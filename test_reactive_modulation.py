"""Independent analytic, refusal and cross-runtime modulation qualification."""
import copy
import json
import math
from pathlib import Path
import subprocess
import unittest

from reactive_modulation import ModulationEngine, validate_modulation

ROOT = Path(__file__).resolve().parent


def route(source="signal", layer=0, parameter="warp", amount=.2, offset=0, smoothing=0):
    return dict(source=source, layer=layer, parameter=parameter, amount=amount, offset=offset, smoothing=smoothing)


def config(signals, routes=None):
    return {"version": 1, "signals": signals, "routes": [] if routes is None else routes}


def lfo(wave="sine", **kwargs):
    return dict(id="signal", type="lfo", wave=wave, rate=1, phase=0, **kwargs)


def full_fixture():
    signals = []
    for i, wave in enumerate(("sine", "triangle", "saw", "pulse", "smooth_noise")):
        signals.append(dict(id=wave, type="lfo", wave=wave, rate=.23 + .13 * i, phase=.17, seed=0xFFFFFFFF))
    signals += [
        dict(id="env", type="envelope", period=4, attack=.5, decay=.5, sustain=.35, gate=2, release=1, phase=.13),
        dict(id="recorded", type="recorded", duration=3, loop=True, interpolation="smooth", points=[[0, -.5], [.4, 1], [1.9, -.8], [3, -.5]]),
        dict(id="external", type="external", channel="energy", fallback=-.2),
        dict(id="linked", type="parameter", layer=1, parameter="warp"),
    ]
    for operation in ("multiply", "average", "difference", "min", "max"):
        signals.append(dict(id=operation, type="combine", operation=operation, a="recorded", b="smooth_noise"))
    routes = [route("sine", parameter="phase", amount=3, smoothing=.13),
              route("recorded", parameter="warp", amount=.6),
              route("external", layer=1, parameter="weight", amount=.2, smoothing=.2),
              route("linked", parameter="angle", amount=.4),
              route("env", layer=1, parameter="phase", amount=2, smoothing=.08),
              route("multiply", parameter="warp", amount=.15)]
    layers = [dict(warp=.4, phase=1, angle=.1, nested={"retain": [1, 2]}), dict(warp=.8, weight=.5, phase=-1)]
    return config(signals, routes), layers


