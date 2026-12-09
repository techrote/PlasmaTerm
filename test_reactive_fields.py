"""Numerical contracts; these are not physical-display FPS measurements."""
import copy
import json
from pathlib import Path
import subprocess
import unittest
import numpy as np
from plasma_instrument import Engine, load_document
from reactive_fields import (ReactiveEngine, KINDS, STATEFUL, validate_layers,
                             MAX_STEPS, SIM_HZ, MAX_STATES)

ROOT = Path(__file__).resolve().parent


def fixture():
    layer = {"kind": "harmonic", "palette": "ink", "op": "mix", "f": 9,
             "rate": .63, "angle": .31, "phase": .2, "warp": .32, "sym": 5,
             "weight": 1, "cycle": .011, "depth": .24, "lfo": .073, "couple": 0}
    palettes = {"ink": ["020712", "17304c", "2f9299", "e1e8ab", "e66a57", "291d40"]}
    scenes = []
    for kind in KINDS:
        item = dict(layer, kind=kind)
        if kind in STATEFUL:
            item["dynamics"] = {"memory": .978, "flow": .8, "diffusion": .13,
                                "feed": .036, "kill": .061, "excitation": .85}
        scenes.append({"name": kind, "description": "Numerical test fixture", "seed": 0xABC123,
                       "layers": [item], "modulation": {"sources": [], "routes": []}})
    return {"version": 2, "palettes": palettes, "scenes": scenes}


