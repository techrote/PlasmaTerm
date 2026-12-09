"""Cross-module product contracts, not snapshots of implementation details."""
import base64
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
from plasma_instrument import Engine
from plasma_reactive import Crossfade, KeyDecoder, ReactiveSession, SignalInput, demo_channels, main, replay_frame
from reactive_document import load_document, parse_document, save_document, validate_document
from tools.build_reactive_catalogue import catalogue

ROOT=Path(__file__).resolve().parent


class ReactiveIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.doc=load_document()

    def test_authored_catalogue_is_reproducible(self):
        self.assertEqual(catalogue(),self.doc)
        self.assertEqual(len(self.doc["scenes"]),24)
        self.assertEqual(len({s["name"] for s in self.doc["scenes"]}),24)
        kinds={l["kind"] for s in self.doc["scenes"] for l in s["layers"]}
        self.assertEqual(len(kinds),16)

    def test_whole_catalogue_history_matches_javascript(self):
        raw=subprocess.check_output(["node","instrument-web/test-reactive-catalogue.mjs","--samples"],
                                    cwd=ROOT,timeout=180)
        samples=json.loads(raw)
        expected={(s["scene"],s["frame"]):s for s in samples}
        self.assertEqual(len(expected),96)
        signatures=set()
        worst=0
        for scene in range(24):
            session=ReactiveSession(self.doc)
            for frame in range(91):
                t=frame/60
                import math
                external={"energy":math.sin(t*.7),"kick":math.cos(t*2.1),
                          "tilt":math.sin(t*.2),"cpu":.2}
                rgb=session.render(scene,31,13,t,external=external)
                if (scene,frame) in expected:
                    sample=expected[scene,frame]
                    reference=np.frombuffer(base64.b64decode(sample["rgb"]),dtype=np.uint8).reshape(rgb.shape)
                    delta=int(np.max(np.abs(rgb.astype(np.int16)-reference.astype(np.int16))))
                    worst=max(worst,delta)
                    self.assertLessEqual(delta,1,(scene,frame,delta))
            signatures.add(hashlib.sha256(rgb.tobytes()).hexdigest())
        self.assertEqual(len(signatures),24)
        print("Reactive catalogue parity: 96 history samples; max channel delta",worst)

    def test_v1_session_uses_unchanged_oracle(self):
        doc=load_document(ROOT/"instrument-v1.json")
        session,oracle=ReactiveSession(doc),Engine(doc)
        for scene in (0,4,15):
            for stamp in (0,.75,25.5):
                np.testing.assert_array_equal(session.render(scene,41,19,stamp),
                                              oracle.render(scene,41,19,stamp))
        with self.assertRaises(ValueError):
            session.edit(0,0,"f",1)

    def test_invalid_metadata_and_cross_module_routes_refused(self):
        variants=[]
        d=deepcopy(self.doc);d["scenes"][0]["name"]="bad\x1b[2J";variants.append(d)
        d=deepcopy(self.doc);d["scenes"][1]["name"]=d["scenes"][0]["name"];variants.append(d)
        d=deepcopy(self.doc);d["extra"]=0;variants.append(d)
        d=deepcopy(self.doc);d["scenes"][0]["seed"]=True;variants.append(d)
        d=deepcopy(self.doc);d["scenes"][0]["modulation"]["routes"][0]["layer"]=3;variants.append(d)
        for doc in variants:
            with self.assertRaises(ValueError):
                validate_document(doc)
        for text in ('{"version":2,"version":2}',"["*2000,
                     '{"version":NaN}'," "*1_000_001):
            with self.assertRaises(ValueError):
                parse_document(text)

    def test_atomic_explicit_document_roundtrip_preserves_exact_lut(self):
        doc=deepcopy(self.doc)
        doc["palettes"]["exact"]=["%06x"%((i*65497)%0xffffff) for i in range(256)]
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/"custom.json"
            save_document(doc,path)
            self.assertEqual(load_document(path),doc)
            invalid=deepcopy(doc);invalid["version"]=5
            with self.assertRaises(ValueError):
                save_document(invalid,path)
            self.assertEqual(load_document(path),doc)

    def test_key_decoder_discards_split_arrows_and_osc(self):
        decoder=KeyDecoder()
        self.assertEqual(decoder.feed("\x1b"),[])
        self.assertEqual(decoder.feed("[A"),[])
        self.assertEqual(decoder.feed("\x1b[1;5D"),[])
        self.assertEqual(decoder.feed("\x1b]0;injected[]q\x07"),[])
        self.assertEqual(decoder.feed("[] \tuiq"),list("[] \tuiq"))
        self.assertEqual(decoder.feed("\x1b[123\x03"),["\x03"])

    def test_interrupted_crossfade_starts_at_displayed_image(self):
        fade=Crossfade()
        black=np.zeros((3,5,3),dtype=np.uint8)
        white=np.full((3,5,3),255,dtype=np.uint8)
        fade.apply(black,0)
        fade.begin(1)
        middle=fade.apply(white,1.4)
        fade.begin(1.4)
        np.testing.assert_array_equal(fade.apply(black,1.4),middle)
        np.testing.assert_array_equal(fade.apply(black,3),black)

    def test_recorded_and_synthetic_demos_change_reactive_scene(self):
        for mode in ("synthetic","recorded"):
            signals=demo_channels(mode,.5)
            self.assertTrue({"energy","kick","tilt"} <= set(signals))
            self.assertTrue(all(-1<=x<=1 for x in signals.values()))
        session=ReactiveSession(self.doc)
        baseline=replay_frame(session,19,40,20,1,demo="none")
        driven=replay_frame(session,19,40,20,1,demo="synthetic")
        self.assertFalse(np.array_equal(baseline,driven))

    def test_cli_headless_never_opens_a_control_listener(self):
        import contextlib
        import io
        with patch("plasma_reactive.ControlServer") as listener,contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(main(["--headless","--frames","3","--cols","16","--rows","8"]),0)
        listener.assert_not_called()
        report=json.loads(out.getvalue())
        self.assertEqual(report["frames"],3)
        self.assertIn("no terminal presentation",report["scope"])

    def test_original_sources_are_byte_preserved_against_donor(self):
        # Git-independent package checks use the exported custody manifest instead.
        try:
            subprocess.run(["git","rev-parse","--is-inside-work-tree"],cwd=ROOT,check=True,
                           stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        except (OSError,subprocess.CalledProcessError):
            self.skipTest("source archive; Git custody checked before packaging")
        donor="ba43389519a73d69a158d6dcc02eb921485ab232"
        paths=["plasma.py","plasma_config_gen.py","plasma.conf.example","plasma_instrument.py",
               "instrument-v1.json","instrument-web/field.mjs","instrument-web/index.html"]
        paths+=subprocess.check_output(["git","ls-tree","-r","--name-only",donor,"browser-legacy"],
                                      cwd=ROOT,text=True).splitlines()
        for name in paths:
            expected=subprocess.check_output(["git","show",donor+":"+name],cwd=ROOT)
            self.assertEqual((ROOT/name).read_bytes(),expected,name)

    def test_integral_v2_numbers_and_unicode_scalar_admission(self):
        doc=deepcopy(self.doc)
        doc["version"]=2.0
        doc["scenes"][0]["seed"]=501.0
        doc["scenes"][0]["name"]="Moon "+chr(0x1f319)
        ReactiveSession(doc).render(0,16,8,0)
        doc["scenes"][0]["name"]="invalid "+chr(0xd800)
        with self.assertRaises(ValueError):
            validate_document(doc)

    def test_no_telemetry_sampler_without_explicit_selection(self):
        with patch("tools.reactive_signal_demo.SelfCPUReader") as sampler:
            for mode in ("none","synthetic","recorded"):
                SignalInput(mode).read(.5)
            sampler.assert_not_called()
            sampler.return_value.read.return_value={"cpu":.25}
            self.assertEqual(SignalInput("self-cpu").read(.5),{"cpu":.25})
            sampler.assert_called_once_with()

    def test_long_escape_payload_never_becomes_a_keyboard_command(self):
        decoder=KeyDecoder()
        self.assertEqual(decoder.feed("\x1b]0;"+"x"*70+"sq\x07"),[])
        self.assertEqual(decoder.feed("\x1b["+"1"*80),[])
        self.assertEqual(decoder.feed("Aq"),["q"])

    def test_terminal_interruption_and_diagnostics_are_safe(self):
        with patch("plasma_reactive.run_terminal",side_effect=KeyboardInterrupt):
            self.assertEqual(main([]),130)
        with self.assertRaises(ValueError) as error:
            parse_document('{"\\u001b[2J":0,"\\u001b[2J":1}')
        self.assertNotIn("\x1b",str(error.exception))

    def test_cli_bandwidth_never_silently_exceeds_selected_limit(self):
        import contextlib
        import io
        with contextlib.redirect_stderr(io.StringIO()),self.assertRaises(SystemExit) as error:
            main(["--headless","--bandwidth","1","--fps","40"])
        self.assertEqual(error.exception.code,2)
        with contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(main(["--headless","--frames","4","--cols","20","--rows","10",
                                   "--bandwidth","2.5","--fps","40"]),0)
        report=json.loads(output.getvalue())
        self.assertLessEqual(report["bytes_per_frame"],64)
        self.assertLessEqual(report["terminal_stats"]["frame_bytes"],64)


if __name__=="__main__":
    unittest.main()