class ModulationTests(unittest.TestCase):
    def test_waveforms_have_known_quarter_cycle_values(self):
        expected = {"sine": [0, 1, 0, -1, 0], "triangle": [-1, 0, 1, 0, -1],
                    "saw": [-1, -.5, 0, .5, -1], "pulse": [1, 1, -1, -1, 1]}
        for wave, values in expected.items():
            engine = ModulationEngine(config([lfo(wave)]))
            for t, value in zip((0, .25, .5, .75, 1), values):
                self.assertAlmostEqual(engine.evaluate(t, [{}])[1]["signals"]["signal"], value, places=14)

    def test_envelope_segments_and_zero_duration(self):
        signal = dict(id="env", type="envelope", period=5, attack=1, decay=1, sustain=.4, gate=3, release=1, phase=0)
        engine = ModulationEngine(config([signal]))
        for stamp, expected in [(0, 0), (.5, .5), (1, 1), (1.5, .7), (2, .4), (3, .4), (3.5, .2), (4, 0), (5, 0)]:
            self.assertAlmostEqual(engine.evaluate(stamp, [{}])[1]["signals"]["env"], expected)
        signal.update(attack=0, decay=0, gate=2, release=0)
        engine = ModulationEngine(config([signal]))
        self.assertEqual(engine.evaluate(0, [{}])[1]["signals"]["env"], .4)
        self.assertEqual(engine.evaluate(2, [{}])[1]["signals"]["env"], 0)

    def test_recording_interpolates_clamps_and_loops_without_a_seam(self):
        signal = dict(id="record", type="recorded", duration=4, loop=False, interpolation="linear", points=[[0, -1], [2, 1], [4, -1]])
        engine = ModulationEngine(config([signal]))
        for stamp, expected in [(0, -1), (1, 0), (2, 1), (3, 0), (4, -1), (5, -1)]:
            self.assertEqual(engine.evaluate(stamp, [{}])[1]["signals"]["record"], expected)
        signal.update(loop=True, interpolation="smooth")
        engine = ModulationEngine(config([signal]))
        self.assertAlmostEqual(engine.evaluate(.5, [{}])[1]["signals"]["record"], -.6875)
        self.assertAlmostEqual(engine.evaluate(4.5, [{}])[1]["signals"]["record"], -.6875)
        self.assertAlmostEqual(engine.evaluate(4 - 1e-6, [{}])[1]["signals"]["record"], -1, places=10)

    def test_route_smoothing_is_exact_exponential_and_pause_freezes(self):
        engine = ModulationEngine(config([dict(id="signal", type="external", channel="energy", fallback=0)],
                                         [route(amount=1, smoothing=.5)]))
        layers = [dict(warp=0)]
        self.assertEqual(engine.evaluate(0, layers, {"energy": 0})[0][0]["warp"], 0)
        value = engine.evaluate(.25, layers, {"energy": 1})[0][0]["warp"]
        self.assertAlmostEqual(value, 1 - math.exp(-.5))
        self.assertEqual(engine.evaluate(.25, layers, {"energy": -1})[0][0]["warp"], value)
        self.assertAlmostEqual(engine.evaluate(.5, layers, {"energy": 1})[0][0]["warp"], 1 - math.exp(-1))
        self.assertEqual(engine.evaluate(.1, layers, {"energy": .2})[0][0]["warp"], .2)

    def test_routes_add_before_clamp_and_never_mutate_base(self):
        layers = [dict(warp=.5, nested={"list": [1]})]
        before = copy.deepcopy(layers)
        cfg = config([dict(id="signal", type="external", channel="energy", fallback=1)],
                     [route(amount=10), route(amount=-10)])
        engine = ModulationEngine(cfg)
        output, diagnostics = engine.evaluate(0, layers)
        self.assertEqual(output[0]["warp"], .5)
        self.assertEqual(diagnostics["clamped"], [])
        output[0]["nested"]["list"].append(2)
        self.assertEqual(layers, before)
        cfg["routes"][1]["amount"] = 0
        output, diagnostics = ModulationEngine(cfg).evaluate(0, layers)
        self.assertEqual(output[0]["warp"], 1)
        self.assertEqual(diagnostics["clamped"], [dict(layer=0, parameter="warp")])

    def test_parameter_links_read_base_and_signal_graph_is_bounded(self):
        cfg = config([dict(id="source", type="parameter", layer=0, parameter="warp")],
                     [route("source", layer=1, amount=.5)])
        layers = [dict(warp=.8), dict(warp=.2)]
        output, diagnostics = ModulationEngine(cfg).evaluate(0, layers)
        self.assertAlmostEqual(diagnostics["signals"]["source"], .6)
        self.assertAlmostEqual(output[1]["warp"], .5)
        with self.assertRaises(ValueError):
            ModulationEngine(cfg).evaluate(0, layers[:1])

    def test_invalid_documents_and_hostile_channels_refused(self):
        base = config([lfo()], [route()])
        mutations = [lambda d: d.update(version=True), lambda d: d.update(extra=1),
                     lambda d: d["signals"][0].update(id="__proto__"),
                     lambda d: d["signals"][0].update(rate=float("nan")),
                     lambda d: d["signals"][0].update(seed=True),
                     lambda d: d["signals"].append(d["signals"][0]),
                     lambda d: d["routes"][0].update(parameter="sym"),
                     lambda d: d["routes"][0].update(parameter=[]),
                     lambda d: d["routes"][0].update(source={}),
                     lambda d: d["routes"][0].update(layer=True),
                     lambda d: d["routes"][0].update(amount=float("inf")),
                     lambda d: d["routes"][0].update(smoothing=11),
                     lambda d: d.update(routes=d["routes"] * 33)]
        for mutate in mutations:
            doc = copy.deepcopy(base)
            mutate(doc)
            with self.assertRaises(ValueError):
                validate_modulation(doc)
        engine = ModulationEngine(base)
        for external in ({"signal": True}, {"signal": float("nan")}, {"signal": 1.1}, {"__proto__": 0}, {"a" * 49: 0}):
            with self.assertRaises(ValueError):
                engine.evaluate(0, [dict(warp=.5)], external)
        cyclic = config([dict(id="cycle", type="combine", operation="multiply", a="cycle", b="cycle")])
        with self.assertRaises(ValueError):
            validate_modulation(cyclic)
        bad_record = config([dict(id="r", type="recorded", duration=1, loop=True, interpolation="linear", points=[[0, 0], [1, 1]])])
        with self.assertRaises(ValueError):
            validate_modulation(bad_record)

    def test_noise_continuity_reset_and_long_transport(self):
        engine = ModulationEngine(config([lfo("smooth_noise", seed=7)]))
        a = engine.evaluate(1 - 1e-6, [{}])[1]["signals"]["signal"]
        b = engine.evaluate(1 + 1e-6, [{}])[1]["signals"]["signal"]
        self.assertLess(abs(a - b), 1e-10)
        value = engine.evaluate(1e7, [{}])[1]["signals"]["signal"]
        self.assertTrue(-1 <= value <= 1)
        engine.reset()
        self.assertEqual(engine.evaluate(1e7, [{}])[1]["signals"]["signal"], value)

    def test_python_javascript_parity_with_filter_history_and_seek(self):
        cfg, layers = full_fixture()
        frames = [{"time": t, "external": {"energy": math.sin(i / 9)}} for i, t in enumerate(
            [0, .016, .033, .05, .25, .5, 1, 1.25, 1.25, 2.5, 8, 1234.5, .25, 1e7])]
        payload = dict(config=cfg, layers=layers, frames=frames)
        output = subprocess.check_output(["node", "instrument-web/test-reactive-modulation.mjs", "--evaluate"],
                                         input=json.dumps(payload).encode(), cwd=ROOT)
        js = json.loads(output)
        engine = ModulationEngine(cfg)
        max_delta = 0
        for frame, expected in zip(frames, js):
            actual, diagnostics = engine.evaluate(frame["time"], layers, frame["external"])
            self.assertEqual(expected["clamped"], diagnostics["clamped"])
            self.assertEqual(expected["reset"], diagnostics["reset"])
            for name, value in diagnostics["signals"].items():
                delta = abs(value - expected["signals"][name])
                max_delta = max(max_delta, delta)
                self.assertLessEqual(delta, 1e-10)
            for a, b in zip(actual, expected["layers"]):
                for name, value in a.items():
                    if isinstance(value, (int, float)):
                        self.assertAlmostEqual(value, b[name], places=10)
        print("Modulation cross-runtime: %d frames, %d signals, max delta %.3g" % (len(frames), len(cfg["signals"]), max_delta))

    def test_integral_json_numbers_match_browser_admission(self):
        cfg, layers = full_fixture()
        cfg["version"] = 1.0
        for signal in cfg["signals"]:
            if signal["type"] == "lfo":
                signal["seed"] = float(signal["seed"])
            elif signal["type"] == "parameter":
                signal["layer"] = float(signal["layer"])
        for r in cfg["routes"]:
            r["layer"] = float(r["layer"])
        original = copy.deepcopy(cfg)
        frames = [{"time": .25, "external": {}}]
        payload = dict(config=cfg, layers=layers, frames=frames)
        js = json.loads(subprocess.check_output(
            ["node", "instrument-web/test-reactive-modulation.mjs", "--evaluate"],
            input=json.dumps(payload).encode(), cwd=ROOT))[0]
        engine = ModulationEngine(cfg)
        resolved, diagnostics = engine.evaluate(.25, layers)
        self.assertEqual(cfg, original)
        for name, value in diagnostics["signals"].items():
            self.assertAlmostEqual(value, js["signals"][name], places=10)
        for a, b in zip(resolved, js["layers"]):
            for name, value in a.items():
                if isinstance(value, (int, float)):
                    self.assertAlmostEqual(value, b[name], places=10)
        self.assertTrue(all(type(r["layer"]) is int for r in engine.config["routes"]))
        cfg["routes"][0]["layer"] = .5
        with self.assertRaises(ValueError):
            validate_modulation(cfg)


if __name__ == "__main__":
    unittest.main()
