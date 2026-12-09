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
import tempfile
import time
import numpy as np
from plasma_instrument import serialize
from plasma_reactive import ReactiveSession, demo_channels
from reactive_document import load_document
from reactive_terminal import TerminalRenderer

ROOT=Path(__file__).resolve().parent
SOURCE_FILES=["plasma.py","plasma_config_gen.py","plasma_instrument.py",
 "plasma_reactive.py","reactive_fields.py","reactive_modulation.py",
 "reactive_terminal.py","reactive_control.py","reactive_document.py","instrument-v2.json",
 "instrument-v1.json","examples/recorded-modulation-v1.json",
 "tools/reactive_signal_demo.py","instrument-web/field.mjs","instrument-web/reactive-fields.mjs",
 "instrument-web/reactive-modulation.mjs","instrument-web/reactive-document.mjs",
 "instrument-web/reactive-presentation.mjs","instrument-web/reactive-app.mjs",
 "instrument-web/reactive.html","instrument-web/reactive.css","qualify_reactive.py",
 "requirements-reactive.txt","requirements-reactive-build.txt"]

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

def _file_sha256(path):
    digest=hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda:stream.read(1024*1024),b""):
            digest.update(chunk)
    return digest.hexdigest()


def _gif_durations(frames,fps):
    """Quantize cumulative timestamps, preserving the clip's total duration."""
    if type(frames) is not int or not 1<=frames<=450 or type(fps) is not int or not 1<=fps<=100:
        raise ValueError("bounded GIF frame count/rate required")
    boundaries=[10*((i*100+fps//2)//fps) for i in range(frames+1)]
    return [b-a for a,b in zip(boundaries,boundaries[1:])]


def _gif_metadata(path,frames,size,duration_ms):
    from PIL import Image
    with Image.open(path) as image:
        if image.size!=size or image.n_frames!=frames:
            raise RuntimeError("encoded GIF dimensions/frame count differ from the rendered sequence")
        durations=[]
        for index in range(image.n_frames):
            image.seek(index)
            durations.append(image.info.get("duration",0))
        if sum(durations)!=duration_ms or any(delay<=0 for delay in durations):
            raise RuntimeError("encoded GIF timing differs from the rendered sequence")
    return {"file":Path(path).name,"width":size[0],"height":size[1],"frames":frames,
            "duration_ms":sum(durations),"mean_fps":1000*frames/sum(durations),
            "frame_delay_ms":sorted(set(durations)),"sha256":_file_sha256(path)}


def _write_streaming_gif(path,frame_at,frames,fps):
    """Encode one frame at a time with a stable per-clip 256-colour palette."""
    from PIL import Image,GifImagePlugin
    durations=_gif_durations(frames,fps)
    samples=[]
    for index in sorted({0,frames//4,frames//2,3*frames//4,frames-1}):
        frame=frame_at(index)
        frame.thumbnail((384,510),Image.Resampling.NEAREST)
        samples.append(frame)
    sheet=Image.new("RGB",(sum(sample.width for sample in samples),max(sample.height for sample in samples)))
    x=0
    for sample in samples:
        sheet.paste(sample,(x,0));x+=sample.width
        sample.close()
    palette=sheet.quantize(colors=256,method=Image.Quantize.MEDIANCUT,dither=Image.Dither.NONE)
    sheet.close()
    first=frame_at(0);size=first.size
    with Path(path).open("wb") as stream:
        for index in range(frames):
            frame=first if index==0 else frame_at(index)
            if frame.size!=size:
                raise RuntimeError("animation frame dimensions changed")
            indexed=frame.quantize(palette=palette,dither=Image.Dither.NONE)
            frame.close()
            if index==0:
                for chunk in GifImagePlugin.getheader(indexed,info={"loop":0,"optimize":False})[0]:
                    stream.write(chunk)
            for chunk in GifImagePlugin.getdata(indexed,duration=durations[index],disposal=2):
                stream.write(chunk)
            indexed.close()
        stream.write(b";")
    palette.close()
    return _gif_metadata(path,frames,size,sum(durations))


def _spooled_frame(path,index,cols,rows,size):
    from PIL import Image
    length=cols*rows*3
    with Path(path).open("rb") as stream:
        stream.seek(index*length)
        data=stream.read(length)
    if len(data)!=length:
        raise RuntimeError("incomplete RGB frame spool")
    return Image.frombytes("RGB",(cols,rows),data).resize(size,Image.Resampling.NEAREST)


def gallery(doc,out,seconds=8,preroll=12):
    from PIL import Image,ImageDraw,ImageFont
    if type(seconds) is not int or not 1<=seconds<=30 or type(preroll) is not int or not 0<=preroll<=60:
        raise ValueError("gallery capture/preroll outside bounded export limits")
    if len(doc["scenes"])!=24:
        raise ValueError("the delivered gallery must contain all 24 authored compositions")
    source=source_identity()
    images=out/"animations";images.mkdir(parents=True,exist_ok=True)
    font=ImageFont.load_default(size=14)
    cols,rows,fps=96,36,15
    frames=seconds*fps
    records=[];thumbnails=[]
    with tempfile.TemporaryDirectory(prefix="render-spool-",dir=out) as temporary:
        spool=Path(temporary);raw_paths=[]
        for scene,spec in enumerate(doc["scenes"]):
            session=ReactiveSession(doc)
            digest=hashlib.sha256();previous=None;temporal=[];captured=0
            demo="synthetic" if scene==19 else "none"
            raw_path=spool/("%02d.rgb"%scene);raw_paths.append(raw_path)
            with raw_path.open("wb") as stream:
                for tick in range((preroll+seconds)*60):
                    stamp=tick/60
                    rgb=session.render(scene,cols,rows,stamp,external=demo_channels(demo,stamp))
                    if tick<preroll*60 or (tick-preroll*60)%4:
                        continue
                    raw=rgb.tobytes();digest.update(raw);stream.write(raw);captured+=1
                    if previous is not None:
                        temporal.append(float(np.abs(rgb.astype(np.int16)-previous.astype(np.int16)).mean()))
                    previous=rgb.copy()
            if captured!=frames:
                raise RuntimeError("incomplete captured composition")
            slug=spec["name"].lower().replace(" ","-")
            target=images/("%02d-%s.gif"%(scene+1,slug))
            frame_at=lambda index,path=raw_path:_spooled_frame(path,index,cols,rows,(288,216))
            encoded=_write_streaming_gif(target,frame_at,frames,fps)
            thumbnail=target.with_suffix(".png")
            with frame_at(0) as frame:
                frame.save(thumbnail)
            thumbnails.append(thumbnail)
            records.append({"scene":scene,"name":spec["name"],"file":target.name,
             "frames":frames,"fps":fps,"preroll_seconds":preroll,"capture_seconds":seconds,
             "cols":cols,"rows":rows,"demo":demo,"rgb_sequence_sha256":digest.hexdigest(),
             "mean_adjacent_frame_rgb_change":statistics.mean(temporal),
             "gif_sha256":encoded["sha256"],"encoded_gif":encoded,
             "field_stats":session.engine.stats})
            print("Exported",spec["name"],flush=True)
        poster=Image.new("RGB",(1200,1600),"#0a101b");draw=ImageDraw.Draw(poster)
        draw.text((20,16),"PLASMATERM / REACTIVE-005",font=ImageFont.load_default(size=26),fill="#daf1ed")
        draw.text((20,55),"24 authored compositions / native cell RGB / %d seconds from reset"%preroll,font=font,fill="#91a9be")
        for i,thumbnail in enumerate(thumbnails):
            x,y=12+(i%4)*298,86+(i//4)*250
            with Image.open(thumbnail) as thumb:
                poster.paste(thumb,(x,y))
            draw.text((x+2,y+221),"%02d  %s"%(i+1,doc["scenes"][i]["name"]),font=font,fill="#d4e2eb")
        poster.save(out/"composition-atlas.png");poster.close()

        def atlas_frame(index):
            image=Image.new("RGB",(768,1020),"#0a101b")
            draw=ImageDraw.Draw(image)
            for i,path in enumerate(raw_paths):
                x,y=(i%4)*192,(i//4)*170
                with _spooled_frame(path,index,cols,rows,(192,144)) as tile:
                    image.paste(tile,(x,y))
                draw.text((x+5,y+149),"%02d  %s"%(i+1,doc["scenes"][i]["name"]),font=font,fill="#d4e2eb")
            return image

        atlas={"gif":_write_streaming_gif(out/"composition-atlas.gif",atlas_frame,frames,fps),
               "png":{"file":"composition-atlas.png","width":1200,"height":1600,
                      "sha256":_file_sha256(out/"composition-atlas.png")},"mp4":None}
        ffmpeg=shutil.which("ffmpeg")
        if ffmpeg:
            video=out/"composition-atlas.mp4"
            process=subprocess.Popen([ffmpeg,"-hide_banner","-loglevel","error","-y",
              "-f","rawvideo","-pix_fmt","rgb24","-s","768x1020","-r",str(fps),"-i","-",
              "-an","-c:v","libx264","-threads","2","-preset","medium","-crf","19","-pix_fmt","yuv420p",
              "-movflags","+faststart",
              str(video)],stdin=subprocess.PIPE)
            try:
                for index in range(frames):
                    with atlas_frame(index) as frame:
                        process.stdin.write(frame.tobytes())
                process.stdin.close()
                if process.wait(timeout=120):
                    raise RuntimeError("ffmpeg failed to encode the actual rendered frames")
            except BaseException:
                process.kill();process.wait()
                raise
            atlas["mp4"]={"file":video.name,"width":768,"height":1020,"frames":frames,
                          "fps":fps,"duration_ms":seconds*1000,"sha256":_file_sha256(video),
                          "encoder":subprocess.check_output([ffmpeg,"-version"],text=True,timeout=10).splitlines()[0]}
            ffprobe=shutil.which("ffprobe")
            if ffprobe:
                probe=json.loads(subprocess.check_output([ffprobe,"-v","error","-count_frames",
                  "-select_streams","v:0","-show_entries","stream=width,height,nb_read_frames,duration",
                  "-of","json",str(video)],text=True,timeout=120))["streams"][0]
                if (probe["width"],probe["height"],int(probe["nb_read_frames"]))!=(768,1020,frames) or abs(float(probe["duration"])-seconds)>.001:
                    raise RuntimeError("encoded MP4 geometry/timing differs from the rendered sequence")
                atlas["mp4"]["decoded_probe"]=probe
    if source_identity()!=source:
        raise RuntimeError("source changed during gallery generation; rerun the frozen candidate")
    return {"scope":"Actual native engine RGB at cell aspect 1:2; no terminal capture or generated illustration",
     "loop_note":"GIF playback repeats an evolving excerpt; this is not a seamless mathematical loop",
     "encoding":"One stable 256-colour palette per GIF, no dithering; exact total duration through cumulative centisecond scheduling",
     "memory_policy":"Disk-spooled native RGB; one scene/frame encoded at a time; no retained movie-frame lists",
     "source":source,"compositions":records,"atlas":atlas}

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
