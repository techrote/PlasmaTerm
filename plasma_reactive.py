"""PlasmaTerm REACTIVE-005: an opt-in terminal and browser visual instrument.

Original entry points and INI/LUT contracts remain in plasma.py,
plasma_instrument.py and browser-legacy/. Run --help for offline evaluation.
"""
import argparse
from contextlib import contextmanager
from copy import deepcopy
import hashlib
import json
import math
import os
from pathlib import Path
import platform
import shutil
import statistics
import sys
import time
import webbrowser
from urllib.parse import urlencode

import numpy as np

from plasma_instrument import BOUNDS, MAX_COLS, MAX_ROWS, keyboard
from reactive_control import ControlServer
from reactive_document import load_document, save_document, validate_document
from reactive_fields import ReactiveEngine
from reactive_modulation import ModulationEngine
from reactive_terminal import TerminalRenderer

ROOT = Path(__file__).resolve().parent
EDITABLE = ("f", "warp", "phase", "angle", "weight", "rate", "cycle",
            "couple", "depth", "lfo")
STEPS = {"f": .1, "warp": .02, "phase": .05, "angle": .03, "weight": .02,
         "rate": .02, "cycle": .002, "couple": .05, "depth": .03, "lfo": .002}


class KeyDecoder:
    """Discard bounded terminal escape sequences, including split arrows/OSC."""
    def __init__(self):
        self.state = ""
        self.length = 0

    def feed(self, raw):
        keys = []
        for char in raw[:128]:
            if char == "\x03":
                keys.append(char)
                self.state = ""
            elif self.state:
                self.length = min(64, self.length + 1)
                if self.state == "esc":
                    self.state = "csi" if char == "[" else "osc" if char == "]" else ""
                elif self.state == "csi" and "@" <= char <= "~":
                    self.state = ""
                elif self.state == "osc":
                    if char == "\x07":
                        self.state = ""
                    elif char == "\x1b":
                        self.state = "osc_end"
                elif self.state == "osc_end":
                    self.state = "" if char == "\\" else "osc"
            elif char == "\x1b":
                self.state, self.length = "esc", 0
            else:
                keys.append(char)
        return keys


class ReactiveSession:
    def __init__(self, doc):
        self.doc = deepcopy(validate_document(doc))
        self.engine = ReactiveEngine(self.doc)
        self.modulators = [ModulationEngine(s.get("modulation")) for s in self.doc["scenes"]]
        self.diagnostics = {}

    def reset(self):
        self.engine.reset()
        for modulator in self.modulators:
            modulator.reset()
        self.diagnostics = {}

    def render(self, scene, cols, rows, t, modulation=1, external=None):
        if type(scene) is not int or not 0 <= scene < len(self.doc["scenes"]):
            raise ValueError("invalid composition")
        if self.doc["version"] == 1:
            self.diagnostics = {}
            return self.engine.render(scene, cols, rows, t, modulation)
        layers, self.diagnostics = self.modulators[scene].evaluate(
            t, self.doc["scenes"][scene]["layers"], external)
        return self.engine.render(scene, cols, rows, t, modulation, layers)

    def edit(self, scene, layer, parameter, direction):
        if self.doc["version"] != 2:
            raise ValueError("v1 documents remain read-only in the reactive evaluator")
        if parameter not in EDITABLE or direction not in (-1, 1):
            raise ValueError("invalid edit")
        target = self.doc["scenes"][scene]["layers"][layer]
        lo, hi = BOUNDS[parameter]
        target[parameter] = min(hi, max(lo, target[parameter] + direction * STEPS[parameter]))
        return target[parameter]


class Crossfade:
    """Capture the actually displayed frame when a transition is interrupted."""
    def __init__(self, seconds=.8):
        self.seconds = seconds
        self.last = None
        self.origin = None
        self.started = 0.0

    def begin(self, now):
        self.origin = None if self.last is None else self.last.copy()
        self.started = now

    def apply(self, rgb, now):
        if self.origin is not None and self.origin.shape == rgb.shape:
            weight = max(0, min(1, (now - self.started) / self.seconds))
            weight = weight * weight * (3 - 2 * weight)
            rgb = np.floor(self.origin * (1 - weight) + rgb * weight + .5).astype(np.uint8)
            if weight >= 1:
                self.origin = None
        else:
            self.origin = None
        self.last = rgb.copy()
        return rgb


