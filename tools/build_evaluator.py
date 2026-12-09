"""Build and extraction-test source/Windows evaluators from this checkout."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import zipfile

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from qualify_reactive import source_identity

def command(args,cwd=ROOT):
    subprocess.run([str(x) for x in args],cwd=cwd,check=True)

def tracked_paths():
    return [name for name in subprocess.check_output(
        ["git","ls-files","-z"],cwd=ROOT).decode().split("\0") if name]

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
choice /C 12345 /N /M "Choose: "
if errorlevel 6 exit /b 1
if not errorlevel 1 exit /b 0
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
      "005-OWN-CPU-GARDEN.cmd":r'"%~dp0PlasmaTermReactive\PlasmaTermReactive.exe" --scene 21 --demo self-cpu --hud'}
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
    command([binary,"--web","--port","0","--serve-seconds",".5"])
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
        command([extracted/"PlasmaTermReactive/PlasmaTermReactive.exe","--web","--port","0","--serve-seconds",".3"],cwd=extracted)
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
