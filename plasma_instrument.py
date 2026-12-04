"""Experimental PlasmaTerm v1 field instrument; GPL-3.0, same as PlasmaTerm.

The original plasma.py remains the scalar/configuration oracle.
"""
import argparse
from functools import lru_cache
import json
import math
import os
from pathlib import Path
import re
import shutil
import sys
import time
from contextlib import contextmanager
import numpy as np

ROOT = Path(__file__).resolve().parent
KINDS = ("harmonic", "radial", "angular", "nested", "vortex",
         "anisotropic", "cellular", "fractal", "filament", "caustic")
OPS = ("mix", "add", "multiply", "mask")
BOUNDS = {"f": (0.1, 40), "rate": (-4, 4), "angle": (-7, 7),
          "phase": (-100, 100), "warp": (0, 1), "sym": (1, 16),
          "weight": (0, 1), "cycle": (-1, 1), "depth": (0, 2),
          "lfo": (0, 4), "couple": (-4, 4)}
MAX_COLS, MAX_ROWS = 400, 200
TAU = 2 * math.pi

def bounded(value, lo, hi):
    if type(value) not in (int, float) or not math.isfinite(value) or not lo <= value <= hi:
        raise ValueError("invalid bounded number: " + repr(value))
    return value

def validate(doc):
    if not isinstance(doc, dict) or set(doc) != {"version", "palettes", "scenes"} or type(doc["version"]) is not int or doc["version"] != 1:
        raise ValueError("unsupported field document")
    palettes, scenes = doc["palettes"], doc["scenes"]
    if not isinstance(palettes, dict) or not 1 <= len(palettes) <= 64:
        raise ValueError("invalid palette count")
    for name, colors in palettes.items():
        if not isinstance(name, str) or not 1 <= len(name) <= 64 or not isinstance(colors, list) or not 2 <= len(colors) <= 256:
            raise ValueError("invalid palette")
        if not all(isinstance(c, str) and re.fullmatch("[0-9A-Fa-f]{6}", c) for c in colors):
            raise ValueError("invalid RGB")
    if not isinstance(scenes, list) or not 1 <= len(scenes) <= 64:
        raise ValueError("invalid scene count")
    names = set()
    for scene in scenes:
        if not isinstance(scene, dict) or set(scene) != {"name", "layers"}:
            raise ValueError("invalid scene")
        name, layers = scene["name"], scene["layers"]
        if not isinstance(name, str) or not 1 <= len(name) <= 64 or name in names:
            raise ValueError("invalid/duplicate scene name")
        names.add(name)
        if not isinstance(layers, list) or not 1 <= len(layers) <= 4:
            raise ValueError("invalid layer count")
        for layer in layers:
            if not isinstance(layer, dict) or set(layer) != set(BOUNDS) | {"kind", "palette", "op"}:
                raise ValueError("invalid layer schema")
            if layer["kind"] not in KINDS or layer["op"] not in OPS or not isinstance(layer["palette"], str) or layer["palette"] not in palettes:
                raise ValueError("invalid layer identity")
            for key, (lo, hi) in BOUNDS.items():
                bounded(layer[key], lo, hi)
            if int(layer["sym"]) != layer["sym"]:
                raise ValueError("sym must be integral")
    return doc

def load_document(path=ROOT / "instrument-v1.json"):
    with open(path, "rb") as f:
        raw = f.read(1_000_001)
    if len(raw) > 1_000_000:
        raise ValueError("document too large")
    return validate(json.loads(raw))

def palette_table(anchors):
    rgb = np.array([[int(c[i:i+2], 16) for i in (0,2,4)] for c in anchors], dtype=np.float64)
    if len(rgb) == 256:
        return rgb
    pos = np.arange(256) * len(rgb) / 256
    i = pos.astype(int)
    a = (pos-i)[:,None]
    return rgb[i]*(1-a) + rgb[(i+1)%len(rgb)]*a

