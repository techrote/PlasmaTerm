"""Strict, shared document boundary for the opt-in v2 instrument."""
from pathlib import Path
import json
import math
import re
import plasma_instrument
from reactive_fields import validate_layers
from reactive_modulation import validate_scene_modulation

MAX_DOCUMENT_BYTES = 1_000_000
ROOT = Path(__file__).resolve().parent


def _text(value, limit):
    return (isinstance(value, str) and 1 <= len(value) <= limit
            and all(ord(c) >= 32 and not 127 <= ord(c) <= 159
                    and not 0xd800 <= ord(c) <= 0xdfff for c in value))


def _integer(value):
    return type(value) in (int, float) and math.isfinite(value) and int(value) == value


def validate_document(doc):
    if isinstance(doc, dict) and type(doc.get("version")) is int and doc["version"] == 1:
        return plasma_instrument.validate(doc)
    if (not isinstance(doc, dict) or set(doc) != {"version", "palettes", "scenes"}
            or not _integer(doc["version"]) or doc["version"] != 2):
        raise ValueError("unsupported instrument document")
    palettes, scenes = doc["palettes"], doc["scenes"]
    if not isinstance(palettes, dict) or not 1 <= len(palettes) <= 64:
        raise ValueError("invalid palette count")
    for name, colors in palettes.items():
        if not _text(name, 64) or not isinstance(colors, list) or not 2 <= len(colors) <= 256:
            raise ValueError("invalid palette")
        if not all(isinstance(c, str) and re.fullmatch(r"[0-9a-fA-F]{6}", c) for c in colors):
            raise ValueError("invalid RGB anchor")
    if not isinstance(scenes, list) or not 1 <= len(scenes) <= 64:
        raise ValueError("invalid composition count")
    names = set()
    for scene in scenes:
        if not isinstance(scene, dict) or set(scene) != {"name", "description", "seed", "layers", "modulation"}:
            raise ValueError("invalid composition schema")
        if not _text(scene["name"], 64) or scene["name"] in names:
            raise ValueError("invalid or duplicate composition name")
        names.add(scene["name"])
        if not _text(scene["description"], 512):
            raise ValueError("invalid composition description")
        if not _integer(scene["seed"]) or not 0 <= scene["seed"] <= 0xffffffff:
            raise ValueError("composition seed must be uint32")
        validate_layers(scene["layers"], palettes)
        validate_scene_modulation(scene["modulation"], scene["layers"])
    return doc


def _unique(pairs):
    result = {}
    for name, value in pairs:
        if name in result:
            raise ValueError("duplicate JSON key: " + repr(name))
        result[name] = value
    return result


def _invalid_constant(value):
    raise ValueError("non-finite JSON value: " + value)


def parse_document(raw):
    if not isinstance(raw, (bytes, str)):
        raise ValueError("document must be JSON bytes or text")
    encoded = raw.encode("utf-8") if isinstance(raw, str) else raw
    if len(encoded) > MAX_DOCUMENT_BYTES:
        raise ValueError("document exceeds 1,000,000 bytes")
    try:
        doc = json.loads(encoded.decode("utf-8"), object_pairs_hook=_unique,
                         parse_constant=_invalid_constant)
    except (UnicodeError, RecursionError) as error:
        raise ValueError("invalid JSON encoding or nesting") from error
    return validate_document(doc)


def load_document(path=ROOT / "instrument-v2.json"):
    with Path(path).open("rb") as handle:
        return parse_document(handle.read(MAX_DOCUMENT_BYTES + 1))


def save_document(doc, path):
    """Explicit user save; atomically replace only the requested document."""
    import os
    import tempfile
    validate_document(doc)
    encoded = (json.dumps(doc, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    if len(encoded) > MAX_DOCUMENT_BYTES:
        raise ValueError("document exceeds 1,000,000 bytes")
    path = Path(path)
    name = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".plasmaterm-save-", delete=False) as handle:
            name = handle.name
            handle.write(encoded)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(name, path)
    finally:
        if name is not None and os.path.exists(name):
            os.unlink(name)


__all__ = ["validate_document", "parse_document", "load_document", "save_document", "MAX_DOCUMENT_BYTES"]