def demo_channels(mode, t):
    if mode == "none":
        return {}
    from tools.reactive_signal_demo import synthetic_channels, recorded_channels
    if mode == "synthetic":
        return synthetic_channels(t)
    if mode == "recorded":
        return recorded_channels(t)
    raise ValueError("this signal mode requires a live input instance")


class SignalInput:
    """Construct a process sampler only after an explicit self-cpu selection."""
    def __init__(self, mode):
        self.mode = mode
        self.reader = None
        if mode == "self-cpu":
            from tools.reactive_signal_demo import SelfCPUReader
            self.reader = SelfCPUReader()

    def read(self, t):
        return self.reader.read() if self.reader is not None else demo_channels(self.mode, t)


def replay_frame(session, scene, cols, rows, stamp, modulation=1, demo="none"):
    """Replay every 60 Hz tick from zero. No time-jump approximation."""
    if not math.isfinite(stamp) or not 0 <= stamp <= 180:
        raise ValueError("offline replay time must be 0..180 seconds")
    session.reset()
    last = int(math.floor(stamp * 60))
    rgb = None
    for tick in range(last + 1):
        t = tick / 60
        rgb = session.render(scene, cols, rows, t, modulation, demo_channels(demo, t))
    if stamp > last / 60 + 1e-10:
        rgb = session.render(scene, cols, rows, stamp, modulation, demo_channels(demo, stamp))
    return rgb


def write_ppm(path, rgb):
    rows, cols, _ = rgb.shape
    Path(path).write_bytes(("P6\n%d %d\n255\n" % (cols, rows)).encode("ascii") + rgb.tobytes())


@contextmanager
def terminal_mode():
    saved = None
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.GetStdHandle.argtypes = (wintypes.DWORD,)
        kernel.GetStdHandle.restype = wintypes.HANDLE
        kernel.GetConsoleMode.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
        kernel.SetConsoleMode.argtypes = (wintypes.HANDLE, wintypes.DWORD)
        handle = kernel.GetStdHandle(-11)
        mode = wintypes.DWORD()
        if not kernel.GetConsoleMode(handle, ctypes.byref(mode)):
            raise RuntimeError("Windows console output is required")
        if not kernel.SetConsoleMode(handle, mode.value | 0x0004):
            raise RuntimeError("This Windows console does not support VT output")
        saved = kernel, handle, mode.value
    out = sys.stdout.buffer
    try:
        with keyboard() as read:
            out.write(b"\x1b[?1049h\x1b[?25l\x1b[?7l\x1b[2J")
            out.flush()
            yield read
    finally:
        try:
            out.write(b"\x1b[0m\x1b[?2026l\x1b[?7h\x1b[?25h\x1b[?1049l")
            out.flush()
        finally:
            if saved is not None:
                saved[0].SetConsoleMode(saved[1], saved[2])


def _renderer(args):
    budget = None if args.bandwidth == 0 else min(16_000_000, int(args.bandwidth * 1024 / args.fps))
    return TerminalRenderer(args.colour, args.levels, args.threshold, budget)


def _hud(out, cols, first_row, lines):
    for index, line in enumerate(lines):
        line = "".join(c if 32 <= ord(c) < 127 else "?" for c in line)
        text = line.encode("ascii", "replace")[:cols].ljust(cols, b" ")
        out.write(("\x1b[%d;1H\x1b[48;2;10;16;25m\x1b[38;2;192;211;220m" %
                   (first_row + index)).encode("ascii") + text)
    out.write(b"\x1b[0m")


