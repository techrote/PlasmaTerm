"""Record real opt-in loopback controls, then replay the exact captured timeline.

The default capture is synthetic followed by playback of that actual recording.
--include-self-cpu (or --cpu-only) explicitly adds the sender process's own CPU
measurement. Capture reads no host-wide counters. Render streams one frame at a
time from a small disk spool and records a separate source identity.

  python tools/qualify_reactive_inputs.py capture --out evidence/inputs
  python tools/qualify_reactive_inputs.py render --capture-dir evidence/inputs --out evidence/replay
"""
import argparse
import csv
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tempfile
import time
from urllib.request import ProxyHandler, Request, build_opener

CAPTURE_FILES = ("reactive_control.py", "reactive_modulation.py",
                 "plasma_instrument.py", "tools/reactive_signal_demo.py")
CASE_NAMES = ("01-synthetic", "02-recorded-replay", "03-sender-cpu")
MAX_FRAMES = 450


def sha256(path):
    result = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            result.update(block)
    return result.hexdigest()


def write_json(path, value):
    path = Path(path)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    temporary.replace(path)


def source_identity(repo, files):
    def git(*arguments):
        return subprocess.check_output(["git", *arguments], cwd=repo,
                                       text=True, stderr=subprocess.DEVNULL).strip()
    hashes = {name: sha256(repo / name) for name in files}
    encoded = json.dumps(hashes, sort_keys=True, separators=(",", ":")).encode()
    return {"commit": git("rev-parse", "HEAD"), "tree": git("rev-parse", "HEAD^{tree}"),
            "tracked_source_dirty": bool(git("diff", "HEAD", "--", *files)),
            "runtime_sha256": hashlib.sha256(encoded).hexdigest(), "files": hashes}


def get_status(opener, origin, token):
    request = Request(origin + "/v1/status", headers={"Authorization": "Bearer " + token})
    with opener.open(request, timeout=1.5) as response:
        raw = response.read(8193)
    if len(raw) > 8192:
        raise RuntimeError("receiver returned an oversized status")
    value = json.loads(raw)
    if value.get("version") != 1 or value.get("control_enabled") is not True:
        raise RuntimeError("receiver did not expose enabled protocol v1")
    return value


