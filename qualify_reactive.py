"""Source-bound software measurements and actual reactive animation exports.

These timings cover fields and ANSI serialization, not physical presentation.
"""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import platform
import shutil
import statistics
import subprocess
import time
import numpy as np
from plasma_instrument import serialize
from plasma_reactive import ReactiveSession, demo_channels
from reactive_document import load_document
from reactive_terminal import TerminalRenderer

ROOT=Path(__file__).resolve().parent
SOURCE_FILES=["plasma_reactive.py","reactive_fields.py","reactive_modulation.py",
 "reactive_terminal.py","reactive_control.py","reactive_document.py","instrument-v2.json",
 "tools/reactive_signal_demo.py","instrument-web/reactive-fields.mjs",
 "instrument-web/reactive-modulation.mjs","instrument-web/reactive-document.mjs",
 "instrument-web/reactive-presentation.mjs","instrument-web/reactive-app.mjs",
 "instrument-web/reactive.html","instrument-web/reactive.css","qualify_reactive.py"]

def source_identity():
    def git(*args):
        try:
            return subprocess.check_output(["git",*args],cwd=ROOT,text=True,stderr=subprocess.DEVNULL).strip()
        except (OSError,subprocess.CalledProcessError):
            return None
    hashes={name:hashlib.sha256((ROOT/name).read_bytes()).hexdigest() for name in SOURCE_FILES}
    encoded=json.dumps(hashes,sort_keys=True,separators=(",",":")).encode()
    return {"commit":git("rev-parse","HEAD"),"tree":git("rev-parse","HEAD^{tree}"),
            "tracked_source_dirty":bool(git("diff","HEAD","--",*SOURCE_FILES)),
            "runtime_sha256":hashlib.sha256(encoded).hexdigest(),"files":hashes}

def distribution(values):
    ordered=sorted(values)
    return {"median":statistics.median(ordered),
            "p99":ordered[min(len(ordered)-1,math.ceil(len(ordered)*.99)-1)],
            "maximum":max(ordered),"samples":len(ordered)}

def benchmark(doc,frames):
    results=[]
    for cols,rows in [(120,40),(200,60)]:
        for scene in [0,6,12,16,19,23]:
            session=ReactiveSession(doc)
            renderers={"exact_delta":TerminalRenderer("truecolor",256,0),
                       "balanced_delta":TerminalRenderer("truecolor",64,2),
                       "xterm256_delta":TerminalRenderer("ansi256",256,0),
                       "budget_16k":TerminalRenderer("truecolor",64,2,16_384)}
            records={name:{"ms":[],"bytes":[],"error":[],"pending":[]}
                     for name in ["full_truecolor",*renderers]}
            field_ms=[]
            for frame in range(frames+10):
                stamp=frame/40
                before=time.perf_counter()
                rgb=session.render(scene,cols,rows,stamp)
                field_elapsed=(time.perf_counter()-before)*1000
                names=list(records);shift=frame%len(names)
                for name in names[shift:]+names[:shift]:
                    before=time.perf_counter()
                    packet=serialize(rgb) if name=="full_truecolor" else renderers[name].render(rgb)
                    elapsed=(time.perf_counter()-before)*1000
                    if frame<10:
                        continue
                    record=records[name]
                    record["ms"].append(elapsed);record["bytes"].append(len(packet))
                    if name=="full_truecolor":
                        error,pending=0.0,0
                    else:
                        renderer=renderers[name]
                        error=float(np.abs(rgb.astype(np.int16)-renderer._screen_rgb.astype(np.int16)).mean())
                        pending=renderer.stats["pending_cells"]
                    record["error"].append(error);record["pending"].append(pending)
                if frame>=10:
                    field_ms.append(field_elapsed)
            reference=statistics.mean(records["full_truecolor"]["bytes"])
            variants={}
            for name,record in records.items():
                totals=[a+b for a,b in zip(field_ms,record["ms"])]
                idle=len(serialize(rgb))
                if name!="full_truecolor":
                    for _ in range(200):
                        idle=len(renderers[name].render(rgb))
                        if idle==0:
                            break
                variants[name]={"serialization_ms":distribution(record["ms"]),
                 "field_plus_serialization_ms":distribution(totals),
                 "mean_bytes_per_frame":statistics.mean(record["bytes"]),
                 "byte_reduction_percent":100*(1-statistics.mean(record["bytes"])/reference),
                 "mean_absolute_rgb_error":statistics.mean(record["error"]),
                 "max_pending_cells":max(record["pending"]),
                 "steady_static_frame_bytes":idle}
            results.append({"scene":scene,"name":doc["scenes"][scene]["name"],
             "cols":cols,"rows":rows,"transport_fps":40,"field_ms":distribution(field_ms),
             "variants":variants,"field_stats":session.engine.stats})
            print("Measured",cols,rows,doc["scenes"][scene]["name"],flush=True)
    return results

