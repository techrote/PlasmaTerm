"""Explicit synthetic, recorded and self-process CPU control demonstrations.

Importing this module never opens a socket, samples telemetry or reads a file.
The self-cpu mode measures only this sender process and requires explicit choice.
"""
import argparse
from copy import deepcopy
from functools import lru_cache
import getpass
import json
import math
import os
from pathlib import Path
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, build_opener, ProxyHandler

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from reactive_modulation import ModulationEngine, bounded, validate_modulation
from reactive_control import MAX_BODY_BYTES, MAX_SEQUENCE

MAX_RECORDING_BYTES = 1_000_000


def synthetic_channels(t):
    """Explicit test conductor: two energy waves, a 90 BPM kick and slow tilt."""
    bounded(t, 0, 1e7, "demo time")
    return {
        "energy": max(-1, min(1, math.sin(2 * math.pi * t / 7) * .55
                              + math.sin(2 * math.pi * t / 2.3) * .25)),
        "kick": 2 * math.exp(-10 * ((t * 1.5) % 1)) - 1,
        "tilt": math.sin(2 * math.pi * t / 13) * .85,
    }


def default_recording():
    """A reproducible sampled SYNTHETIC timeline, never a sensor measurement."""
    channels = ("energy", "kick", "tilt")
    return {"version": 1, "signals": [
        {"id": channel, "type": "recorded", "duration": 12, "loop": False,
         "interpolation": "smooth",
         "points": [[i / 5, round(synthetic_channels(i / 5)[channel], 12)] for i in range(61)]}
        for channel in channels], "routes": []}


@lru_cache(maxsize=1)
def _default_player():
    return ModulationEngine(default_recording())


def recorded_channels(t):
    """Replay the labelled synthetic capture; hold its endpoint after 12 seconds."""
    return _default_player().evaluate(t, [{}])[1]["signals"]


def load_recording(path):
    with open(path, "rb") as handle:
        raw = handle.read(MAX_RECORDING_BYTES + 1)
    if len(raw) > MAX_RECORDING_BYTES:
        raise ValueError("recording exceeds 1 MB")
    config = json.loads(raw)
    validate_modulation(config)
    if config["routes"] or not config["signals"] or any(s["type"] != "recorded" for s in config["signals"]):
        raise ValueError("sender recordings contain recorded signals and no routes")
    return ModulationEngine(config)


class SelfCPUReader:
    """Normalized CPU use of this process: -1=idle; +1=one fully used CPU core."""
    def __init__(self, wall_clock=time.perf_counter, cpu_clock=time.process_time):
        self.wall_clock, self.cpu_clock = wall_clock, cpu_clock
        self.wall, self.cpu = wall_clock(), cpu_clock()

    def read(self):
        wall, cpu = self.wall_clock(), self.cpu_clock()
        elapsed = wall - self.wall
        fraction = 0 if elapsed <= 0 else (cpu - self.cpu) / elapsed
        self.wall, self.cpu = wall, cpu
        return {"cpu": 2 * max(0, min(1, fraction)) - 1}


def validate_url(value):
    parsed = urlsplit(value)
    if (parsed.scheme != "http" or parsed.hostname != "127.0.0.1" or parsed.port is None
            or parsed.username or parsed.password or parsed.path not in ("", "/")
            or parsed.query or parsed.fragment):
        raise ValueError("URL must be an explicit http://127.0.0.1:PORT loopback origin")
    return "http://127.0.0.1:" + str(parsed.port)


def _request(opener, url, token, packet=None):
    data = None if packet is None else json.dumps(packet, separators=(",", ":"), allow_nan=False).encode("utf-8")
    if data is not None and len(data) > MAX_BODY_BYTES:
        raise ValueError("packet too large")
    headers = {"Authorization": "Bearer " + token}
    if data is not None:
        headers["Content-Type"] = "application/json"
    request = Request(url, data=data, headers=headers, method="GET" if packet is None else "POST")
    with opener.open(request, timeout=2) as response:
        raw = response.read(MAX_BODY_BYTES + 1)
    if len(raw) > MAX_BODY_BYTES:
        raise ValueError("oversized server response")
    return json.loads(raw)


def _recording_from_samples(samples):
    if len(samples) < 2 or samples[-1][0] <= 0:
        raise ValueError("capture requires at least two samples")
    duration = samples[-1][0]
    channels = list(samples[0][1])
    config = {"version": 1, "signals": [
        {"id": channel, "type": "recorded", "duration": duration, "loop": False,
         "interpolation": "smooth", "points": [[stamp, values[channel]] for stamp, values in samples]}
        for channel in channels], "routes": []}
    validate_modulation(config)
    return config


