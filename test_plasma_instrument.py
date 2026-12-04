import configparser
import copy
import json
import math
import os
from pathlib import Path
import subprocess
import unittest
from unittest.mock import patch
import numpy as np
import plasma
import plasma_config_gen as generator
import plasma_instrument as ins

class InstrumentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.doc=ins.load_document()
        cls.engine=ins.Engine(cls.doc)

    def test_catalogue(self):
        self.assertEqual(len(self.doc["scenes"]),16)
        self.assertEqual(len(self.doc["palettes"]),20)
        signatures=set()
        for scene in range(16):
            a=self.engine.render(scene,80,32,.75)
            b=self.engine.render(scene,80,32,.75)
            c=self.engine.render(scene,80,32,1.75)
            self.assertEqual(a.shape,(32,80,3))
            np.testing.assert_array_equal(a,b)
            self.assertFalse(np.array_equal(a,c))
            signatures.add(a.tobytes())
        self.assertEqual(len(signatures),16)

    def test_legacy_matched_frames(self):
        parser=configparser.ConfigParser()
        parser.read_string(generator.generate_config_text(0))
        for slot in range(10):
            cfg=plasma.load_config(parser,f"preset-{slot}")
            palette=plasma.compile_palette(plasma.resolve_palette(cfg,parser))
            for cols,rows in [(41,19),(120,40),(160,50)]:
                with patch("os.get_terminal_size",return_value=os.terminal_size((cols,rows))):
                    for t in [0,.75,3.25,99.75]:
                        args=(t,palette,cfg["hue_shift"],cfg["fx"],cfg["fy"],cfg["rad"],5.125)
                        self.assertEqual(plasma.render(*args),ins.legacy_render(*args))

    def test_legacy_lut_roundtrip(self):
        parser=configparser.ConfigParser()
        parser.read_string(generator.generate_config_text(0))
        for slot in range(10):
            colors=plasma.load_lut(str(slot),parser)
            table=ins.palette_table(colors)
            out=["".join(f"{int(c):02X}" for c in rgb) for rgb in table]
            self.assertEqual(colors,out)

    def test_document_refusal(self):
        for key,val in [("f",1e6),("sym",1.5),("rate",float("nan")),("palette","absent"),("weight",True),("kind","unbounded")]:
            doc=copy.deepcopy(self.doc)
            doc["scenes"][0]["layers"][0][key]=val
            with self.assertRaises(ValueError):
                ins.validate(doc)
        with self.assertRaises(ValueError):
            self.engine.render(0,401,20,0)
        with self.assertRaises(ValueError):
            self.engine.render(0,40,20,float("inf"))

    def test_morph_and_modulation(self):
        a=self.engine.render(0,41,19,1.25)
        b=self.engine.render(1,41,19,1.25)
        np.testing.assert_array_equal(a,self.engine.morph(0,1,0,41,19,1.25))
        np.testing.assert_array_equal(b,self.engine.morph(0,1,1,41,19,1.25))
        self.assertFalse(np.array_equal(a,self.engine.render(0,41,19,1.25,0)))

    def test_serialized_runs(self):
        rgb=np.array([[[1,2,3],[1,2,3],[4,5,6]]],dtype=np.uint8)
        self.assertEqual(ins.serialize(rgb),b"\x1b[?2026h\x1b[H\x1b[48;2;1;2;3m  \x1b[48;2;4;5;6m \x1b[0m\x1b[?2026l")

    def test_browser_contract(self):
        sample=json.loads(subprocess.check_output(["node","instrument-web/test.mjs"],cwd=ins.ROOT))
        worst=0
        for s in sample:
            native=self.engine.render(s["scene"],s["cols"],s["rows"],s["time"])
            expected=np.asarray(s["rgb"],dtype=np.int16).reshape(native.shape)
            delta=np.abs(native.astype(np.int16)-expected)
            worst=max(worst,int(delta.max()))
            self.assertLessEqual(int(delta.max()),1)
        print(f"Cross-runtime samples: {len(sample)}; max channel delta: {worst}")

if __name__=="__main__":
    unittest.main()