@lru_cache(maxsize=4)
def coordinates(cols, rows):
    if type(cols) is not int or type(rows) is not int or not 1 <= cols <= MAX_COLS or not 1 <= rows <= MAX_ROWS:
        raise ValueError("viewport out of bounds")
    # Terminal character cells are approximately twice as tall as wide.
    s = max(cols, 2*rows)/2
    x, y = np.meshgrid((np.arange(cols)+0.5-cols/2)/s,
                       (np.arange(rows)+0.5-rows/2)*2/s)
    x.flags.writeable = y.flags.writeable = False
    return x, y

def field(kind, x, y, p, f, sym, xp=np):
    sin, cos = xp.sin, xp.cos
    r = xp.hypot(x,y)
    a = xp.arctan2(y,x) if xp is np else xp.atan2(y,x)
    if kind == "harmonic":
        return (sin(f*x+p)+sin(f*y-p*0.8)+sin(f*(x+y)*0.7+p*0.4))/3
    if kind == "radial":
        return sin(f*r-p+0.8*cos(3*a))
    if kind == "angular":
        return cos(sym*a+p)*sin(f*r-p*0.35)
    if kind == "nested":
        return sin(f*x+p+2*sin(f*y*0.7-p))*cos(f*y*0.55+p*0.4)
    if kind == "vortex":
        return sin(f*r+sym*a+p+2*cos(f*r*0.3-p))
    if kind == "anisotropic":
        return sin(f*x+p)*cos(f*y*0.27-p*0.4)
    if kind == "cellular":
        # Analytic cellular boundaries, not a random Voronoi implementation.
        return 1-2*abs(sin(f*x+p)*sin(f*y-p*0.6))
    if kind == "fractal":
        return (sin(f*(x+y)+p)+0.5*sin(2*f*(x-y)-p)+0.25*sin(4*f*r+p*0.5))/1.75
    if kind == "filament":
        return 2*xp.exp(-12*sin(f*x+p+2*cos(f*y-p))**2)-1
    if kind == "caustic":
        return cos(f*r+p+3*sin(f*x*0.6-p))*cos(f*y-p*0.8)
    raise ValueError("unknown field")

def layer_field(layer, x, y, t, previous, modulation=1, xp=np):
    angle = layer["angle"]
    u = x*math.cos(angle)-y*math.sin(angle)
    v = x*math.sin(angle)+y*math.cos(angle)
    phase = (t*layer["rate"]+layer["phase"]+
             modulation*layer["depth"]*math.sin(TAU*layer["lfo"]*t))
    p = phase+layer["couple"]*previous
    w = layer["warp"]
    f = layer["f"]
    xw = u+w*0.2*xp.sin(f*v*0.55+p)
    yw = v+w*0.2*xp.cos(f*u*0.55-p)
    return (field(layer["kind"], xw, yw, p, f, layer["sym"], xp)+1)*0.5

class Engine:
    def __init__(self, doc):
        self.doc = validate(doc)
        self.tables = {k:palette_table(v) for k,v in doc["palettes"].items()}

    def render(self, scene, cols, rows, t, modulation=1):
        bounded(t, 0, 1e7)
        bounded(modulation, 0, 2)
        if type(scene) is not int or not 0 <= scene < len(self.doc["scenes"]):
            raise ValueError("invalid scene")
        x,y = coordinates(cols, rows)
        previous = 0.0
        rgb = np.zeros((rows,cols,3), dtype=np.float64)
        for layer in self.doc["scenes"][scene]["layers"]:
            q = np.clip(layer_field(layer,x,y,t,previous,modulation),0,1)
            pos = np.mod(q+t*layer["cycle"],1)*256
            i = pos.astype(np.int32)
            lut = self.tables[layer["palette"]]
            a = (pos-i)[...,None]
            color = lut[i]*(1-a)+lut[(i+1)%256]*a
            w = layer["weight"]
            op = layer["op"]
            if op == "mix":
                rgb = rgb*(1-w)+color*w
            elif op == "add":
                rgb += color*w
            elif op == "multiply":
                rgb *= 1-w+w*color/255
            else:
                rgb *= (1-w+w*q)[...,None]
            previous = q
        return np.floor(np.clip(rgb,0,255)+0.5).astype(np.uint8)

    def morph(self, a, b, fraction, cols, rows, t, modulation=1):
        w = bounded(fraction, 0, 1)
        w = w*w*(3-2*w)
        left = self.render(a,cols,rows,t,modulation)
        right = self.render(b,cols,rows,t,modulation)
        return np.floor(left*(1-w)+right*w+0.5).astype(np.uint8)

