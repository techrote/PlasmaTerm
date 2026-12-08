"""Bounded, versioned modulation for the opt-in PlasmaTerm instrument.

Signals are deterministic functions of transport time, except explicitly supplied
external channels. Route smoothing is a first-order filter with one state value
per route. Rewinding resets that state; there is no catch-up loop or event queue.
The historical INI renderer and v1 field document are untouched.
"""
from bisect import bisect_right
from copy import deepcopy
import math
import re

PARAMETER_BOUNDS = {
    "f": (0.1, 40), "rate": (-4, 4), "angle": (-7, 7),
    "phase": (-100, 100), "warp": (0, 1), "weight": (0, 1),
    "cycle": (-1, 1), "depth": (0, 2), "lfo": (0, 4), "couple": (-4, 4),
}
MAX_SIGNALS, MAX_ROUTES, MAX_POINTS, MAX_CHANNELS = 16, 32, 4096, 16
EMPTY_MODULATION = {"version": 1, "signals": [], "routes": []}
WAVES = ("sine", "triangle", "saw", "pulse", "smooth_noise")
OPERATIONS = ("multiply", "average", "difference", "min", "max")
_IDENTIFIER = re.compile(r"[a-z][a-z0-9_.-]{0,47}\Z")


def bounded(value, lo, hi, label="number"):
    if type(value) not in (int, float) or not math.isfinite(value) or not lo <= value <= hi:
        raise ValueError("invalid " + label)
    return value


def _integer(value, lo, hi, label):
    bounded(value, lo, hi, label)
    if int(value) != value:
        raise ValueError("invalid " + label)
    return int(value)


def identifier(value):
    return (isinstance(value, str) and _IDENTIFIER.fullmatch(value) is not None
            and value not in ("constructor", "prototype"))


def _exact(obj, required, optional=()):
    return (isinstance(obj, dict) and set(required) <= set(obj)
            and set(obj) <= set(required) | set(optional))


def validate_channels(channels):
    if not isinstance(channels, dict) or len(channels) > MAX_CHANNELS:
        raise ValueError("invalid channel count")
    for name, value in channels.items():
        if not identifier(name):
            raise ValueError("invalid channel name")
        bounded(value, -1, 1, "channel value")
    return channels


def _target(layer, parameter):
    _integer(layer, 0, 3, "modulation layer")
    if not isinstance(parameter, str) or parameter not in PARAMETER_BOUNDS:
        raise ValueError("invalid modulation target")