def save_recording(path, config):
    """Never create a capture larger than the reader's document limit."""
    validate_modulation(config)
    encoded = (json.dumps(config, indent=2, allow_nan=False) + "\n").encode("utf-8")
    if len(encoded) > MAX_RECORDING_BYTES:
        raise ValueError("capture exceeds 1 MB; reduce duration or sample rate")
    with Path(path).open("xb") as handle:
        handle.write(encoded)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=("synthetic", "recorded", "self-cpu"), default="synthetic")
    parser.add_argument("--url", default="http://127.0.0.1:8765")
    parser.add_argument("--seconds", type=float, default=12)
    parser.add_argument("--rate", type=float, default=20)
    parser.add_argument("--recording", type=Path, help="Explicit recorded-modulation v1 JSON input")
    parser.add_argument("--record-to", type=Path, help="Write a bounded capture of this demonstration")
    parser.add_argument("--preview", action="store_true", help="Print sample packets; do not open a network connection")
    args = parser.parse_args(argv)
    try:
        bounded(args.seconds, .1, 3600, "demonstration duration")
        bounded(args.rate, 1, 30, "demonstration rate")
        base = validate_url(args.url)
        if args.record_to and args.seconds * args.rate + 2 > 4096:
            raise ValueError("capture limited to 4096 samples; reduce seconds or rate")
        if args.recording and args.mode != "recorded":
            raise ValueError("--recording requires --mode recorded")
        if args.record_to and args.record_to.exists():
            raise ValueError("capture destination already exists")
        player = load_recording(args.recording) if args.recording else None
        if args.record_to:
            channel_count = len(player.config["signals"]) if player is not None else (1 if args.mode == "self-cpu" else 3)
            # Conservative allowance for readable JSON, including 48-char IDs.
            estimated_bytes = channel_count * (1024 + 128 * (math.ceil(args.seconds * args.rate) + 2))
            if estimated_bytes > MAX_RECORDING_BYTES:
                raise ValueError("capture could exceed 1 MB; reduce duration or sample rate")
        cpu = SelfCPUReader() if args.mode == "self-cpu" else None

        def sample(t):
            if args.mode == "self-cpu":
                return cpu.read()
            if args.mode == "recorded":
                return recorded_channels(t) if player is None else player.evaluate(t, [{}])[1]["signals"]
            return synthetic_channels(t)

        if args.preview:
            if args.mode == "self-cpu":
                raise ValueError("self-cpu preview is not a synthetic sample; run explicit live capture")
            for stamp in (0, .25, 1, 3):
                print(json.dumps({"version": 1, "sequence": int(stamp * 100), "channels": sample(stamp)}, separators=(",", ":")))
            return 0

        token = os.environ.get("PLASMATERM_CONTROL_TOKEN") or getpass.getpass("Loopback control token: ")
        if not 24 <= len(token) <= 128 or not all(c.isascii() and (c.isalnum() or c in "-_") for c in token):
            raise ValueError("invalid token format")
        # Environment proxy settings cannot move loopback traffic off the machine.
        opener = build_opener(ProxyHandler({}))
        status = _request(opener, base + "/v1/status", token)
        if status.get("version") != 1 or not status.get("control_enabled"):
            raise ValueError("receiver control is not enabled")
        sequence = status["sequence"] + 1
        if type(sequence) is not int or sequence < 0 or sequence > MAX_SEQUENCE:
            raise ValueError("receiver returned an invalid sequence")
        started = time.perf_counter()
        next_frame, sent, samples = started, 0, []
        while True:
            now = time.perf_counter()
            elapsed = now - started
            if elapsed > args.seconds and sent:
                break
            channels = sample(elapsed)
            _request(opener, base + "/v1/control", token, {"version": 1, "sequence": sequence, "channels": channels})
            if args.record_to:
                stamp = 0.0 if not samples else round(elapsed, 6)
                if not samples or stamp > samples[-1][0]:
                    samples.append((stamp, deepcopy(channels)))
            sequence += 1
            sent += 1
            next_frame += 1 / args.rate
            delay = next_frame - time.perf_counter()
            if delay > 0:
                time.sleep(min(delay, 1))
            else:
                # Missed deadlines do not cause an unbounded burst or catch-up queue.
                next_frame = time.perf_counter()
        if args.record_to:
            recording = _recording_from_samples(samples)
            save_recording(args.record_to, recording)
        print("Sent %d %s packets to the explicit loopback receiver." % (sent, args.mode))
        return 0
    except (ValueError, OSError, HTTPError, URLError, KeyError, json.JSONDecodeError) as error:
        # Do not print request objects or the bearer token.
        print("Demonstration stopped: " + str(error), file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("Demonstration stopped.", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
