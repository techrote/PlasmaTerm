"""Terminal output is qualified by replaying bytes into a small ANSI screen.

These tests exercise external colour/cursor semantics and eventual delivery,
including partial-budget frames, rather than comparing serializer strings.
"""
import json
from pathlib import Path
import re
import shutil
import subprocess
import unittest

import numpy as np

from reactive_terminal import ANSI16, XTERM, TerminalRenderer, quantize


class Screen:
    def __init__(self, rows, cols):
        self.rgb = np.full((rows, cols, 3), 17, dtype=np.uint8)
        self.row = self.col = 0
        self.background = (0, 0, 0)
        self.scrolls = 0

    def write(self, data):
        text = data.decode("ascii")
        pos = 0
        while pos < len(text):
            if text[pos] == "\x1b":
                m = re.match(r"\x1b\[([?\d;]*)([A-Za-z])", text[pos:])
                if not m:
                    raise AssertionError("truncated or invalid escape sequence")
                raw, command = m.groups()
                args = [int(s) for s in raw.split(";")] if raw and not raw.startswith("?") else []
                if command == "H":
                    self.row, self.col = (args[0] - 1, args[1] - 1) if args else (0, 0)
                elif command == "m":
                    if args[:2] == [48, 2]:
                        self.background = tuple(args[2:5])
                    elif args[:2] == [48, 5]:
                        self.background = tuple(XTERM[args[2]])
                    elif len(args) == 1 and 40 <= args[0] <= 47:
                        self.background = tuple(ANSI16[args[0] - 40])
                    elif len(args) == 1 and 100 <= args[0] <= 107:
                        self.background = tuple(ANSI16[args[0] - 100 + 8])
                    elif args in ([0], []):
                        self.background = (0, 0, 0)
                    else:
                        raise AssertionError("unsupported SGR")
                elif command not in ("h", "l"):
                    raise AssertionError("unexpected cursor operation")
                pos += m.end()
            else:
                if text[pos] != " ":
                    raise AssertionError("renderer emitted non-space text")
                if not (0 <= self.row < self.rgb.shape[0] and 0 <= self.col < self.rgb.shape[1]):
                    raise AssertionError("cursor left viewport")
                self.rgb[self.row, self.col] = self.background
                self.col += 1
                pos += 1


