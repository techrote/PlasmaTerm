import assert from "node:assert/strict";
import fs from "node:fs";
import {compileReactive} from "./reactive-fields.mjs";
import {compileModulation} from "./reactive-modulation.mjs";
import {parseDocument,validateDocument} from "./reactive-document.mjs";
const doc=parseDocument(fs.readFileSync(new URL("../instrument-v2.json",import.meta.url),"utf8"));
assert.equal(doc.scenes.length,24);
const samples=[],signatures=new Set();
for(let scene=0;scene<doc.scenes.length;scene++){
 const render=compileReactive(doc),mod=compileModulation(doc.scenes[scene].modulation);
 for(let frame=0;frame<=90;frame++){
  const t=frame/60,external={energy:Math.sin(t*.7),kick:Math.cos(t*2.1),tilt:Math.sin(t*.2),cpu:.2};
  const resolved=mod(t,doc.scenes[scene].layers,external);
  const rgb=render(scene,31,13,t,1,resolved.layers);
  if([0,17,59,90].includes(frame))samples.push({scene,frame,cols:31,rows:13,rgb:Buffer.from(rgb).toString("base64")});
  if(frame===90)signatures.add(Buffer.from(rgb).toString("base64"));
 }
}
assert.equal(signatures.size,24);
assert.throws(()=>parseDocument('{"version":2,"version":2}'));
const duplicate=structuredClone(doc);duplicate.scenes[1].name=duplicate.scenes[0].name;
assert.throws(()=>validateDocument(duplicate));
const invalid=structuredClone(doc);invalid.scenes[0].modulation.routes[0].layer=3;
assert.throws(()=>validateDocument(invalid));
if(process.argv.includes("--samples"))process.stdout.write(JSON.stringify(samples));
else console.log(JSON.stringify({compositions:24,samples:samples.length,signatures:signatures.size,validation:"passed"}));