@lru_cache(maxsize=4)
def legacy_spatial(cols, rows, fx, fy, rad):
    x = np.arange(cols,dtype=np.float64)
    y = np.arange(rows,dtype=np.float64)
    # Retain math.hypot for the historical radial coefficient.
    radial = np.array([[math.hypot(i-cols/2,j-rows/2)*rad
                         for i in range(cols)] for j in range(rows)])
    return x*fx, y*fy, (x[None,:]+y[:,None])*0.25, radial

def legacy_render(t, palette, hue_shift=0.0, fx=0.35, fy=0.45, rad=0.6, frame_time=None):
    import plasma
    cols,rows = os.get_terminal_size()
    if not (1 <= cols <= MAX_COLS and 1 <= rows <= MAX_ROWS) or not all(math.isfinite(v) and abs(v)<=1e5 for v in (t,fx,fy,rad,hue_shift)):
        return (plasma_scalar or plasma.render)(t,palette,hue_shift,fx,fy,rad,frame_time)
    if frame_time is None:
        frame_time=time.perf_counter()
    n=len(palette)
    offset=int(frame_time*hue_shift*n/360.0)%n
    x,y,xy,r=legacy_spatial(cols,rows,fx,fy,rad)
    v=(((np.sin(x+t)[None,:]+np.sin(y-t*1.2)[:,None]+np.sin(xy+t*0.6)+np.sin(r-t))/4+1)/2)*n
    idx=np.minimum(n-1,v.astype(np.int32))
    # Re-evaluate near a quantisation boundary with the original scalar order.
    yy,xx=np.where(np.abs(v-np.rint(v))<1e-8)
    for j,i in zip(yy.tolist(),xx.tolist()):
        z=(math.sin(i*fx+t)+math.sin(j*fy-t*1.2)+math.sin((i+j)*0.25+t*0.6)+math.sin(math.hypot(i-cols/2,j-rows/2)*rad-t))/4
        idx[j,i]=min(n-1,int((z+1)/2*n))
    idx=(idx+offset)%n
    lines=[]
    for indices in idx.tolist():
        row=[]
        prev=-1
        for i in indices:
            if i!=prev:
                row.append(palette[i])
                prev=i
            row.append(" ")
        lines.append("".join(row))
    return "\x1b[?2026h\x1b[H"+"\r\n".join(lines)+"\x1b[0m\x1b[?2026l"

plasma_scalar = None

@lru_cache(maxsize=8192)
def ansi_color(packed):
    return ("\x1b[48;2;%d;%d;%dm" % (packed>>16,(packed>>8)&255,packed&255)).encode("ascii")

def serialize(rgb):
    """Full-frame truecolour runs; no presentation-rate claim."""
    z=rgb.astype(np.uint32)
    packed=(z[:,:,0]<<16)|(z[:,:,1]<<8)|z[:,:,2]
    out=[b"\x1b[?2026h\x1b[H"]
    for j,row in enumerate(packed.tolist()):
        if j:
            out.append(b"\r\n")
        last=row[0]
        n=0
        for c in row:
            if c!=last:
                out.extend((ansi_color(last),b" "*n))
                last,n=c,0
            n+=1
        out.extend((ansi_color(last),b" "*n))
    out.append(b"\x1b[0m\x1b[?2026l")
    return b"".join(out)