def run_terminal(session, args, server=None):
    scene, transport, speed, mod = args.scene, 0.0, args.speed, args.modulation
    fade_time = 0.0
    paused, hud, autoplay = False, args.hud, args.autoplay
    layer_index, parameter_index, message = 0, 0, ""
    last_hud, hud_time = None, -1.0
    renderer, fade, decoder = _renderer(args), Crossfade(), KeyDecoder()
    signal_input = SignalInput(args.demo)
    scene_started = fade_time
    last_shape = None
    with terminal_mode() as read:
        out = sys.stdout.buffer
        last = time.perf_counter()
        while True:
            start = time.perf_counter()
            dt, last = min(.1, max(0, start - last)), start
            display_dirty = False
            if not paused:
                transport += dt * speed
                fade_time += dt
            if transport >= 9_999_000:
                session.reset()
                transport = 0.0
                fade.begin(fade_time)
            for key in decoder.feed(read()):
                if key in ("q", "\x03"):
                    return
                if key in "[]":
                    # Apply commands in input order: a next/edit/save sequence
                    # arriving in one read must edit the newly selected scene.
                    fade.begin(fade_time)
                    scene = (scene + (1 if key == "]" else -1)) % len(session.doc["scenes"])
                    layer_index = 0
                    scene_started = fade_time
                    display_dirty = True
                elif key == " ":
                    paused = not paused
                elif key in "+=-":
                    speed = min(4, max(.05, speed + (.05 if key != "-" else -.05)))
                elif key in ",.":
                    mod = min(2, max(0, mod + (.05 if key == "." else -.05)))
                    display_dirty = True
                elif key == "\t":
                    layer_index = (layer_index + 1) % len(session.doc["scenes"][scene]["layers"])
                elif key in "jk":
                    parameter_index = (parameter_index + (1 if key == "k" else -1)) % len(EDITABLE)
                elif key in "ui":
                    try:
                        value = session.edit(scene, layer_index, EDITABLE[parameter_index], 1 if key == "i" else -1)
                        message = "%s %.4f" % (EDITABLE[parameter_index], value)
                        display_dirty = True
                    except ValueError as error:
                        message = str(error)
                elif key == "r":
                    fade.begin(fade_time)
                    session.reset()
                    transport = 0.0
                    scene_started = fade_time
                    display_dirty = True
                elif key in ("h", "?"):
                    hud = not hud
                    renderer.invalidate()
                    out.write(b"\x1b[2J")
                    last_hud = None
                elif key == "a":
                    autoplay = 0 if autoplay else 45
                    scene_started = fade_time
                elif key == "c":
                    modes = ("truecolor", "ansi256", "ansi16")
                    args.colour = modes[(modes.index(renderer.mode) + 1) % len(modes)]
                    renderer = _renderer(args)
                elif key == "s":
                    try:
                        save_document(session.doc, args.save_to)
                        message = "Saved " + str(args.save_to)
                    except (OSError, ValueError) as error:
                        message = "Save failed: " + str(error)
            if autoplay and not paused and fade_time - scene_started >= autoplay:
                fade.begin(fade_time)
                scene = (scene + 1) % len(session.doc["scenes"])
                layer_index = 0
                scene_started = fade_time
                display_dirty = True
            width, height = shutil.get_terminal_size((120, 40))
            cols = max(1, min(width, args.cols))
            reserve = 2 if hud and height >= 4 else 0
            rows = max(1, min(height - reserve, args.rows))
            shape = rows, cols
            if shape != last_shape:
                renderer.invalidate()
                fade.origin = None
                out.write(b"\x1b[2J")
                last_shape = shape
                last_hud = None
                display_dirty = True
            channels = signal_input.read(transport)
            if server is not None:
                channels.update(server.snapshot())
            if paused and not display_dirty and fade.last is not None:
                rgb = fade.last
            else:
                if paused:
                    fade.origin = None
                rgb = session.render(scene, cols, rows, transport, mod, channels)
                rgb = fade.apply(rgb, fade_time)
            packet = renderer.render(rgb)
            if packet:
                out.write(packet)
            if reserve:
                p = EDITABLE[parameter_index]
                value = session.doc["scenes"][scene]["layers"][layer_index][p]
                line1 = "%02d %s | %.2fx %s | L%d %s=%.3f | %s | %d B" % (
                    scene + 1, session.doc["scenes"][scene]["name"], speed,
                    "PAUSED" if paused else "playing", layer_index + 1, p, value,
                    renderer.mode, len(packet))
                line2 = "[] scene Space pause +/- speed ,. depth Tab layer jk parameter ui edit r reset h HUD a tour c colour s save q quit"
                lines = (line1, message or line2)
                if lines != last_hud and (last_hud is None or start - hud_time >= .25):
                    _hud(out, cols, rows + 1, lines)
                    last_hud, hud_time = lines, start
            out.flush()
            time.sleep(max(0, 1 / args.fps - (time.perf_counter() - start)))