class ReactiveFieldTests(unittest.TestCase):
    def setUp(self):
        self.doc = fixture()

    def test_legacy_delegates_exactly(self):
        doc = load_document()
        a, b = ReactiveEngine(doc), Engine(doc)
        for scene in range(len(doc["scenes"])):
            for t in (0, .75, 1234.5):
                np.testing.assert_array_equal(a.render(scene, 41, 19, t), b.render(scene, 41, 19, t))

    def test_schema_and_override_refusal(self):
        for key, value in (("f", float("nan")), ("rate", 5), ("sym", 1.1),
                           ("weight", True), ("kind", "unknown"), ("extra", 1)):
            layers = copy.deepcopy(self.doc["scenes"][0]["layers"])
            layers[0][key] = value
            with self.assertRaises(ValueError):
                validate_layers(layers, self.doc["palettes"])
        for dynamics in ({"memory": 1}, {"flow": float("inf")}, {"extra": 0}, [], {"diffusion": True}):
            layers = copy.deepcopy(self.doc["scenes"][0]["layers"])
            layers[0]["dynamics"] = dynamics
            with self.assertRaises(ValueError):
                validate_layers(layers, self.doc["palettes"])
        engine = ReactiveEngine(self.doc)
        for args in ((0, 401, 20, 0), (0, 40, 201, 0), (False, 40, 20, 0),
                     (0, 0, 20, 0), (0, 40, 20, float("nan")), (0, 40, 20, -1)):
            with self.assertRaises(ValueError):
                engine.render(*args)
        with self.assertRaises(ValueError):
            engine.render(0, 40, 20, 0, layers=self.doc["scenes"][0]["layers"] * 2)

    def test_owned_document(self):
        engine = ReactiveEngine(self.doc)
        a = engine.render(0, 32, 16, 0)
        self.doc["scenes"][0]["layers"][0]["f"] = float("nan")
        np.testing.assert_array_equal(a, engine.render(0, 32, 16, 0))

    def test_v2_integral_numbers_and_unicode_names(self):
        doc = copy.deepcopy(self.doc)
        doc["version"] = 2.0
        for scene in doc["scenes"]:
            scene["seed"] = float(scene["seed"])
        engine = ReactiveEngine(doc)
        np.testing.assert_array_equal(engine.render(0.0, 32.0, 16.0, 0),
                                      ReactiveEngine(self.doc).render(0, 32, 16, 0))
        for seed in (True, 1.5, float("inf"), -1, 2 ** 32, 10 ** 1000):
            bad = copy.deepcopy(doc)
            bad["scenes"][0]["seed"] = seed
            with self.assertRaises(ValueError):
                ReactiveEngine(bad)
        name = "\U0001f30c" * 64
        doc["palettes"][name] = doc["palettes"].pop("ink")
        for scene in doc["scenes"]:
            scene["name"] = name
            scene["layers"][0]["palette"] = name
        ReactiveEngine(doc).render(0, 32, 16, 0)
        for name in ("\U0001f30c" * 65, "\ud800", "\udfff"):
            bad = copy.deepcopy(self.doc)
            bad["scenes"][0]["name"] = name
            with self.assertRaises(ValueError):
                ReactiveEngine(bad)
            bad = copy.deepcopy(self.doc)
            bad["palettes"][name] = bad["palettes"].pop("ink")
            with self.assertRaises(ValueError):
                ReactiveEngine(bad)

    def test_repeat_and_reset_deterministic(self):
        for scene in range(len(KINDS)):
            engine = ReactiveEngine(self.doc)
            first = engine.render(scene, 37, 17, 0)
            for tick in range(1, 121):
                last = engine.render(scene, 37, 17, tick / 60)
            steps = engine.stats["simulation_steps"]
            np.testing.assert_array_equal(last, engine.render(scene, 37, 17, 2))
            self.assertEqual(steps, engine.stats["simulation_steps"])
            self.assertFalse(np.array_equal(first, last), KINDS[scene])
            engine.reset()
            for tick in range(121):
                replay = engine.render(scene, 37, 17, tick / 60)
            np.testing.assert_array_equal(last, replay)

    def test_fixed_steps_30_60_cadence(self):
        for kind in STATEFUL:
            scene = KINDS.index(kind)
            a, b = ReactiveEngine(self.doc), ReactiveEngine(self.doc)
            for tick in range(121):
                left = a.render(scene, 41, 19, tick / 60)
            for tick in range(61):
                right = b.render(scene, 41, 19, tick / 30)
            self.assertLessEqual(int(np.abs(left.astype(int) - right.astype(int)).max()), 1, kind)
            self.assertEqual(a.stats["simulation_steps"], b.stats["simulation_steps"])
            self.assertEqual(a.stats["skipped_steps"], 0)
            self.assertEqual(b.stats["skipped_steps"], 0)

    def test_temporal_history_is_real(self):
        for kind in STATEFUL:
            scene = KINDS.index(kind)
            engine = ReactiveEngine(self.doc)
            for tick in range(181):
                history = engine.render(scene, 48, 24, tick / 60)
            warm = ReactiveEngine(self.doc).render(scene, 48, 24, 3)
            self.assertGreater(float(np.abs(history.astype(int) - warm.astype(int)).mean()), .5, kind)

    def test_fractional_speed_uses_interpolated_readout(self):
        scene = KINDS.index("flow")
        layer = self.doc["scenes"][scene]["layers"][0]
        layer.update(rate=0, cycle=0, depth=0)
        layer["dynamics"]["memory"] = .8
        engine = ReactiveEngine(self.doc)
        initial = engine.render(scene, 64, 32, 0)
        boundary = engine.render(scene, 64, 32, 1 / 60)
        np.testing.assert_array_equal(initial, boundary)
        quarter = engine.render(scene, 64, 32, 1.25 / 60)
        half = engine.render(scene, 64, 32, 1.5 / 60)
        almost = engine.render(scene, 64, 32, (2 - 1e-6) / 60)
        self.assertFalse(np.array_equal(boundary, quarter))
        self.assertFalse(np.array_equal(quarter, half))
        self.assertEqual(engine.stats["simulation_steps"], 1)
        following = engine.render(scene, 64, 32, 2 / 60)
        self.assertLessEqual(int(np.abs(almost.astype(int) - following.astype(int)).max()), 1)

    def test_seek_resize_and_step_budget(self):
        scene = KINDS.index("feedback")
        engine = ReactiveEngine(self.doc)
        start = engine.render(scene, 64, 32, 0)
        engine.render(scene, 64, 32, 100)
        self.assertEqual(engine.stats["last_steps"], MAX_STEPS)
        self.assertEqual(engine.stats["skipped_steps"], 100 * SIM_HZ - MAX_STEPS)
        np.testing.assert_array_equal(start, engine.render(scene, 64, 32, 0))
        self.assertEqual(engine.stats["backward_resets"], 1)
        for cols, rows in ((400, 200), (1, 1), (131, 67), (97, 12), (37, 100)):
            frame = engine.render(scene, cols, rows, .5)
            self.assertEqual(frame.shape, (rows, cols, 3))
            self.assertEqual(engine.stats["states"], 1)
            self.assertLessEqual(engine.stats["state_cells"], 128 * 64)

    def test_kind_edit_invalidates_old_state(self):
        scene = KINDS.index("feedback")
        engine = ReactiveEngine(self.doc)
        layers = copy.deepcopy(self.doc["scenes"][scene]["layers"])
        for tick in range(121):
            engine.render(scene, 48, 24, tick / 60, layers=layers)
        self.assertEqual(engine.stats["states"], 1)
        layers[0]["kind"] = "harmonic"
        engine.render(scene, 48, 24, 2.001, layers=layers)
        self.assertEqual(engine.stats["states"], 0)
        layers[0]["kind"] = "feedback"
        engine.render(scene, 48, 24, 2.002, layers=layers)
        self.assertEqual(engine.stats["warm_starts"], 2)
        self.assertEqual(engine.stats["states"], 1)

    def test_bounded_state_cache(self):
        base = copy.deepcopy(self.doc["scenes"][KINDS.index("reaction")])
        self.doc["scenes"] = [dict(copy.deepcopy(base), name=str(i), seed=i) for i in range(16)]
        engine = ReactiveEngine(self.doc)
        for scene in range(16):
            engine.render(scene, 160, 80, 0)
        self.assertEqual(engine.stats["states"], MAX_STATES)
        self.assertEqual(engine.stats["clocks"], MAX_STATES)
        self.assertEqual(engine.stats["evictions"], 8)
        self.assertLessEqual(engine.stats["state_cells"], 8 * 128 * 64)

    def test_rate_changes_do_not_multiply_the_epoch(self):
        for kind in ("harmonic", "flow", "feedback", "reaction", "membrane"):
            scene = KINDS.index(kind)
            layers = copy.deepcopy(self.doc["scenes"][scene]["layers"])
            engine = ReactiveEngine(self.doc)
            before = engine.render(scene, 61, 27, 1234.5, layers=layers)
            layers[0].update(rate=-4, cycle=-1, lfo=4)
            same_time = engine.render(scene, 61, 27, 1234.5, layers=layers)
            np.testing.assert_array_equal(before, same_time)
            next_frame = engine.render(scene, 61, 27, 1234.501, layers=layers)
            self.assertLess(float(np.abs(before.astype(int) - next_frame.astype(int)).mean()), 5, kind)

    def test_extreme_dynamics_remain_finite(self):
        for kind in STATEFUL:
            scene = KINDS.index(kind)
            layer = self.doc["scenes"][scene]["layers"][0]
            layer["dynamics"] = {"memory": .995, "flow": -2, "diffusion": .24,
                                 "feed": .08, "kill": .09, "excitation": 1}
            engine = ReactiveEngine(self.doc)
            engine.render(scene, 24, 12, 0)
            for tick in range(8, 6001, 8):
                engine.render(scene, 24, 12, tick / 60)
            self.assertEqual(engine.stats["skipped_steps"], 0)
            state = next(iter(engine.states.values()))
            self.assertTrue(np.isfinite(state.a).all() and np.isfinite(state.b).all())
            self.assertGreaterEqual(float(state.a.min()), -1 if kind == "membrane" else 0)
            self.assertLessEqual(float(state.a.max()), 1)
            self.assertGreaterEqual(float(state.b.min()), -.5 if kind == "membrane" else 0)
            self.assertLessEqual(float(state.b.max()), .5 if kind == "membrane" else 1)

    def test_unforced_membrane_recovers_from_uniform_displacement(self):
        from reactive_fields import _Clock, _State
        # With no restoring force the mean displacement is a neutral mode:
        # damping velocity cannot remove this offset, and drive can accumulate it.
        layer = copy.deepcopy(self.doc["scenes"][KINDS.index("membrane")]["layers"][0])
        layer.update(rate=0, cycle=0, depth=0, lfo=0)
        for memory in (.975, .995):
            layer["dynamics"].update(memory=memory, excitation=0)
            clock = _Clock(0, layer)
            state = _State("membrane", 4, 3, 517, 0, layer, 1, clock)
            state.a.fill(.6)
            state.b.fill(0)
            for tick in range(1, 2401):
                clock.advance(tick / 60, layer)
                state.step(layer, tick / 60, 1, clock)
            self.assertTrue(np.isfinite(state.a).all() and np.isfinite(state.b).all())
            self.assertLess(float(np.max(np.abs(state.a))), .005)
            self.assertLess(float(np.max(np.abs(state.b))), .001)

    def compare_runtime(self, doc, cols, rows, ticks):
        request = {"doc": doc, "cols": cols, "rows": rows, "ticks": ticks}
        raw = subprocess.check_output(["node", "instrument-web/test-reactive-fields.mjs", "--samples"],
                                      input=json.dumps(request).encode(), cwd=ROOT)
        samples = json.loads(raw)
        worst = 0
        timeline = sorted(set(range(int(max(ticks)) + 1)) | set(ticks))
        for scene in range(len(doc["scenes"])):
            engine = ReactiveEngine(doc)
            for tick in timeline:
                native = engine.render(scene, cols, rows, tick / 60)
                if tick in ticks:
                    expected = np.asarray(samples[f"{scene}:{tick}"], dtype=np.int16).reshape(native.shape)
                    delta = int(np.abs(native.astype(np.int16) - expected).max())
                    worst = max(worst, delta)
                    self.assertLessEqual(delta, 1, f"{doc['scenes'][scene]['name']} tick {tick}")
        print(f"Reactive cross-runtime samples: {len(samples)} at {cols}x{rows}; max channel delta: {worst}")

    def test_cross_runtime_samples(self):
        self.compare_runtime(self.doc, 41, 19, [0, 1, 1.25, 1.5, 1.75, 15, 60, 90])

    def test_cross_runtime_lattice_upsampling(self):
        doc = copy.deepcopy(self.doc)
        doc["scenes"] = [s for s in doc["scenes"] if s["layers"][0]["kind"] in STATEFUL]
        self.compare_runtime(doc, 161, 83, [0, 1.5, 8])


if __name__ == "__main__":
    unittest.main()
