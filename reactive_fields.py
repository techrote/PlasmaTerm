"""Bounded, deterministic v2 field synthesis for PlasmaTerm (GPL-3.0).

Analytic fields use continuous time. Four stateful families use a fixed 60 Hz
lattice, at most eight steps per call and at most 128 x 64 state cells. A first
sample at t > 0 is a warm start, not a replay from zero. See
docs/reactive-fields.md for the seek, sampling and resource contracts.
"""
from collections import OrderedDict
import copy
import math
import re
import numpy as np
from plasma_instrument import (BOUNDS, KINDS as V1_KINDS, OPS, Engine,
                               bounded, coordinates, field, palette_table)

KINDS = V1_KINDS + ("interference", "recursive", "flow", "feedback", "reaction", "membrane")
STATEFUL = frozenset(("flow", "feedback", "reaction", "membrane"))
DYNAMICS_BOUNDS = {"memory": (0, .995), "flow": (-2, 2), "diffusion": (0, .24),
                   "feed": (0, .08), "kill": (0, .09), "excitation": (0, 1)}
DYNAMICS_DEFAULTS = {"memory": .92, "flow": .35, "diffusion": .16,
                     "feed": .036, "kill": .061, "excitation": .6}
SIM_HZ, MAX_STEPS = 60, 8
SIM_MAX_COLS, SIM_MAX_ROWS, MAX_STATES = 128, 64, 8
TAU = 2 * math.pi


def _integer(value, lo, hi):
    if type(value) not in (int, float) or not lo <= value <= hi or not math.isfinite(value) or int(value) != value:
        raise ValueError("invalid bounded integer")
    return int(value)


def _text(value):
    return (isinstance(value, str) and 1 <= len(value) <= 64 and
            not any(0xD800 <= ord(c) <= 0xDFFF for c in value))


def validate_layers(layers, palettes):
    """Validate the field-owned part of a v2 scene without changing the document."""
    if not isinstance(layers, list) or not 1 <= len(layers) <= 4:
        raise ValueError("a scene needs one to four layers")
    required = set(BOUNDS) | {"kind", "palette", "op"}
    for layer in layers:
        if not isinstance(layer, dict) or not required <= set(layer) or set(layer) - required - {"dynamics"}:
            raise ValueError("invalid reactive layer schema")
        if not isinstance(layer["kind"], str) or layer["kind"] not in KINDS:
            raise ValueError("unknown reactive field")
        if layer["op"] not in OPS or not isinstance(layer["palette"], str) or layer["palette"] not in palettes:
            raise ValueError("invalid blend or palette")
        for key, (lo, hi) in BOUNDS.items():
            bounded(layer[key], lo, hi)
        if int(layer["sym"]) != layer["sym"]:
            raise ValueError("sym must be integral")
        dynamics = layer.get("dynamics", {})
        if not isinstance(dynamics, dict) or set(dynamics) - set(DYNAMICS_BOUNDS):
            raise ValueError("invalid dynamics schema")
        for key, value in dynamics.items():
            bounded(value, *DYNAMICS_BOUNDS[key])
    return layers


def _validate_fields(doc):
    if not isinstance(doc, dict):
        raise ValueError("unsupported reactive field document")
    _integer(doc.get("version"), 2, 2)
    palettes, scenes = doc.get("palettes"), doc.get("scenes")
    if not isinstance(palettes, dict) or not 1 <= len(palettes) <= 64:
        raise ValueError("invalid palette count")
    for name, colors in palettes.items():
        if not _text(name) or not isinstance(colors, list) or not 2 <= len(colors) <= 256:
            raise ValueError("invalid palette")
        if not all(isinstance(c, str) and re.fullmatch("[0-9A-Fa-f]{6}", c) for c in colors):
            raise ValueError("invalid RGB")
    if not isinstance(scenes, list) or not 1 <= len(scenes) <= 64:
        raise ValueError("invalid scene count")
    for scene in scenes:
        if not isinstance(scene, dict):
            raise ValueError("invalid scene")
        if "name" in scene and not _text(scene["name"]):
            raise ValueError("invalid scene name")
        _integer(scene.get("seed", 0), 0, 0xffffffff)
        validate_layers(scene.get("layers"), palettes)
    return doc