def headless(session, args):
    renderer = _renderer(args)
    signal_input = SignalInput(args.demo)
    timings, byte_counts = [], []
    digest = hashlib.sha256()
    for frame in range(args.frames):
        t = frame / args.fps * args.speed
        start = time.perf_counter()
        rgb = session.render(args.scene, args.cols, args.rows, t, args.modulation,
                             signal_input.read(t))
        packet = renderer.render(rgb)
        timings.append((time.perf_counter() - start) * 1000)
        byte_counts.append(len(packet))
        digest.update(rgb.tobytes())
    ordered = sorted(timings)
    return {"scope": "software rendering and serialization; no terminal presentation",
            "platform": platform.platform(), "python": platform.python_version(),
            "numpy": np.__version__, "frames": args.frames, "cols": args.cols, "rows": args.rows,
            "scene": args.scene, "mode": renderer.mode, "demo": args.demo,
            "median_ms": statistics.median(timings),
            "p99_ms": ordered[min(len(ordered) - 1, math.ceil(.99 * len(ordered)) - 1)],
            "bytes_per_frame": statistics.mean(byte_counts), "rgb_sha256": digest.hexdigest(),
            "field_stats": session.engine.stats, "terminal_stats": renderer.stats}


def parser():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--document", type=Path, default=ROOT / "instrument-v2.json")
    p.add_argument("--list", action="store_true")
    p.add_argument("--scene", type=int, default=0, help="zero-based composition index")
    p.add_argument("--fps", type=float, default=40, help="target submission rate, not a display FPS claim")
    p.add_argument("--cols", type=int, default=160, help="terminal column cap or offline width (1..400)")
    p.add_argument("--rows", type=int, default=60, help="terminal row cap or offline height (1..200)")
    p.add_argument("--speed", type=float, default=1)
    p.add_argument("--modulation", type=float, default=1)
    p.add_argument("--colour", choices=("truecolor", "ansi256", "ansi16"), default="ansi256")
    p.add_argument("--levels", type=int, default=64, help="truecolour quantization levels per channel (2..256)")
    p.add_argument("--threshold", type=int, default=2, help="maximum skipped per-channel change from emitted colour")
    p.add_argument("--bandwidth", type=float, default=0,
                   help="KiB/s field-packet budget (HUD/control bytes excluded); 0 disables the cap; at least 64 bytes per submitted frame")
    p.add_argument("--hud", action="store_true")
    p.add_argument("--autoplay", type=float, default=0, help="seconds per composition; 0 is manual")
    p.add_argument("--save-to", type=Path, default=Path("reactive-session.json"))
    p.add_argument("--demo", choices=("none", "synthetic", "recorded", "self-cpu"), default="none",
                   help="explicit synthetic/replay input or this renderer process\'s CPU use")
    p.add_argument("--headless", action="store_true")
    p.add_argument("--frames", type=int, default=120)
    p.add_argument("--report", type=Path)
    p.add_argument("--ppm", type=Path)
    p.add_argument("--time", type=float, default=0, help="offline replay time, 0..180 seconds from reset")
    p.add_argument("--web", action="store_true", help="serve the local browser evaluator")
    p.add_argument("--open", action="store_true", help="open the local browser URL")
    p.add_argument("--control", action="store_true", help="explicitly enable authenticated loopback signal input")
    p.add_argument("--port", type=int, default=8765, help="loopback server port; 0 selects a free port")
    p.add_argument("--token-file", type=Path, help="explicit path to a bearer token; read only when supplied")
    p.add_argument("--serve-seconds", type=float, default=0, help="bounded server smoke test; 0 waits for Ctrl+C")
    return p