@contextmanager
def keyboard():
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        raise RuntimeError("interactive instrument requires a terminal")
    if os.name=="nt":
        import msvcrt
        def read():
            # Bounded event consumption; discard extended-key pairs.
            keys=[]
            for _ in range(32):
                if not msvcrt.kbhit():
                    break
                c=msvcrt.getwch()
                if c in ("\x00","\xe0"):
                    if msvcrt.kbhit():
                        msvcrt.getwch()
                else:
                    keys.append(c)
            return "".join(keys)
        yield read
    else:
        import select
        import termios
        import tty
        fd=sys.stdin.fileno()
        old=termios.tcgetattr(fd)
        try:
            tty.setcbreak(fd)
            def read():
                return os.read(fd,32).decode("ascii","ignore") if select.select([fd],[],[],0)[0] else ""
            yield read
        finally:
            termios.tcsetattr(fd,termios.TCSADRAIN,old)

def run(engine,fps,scene):
    out=sys.stdout.buffer
    count=len(engine.doc["scenes"])
    t=0.0
    speed=1.0
    mod=1.0
    previous=scene
    transition=-1.0
    paused=False
    with keyboard() as read:
        try:
            out.write(b"\x1b[?1049h\x1b[?25l\x1b[?7l\x1b[2J")
            out.flush()
            last=time.perf_counter()
            while True:
                start=time.perf_counter()
                dt=start-last
                last=start
                if not paused:
                    t+=dt*speed
                for key in read():
                    if key in ("q","\x03"):
                        return
                    if key in "[]":
                        previous,scene=scene,(scene+(1 if key=="]" else -1))%count
                        transition=start
                    elif key==" ":
                        paused=not paused
                    elif key in "+-":
                        speed=max(0.05,min(4,speed+(0.1 if key=="+" else -0.1)))
                    elif key in ",.":
                        mod=max(0,min(2,mod+(0.1 if key=="." else -0.1)))
                cols,rows=shutil.get_terminal_size((100,30))
                cols=max(1,min(cols,MAX_COLS))
                rows=max(1,min(rows,MAX_ROWS))
                w=min(1,max(0,(start-transition)/0.8)) if transition>=0 else 1
                rgb=engine.morph(previous,scene,w,cols,rows,t,mod) if w<1 else engine.render(scene,cols,rows,t,mod)
                out.write(serialize(rgb))
                out.flush()
                time.sleep(max(0,1/fps-(time.perf_counter()-start)))
        finally:
            out.write(b"\x1b[0m\x1b[?2026l\x1b[?7h\x1b[?25h\x1b[?1049l")
            out.flush()

def main():
    global plasma_scalar
    if len(sys.argv)>1 and sys.argv[1]=="--legacy":
        import plasma
        plasma_scalar=plasma.render
        plasma.render=legacy_render
        del sys.argv[1]
        try:
            plasma.main()
        finally:
            plasma.render=plasma_scalar
        return
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--scene",type=int,default=0)
    p.add_argument("--fps",type=float,default=60)
    p.add_argument("--document",type=Path,default=ROOT/"instrument-v1.json")
    p.add_argument("--list",action="store_true")
    p.add_argument("--ppm",type=Path,help="render one exact terminal-cell RGB frame")
    p.add_argument("--cols",type=int,default=120)
    p.add_argument("--rows",type=int,default=50)
    p.add_argument("--time",type=float,default=0)
    args=p.parse_args()
    engine=Engine(load_document(args.document))
    bounded(args.fps,1,144)
    if args.list:
        for i,s in enumerate(engine.doc["scenes"]):
            print(i,s["name"])
    elif args.ppm:
        rgb=engine.render(args.scene,args.cols,args.rows,args.time)
        args.ppm.write_bytes(("P6\n%d %d\n255\n"%(args.cols,args.rows)).encode()+rgb.tobytes())
    else:
        if not 0<=args.scene<len(engine.doc["scenes"]):
            p.error("invalid scene")
        run(engine,args.fps,args.scene)

if __name__=="__main__":
    main()