class _Clock:
    """Integral oscillators: changing rate never multiplies the elapsed epoch."""
    def __init__(self, t, layer):
        self.start = self.end = t
        self.rates0 = self.rates1 = (layer["rate"], layer["cycle"], layer["lfo"])
        self.phase0 = self.phase1 = tuple(t * rate for rate in self.rates1)
        self.kind = layer["kind"]

    def advance(self, t, layer):
        self.start, self.end = self.end, t
        self.phase0, self.rates0 = self.phase1, self.rates1
        self.rates1 = (layer["rate"], layer["cycle"], layer["lfo"])
        dt = self.end - self.start
        self.phase1 = tuple(p + dt * .5 * (a + b) for p, a, b in zip(self.phase0, self.rates0, self.rates1))
        self.kind = layer["kind"]

    def sample(self, t):
        span = self.end - self.start
        if span <= 0:
            return self.phase1
        dt = min(span, max(0, t - self.start))
        return tuple(p + dt * a + .5 * dt * dt * (b - a) / span
                     for p, a, b in zip(self.phase0, self.rates0, self.rates1))


def _phase(layer, t, modulation, clock):
    rate, _, lfo = clock.sample(t)
    return rate + layer["phase"] + modulation * layer["depth"] * math.sin(TAU * lfo)


def analytic(kind, x, y, p, f, sym):
    if kind in V1_KINDS:
        return field(kind, x, y, p, f, sym)
    if kind == "interference":
        r1 = np.hypot(x - .43 * np.cos(p * .21), y - .34 * np.sin(p * .17))
        r2 = np.hypot(x + .46 * np.cos(p * .19), y + .31 * np.sin(p * .23))
        r3 = np.hypot(x - .35 * np.sin(p * .13), y + .41 * np.cos(p * .11))
        return (np.sin(f * r1 - p) + np.sin(f * r2 + p * .73) + np.sin(f * r3 - p * .43)) / 3
    if kind == "recursive":
        u, v, out = x, y, np.zeros_like(x)
        for octave in range(4):
            out += (0.5 ** octave) * np.sin(f * .55 * u + p * (.3 + .1 * octave)) * np.cos(f * .55 * v - p * .23)
            u, v = 1.7 * u + .32 * np.sin(2.4 * v + p * .2), 1.7 * v + .32 * np.sin(2.4 * u - p * .17)
        return out / 1.875
    raise ValueError("stateful field requires a reactive engine")


def _analytic_layer(layer, x, y, t, previous, modulation, clock):
    c, s = math.cos(layer["angle"]), math.sin(layer["angle"])
    u, v = x * c - y * s, x * s + y * c
    p = _phase(layer, t, modulation, clock) + layer["couple"] * previous
    f, w = layer["f"], layer["warp"] * .2
    return np.clip((analytic(layer["kind"], u + w * np.sin(f * v * .55 + p),
                             v + w * np.cos(f * u * .55 - p), p, f, layer["sym"]) + 1) * .5, 0, 1)


def _lap(a):
    return np.roll(a, 1, axis=0) + np.roll(a, -1, axis=0) + np.roll(a, 1, axis=1) + np.roll(a, -1, axis=1) - 4 * a


def _bilinear(a, x, y, wrap=True):
    rows, cols = a.shape
    if wrap:
        x, y = np.mod(x, cols), np.mod(y, rows)
    else:
        x, y = np.clip(x, 0, cols - 1), np.clip(y, 0, rows - 1)
    ix, iy = np.floor(x).astype(np.int32), np.floor(y).astype(np.int32)
    fx, fy = x - ix, y - iy
    nx = (ix + 1) % cols if wrap else np.minimum(ix + 1, cols - 1)
    ny = (iy + 1) % rows if wrap else np.minimum(iy + 1, rows - 1)
    return ((a[iy, ix] * (1 - fx) + a[iy, nx] * fx) * (1 - fy) +
            (a[ny, ix] * (1 - fx) + a[ny, nx] * fx) * fy)


