"""Rebuild the authored REACTIVE-005 score book without random search."""
import argparse
from copy import deepcopy
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

def catalogue():
    spec = json.loads((ROOT / "tools" / "reactive-scores.json").read_text(encoding="utf-8"))
    scenes = deepcopy(spec["scenes"])
    for scene in scenes:
        scene["layers"] = [{**spec["defaults"], **layer} for layer in scene["layers"]]
    return {"version": 2, "palettes": {name: value.split() for name, value in spec["palettes"].items()},
            "scenes": scenes}

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--output", type=Path, default=ROOT / "instrument-v2.json")
    args = parser.parse_args()
    doc = catalogue()
    if args.check:
        if json.loads(args.output.read_text(encoding="utf-8")) != doc:
            raise SystemExit("Catalogue differs from the authored scores.")
        print("Authored catalogue is reproducible: 24 compositions.")
    else:
        args.output.write_text(json.dumps(doc, ensure_ascii=False, indent=2)+"\n", encoding="utf-8")

if __name__ == "__main__":
    main()