def validate_modulation(config):
    """Validate v1 modulation without mutating the supplied document."""
    if not _exact(config, ("version", "signals", "routes")) or type(config["version"]) not in (int, float) or config["version"] != 1:
        raise ValueError("unsupported modulation document")
    signals, routes = config["signals"], config["routes"]
    if not isinstance(signals, list) or len(signals) > MAX_SIGNALS:
        raise ValueError("invalid signal count")
    if not isinstance(routes, list) or len(routes) > MAX_ROUTES:
        raise ValueError("invalid route count")
    seen = set()
    for signal in signals:
        if not isinstance(signal, dict) or not identifier(signal.get("id")) or signal["id"] in seen:
            raise ValueError("invalid or duplicate signal id")
        kind = signal.get("type")
        if kind == "lfo":
            if not _exact(signal, ("id", "type", "wave", "rate", "phase"), ("seed",)) or signal["wave"] not in WAVES:
                raise ValueError("invalid LFO")
            bounded(signal["rate"], 0, 8, "LFO rate")
            bounded(signal["phase"], 0, 1, "LFO phase")
            _integer(signal.get("seed", 0), 0, 0xFFFFFFFF, "LFO seed")
        elif kind == "envelope":
            if not _exact(signal, ("id", "type", "period", "attack", "decay", "sustain", "gate", "release", "phase")):
                raise ValueError("invalid envelope")
            bounded(signal["period"], .05, 600, "envelope period")
            for key in ("attack", "decay", "gate", "release"):
                bounded(signal[key], 0, 600, "envelope " + key)
            bounded(signal["sustain"], 0, 1, "envelope sustain")
            bounded(signal["phase"], 0, 1, "envelope phase")
            if signal["attack"] + signal["decay"] > signal["gate"] or signal["gate"] + signal["release"] > signal["period"]:
                raise ValueError("envelope segments exceed period or gate")
        elif kind == "recorded":
            if not _exact(signal, ("id", "type", "duration", "loop", "interpolation", "points")):
                raise ValueError("invalid recording")
            duration = bounded(signal["duration"], .001, 3600, "recording duration")
            if type(signal["loop"]) is not bool or signal["interpolation"] not in ("linear", "smooth"):
                raise ValueError("invalid playback mode")
            points = signal["points"]
            if not isinstance(points, list) or not 2 <= len(points) <= MAX_POINTS:
                raise ValueError("invalid recording point count")
            last = -1
            for point in points:
                if not isinstance(point, list) or len(point) != 2:
                    raise ValueError("invalid recording point")
                stamp = bounded(point[0], 0, duration, "recording time")
                bounded(point[1], -1, 1, "recording value")
                if stamp <= last:
                    raise ValueError("recording times must increase")
                last = stamp
            if points[0][0] != 0 or points[-1][0] != duration:
                raise ValueError("recording must include both endpoints")
            if signal["loop"] and points[0][1] != points[-1][1]:
                raise ValueError("loop endpoints must have the same value")
        elif kind == "external":
            if not _exact(signal, ("id", "type", "channel", "fallback")) or not identifier(signal["channel"]):
                raise ValueError("invalid external signal")
            bounded(signal["fallback"], -1, 1, "external fallback")
        elif kind == "parameter":
            if not _exact(signal, ("id", "type", "layer", "parameter")):
                raise ValueError("invalid parameter relationship")
            _target(signal["layer"], signal["parameter"])
        elif kind == "combine":
            if not _exact(signal, ("id", "type", "operation", "a", "b")) or signal["operation"] not in OPERATIONS:
                raise ValueError("invalid combination")
            if not identifier(signal["a"]) or not identifier(signal["b"]) or signal["a"] not in seen or signal["b"] not in seen:
                raise ValueError("combination must reference earlier signals")
        else:
            raise ValueError("unsupported signal type")
        seen.add(signal["id"])
    for route in routes:
        if not _exact(route, ("source", "layer", "parameter", "amount", "offset", "smoothing")) or not identifier(route["source"]) or route["source"] not in seen:
            raise ValueError("invalid route or missing source")
        _target(route["layer"], route["parameter"])
        bounded(route["amount"], -80, 80, "route amount")
        bounded(route["offset"], -80, 80, "route offset")
        bounded(route["smoothing"], 0, 10, "route smoothing")
    return config


def _smooth(x):
    return x * x * (3 - 2 * x)


def _noise(index, seed):
    x = (seed ^ ((index * 0x9E3779B1) & 0xFFFFFFFF)) & 0xFFFFFFFF
    x ^= x >> 16
    x = (x * 0x7FEB352D) & 0xFFFFFFFF
    x ^= x >> 15
    x = (x * 0x846CA68B) & 0xFFFFFFFF
    x ^= x >> 16
    return x / 0xFFFFFFFF * 2 - 1


def _lfo(signal, t):
    phase = t * signal["rate"] + signal["phase"]
    i = math.floor(phase)
    x = phase - i
    wave = signal["wave"]
    if wave == "sine":
        return math.sin(2 * math.pi * x)
    if wave == "triangle":
        return 1 - 4 * abs(x - .5)
    if wave == "saw":
        return 2 * x - 1
    if wave == "pulse":
        return 1.0 if x < .5 else -1.0
    a, b = _noise(i, signal.get("seed", 0)), _noise(i + 1, signal.get("seed", 0))
    return a + (b - a) * _smooth(x)


def _envelope(signal, t):
    x = (t + signal["phase"] * signal["period"]) % signal["period"]
    attack, decay = signal["attack"], signal["decay"]
    gate, release, sustain = signal["gate"], signal["release"], signal["sustain"]
    if x < attack:
        return _smooth(x / attack)
    if x < attack + decay:
        return 1 + (sustain - 1) * _smooth((x - attack) / decay)
    if x < gate:
        return sustain
    if x < gate + release:
        return sustain * (1 - _smooth((x - gate) / release))
    return 0.0