def _resize(a, cols, rows):
    if a.shape == (rows, cols):
        return a
    sy, sx = a.shape
    x, y = np.meshgrid((np.arange(cols) + .5) * sx / cols - .5,
                       (np.arange(rows) + .5) * sy / rows - .5)
    return _bilinear(a, x, y, wrap=False)


def _hash(seed):
    value = (seed ^ 0x9e3779b9) & 0xffffffff
    value = ((value ^ (value >> 16)) * 0x21f0aaad) & 0xffffffff
    value = ((value ^ (value >> 15)) * 0x735a2d97) & 0xffffffff
    return (value ^ (value >> 15)) / 4294967296.0


class _State:
    def __init__(self, kind, cols, rows, seed, t, layer, modulation, clock):
        scale = min(1, SIM_MAX_COLS / cols, SIM_MAX_ROWS / rows)
        self.cols, self.rows = max(1, int(math.floor(cols * scale))), max(1, int(math.floor(rows * scale)))
        self.x, self.y = coordinates(self.cols, self.rows)
        self.ix, self.iy = np.meshgrid(np.arange(self.cols), np.arange(self.rows))
        self.tick = int(math.floor(t * SIM_HZ + 1e-8))
        self.last_time, self.kind, self.seed = t, kind, seed
        phase = _phase(layer, t, modulation, clock) + _hash(seed) * TAU
        q = .5 + .5 * np.sin(layer["f"] * self.x + 1.7 * np.sin(layer["f"] * .6 * self.y - phase) + phase)
        self.a, self.b = q, np.zeros_like(q)
        if kind == "reaction":
            patch = np.zeros_like(q)
            for n in range(12):
                cx = (_hash((seed + n * 3 + 1) & 0xffffffff) * 2 - 1) * .82
                cy = (_hash((seed + n * 3 + 2) & 0xffffffff) * 2 - 1) * .58
                radius = .065 + .07 * _hash((seed + n * 3 + 3) & 0xffffffff)
                patch = np.maximum(patch, np.clip((radius - np.hypot(self.x - cx, self.y - cy)) / .025, 0, 1))
            self.a, self.b = 1 - .5 * patch, .45 * patch
        elif kind == "membrane":
            self.a = (q - .5) * .04
        self.previous = self.field().copy()

    def step(self, layer, t, modulation, clock):
        self.previous = self.field().copy()
        d = {**DYNAMICS_DEFAULTS, **layer.get("dynamics", {})}
        p = _phase(layer, t, modulation, clock) + _hash(self.seed) * TAU
        x, y, f = self.x, self.y, layer["f"]
        c, s = math.cos(layer["angle"]), math.sin(layer["angle"])
        u, v = x * c - y * s, x * s + y * c
        if self.kind == "reaction":
            a, b = self.a, self.b
            ab2 = a * b * b
            stimulus = d["excitation"] * .002 * np.maximum(0, np.sin(f * u + p) * np.sin(f * v - p * .7) - .85)
            self.a = np.clip(a + d["diffusion"] * _lap(a) - ab2 + d["feed"] * (1 - a) - stimulus, 0, 1)
            self.b = np.clip(b + d["diffusion"] * .5 * _lap(b) + ab2 - (d["feed"] + d["kill"]) * b + stimulus, 0, 1)
        elif self.kind == "membrane":
            source1 = np.exp(-45 * ((u - .42 * math.cos(p * .19)) ** 2 + (v - .3 * math.sin(p * .23)) ** 2))
            source2 = np.exp(-38 * ((u + .38 * math.sin(p * .17)) ** 2 + (v + .27 * math.cos(p * .13)) ** 2))
            drive = (source1 * math.sin(p * 2.3) - source2 * math.sin(p * 1.7)) * .018 * d["excitation"]
            # Restore the uniform displacement mode; damping velocity alone
            # otherwise lets the driven surface accumulate against its clamp.
            self.b = np.clip(d["memory"] * self.b + d["diffusion"] * _lap(self.a)
                             - .002 * self.a + drive, -.5, .5)
            self.a = np.clip(self.a + self.b, -1, 1)
        else:
            vx = d["flow"] * (.65 * np.sin(2.3 * v + p * .31) + .35 * np.cos(1.7 * u - p * .2)) * self.cols / 128
            vy = d["flow"] * (-.65 * np.sin(2.3 * u - p * .28) + .35 * np.sin(1.9 * v + p * .19)) * self.rows / 64
            advected = _bilinear(self.a, self.ix - vx, self.iy - vy)
            advected = advected + d["diffusion"] * _lap(advected)
            feedback = (advected - .5) * layer["sym"] * .7 if self.kind == "feedback" else 0
            forcing = .5 + .5 * np.sin(f * u + p + feedback + (1 + layer["warp"] * 2) * np.cos(f * v * .6 - p * .7))
            memory = d["memory"]
            injection = .5 + (forcing - .5) * d["excitation"]
            self.a = np.clip(advected * memory + injection * (1 - memory), 0, 1)

    def field(self):
        if self.kind == "reaction":
            return np.clip(self.b * 2.6, 0, 1)
        if self.kind == "membrane":
            return .5 + .5 * np.tanh(self.a * 4)
        return self.a

    @property
    def bytes(self):
        return sum(a.nbytes for a in (self.a, self.b, self.ix, self.iy, self.x, self.y, self.previous))


