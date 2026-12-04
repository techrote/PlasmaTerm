"""Bounded software rendering benchmark and genuine frame sequence generator."""
import argparse
import configparser
import json
import os
from pathlib import Path
import platform
import statistics
import time
from unittest.mock import patch
import numpy as np
import plasma
import plasma_config_gen as generator
import plasma_instrument as ins

def summary(values):
    v=sorted(values)
    return {"median_ms":statistics.median(v)*1000,
            "p99_ms":v[min(len(v)-1,int(.99*len(v)))]*1000,
            "samples":len(v)}

def timed(fn):
    t=time.perf_counter()
    result=fn()
    return result,time.perf_counter()-t

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--out",type=Path,default=Path("instrument-evidence"))
    p.add_argument("--frames",type=int,default=90,choices=range(10,301))
    args=p.parse_args()
    args.out.mkdir(parents=True,exist_ok=True)
    doc=ins.load_document()
    engine=ins.Engine(doc)
    parser=configparser.ConfigParser()
    parser.read_string(generator.generate_config_text(0))
    result={"platform":platform.platform(),"python":platform.python_version(),
            "numpy":np.__version__,"scope":"software rendering and /dev/null or NUL writes, not physical presentation","legacy":[],"instrument":[]}
    for cols,rows in [(80,24),(120,40),(160,50),(200,60)]:
        for slot in [0,4,9]:
            cfg=plasma.load_config(parser,f"preset-{slot}")
            palette=plasma.compile_palette(plasma.resolve_palette(cfg,parser))
            scalar,fast=[],[]
            byte_count=0
            with patch("os.get_terminal_size",return_value=os.terminal_size((cols,rows))):
                for i in range(-5,args.frames):
                    a=(i/60,palette,cfg["hue_shift"],cfg["fx"],cfg["fy"],cfg["rad"],i/60+10)
                    if i%2:
                        new,dt2=timed(lambda:ins.legacy_render(*a))
                        ref,dt1=timed(lambda:plasma.render(*a))
                    else:
                        ref,dt1=timed(lambda:plasma.render(*a))
                        new,dt2=timed(lambda:ins.legacy_render(*a))
                    if ref!=new:
                        raise AssertionError("legacy frame mismatch")
                    if i>=0:
                        scalar.append(dt1);fast.append(dt2);byte_count+=len(new)
            result["legacy"].append({"cols":cols,"rows":rows,"slot":slot,
                "scalar":summary(scalar),"vectorized":summary(fast),
                "median_speedup":statistics.median(scalar)/statistics.median(fast),
                "bytes_per_frame":byte_count/args.frames})
        for scene in [0,4,15]:
            stages={k:[] for k in ("field_and_palette","serialization","null_write","total")}
            total_bytes=0
            with open(os.devnull,"wb") as sink:
                for i in range(-5,args.frames):
                    start=time.perf_counter()
                    rgb,d1=timed(lambda:engine.render(scene,cols,rows,max(i,0)/60))
                    frame,d2=timed(lambda:ins.serialize(rgb))
                    def write():
                        sink.write(frame);sink.flush()
                    _,d3=timed(write)
                    elapsed=time.perf_counter()-start
                    if i>=0:
                        for k,v in zip(stages,(d1,d2,d3,elapsed)):
                            stages[k].append(v)
                        total_bytes+=len(frame)
            result["instrument"].append({"cols":cols,"rows":rows,"scene":scene,
                **{k:summary(v) for k,v in stages.items()},
                "software_fps":args.frames/sum(stages["total"]),
                "bytes_per_frame":total_bytes/args.frames})
    (args.out/"benchmark.json").write_text(json.dumps(result,indent=2),encoding="utf-8")
    # Each sequence contains 24 exact 96x36 cell frames at 12 samples/sec.
    for i in range(len(doc["scenes"])):
        target=args.out/f"scene-{i:02d}"
        target.mkdir(exist_ok=True)
        for frame in range(24):
            rgb=engine.render(i,96,36,frame/12)
            (target/f"{frame:03d}.ppm").write_bytes(b"P6\n96 36\n255\n"+rgb.tobytes())
    print(json.dumps(result,indent=2))

if __name__=="__main__":
    main()