def capture_case(repo, root, name, mode, seconds, recording=None):
    from reactive_control import ControlServer
    folder = root / name
    folder.mkdir()
    recorded_path = folder / "captured-modulation-v1.json"
    source = source_identity(repo, CAPTURE_FILES)
    if source["tracked_source_dirty"]:
        raise RuntimeError("capture runtime has tracked changes; freeze it first")
    metadata = {
        "version": 1, "complete": False, "mode": mode,
        "composition": "Machine Garden" if mode == "self-cpu" else "Spectral Relay",
        "source": source, "source_manifest_captured_before_sampling": True,
        "capture_utc": datetime.now(timezone.utc).isoformat(),
        "script_sha256": sha256(__file__), "python": platform.python_version(),
        "platform": platform.platform(), "requested_sender_seconds": seconds,
        "requested_sender_hz": 20, "status_poll_target_hz": 20, "expiry_seconds": 2.0,
        "telemetry_scope": "sender process CPU only" if mode == "self-cpu" else "none",
        "input_kind": "measured process CPU" if mode == "self-cpu" else
                      "playback of the actual synthetic capture" if mode == "recorded" else
                      "explicit synthetic channels",
        "input_recording_sha256": sha256(recording) if recording else None,
        "transport": "actual authenticated HTTP POST sender and HTTP GET status on 127.0.0.1",
        "credentials_recorded": False,
    }
    write_json(folder / "capture.json", metadata)
    traces = []
    with ControlServer(port=0, control_enabled=True, expiry=2.0) as server:
        opener = build_opener(ProxyHandler({}))
        traces.append({"elapsed_s": 0.0, **get_status(opener, server.url, server.token)})
        arguments = [sys.executable, str(repo / "tools/reactive_signal_demo.py"),
                     "--mode", mode, "--url", server.url, "--seconds", str(seconds),
                     "--rate", "20", "--record-to", str(recorded_path)]
        if recording:
            arguments += ["--recording", str(recording)]
        environment = dict(os.environ)
        environment["PLASMATERM_CONTROL_TOKEN"] = server.token
        sender = subprocess.Popen(arguments, cwd=repo, env=environment,
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        started = time.monotonic()
        next_poll = started + .05
        ever_live, first_expired = False, None
        try:
            while len(traces) < MAX_FRAMES:
                delay = next_poll - time.monotonic()
                if delay > 0:
                    time.sleep(min(delay, .05))
                status = get_status(opener, server.url, server.token)
                elapsed = time.monotonic() - started
                traces.append({"elapsed_s": elapsed, **status})
                if len(traces) % 20 == 0:
                    write_json(folder / "trace.json", traces)
                if not status["stale"]:
                    ever_live = True
                elif ever_live and first_expired is None:
                    first_expired = elapsed
                if first_expired is not None and elapsed - first_expired >= 4.2:
                    break
                if elapsed > seconds + 9:
                    raise RuntimeError("capture did not reach its bounded expiry endpoint")
                if sender.poll() is not None and sender.returncode != 0:
                    raise RuntimeError("the published sender failed")
                next_poll = max(next_poll + .05, time.monotonic())
            else:
                raise RuntimeError("capture exceeded its bounded frame count")
            stdout, stderr = sender.communicate(timeout=3)
            if sender.returncode:
                raise RuntimeError("the published sender exited unsuccessfully")
            final = get_status(opener, server.url, server.token)
            if not ever_live or first_expired is None:
                raise RuntimeError("capture did not establish accepted input and expiry")
            if final["rejected"] or final["rate_limited"]:
                raise RuntimeError("unexpected packet refusal during capture")
            if source_identity(repo, CAPTURE_FILES) != source:
                raise RuntimeError("capture source changed while sampling")
            output = (stdout + stderr).replace(server.token, "[redacted]")
            (folder / "sender-output.txt").write_text(output, encoding="utf-8")
            first = next(row for row in traces if row["elapsed_s"] == first_expired)
            metadata.update(complete=True, accepted_packets=final["accepted"],
                            rejected_packets=final["rejected"], rate_limited_packets=final["rate_limited"],
                            first_expired_frame_s=first_expired, first_expired_age_ms=first["age_ms"],
                            expiry_channels_empty=first["channels"] == {},
                            recording_sha256=sha256(recorded_path), snapshots=len(traces),
                            observed_duration_s=traces[-1]["elapsed_s"])
        finally:
            if sender.poll() is None:
                sender.terminate()
                try:
                    sender.communicate(timeout=3)
                except subprocess.TimeoutExpired:
                    sender.kill()
                    sender.communicate(timeout=3)
            write_json(folder / "trace.json", traces)
            metadata["trace_sha256"] = sha256(folder / "trace.json")
            write_json(folder / "capture.json", metadata)
    print(json.dumps({"case": name, "accepted": metadata["accepted_packets"],
                      "expired_age_ms": metadata["first_expired_age_ms"],
                      "telemetry": metadata["telemetry_scope"]}), flush=True)
    return recorded_path


def capture(args, repo):
    root = args.out.resolve()
    root.mkdir(parents=True, exist_ok=False)
    names = ["03-sender-cpu"] if args.cpu_only else ["01-synthetic", "02-recorded-replay"]
    if args.include_self_cpu:
        names.append("03-sender-cpu")
    manifest = {"version": 1, "complete": False, "cases": [],
                "scope": "explicit loopback control snapshots; no system-wide telemetry"}
    write_json(root / "capture-manifest.json", manifest)
    recording = None
    for name in names:
        mode = {"01-synthetic": "synthetic", "02-recorded-replay": "recorded", "03-sender-cpu": "self-cpu"}[name]
        result = capture_case(repo, root, name, mode, 4 if mode == "self-cpu" else 6,
                              recording if mode == "recorded" else None)
        if mode == "synthetic":
            recording = result
        manifest["cases"].append(name)
        write_json(root / "capture-manifest.json", manifest)
    manifest["complete"] = True
    write_json(root / "capture-manifest.json", manifest)


def load_trace(folder):
    from reactive_modulation import validate_channels
    path = folder / "trace.json"
    if path.stat().st_size > 1_000_000:
        raise ValueError("trace exceeds one megabyte")
    rows = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(rows, list) or not 2 <= len(rows) <= MAX_FRAMES:
        raise ValueError("trace must have 2..450 snapshots")
    previous = -1.0
    for row in rows:
        stamp = row["elapsed_s"]
        if type(stamp) not in (int, float) or not math.isfinite(stamp) or not previous < stamp <= 30:
            raise ValueError("trace times must increase within thirty seconds")
        previous = stamp
        validate_channels(row["channels"])
        if type(row["stale"]) is not bool or row["stale"] and row["channels"]:
            raise ValueError("expired snapshots must contain no channels")
        for name in ("sequence", "accepted"):
            if type(row[name]) is not int:
                raise ValueError("trace sequence/count must be integral")
    return rows


def comparison_image(driven, fallback, row, title, source_label):
    from PIL import Image, ImageDraw, ImageFont
    width, height = driven.shape[1] * 3, driven.shape[0] * 6
    canvas = Image.new("RGB", (width * 2 + 48, height + 148), (11, 17, 24))
    draw = ImageDraw.Draw(canvas)
    font, heading = ImageFont.load_default(size=13), ImageFont.load_default(size=18)
    draw.text((16, 10), title, font=heading, fill=(226, 238, 241))
    draw.text((16, 34), source_label, font=font, fill=(150, 177, 190))
    draw.text((16, 58), "CAPTURED LOOPBACK INPUT", font=font, fill=(125, 225, 187))
    draw.text((width + 32, 58), "DECLARED FALLBACK", font=font, fill=(179, 190, 202))
    for data, x in ((driven, 16), (fallback, width + 32)):
        image = Image.fromarray(data).resize((width, height), Image.Resampling.NEAREST)
        canvas.paste(image, (x, 78))
        image.close()
    status = "WAITING" if row["accepted"] == 0 else "EXPIRED - FALLBACK ACTIVE" if row["stale"] else "LIVE"
    color = (238, 188, 119) if row["stale"] else (125, 225, 187)
    y = height + 88
    draw.text((16, y), "%s | t %.2fs | accepted %d | seq %d" %
              (status, row["elapsed_s"], row["accepted"], row["sequence"]), font=font, fill=color)
    values = row["resolved_signals"]
    draw.text((16, y + 19), "   ".join("%s %+.2f" % (key, values[key])
              for key in ("energy", "kick", "tilt", "cpu") if key in values),
              font=font, fill=(201, 213, 220))
    draw.text((16, y + 38), "Mean RGB difference from fallback: %.2f / 255" % row["mae_vs_fallback"],
              font=font, fill=(150, 177, 190))
    return canvas


def write_mp4(path, frame_at, count, fps):
    first = frame_at(0)
    size = first.size
    first.close()
    arguments = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
                 "-filter_threads", "1", "-filter_complex_threads", "1", "-f", "rawvideo",
                 "-pix_fmt", "rgb24", "-s", "%dx%d" % size, "-r", str(fps), "-i", "-",
                 "-an", "-c:v", "libx264", "-threads", "1", "-preset", "veryfast",
                 "-tune", "zerolatency", "-crf", "19", "-pix_fmt", "yuv420p",
                 "-movflags", "+faststart", str(path)]
    process = subprocess.Popen(arguments, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        for index in range(count):
            frame = frame_at(index)
            try:
                process.stdin.write(frame.tobytes())
            finally:
                frame.close()
        process.stdin.close()
        process.stdin = None
        _, error = process.communicate(timeout=120)
        if process.returncode:
            raise RuntimeError("ffmpeg exited %d: %s" %
                               (process.returncode, error.decode("utf-8", "replace")[:500]))
    except BaseException as failure:
        process.kill()
        if process.stdin is not None:
            try:
                process.stdin.close()
            except OSError:
                pass
            process.stdin = None
        _, error = process.communicate()
        if isinstance(failure, BrokenPipeError):
            raise RuntimeError("ffmpeg closed its input (exit %s): %s" %
                               (process.returncode, error.decode("utf-8", "replace")[:500])) from None
        raise
    probe = json.loads(subprocess.check_output([
        "ffprobe", "-v", "error", "-count_frames", "-select_streams", "v:0",
        "-show_entries", "stream=width,height,nb_read_frames,duration", "-of", "json", str(path)], text=True))
    value = probe["streams"][0]
    if (value["width"], value["height"]) != size or int(value["nb_read_frames"]) != count or \
            abs(float(value["duration"]) - count / fps) > .02:
        raise RuntimeError("encoded MP4 frame count, duration or dimensions differ")
    return {"file": path.name, "width": size[0], "height": size[1], "frames": count,
            "duration_s": float(value["duration"]), "sha256": sha256(path)}


def render_case(repo, source_dir, output, name, identity, video):
    import numpy as np
    from plasma_reactive import ReactiveSession
    from qualify_reactive import _write_streaming_gif
    from reactive_document import load_document
    from reactive_modulation import ModulationEngine
    captured = json.loads((source_dir / "capture.json").read_text(encoding="utf-8"))
    if captured.get("version") != 1 or captured.get("complete") is not True:
        raise ValueError("refusing an incomplete capture")
    if sha256(source_dir / "trace.json") != captured["trace_sha256"]:
        raise ValueError("capture trace hash changed")
    if sha256(source_dir / "captured-modulation-v1.json") != captured["recording_sha256"]:
        raise ValueError("capture recording hash changed")
    traces = load_trace(source_dir)
    document = load_document(repo / "instrument-v2.json")
    scene = next(i for i, value in enumerate(document["scenes"]) if value["name"] == captured["composition"])
    specification = document["scenes"][scene]
    driven, baseline = ReactiveSession(document), ReactiveSession(document)
    probe = ModulationEngine(specification["modulation"])
    cols, rows, fps = 96, 32, 20
    folder = output / name
    folder.mkdir()
    write_json(folder / "render-source.json", identity)
    shutil.copy2(source_dir / "capture.json", folder / "capture.json")
    shutil.copy2(source_dir / "captured-modulation-v1.json", folder / "captured-modulation-v1.json")
    resolved_trace = []
    title = "%s | %s" % (captured["composition"], captured["mode"].upper())
    subtitle = "Measured sender process CPU only" if captured["mode"] == "self-cpu" else \
               "Replay of actual recorded synthetic input" if captured["mode"] == "recorded" else \
               "Explicit synthetic energy, 90 BPM kick and tilt"
    with tempfile.TemporaryDirectory(prefix="rgb-spool-", dir=output) as temporary:
        spool = Path(temporary) / "pairs.rgb"
        max_live, keyframe_index = -1.0, 0
        with spool.open("wb") as handle:
            for index, observed in enumerate(traces):
                stamp, channels = observed["elapsed_s"], observed["channels"]
                left = driven.render(scene, cols, rows, stamp, external=channels)
                right = baseline.render(scene, cols, rows, stamp, external={})
                layers, diagnostics = probe.evaluate(stamp, specification["layers"], channels)
                difference = float(np.abs(left.astype(np.int16) - right.astype(np.int16)).mean())
                row = {key: observed[key] for key in ("elapsed_s", "sequence", "accepted", "stale", "age_ms", "channels")}
                row.update(resolved_signals=diagnostics["signals"], mae_vs_fallback=difference,
                           resolved_layer_values=[{key: layer[key] for key in ("warp", "phase", "weight", "angle")}
                                                  for layer in layers],
                           driven_rgb_sha256=hashlib.sha256(left.tobytes()).hexdigest(),
                           fallback_rgb_sha256=hashlib.sha256(right.tobytes()).hexdigest())
                resolved_trace.append(row)
                handle.write(left.tobytes())
                handle.write(right.tobytes())
                if not row["stale"] and difference > max_live:
                    max_live, keyframe_index = difference, index
        write_json(folder / "trace.json", resolved_trace)
        with (folder / "trace.csv").open("w", encoding="utf-8", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(("elapsed_s", "sequence", "accepted", "stale", "age_ms", "mae_vs_fallback", "channels_json"))
            for row in resolved_trace:
                writer.writerow((row["elapsed_s"], row["sequence"], row["accepted"], row["stale"],
                                 row["age_ms"], row["mae_vs_fallback"], json.dumps(row["channels"], sort_keys=True)))
        length = cols * rows * 3

        def frame_at(index):
            with spool.open("rb") as handle:
                handle.seek(index * length * 2)
                raw = handle.read(length * 2)
            if len(raw) != length * 2:
                raise RuntimeError("incomplete RGB spool")
            array = np.frombuffer(raw, dtype=np.uint8).reshape(2, rows, cols, 3)
            return comparison_image(array[0], array[1], resolved_trace[index], title, subtitle)

        for index, filename in ((keyframe_index, "live-response.png"), (len(traces) - 1, "expired-fallback.png")):
            frame = frame_at(index)
            frame.save(folder / filename)
            frame.close()
        gif = _write_streaming_gif(folder / "loopback-vs-fallback.gif", frame_at, len(traces), fps)
        mp4 = write_mp4(folder / "loopback-vs-fallback.mp4", frame_at, len(traces), fps) if video else None
    fallbacks = {signal["id"]: signal["fallback"] for signal in specification["modulation"]["signals"]
                 if signal["type"] == "external"}
    final = {key: resolved_trace[-1]["resolved_signals"][key] for key in fallbacks}
    if final != fallbacks or max_live <= 1:
        raise RuntimeError("replay did not establish a visible response and declared fallback")
    live = [row["mae_vs_fallback"] for row in resolved_trace if not row["stale"]]
    late = [row["mae_vs_fallback"] for row in resolved_trace
            if row["elapsed_s"] >= resolved_trace[-1]["elapsed_s"] - .5]
    summary = {
        "mode": captured["mode"], "composition": captured["composition"], "scene_index": scene,
        "capture": captured, "render_source": identity, "cols": cols, "rows": rows,
        "frames": len(traces), "mean_live_rgb_difference": float(np.mean(live)),
        "maximum_live_rgb_difference": max_live, "mean_final_half_second_rgb_difference": float(np.mean(late)),
        "final_external_signals": final, "declared_fallbacks": fallbacks, "gif": gif, "mp4": mp4,
        "rendering_scope": "native RGB cell renderer at observed times; identical seed/time in both panels",
        "presentation_scope": "20 Hz encoded preview; capture jitter remains in trace; no physical terminal FPS claim",
    }
    write_json(folder / "summary.json", summary)
    print(json.dumps({"case": name, "frames": len(traces), "live_rgb_difference": summary["mean_live_rgb_difference"],
                      "late_rgb_difference": summary["mean_final_half_second_rgb_difference"]}), flush=True)
    return summary


def render(args, repo):
    from qualify_reactive import SOURCE_FILES
    source_dir = args.capture_dir.resolve()
    manifest = json.loads((source_dir / "capture-manifest.json").read_text(encoding="utf-8"))
    names = manifest.get("cases")
    if manifest.get("version") != 1 or manifest.get("complete") is not True or \
            not isinstance(names, list) or not 1 <= len(names) <= 3 or len(set(names)) != len(names) or \
            any(name not in CASE_NAMES for name in names):
        raise ValueError("invalid or incomplete capture manifest")
    source_files = sorted(set(SOURCE_FILES) | {"plasma_instrument.py", "instrument-web/field.mjs", "examples/recorded-modulation-v1.json"})
    identity = source_identity(repo, source_files)
    if identity["tracked_source_dirty"]:
        raise RuntimeError("render runtime has tracked changes; freeze it first")
    identity["qualifier_script_sha256"] = sha256(__file__)
    output = args.out.resolve()
    output.mkdir(parents=True, exist_ok=False)
    write_json(output / "render-source.json", identity)
    video = not args.no_video
    if video and (not shutil.which("ffmpeg") or not shutil.which("ffprobe")):
        raise RuntimeError("MP4 export needs ffmpeg and ffprobe; use --no-video for GIF only")
    report = {"version": 1, "complete": False, "source": identity, "cases": []}
    write_json(output / "reactive-demonstrations.json", report)
    for name in names:
        summary = render_case(repo, source_dir / name, output, name, identity, video)
        report["cases"].append(summary)
        write_json(output / "reactive-demonstrations.json", report)
    after = source_identity(repo, source_files)
    if after != {key: value for key, value in identity.items() if key != "qualifier_script_sha256"}:
        raise RuntimeError("render source changed during export")
    report["complete"] = True
    write_json(output / "reactive-demonstrations.json", report)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=Path(__file__).resolve().parents[1])
    commands = parser.add_subparsers(dest="command", required=True)
    capture_parser = commands.add_parser("capture", help="Acquire loopback snapshots before rendering")
    capture_parser.add_argument("--out", type=Path, required=True)
    telemetry = capture_parser.add_mutually_exclusive_group()
    telemetry.add_argument("--include-self-cpu", action="store_true")
    telemetry.add_argument("--cpu-only", action="store_true")
    render_parser = commands.add_parser("render", help="Replay exact captured snapshot times into paired outputs")
    render_parser.add_argument("--capture-dir", type=Path, required=True)
    render_parser.add_argument("--out", type=Path, required=True)
    render_parser.add_argument("--no-video", action="store_true")
    args = parser.parse_args()
    repo = args.repo.resolve()
    sys.path.insert(0, str(repo))
    (capture if args.command == "capture" else render)(args, repo)


if __name__ == "__main__":
    main()