class ReactiveEngine:
    """V1 compatibility and V2 stateful rendering.

    Resolved layers are validated snapshots supplied by the modulation router.
    Continuous numeric edits retain state. Kind changes and resize reseed state;
    oscillator integrals persist across those edits. The input document is copied.
    """
    def __init__(self, doc):
        self.legacy = Engine(copy.deepcopy(doc)) if isinstance(doc, dict) and doc.get("version") == 1 else None
        self.doc = self.legacy.doc if self.legacy else copy.deepcopy(_validate_fields(doc))
        if not self.legacy:
            for scene in self.doc["scenes"]:
                scene["seed"] = _integer(scene.get("seed", 0), 0, 0xffffffff)
        self.tables = {name: palette_table(colors) for name, colors in self.doc["palettes"].items()}
        self.states = OrderedDict()
        self.clocks = OrderedDict()
        self._stats = {"simulation_steps": 0, "skipped_steps": 0, "warm_starts": 0,
                       "backward_resets": 0, "evictions": 0, "last_steps": 0}

    @property
    def stats(self):
        return {**self._stats, "states": len(self.states), "clocks": len(self.clocks),
                "state_bytes": sum(s.bytes for s in self.states.values()),
                "state_cells": sum(s.cols * s.rows for s in self.states.values()),
                "max_steps_per_layer": MAX_STEPS, "simulation_hz": SIM_HZ,
                "max_state_cells": MAX_STATES * SIM_MAX_COLS * SIM_MAX_ROWS}

    def reset(self):
        self.states.clear()
        self.clocks.clear()
        for key in self._stats:
            self._stats[key] = 0

    def _discard_slot(self, slot, eviction=False):
        for key in list(self.states):
            if key[:2] == slot:
                del self.states[key]
                if eviction:
                    self._stats["evictions"] += 1

    def _stateful(self, scene, index, layer, cols, rows, t, modulation, previous, clock):
        seed = (self.doc["scenes"][scene].get("seed", 0) + index * 0x9e3779b9) & 0xffffffff
        key = (scene, index, layer["kind"], cols, rows, seed)
        for old in list(self.states):
            if old[:2] == key[:2] and old != key:
                del self.states[old]
        state = self.states.get(key)
        if state is None or t < state.last_time - 1e-9:
            if state is not None:
                self._stats["backward_resets"] += 1
            state = _State(layer["kind"], cols, rows, seed, t, layer, modulation, clock)
            self.states[key] = state
            self._stats["warm_starts"] += 1
            if len(self.states) > MAX_STATES:
                self.states.popitem(last=False)
                self._stats["evictions"] += 1
        self.states.move_to_end(key)
        target = int(math.floor(t * SIM_HZ + 1e-8))
        needed = max(0, target - state.tick)
        steps = min(MAX_STEPS, needed)
        if needed > steps:
            self._stats["skipped_steps"] += needed - steps
            state.tick = target - steps
        for _ in range(steps):
            state.tick += 1
            state.step(layer, state.tick / SIM_HZ, modulation, clock)
        state.last_time = t
        self._stats["last_steps"] += steps
        self._stats["simulation_steps"] += steps
        fraction = min(1, max(0, t * SIM_HZ - target))
        q = _resize(state.previous * (1 - fraction) + state.field() * fraction, cols, rows)
        if layer["couple"]:
            q = np.clip(q + .15 * layer["couple"] * (previous - .5), 0, 1)
        return q

    def render(self, scene, cols, rows, t, modulation=1, layers=None):
        if self.legacy:
            if layers is not None:
                raise ValueError("v1 resolved layers are unsupported; use a v2 document")
            return self.legacy.render(scene, cols, rows, t, modulation)
        bounded(t, 0, 1e7)
        bounded(modulation, 0, 2)
        scene = _integer(scene, 0, len(self.doc["scenes"]) - 1)
        cols, rows = _integer(cols, 1, 400), _integer(rows, 1, 200)
        x, y = coordinates(cols, rows)
        actual_layers = self.doc["scenes"][scene]["layers"] if layers is None else validate_layers(layers, self.doc["palettes"])
        if len(actual_layers) != len(self.doc["scenes"][scene]["layers"]):
            raise ValueError("resolved layer count cannot change")
        self._stats["last_steps"] = 0
        previous = np.full((rows, cols), .5, dtype=np.float64)
        rgb = np.zeros((rows, cols, 3), dtype=np.float64)
        for index, layer in enumerate(actual_layers):
            clock_key = (scene, index)
            clock = self.clocks.get(clock_key)
            if clock is not None and clock.kind != layer["kind"]:
                self._discard_slot(clock_key)
            if clock is None or t < clock.end - 1e-9:
                clock = _Clock(t, layer)
                self.clocks[clock_key] = clock
                if len(self.clocks) > MAX_STATES:
                    evicted, _ = self.clocks.popitem(last=False)
                    self._discard_slot(evicted, eviction=True)
            else:
                clock.advance(t, layer)
            self.clocks.move_to_end(clock_key)
            if layer["kind"] in STATEFUL:
                q = self._stateful(scene, index, layer, cols, rows, t, modulation, previous, clock)
            else:
                q = _analytic_layer(layer, x, y, t, previous, modulation, clock)
            pos = np.mod(q + clock.phase1[1], 1) * 256
            i = pos.astype(np.int32)
            frac = (pos - i)[..., None]
            lut = self.tables[layer["palette"]]
            color = lut[i] * (1 - frac) + lut[(i + 1) % 256] * frac
            weight, op = layer["weight"], layer["op"]
            if op == "mix":
                rgb = rgb * (1 - weight) + color * weight
            elif op == "add":
                rgb += color * weight
            elif op == "multiply":
                rgb *= 1 - weight + weight * color / 255
            else:
                rgb *= (1 - weight + weight * q)[..., None]
            previous = q
        return np.floor(np.clip(rgb, 0, 255) + .5).astype(np.uint8)


__all__ = ["ReactiveEngine", "validate_layers", "KINDS", "STATEFUL", "BOUNDS",
           "DYNAMICS_BOUNDS", "DYNAMICS_DEFAULTS", "SIM_HZ", "MAX_STEPS"]
