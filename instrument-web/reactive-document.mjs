/* Strict reactive document boundary; legacy v1 validation stays unchanged. */
import {validate as validateV1} from "./field.mjs";
import {validateLayers} from "./reactive-fields.mjs";
import {validateSceneModulation} from "./reactive-modulation.mjs";

export const MAX_DOCUMENT_BYTES = 1000000;
const exact = (o, keys) => o !== null && typeof o === "object" && !Array.isArray(o)
  && Object.keys(o).length === keys.length && keys.every(k => Object.hasOwn(o, k));
const text = (s, length) => typeof s === "string" && [...s].length >= 1
  && [...s].length <= length && [...s].every(c => {
    const n=c.codePointAt(0);
    return n>=32 && !(n>=127 && n<=159) && !(n>=0xd800 && n<=0xdfff);
  });

export function validateDocument(doc) {
  if (doc?.version === 1) return validateV1(doc);
  if (!exact(doc, ["version", "palettes", "scenes"]) || doc.version !== 2)
    throw new Error("Unsupported instrument document");
  const p = doc.palettes;
  if (p === null || typeof p !== "object" || Array.isArray(p)
      || Object.keys(p).length < 1 || Object.keys(p).length > 64)
    throw new Error("Invalid palette count");
  for (const [name, colors] of Object.entries(p)) {
    if (!text(name, 64) || !Array.isArray(colors) || colors.length < 2 || colors.length > 256
        || !colors.every(c => typeof c === "string" && /^[0-9a-fA-F]{6}$/.test(c)))
      throw new Error("Invalid RGB palette");
  }
  if (!Array.isArray(doc.scenes) || doc.scenes.length < 1 || doc.scenes.length > 64)
    throw new Error("Invalid composition count");
  const names = new Set();
  for (const s of doc.scenes) {
    if (!exact(s, ["name", "description", "seed", "layers", "modulation"]))
      throw new Error("Invalid composition schema");
    if (!text(s.name, 64) || names.has(s.name)) throw new Error("Invalid or duplicate composition name");
    names.add(s.name);
    if (!text(s.description, 512)) throw new Error("Invalid composition description");
    if (!Number.isInteger(s.seed) || s.seed < 0 || s.seed > 0xffffffff)
      throw new Error("Composition seed must be uint32");
    validateLayers(s.layers, p);
    validateSceneModulation(s.modulation, s.layers);
  }
  return doc;
}

// Scan JSON object member names before parsing. This executes no user code.
function rejectDuplicates(raw) {
  let i = 0;
  const ws = () => { while (i < raw.length && /\s/.test(raw[i])) i++; };
  function string() {
    const start = i++;
    while (i < raw.length) {
      if (raw[i] === "\\") { i += 2; continue; }
      if (raw[i++] === '"') return JSON.parse(raw.slice(start, i));
    }
    throw new Error("Unterminated JSON string");
  }
  function value(depth) {
    if (depth > 64) throw new Error("JSON nesting exceeds 64 levels");
    ws();
    if (raw[i] === "{") {
      i++; ws(); const seen = new Set();
      if (raw[i] === "}") { i++; return; }
      while (i < raw.length) {
        ws(); if (raw[i] !== '"') throw new Error("Invalid JSON object");
        const key = string();
        if (seen.has(key)) throw new Error("Duplicate JSON key: " + key);
        seen.add(key); ws(); if (raw[i++] !== ":") throw new Error("Invalid JSON object");
        value(depth + 1); ws();
        if (raw[i] === "}") { i++; return; }
        if (raw[i++] !== ",") throw new Error("Invalid JSON object");
      }
    } else if (raw[i] === "[") {
      i++; ws(); if (raw[i] === "]") { i++; return; }
      while (i < raw.length) {
        value(depth + 1); ws();
        if (raw[i] === "]") { i++; return; }
        if (raw[i++] !== ",") throw new Error("Invalid JSON array");
      }
    } else if (raw[i] === '"') string();
    else {
      const start = i;
      while (i < raw.length && !/[\s,\]}]/.test(raw[i])) i++;
      if (start === i) throw new Error("Invalid JSON value");
    }
  }
  value(0); ws();
  if (i !== raw.length) throw new Error("Unexpected JSON suffix");
}

export function parseDocument(raw) {
  if (typeof raw !== "string" || new TextEncoder().encode(raw).length > MAX_DOCUMENT_BYTES)
    throw new Error("Document exceeds 1,000,000 bytes");
  rejectDuplicates(raw);
  return validateDocument(JSON.parse(raw));
}