class TerminalTests(unittest.TestCase):
    def setUp(self):
        self.rng = np.random.default_rng(512)

    def frame(self, rows=13, cols=29):
        return self.rng.integers(0, 256, (rows, cols, 3), dtype=np.uint8)

    def test_full_delta_stationary_and_resize_semantics(self):
        for mode in ("truecolor", "ansi256", "ansi16"):
            renderer = TerminalRenderer(mode=mode)
            image = self.frame()
            screen = Screen(*image.shape[:2])
            screen.write(renderer.render(image))
            np.testing.assert_array_equal(screen.rgb, quantize(image, mode)[1])
            self.assertEqual(renderer.render(image), b"")
            image[2:5, 4:7] = self.frame(3, 3)
            screen.write(renderer.render(image))
            np.testing.assert_array_equal(screen.rgb, quantize(image, mode)[1])
            self.assertLessEqual(renderer.stats["updated_cells"], 9)
            image = self.frame(7, 11)
            screen = Screen(7, 11)
            screen.write(renderer.render(image))
            self.assertTrue(renderer.stats["full_redraw"])
            np.testing.assert_array_equal(screen.rgb, quantize(image, mode)[1])

    def test_strict_budget_eventually_delivers_static_frame(self):
        for mode in ("truecolor", "ansi256", "ansi16"):
            renderer = TerminalRenderer(mode=mode, max_bytes=128)
            image = self.frame(9, 17)
            screen = Screen(9, 17)
            updated = 0
            for _ in range(200):
                packet = renderer.render(image)
                self.assertLessEqual(len(packet), 128)
                screen.write(packet)
                updated += renderer.stats["updated_cells"]
                if renderer.stats["pending_cells"] == 0:
                    break
            self.assertEqual(updated, image.shape[0] * image.shape[1])
            self.assertEqual(renderer.stats["pending_cells"], 0)
            np.testing.assert_array_equal(screen.rgb, quantize(image, mode)[1])
            self.assertEqual(renderer.render(image), b"")

    def test_budget_continues_to_late_rows_with_changing_targets(self):
        renderer = TerminalRenderer(levels=256, max_bytes=64)
        screen = Screen(5, 10)
        for i in range(80):
            image = np.full((5, 10, 3), 100 + i, dtype=np.uint8)
            screen.write(renderer.render(image))
        self.assertTrue(np.all(screen.rgb >= 100))
        for _ in range(80):
            screen.write(renderer.render(image))
            if not renderer.stats["pending_cells"]:
                break
        np.testing.assert_array_equal(screen.rgb, image)

    def test_threshold_accumulates_against_emitted_colour(self):
        renderer = TerminalRenderer(levels=256, threshold=3)
        screen = Screen(2, 3)
        image = np.full((2, 3, 3), 100, dtype=np.uint8)
        screen.write(renderer.render(image))
        for level in (101, 102, 103):
            self.assertEqual(renderer.render(np.full_like(image, level)), b"")
        screen.write(renderer.render(np.full_like(image, 104)))
        np.testing.assert_array_equal(screen.rgb, np.full_like(image, 104))

    def test_single_cell_rows_edges_and_forced_invalidation(self):
        for shape in ((1, 1), (1, 30), (30, 1), (200, 400)):
            image = np.full((*shape, 3), (32, 64, 128), dtype=np.uint8)
            renderer = TerminalRenderer(levels=256)
            screen = Screen(*shape)
            screen.write(renderer.render(image))
            np.testing.assert_array_equal(screen.rgb, image)
            renderer.invalidate()
            screen.rgb[:] = 17
            screen.write(renderer.render(image))
            np.testing.assert_array_equal(screen.rgb, image)
            screen.write(renderer.render(image, force=True))
            np.testing.assert_array_equal(screen.rgb, image)

    def test_cube_and_grey_quantisation_is_nearest_fixed_xterm_colour(self):
        image = self.frame(13, 29)
        keys, result = quantize(image, "ansi256")
        flat = image.astype(np.int32).reshape(-1, 3)
        distances = np.sum((flat[:, None, :] - XTERM[None, 16:, :].astype(np.int32)) ** 2, axis=2)
        actual = np.sum((flat - result.astype(np.int32).reshape(-1, 3)) ** 2, axis=1)
        np.testing.assert_array_equal(actual, distances.min(axis=1))
        self.assertTrue(np.all(keys >= 16))

    def test_truecolour_quantisation_error_and_exact_mode(self):
        image = self.frame()
        for levels in (2, 8, 32, 64, 256):
            _, result = quantize(image, levels=levels)
            maximum_error = np.max(np.abs(image.astype(np.int16) - result.astype(np.int16)))
            self.assertLessEqual(maximum_error, np.ceil(255 / (2 * (levels - 1))))
        np.testing.assert_array_equal(quantize(image, levels=256)[1], image)

    def test_rejects_unbounded_or_invalid_inputs(self):
        for kwargs in ({"levels": 1}, {"threshold": -1}, {"max_bytes": 63}, {"mode": "html"}, {"levels": True}, {"max_bytes": 1e8}):
            with self.assertRaises(ValueError):
                TerminalRenderer(**kwargs)
        for image in (np.zeros((0, 2, 3), dtype=np.uint8), np.zeros((201, 2, 3), dtype=np.uint8),
                      np.zeros((2, 401, 3), dtype=np.uint8), np.zeros((2, 2, 4), dtype=np.uint8),
                      np.zeros((2, 2, 3), dtype=np.float64)):
            with self.assertRaises(ValueError):
                TerminalRenderer().render(image)


    @unittest.skipUnless(shutil.which("node"), "Node is required for native/browser colour parity")
    def test_browser_quantisation_matches_native_colour_bytes(self):
        image = self.frame(13, 29)
        script = """
import fs from 'node:fs';
import {quantizeFrame} from './instrument-web/reactive-presentation.mjs';
const input=JSON.parse(fs.readFileSync(0,'utf8')),rgb=Uint8Array.from(input.rgb);
const options=[['truecolor',2],['truecolor',8],['truecolor',32],['truecolor',64],['truecolor',256],['ansi256',64],['ansi16',64]];
process.stdout.write(JSON.stringify(options.map(([mode,levels])=>Array.from(quantizeFrame(rgb,mode,levels)))));
"""
        result = subprocess.run([shutil.which("node"), "--input-type=module", "-e", script],
                                input=json.dumps({"rgb": image.ravel().tolist()}),
                                text=True, capture_output=True, check=True, timeout=30,
                                cwd=Path(__file__).resolve().parent)
        options = [("truecolor", 2), ("truecolor", 8), ("truecolor", 32),
                   ("truecolor", 64), ("truecolor", 256), ("ansi256", 64), ("ansi16", 64)]
        actual = json.loads(result.stdout)
        self.assertEqual(len(actual), len(options))
        for values, (mode, levels) in zip(actual, options):
            np.testing.assert_array_equal(np.array(values, dtype=np.uint8).reshape(image.shape),
                                          quantize(image, mode=mode, levels=levels)[1])


if __name__ == "__main__":
    unittest.main()
