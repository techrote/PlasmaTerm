"""Source-bound explicit demonstration tests; local HTTP only."""
import contextlib
import importlib
import io
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from reactive_control import ControlServer
from reactive_modulation import validate_modulation
from tools import reactive_signal_demo as demo

ROOT = Path(__file__).resolve().parent
TOKEN = "plasmaterm-test-token-without-secrets"


class SignalDemoTests(unittest.TestCase):
    def test_explicit_synthetic_values_and_bounds(self):
        self.assertEqual(demo.synthetic_channels(0), {"energy": 0, "kick": 1, "tilt": 0})
        for i in range(1000):
            channels = demo.synthetic_channels(i / 37)
            self.assertEqual(set(channels), {"energy", "kick", "tilt"})
            self.assertTrue(all(math.isfinite(v) and -1 <= v <= 1 for v in channels.values()))

    def test_checked_in_recording_matches_named_synthetic_capture(self):
        fixture = json.loads((ROOT / "examples" / "recorded-modulation-v1.json").read_text())
        validate_modulation(fixture)
        expected = demo.default_recording()
        for left, right in zip(fixture["signals"], expected["signals"]):
            self.assertEqual(left["id"], right["id"])
            self.assertEqual(left["duration"], 12)
            self.assertFalse(left["loop"])
            self.assertEqual(len(left["points"]), 61)
            for a, b in zip(left["points"], right["points"]):
                self.assertEqual(a[0], b[0])
                self.assertLessEqual(abs(a[1] - b[1]), 1e-11)
        for t in (0, .2, 1.6, 12):
            for key, value in demo.recorded_channels(t).items():
                self.assertAlmostEqual(value, demo.synthetic_channels(t)[key], places=10)
        self.assertEqual(demo.recorded_channels(99), demo.recorded_channels(12))

    def test_import_does_not_sample_or_open_a_connection(self):
        def forbidden(*_args, **_kwargs):
            raise AssertionError("import attempted external activity")
        with patch("time.process_time", side_effect=forbidden), patch("time.perf_counter", side_effect=forbidden), \
                patch("urllib.request.build_opener", side_effect=forbidden), patch("builtins.open", side_effect=forbidden):
            importlib.reload(demo)
        # Reload restores default clock function bindings after the test patches.
        importlib.reload(demo)

    def test_self_process_cpu_normalization_with_known_clocks(self):
        wall, cpu = iter([0, 1, 2, 3]), iter([0, .2, .7, .8])
        reader = demo.SelfCPUReader(lambda: next(wall), lambda: next(cpu))
        for expected in (-.6, 0, -.8):
            self.assertAlmostEqual(reader.read()["cpu"], expected)

    def test_sender_refuses_non_loopback_and_credential_urls(self):
        self.assertEqual(demo.validate_url("http://127.0.0.1:8765/"), "http://127.0.0.1:8765")
        for url in ("https://127.0.0.1:8765", "http://example.com:80", "http://localhost:8765",
                    "http://user:secret@127.0.0.1:8765", "http://127.0.0.1:8765/x",
                    "http://127.0.0.1:8765?token=secret", "http://127.0.0.1"):
            with self.assertRaises(ValueError):
                demo.validate_url(url)

    def test_capture_limit_is_replayable_and_refuses_before_writing(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "capture.json"
            config = demo.default_recording()
            demo.save_recording(path, config)
            player = demo.load_recording(path)
            self.assertEqual(set(player.evaluate(0, [{}])[1]["signals"]), {"energy", "kick", "tilt"})
            path.unlink()
            with patch.object(demo, "MAX_RECORDING_BYTES", 100):
                with self.assertRaisesRegex(ValueError, "exceeds 1 MB"):
                    demo.save_recording(path, config)
            self.assertFalse(path.exists())
            error = io.StringIO()
            with contextlib.redirect_stderr(error):
                result = demo.main(["--mode", "synthetic", "--seconds", "100", "--rate", "30", "--record-to", str(path)])
            self.assertEqual(result, 2)
            self.assertIn("could exceed 1 MB", error.getvalue())
            self.assertFalse(path.exists())

    def test_preview_is_token_free_and_machine_readable(self):
        output = subprocess.check_output([sys.executable, "tools/reactive_signal_demo.py", "--preview"], cwd=ROOT)
        packets = [json.loads(line) for line in output.splitlines()]
        self.assertEqual(len(packets), 4)
        self.assertEqual(packets[0]["channels"], {"energy": 0, "kick": 1, "tilt": 0})
        self.assertTrue(all(p["version"] == 1 for p in packets))

    def test_explicit_live_sender_and_actual_self_cpu_capture(self):
        with tempfile.TemporaryDirectory() as directory, ControlServer(token=TOKEN, control_enabled=True) as server:
            destination = Path(directory) / "self-cpu-recording-v1.json"
            output = io.StringIO()
            with patch.dict(os.environ, {"PLASMATERM_CONTROL_TOKEN": TOKEN}), contextlib.redirect_stdout(output):
                result = demo.main(["--mode", "self-cpu", "--url", server.url, "--seconds", ".5",
                                    "--rate", "20", "--record-to", str(destination)])
            self.assertEqual(result, 0)
            self.assertNotIn(TOKEN, output.getvalue())
            self.assertGreaterEqual(server.status()["accepted"], 2)
            capture = json.loads(destination.read_text())
            validate_modulation(capture)
            self.assertEqual(capture["signals"][0]["id"], "cpu")
            self.assertGreaterEqual(len(capture["signals"][0]["points"]), 2)
            player = demo.load_recording(destination)
            values = player.evaluate(0, [{}])[1]["signals"]
            self.assertEqual(set(values), {"cpu"})
            self.assertTrue(-1 <= values["cpu"] <= 1)
            evidence_dir = os.environ.get("PLASMATERM_EVIDENCE_DIR")
            if evidence_dir:
                evidence = Path(evidence_dir)
                evidence.mkdir(parents=True, exist_ok=True)
                (evidence / "self-cpu-recording-v1.json").write_text(json.dumps(capture, indent=2) + "\n", encoding="utf-8")
                provenance = {
                    "source": "explicit own-process CPU time / elapsed wall time",
                    "synthetic": False,
                    "normalized_range": [-1, 1],
                    "duration_seconds": capture["signals"][0]["duration"],
                    "samples": len(capture["signals"][0]["points"]),
                    "hardware_acceptance": False,
                    "purpose": "recorded loopback telemetry smoke test; not host-wide utilization",
                }
                (evidence / "self-cpu-recording-provenance.json").write_text(json.dumps(provenance, indent=2) + "\n", encoding="utf-8")
            error = io.StringIO()
            with contextlib.redirect_stderr(error):
                self.assertEqual(demo.main(["--mode", "self-cpu", "--record-to", str(destination)]), 2)


if __name__ == "__main__":
    unittest.main()