def gallery(doc,out,seconds=8,preroll=12):
    from PIL import Image,ImageDraw,ImageFont
    images=out/"animations";images.mkdir(parents=True,exist_ok=True)
    font=ImageFont.load_default(size=14)
    cols,rows,fps=96,36,15
    tiles=[[] for _ in range(seconds*fps)]
    records=[];thumbnails=[]
    for scene,spec in enumerate(doc["scenes"]):
        session=ReactiveSession(doc)
        saved=[];digest=hashlib.sha256();previous=None;temporal=[]
        demo="synthetic" if scene==19 else "none"
        for tick in range((preroll+seconds)*60):
            stamp=tick/60
            rgb=session.render(scene,cols,rows,stamp,external=demo_channels(demo,stamp))
            if tick<preroll*60 or (tick-preroll*60)%4:
                continue
            digest.update(rgb.tobytes())
            if previous is not None:
                temporal.append(float(np.abs(rgb.astype(np.int16)-previous.astype(np.int16)).mean()))
            previous=rgb.copy()
            frame=Image.fromarray(rgb).resize((288,216),Image.Resampling.NEAREST)
            saved.append(frame)
            tile=Image.new("RGB",(192,170),"#0a101b")
            tile.paste(frame.resize((192,144),Image.Resampling.NEAREST),(0,0))
            ImageDraw.Draw(tile).text((5,149),"%02d  %s"%(scene+1,spec["name"]),font=font,fill="#d4e2eb")
            tiles[len(saved)-1].append(tile)
        slug=spec["name"].lower().replace(" ","-")
        target=images/("%02d-%s.gif"%(scene+1,slug))
        saved[0].save(target,save_all=True,append_images=saved[1:],duration=1000/fps,
                      loop=0,optimize=False,disposal=2)
        saved[0].save(images/("%02d-%s.png"%(scene+1,slug)))
        thumbnails.append(saved[0])
        records.append({"scene":scene,"name":spec["name"],"file":target.name,
         "frames":len(saved),"fps":fps,"preroll_seconds":preroll,"capture_seconds":seconds,
         "cols":cols,"rows":rows,"demo":demo,"rgb_sequence_sha256":digest.hexdigest(),
         "mean_adjacent_frame_rgb_change":statistics.mean(temporal),
         "gif_sha256":hashlib.sha256(target.read_bytes()).hexdigest(),
         "field_stats":session.engine.stats})
        print("Exported",spec["name"],flush=True)
    poster=Image.new("RGB",(1200,1600),"#0a101b");draw=ImageDraw.Draw(poster)
    draw.text((20,16),"PLASMATERM / REACTIVE-005",font=ImageFont.load_default(size=26),fill="#daf1ed")
    draw.text((20,55),"24 authored compositions / native cell RGB / 12 seconds from reset",font=font,fill="#91a9be")
    for i,thumb in enumerate(thumbnails):
        x,y=12+(i%4)*298,86+(i//4)*250
        poster.paste(thumb,(x,y))
        draw.text((x+2,y+221),"%02d  %s"%(i+1,doc["scenes"][i]["name"]),font=font,fill="#d4e2eb")
    poster.save(out/"composition-atlas.png")
    mosaics=[]
    for frame_tiles in tiles:
        image=Image.new("RGB",(768,1020),"#0a101b")
        for i,tile in enumerate(frame_tiles):
            image.paste(tile,((i%4)*192,(i//4)*170))
        mosaics.append(image)
    mosaics[0].save(out/"composition-atlas.gif",save_all=True,append_images=mosaics[1:],
                    duration=1000/fps,loop=0,optimize=False,disposal=2)
    ffmpeg=shutil.which("ffmpeg")
    if ffmpeg:
        process=subprocess.Popen([ffmpeg,"-hide_banner","-loglevel","error","-y",
          "-f","rawvideo","-pix_fmt","rgb24","-s","768x1020","-r",str(fps),"-i","-",
          "-an","-c:v","libx264","-preset","medium","-crf","19","-pix_fmt","yuv420p",
          str(out/"composition-atlas.mp4")],stdin=subprocess.PIPE)
        for image in mosaics:
            process.stdin.write(image.tobytes())
        process.stdin.close()
        if process.wait(timeout=120):
            raise RuntimeError("ffmpeg failed to encode the actual rendered frames")
    return {"scope":"Actual native engine RGB at cell aspect 1:2; no terminal capture or generated illustration",
     "loop_note":"GIF playback repeats an evolving excerpt; this is not a seamless mathematical loop",
     "source":source_identity(),"compositions":records}

def report_markdown(result):
    lines=["# Reactive software qualification","","Commit: "+str(result["source"]["commit"]),
     "Runtime content SHA-256: "+result["source"]["runtime_sha256"],"",result["scope"],"",
     "Exact delta preserves incoming RGB. Other modes change colour precision or defer cells. Their byte reductions are not matched-quality speedups.","",
     "| Composition | Cells | Field median ms | Exact total median ms | xterm256 total median/p99 ms | xterm256 bytes/frame | Reduction | Mean RGB error |",
     "|---|---:|---:|---:|---:|---:|---:|---:|"]
    for row in result["benchmarks"]:
        x=row["variants"]["xterm256_delta"];exact=row["variants"]["exact_delta"]
        total=x["field_plus_serialization_ms"]
        lines.append("| %s | %dx%d | %.3f | %.3f | %.3f / %.3f | %.0f | %.1f%% | %.3f |"%(
         row["name"],row["cols"],row["rows"],row["field_ms"]["median"],
         exact["field_plus_serialization_ms"]["median"],total["median"],total["p99"],
         x["mean_bytes_per_frame"],x["byte_reduction_percent"],x["mean_absolute_rgb_error"]))
    lines+=["","Raw JSON includes all modes, maxima, pending cells, quantization/staleness error, idle traffic and solver statistics.",
            "Physical Windows Terminal presentation and owner hardware throughput require evaluator playback."]
    return "\n".join(lines)+"\n"

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out",type=Path,default=Path("reactive-evidence"))
    p.add_argument("--frames",type=int,default=120)
    p.add_argument("--animations",action="store_true")
    p.add_argument("--gallery-only",action="store_true")
    args=p.parse_args()
    if not 30<=args.frames<=600:
        p.error("frames must be 30..600")
    args.out.mkdir(parents=True,exist_ok=True)
    doc=load_document()
    result={"source":source_identity(),"platform":platform.platform(),"processor":platform.processor(),
     "logical_cpus":os.cpu_count(),"python":platform.python_version(),"numpy":np.__version__,
     "scope":"Software fields and ANSI serialization on this runner; no physical display FPS or terminal write throughput claim.",
     "benchmarks":[] if args.gallery_only else benchmark(doc,args.frames)}
    (args.out/"benchmark.json").write_text(json.dumps(result,indent=2)+"\n",encoding="utf-8")
    (args.out/"BENCHMARK.md").write_text(report_markdown(result),encoding="utf-8")
    if args.animations or args.gallery_only:
        result=gallery(doc,args.out)
        (args.out/"animation-manifest.json").write_text(json.dumps(result,indent=2)+"\n",encoding="utf-8")
    (args.out/"SOURCE.json").write_text(json.dumps(source_identity(),indent=2)+"\n",encoding="utf-8")

if __name__=="__main__":
    main()
