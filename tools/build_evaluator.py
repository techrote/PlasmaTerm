"""Build and extraction-test source/Windows evaluators from this checkout."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener
import zipfile

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from qualify_reactive import source_identity

def command(args,cwd=ROOT):
    subprocess.run([str(x) for x in args],cwd=cwd,check=True)

def tracked_paths():
    return [name for name in subprocess.check_output(
        ["git","ls-files","-z"],cwd=ROOT).decode().split("\0") if name]

def web_smoke(prefix,cwd,report):
    """Read the served packaged assets and exercise its real authenticated API."""
    process=subprocess.Popen([str(x) for x in [*prefix,"--web","--control","--port","0",
                              "--serve-seconds","8"]],cwd=cwd,stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT,text=True,encoding="utf-8",errors="replace")
    lines=queue.Queue()
    def drain():
        for line in process.stdout:
            lines.put(line)
        lines.put(None)
    reader=threading.Thread(target=drain,daemon=True);reader.start()
    origin=token=None
    result={"scope":"actual packaged HTTP asset reads and loopback control; no browser display", "assets":[]}
    try:
        deadline=time.monotonic()+8
        while origin is None or token is None:
            line=lines.get(timeout=max(.01,deadline-time.monotonic()))
            if line is None:
                raise RuntimeError("evaluator exited before HTTP startup")
            if line.startswith("PlasmaTerm loopback: "):
                origin=line.strip().split(": ",1)[1]
            if line.startswith("Control explicitly enabled. Bearer token: "):
                token=line.strip().split("Bearer token: ",1)[1]
            if time.monotonic()>deadline:
                raise RuntimeError("evaluator HTTP startup timed out")
        if not origin.startswith("http://127.0.0.1:"):
            raise RuntimeError("evaluator did not bind IPv4 loopback")
        http=build_opener(ProxyHandler({}))
        for relative in ("instrument-web/reactive.html","instrument-web/reactive.css",
                         "instrument-web/reactive-app.mjs","instrument-web/reactive-fields.mjs",
                         "instrument-web/reactive-modulation.mjs","instrument-web/reactive-document.mjs",
                         "instrument-web/reactive-presentation.mjs","instrument-web/field.mjs",
                         "examples/recorded-modulation-v1.json","browser-legacy/web/index.html",
                         "browser-legacy/web/plasma-browser.js","browser-legacy/web/plasma-worker.js",
                         "browser-legacy/web/plasma-lut-editor.mjs","browser-legacy/web/plasma-colourway.mjs",
                         "browser-legacy/plasma.py","browser-legacy/plasma_config_gen.py",
                         "browser-legacy/plasma.conf.example"):
            with http.open(origin+"/"+relative,timeout=1) as response:
                actual=response.read(2_000_001)
            expected=(ROOT/relative).read_bytes()
            if actual!=expected:
                raise RuntimeError("packaged HTTP asset differs: "+relative)
            result["assets"].append({"path":relative,"bytes":len(actual),
                                     "sha256":hashlib.sha256(actual).hexdigest()})
        with http.open(origin+"/?scene=19&demo=synthetic",timeout=1) as response:
            if not response.geturl().endswith("/instrument-web/reactive.html?scene=19&demo=synthetic"):
                raise RuntimeError("packaged root redirect lost startup options")
        with http.open(origin+"/instrument-v2.json",timeout=1) as response:
            served=json.load(response)
        if served!=json.loads((ROOT/"instrument-v2.json").read_text(encoding="utf-8")):
            raise RuntimeError("packaged served catalogue differs")
        try:
            http.open(origin+"/v1/status",timeout=1)
        except HTTPError as error:
            if error.code!=401:
                raise
        else:
            raise RuntimeError("packaged receiver accepted an unauthenticated read")
        headers={"Authorization":"Bearer "+token,"Content-Type":"application/json"}
        packet={"version":1,"sequence":0,"channels":{"energy":.25,"kick":-.5,"tilt":.1}}
        request=Request(origin+"/v1/control",data=json.dumps(packet).encode(),headers=headers)
        with http.open(request,timeout=1) as response:
            acknowledgement=json.load(response)
        if acknowledgement!={"version":1,"accepted":True,"sequence":0}:
            raise RuntimeError("packaged receiver did not acknowledge the snapshot")
        with http.open(Request(origin+"/v1/signals",headers=headers),timeout=1) as response:
            received=json.load(response)
        if received["channels"]!=packet["channels"] or received["stale"] or received["accepted"]!=1:
            raise RuntimeError("packaged receiver snapshot differs")
        result.update(authenticated_exchange=True,unauthenticated_read_refused=True,
                      canonical_root=True,exact_catalogue=True,credentials_recorded=False)
        result["exit_code"]=process.wait(timeout=10)
        if result["exit_code"]:
            raise RuntimeError("packaged HTTP server did not stop cleanly")
        result["passed"]=True
    except BaseException as error:
        result["passed"]=False
        result["error"]=type(error).__name__
        raise
    finally:
        if process.poll() is None:
            process.terminate()
            try: process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                process.kill();process.wait(timeout=2)
        reader.join(2)
        process.stdout.close()
        Path(report).write_text(json.dumps(result,indent=2)+"\n",encoding="utf-8")
    return result

def build_source(out):
    target=out/"PlasmaTerm-reactive-source.zip"
    paths=tracked_paths()
    with zipfile.ZipFile(target,"w",zipfile.ZIP_DEFLATED,compresslevel=9) as archive:
        for name in paths:
            if name and (ROOT/name).is_file():
                archive.write(ROOT/name,name)
        archive.writestr("SOURCE.json",json.dumps(source_identity(),indent=2)+"\n")
    with tempfile.TemporaryDirectory(prefix="plasmaterm-source-") as tmp:
        with zipfile.ZipFile(target) as archive:
            archive.extractall(tmp)
        command([sys.executable,"plasma_reactive.py","--list"],cwd=tmp)
        command([sys.executable,"plasma_reactive.py","--ppm","smoke.ppm","--cols","40","--rows","20","--time",".2"],cwd=tmp)
        if (Path(tmp)/"smoke.ppm").stat().st_size<=2400:
            raise RuntimeError("extracted source render failed")
        command([sys.executable,"tools/build_reactive_catalogue.py","--check"],cwd=tmp)
    return target

MENU=r"""@echo off
cd /d "%~dp0"
echo PlasmaTerm REACTIVE-005 - Draft evaluator
echo.
echo 1 Terminal instrument
echo 2 Browser instrument
echo 3 Original native legacy
echo 4 Explicit synthetic reactive demo
echo 5 Explicit own-process CPU demo
echo 6 Browser with explicit loopback control
choice /C 123456 /N /M "Choose: "
if errorlevel 7 exit /b 1
if not errorlevel 1 exit /b 0
if errorlevel 6 goto control
if errorlevel 5 goto cpu
if errorlevel 4 goto demo
if errorlevel 3 goto legacy
if errorlevel 2 goto browser
call 001-TERMINAL.cmd
exit /b
:browser
call 002-BROWSER.cmd
exit /b
:legacy
call 003-ORIGINAL-LEGACY.cmd
exit /b
:demo
call 004-SYNTHETIC-RELAY.cmd
exit /b
:cpu
call 005-OWN-CPU-GARDEN.cmd
exit /b
:control
call 006-BROWSER-CONTROL.cmd
"""

def build_windows(out,source):
    if os.name!="nt":
        raise RuntimeError("Windows executables must be built and run on Windows")
    candidate=out/"PlasmaTerm-Windows-x64"
    if candidate.exists():
        raise RuntimeError("candidate directory exists; use a new output directory")
    candidate.mkdir()
    (candidate/"SOURCE.json").write_text(json.dumps(source_identity(),indent=2)+"\n",encoding="utf-8")
    shutil.copy2(ROOT/"LICENSE",candidate/"LICENSE")
    shutil.copy2(source,candidate/source.name)
    shutil.copy2(ROOT/"docs/reactive-visual-instrument-005.md",candidate/"START-HERE.md")
    with tempfile.TemporaryDirectory(prefix="plasmaterm-build-") as tmp:
        options=[sys.executable,"-m","PyInstaller","--noconfirm","--clean","--onedir",
         "--console","--distpath",candidate,"--workpath",Path(tmp)/"work",
         "--specpath",tmp,"--paths",ROOT]
        data=[]
        asset_names=("instrument-v1.json","instrument-v2.json","instrument-web","browser-legacy","examples")
        assets=Path(tmp)/"assets"
        for name in tracked_paths():
            if any(name==prefix or name.startswith(prefix+"/") for prefix in asset_names):
                target=assets/name
                target.parent.mkdir(parents=True,exist_ok=True)
                shutil.copy2(ROOT/name,target)
        for name in asset_names:
            destination=name if (ROOT/name).is_dir() else "."
            # Runtime asset directories must not collect untracked sessions,
            # user configuration or Python caches created during qualification.
            data+=["--add-data",str(assets/name)+os.pathsep+destination]
        data+=["--add-data",str(candidate/"SOURCE.json")+os.pathsep+"."]
        command(options+["--name","PlasmaTermReactive",*data,ROOT/"plasma_reactive.py"])
        command(options+["--name","PlasmaTermLegacy",ROOT/"plasma.py"])
    launches={
      "001-TERMINAL.cmd":r'"%~dp0PlasmaTermReactive\PlasmaTermReactive.exe" --hud',
      "002-BROWSER.cmd":r'"%~dp0PlasmaTermReactive\PlasmaTermReactive.exe" --web --open --port 0',
      "003-ORIGINAL-LEGACY.cmd":r'"%~dp0PlasmaTermLegacy\PlasmaTermLegacy.exe"',
      "004-SYNTHETIC-RELAY.cmd":r'"%~dp0PlasmaTermReactive\PlasmaTermReactive.exe" --scene 19 --demo synthetic --hud',
      "005-OWN-CPU-GARDEN.cmd":r'"%~dp0PlasmaTermReactive\PlasmaTermReactive.exe" --scene 21 --demo self-cpu --hud',
      "006-BROWSER-CONTROL.cmd":r'"%~dp0PlasmaTermReactive\PlasmaTermReactive.exe" --web --open --control --scene 19 --port 0'}
    for name,line in launches.items():
        (candidate/name).write_bytes(('@echo off\ncd /d "%~dp0"\n'+line+'\nif errorlevel 1 pause\n').replace("\n","\r\n").encode("ascii"))
    (candidate/"000-START.cmd").write_bytes(MENU.replace("\n","\r\n").encode("ascii"))
    binary=candidate/"PlasmaTermReactive/PlasmaTermReactive.exe"
    command([binary,"--list"])
    command([binary,"--headless","--frames","12","--cols","40","--rows","20","--report",candidate/"frozen-software-smoke.json"])
    for mode,scene in [("synthetic","19"),("recorded","19"),("self-cpu","21")]:
        command([binary,"--headless","--demo",mode,"--scene",scene,"--frames","4","--cols","24","--rows","12",
                 "--report",candidate/("frozen-"+mode+"-smoke.json")])
    command([binary,"--ppm",candidate/"frozen-render.ppm","--cols","40","--rows","20","--time","1","--scene","12"])
    web_smoke([binary],candidate,candidate/"frozen-http-smoke.json")
    hashes={p.relative_to(candidate).as_posix():hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(candidate.rglob("*")) if p.is_file()}
    (candidate/"SHA256SUMS.json").write_text(json.dumps(hashes,indent=2)+"\n",encoding="utf-8")
    target=out/"PlasmaTerm-Windows-x64.zip"
    with zipfile.ZipFile(target,"w",zipfile.ZIP_DEFLATED,compresslevel=9) as archive:
        for p in sorted(candidate.rglob("*")):
            if p.is_file():
                archive.write(p,p.relative_to(candidate))
    with tempfile.TemporaryDirectory(prefix="PlasmaTerm extracted evaluator ") as tmp:
        with zipfile.ZipFile(target) as archive:
            archive.extractall(tmp)
        extracted=Path(tmp)
        for name,expected in hashes.items():
            if hashlib.sha256((extracted/name).read_bytes()).hexdigest()!=expected:
                raise RuntimeError("extraction checksum mismatch: "+name)
        command([extracted/"PlasmaTermReactive/PlasmaTermReactive.exe","--headless","--frames","4","--cols","20","--rows","10"],cwd=extracted)
        command([extracted/"PlasmaTermReactive/PlasmaTermReactive.exe","--headless","--scene","19","--demo","synthetic","--frames","4","--cols","20","--rows","10"],cwd=extracted)
        web_smoke([extracted/"PlasmaTermReactive/PlasmaTermReactive.exe"],extracted,
                  out/"extracted-http-smoke.json")
        command([extracted/"PlasmaTermLegacy/PlasmaTermLegacy.exe","--help"],cwd=extracted)
        command([sys.executable,ROOT/"tools/qualify_terminal_session.py",
                 "--executable",extracted/"PlasmaTermReactive/PlasmaTermReactive.exe",
                 "--out",out/"terminal-evidence"])
    return target

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out",type=Path,default=Path("reactive-delivery"))
    p.add_argument("--windows",action="store_true")
    args=p.parse_args()
    out=args.out.resolve();out.mkdir(parents=True,exist_ok=True)
    source=build_source(out);files=[source]
    if args.windows:
        files.append(build_windows(out,source))
    (out/"DOWNLOAD-SHA256SUMS.txt").write_text("".join(hashlib.sha256(p.read_bytes()).hexdigest()+"  "+p.name+"\n" for p in files),encoding="ascii")
    (out/"SOURCE.json").write_text(json.dumps(source_identity(),indent=2)+"\n",encoding="utf-8")
    print(json.dumps({"files":[str(p) for p in files],"source":source_identity()},indent=2))

if __name__=="__main__":
    main()