class ModulationEngine:
    """Resolve a bounded scene's modulation while retaining its base parameters."""

    def __init__(self, config=None):
        self.config = deepcopy(validate_modulation(EMPTY_MODULATION if config is None else config))
        # JSON has one numeric type: 1 and 1.0 both denote integral values.
        # Normalize only the private compiled copy, preserving authored data.
        self.config["version"] = 1
        for signal in self.config["signals"]:
            if signal["type"] == "parameter":
                signal["layer"] = int(signal["layer"])
            elif signal["type"] == "lfo" and "seed" in signal:
                signal["seed"] = int(signal["seed"])
        for route in self.config["routes"]:
            route["layer"] = int(route["layer"])
        self._times = {s["id"]: [p[0] for p in s["points"]] for s in self.config["signals"] if s["type"] == "recorded"}
        self.reset()

    def reset(self):
        self._last_time = None
        self._filtered = []

    def _check_layers(self, layers):
        if not isinstance(layers, list) or not 1 <= len(layers) <= 4 or not all(isinstance(l, dict) for l in layers):
            raise ValueError("invalid layer list")
        targets = [(r["layer"], r["parameter"]) for r in self.config["routes"]]
        targets += [(s["layer"], s["parameter"]) for s in self.config["signals"] if s["type"] == "parameter"]
        for i, parameter in targets:
            if i >= len(layers) or parameter not in layers[i]:
                raise ValueError("modulation references a missing layer or parameter")
            bounded(layers[i][parameter], *PARAMETER_BOUNDS[parameter], "base parameter")

    def evaluate(self, t, layers, external=None):
        """Return (copied layers, diagnostics); external values are never sampled here.

        All routes to a parameter add together before a single final clamp. A
        repeated transport time freezes smoothing. Rewind resets filters to the
        current analytical values. Long gaps cost the same as normal frames.
        """
        bounded(t, 0, 1e7, "transport time")
        self._check_layers(layers)
        external = validate_channels({} if external is None else external)
        reset = self._last_time is None or t < self._last_time
        dt = 0 if reset else t - self._last_time
        values = {}
        for signal in self.config["signals"]:
            kind = signal["type"]
            if kind == "lfo":
                value = _lfo(signal, t)
            elif kind == "envelope":
                value = _envelope(signal, t)
            elif kind == "recorded":
                stamp = t % signal["duration"] if signal["loop"] else min(t, signal["duration"])
                points = signal["points"]
                i = min(len(points) - 2, max(0, bisect_right(self._times[signal["id"]], stamp) - 1))
                a, b = points[i], points[i + 1]
                fraction = (stamp - a[0]) / (b[0] - a[0])
                if signal["interpolation"] == "smooth":
                    fraction = _smooth(fraction)
                value = a[1] + (b[1] - a[1]) * fraction
            elif kind == "external":
                value = external.get(signal["channel"], signal["fallback"])
            elif kind == "parameter":
                lo, hi = PARAMETER_BOUNDS[signal["parameter"]]
                value = (layers[signal["layer"]][signal["parameter"]] - lo) / (hi - lo) * 2 - 1
            else:
                a, b = values[signal["a"]], values[signal["b"]]
                op = signal["operation"]
                value = (a * b if op == "multiply" else (a + b) / 2 if op == "average"
                         else (a - b) / 2 if op == "difference" else min(a, b) if op == "min" else max(a, b))
            values[signal["id"]] = max(-1.0, min(1.0, value))
        resolved = deepcopy(layers)
        totals, filtered = {}, []
        for i, route in enumerate(self.config["routes"]):
            value = values[route["source"]]
            tau = route["smoothing"]
            if not reset and tau > 0:
                alpha = -math.expm1(-dt / tau)
                value = self._filtered[i] + (value - self._filtered[i]) * alpha
            filtered.append(value)
            key = (route["layer"], route["parameter"])
            totals[key] = totals.get(key, 0.0) + route["offset"] + route["amount"] * value
        clamped = []
        for (layer, parameter), delta in totals.items():
            lo, hi = PARAMETER_BOUNDS[parameter]
            raw = layers[layer][parameter] + delta
            value = max(lo, min(hi, raw))
            resolved[layer][parameter] = value
            if value != raw:
                clamped.append({"layer": layer, "parameter": parameter})
        self._filtered, self._last_time = filtered, t
        return resolved, {"signals": values, "clamped": clamped, "reset": reset}


def validate_scene_modulation(config, layers):
    """Validate references against scene layers as part of document admission."""
    engine = ModulationEngine(config)
    engine._check_layers(layers)
    return config