def _number(value, lo, hi, name):
    if not math.isfinite(value) or not lo <= value <= hi:
        raise ValueError("%s must be %s..%s" % (name, lo, hi))


def console_text(value):
    return "".join(c if ord(c) >= 32 and not 127 <= ord(c) <= 159
                   else "\\x%02x" % ord(c) for c in str(value))


def main(argv=None):
    p = parser()
    args = p.parse_args(argv)
    try:
        for value, lo, hi, name in (
            (args.fps, 1, 144, "fps"), (args.speed, .05, 4, "speed"),
            (args.modulation, 0, 2, "modulation"), (args.cols, 1, MAX_COLS, "cols"),
            (args.rows, 1, MAX_ROWS, "rows"), (args.levels, 2, 256, "levels"),
            (args.threshold, 0, 255, "threshold"), (args.bandwidth, 0, 16384, "bandwidth"),
            (args.autoplay, 0, 3600, "autoplay"), (args.frames, 1, 36000, "frames"),
            (args.time, 0, 180, "time"), (args.port, 0, 65535, "port"),
            (args.serve_seconds, 0, 86400, "serve-seconds")):
            _number(value, lo, hi, name)
        if 0 < args.autoplay < 2:
            raise ValueError("autoplay must be 0 or at least 2 seconds")
        if args.bandwidth and args.bandwidth * 1024 / args.fps < 64:
            raise ValueError("bandwidth must be 0 or at least %.4g KiB/s at this submission rate" %
                             (64 * args.fps / 1024))
        if args.web and args.demo == "self-cpu":
            raise ValueError("--demo self-cpu samples the native renderer; use it without --web")
        if args.control and (args.headless or args.ppm or args.list):
            raise ValueError("--control requires interactive terminal or browser mode")
        session = ReactiveSession(load_document(args.document))
        if not 0 <= args.scene < len(session.doc["scenes"]):
            raise ValueError("invalid composition")
        if args.list:
            for i, scene in enumerate(session.doc["scenes"]):
                print("%02d  %s" % (i, console_text(scene["name"])))
            return 0
        if args.ppm:
            if args.demo == "self-cpu":
                raise ValueError("self-cpu is live telemetry; use interactive/headless mode or an explicitly recorded signal")
            write_ppm(args.ppm, replay_frame(session, args.scene, args.cols, args.rows,
                                           args.time, args.modulation, args.demo))
            return 0
        if args.headless:
            result = headless(session, args)
            encoded = json.dumps(result, indent=2) + "\n"
            if args.report:
                args.report.write_text(encoded, encoding="utf-8")
            print(encoded, end="")
            return 0
        if args.token_file and not args.control:
            raise ValueError("--token-file requires --control")
        token = None
        if args.token_file:
            with args.token_file.open("r", encoding="ascii") as handle:
                token = handle.read(257).strip()
            if not 24 <= len(token) <= 128:
                raise ValueError("token file must contain 24..128 ASCII characters")
        if args.web or args.control:
            with ControlServer(port=args.port, token=token, control_enabled=args.control,
                               static_root=ROOT if args.web else None,
                               catalogue=session.doc if args.web else None) as server:
                browser_url = server.url + "/instrument-web/reactive.html?" + urlencode(
                    {"scene": args.scene, "demo": args.demo})
                print("PlasmaTerm loopback: " + server.url, flush=True)
                if args.web:
                    print("Browser evaluator: " + browser_url, flush=True)
                if args.control:
                    print("Control explicitly enabled. Bearer token: " + server.token, flush=True)
                    print("Packets expire after two seconds; no telemetry is collected automatically.", flush=True)
                if args.web:
                    if args.open:
                        webbrowser.open(browser_url)
                    deadline = time.monotonic() + args.serve_seconds if args.serve_seconds else None
                    try:
                        while deadline is None or time.monotonic() < deadline:
                            time.sleep(.1)
                    except KeyboardInterrupt:
                        pass
                else:
                    run_terminal(session, args, server)
        else:
            run_terminal(session, args)
        return 0
    except KeyboardInterrupt:
        return 130
    except (OSError, ValueError, RuntimeError) as error:
        p.error(console_text(str(error)))
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
