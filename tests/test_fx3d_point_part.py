"""3D figures can point at a part while it is named: "highlight" lights a part (the rest fade back) and the camera
can target a part by name (merope/fx3d.py Figure._find/_part_centre/_focus/lit).

    .venv\Scripts\python -m unittest tests.test_fx3d_point_part -v
"""
import os
import sys
import unittest
from pathlib import Path

import numpy as np

os.environ["QT_QPA_PLATFORM"] = "offscreen"
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from merope import fx3d  # noqa: E402

SPEC = {"id": "h", "parts": [
    {"shape": "sphere", "name": "heart", "pos": [0, 0, 0], "size": 1, "color": "#cc3344"},
    {"shape": "box", "label": "Left ventricle", "pos": [2, 0, 0], "size": 0.5, "parent": "heart", "color": "#3344cc"},
    {"shape": "cyl", "name": "aorta", "pos": [-2, 1, 0], "size": 0.4, "color": "#33cc44"}]}


class PointAtPart(unittest.TestCase):
    def setUp(self):
        self.f = fx3d.Figure(SPEC)

    def test_find_by_name_label_and_children(self):
        self.assertEqual(self.f._find("aorta"), {2})
        self.assertEqual(self.f._find("left ventricle"), {1})
        self.assertEqual(self.f._find("ventricle left"), {1})
        self.assertEqual(self.f._find("heart"), {0, 1})      # a part brings what hangs under it
        self.assertEqual(self.f._find("liver"), set())

    def test_highlight_lights_one_and_fades_the_rest(self):
        f = self.f
        f.extend({"id": "h", "highlight": "aorta"}, 5.0)
        t = 5.0 + fx3d.FOCUS["secs"] + 0.1
        lit_rgb, lit_em = f.lit(f.parts[2], t, f.parts[2].color, 0.0)
        dim_rgb, _ = f.lit(f.parts[0], t, f.parts[0].color, 0.0)
        self.assertGreater(lit_em, 0.3)
        self.assertGreater(lit_rgb.sum(), np.asarray(f.parts[2].color).sum())
        base = np.asarray(f.parts[0].color, float)
        self.assertLess(np.ptp(dim_rgb), np.ptp(base))           # faded toward grey
        f.extend({"id": "h", "highlight": None}, 10.0)
        rgb, em = f.lit(f.parts[0], 11.0, f.parts[0].color, 0.0)
        self.assertTrue(np.allclose(rgb, base))

    def test_highlight_eases_in(self):
        f = self.f
        f.extend({"id": "h", "highlight": "aorta"}, 5.0)
        _, em0 = f.lit(f.parts[2], 5.0, f.parts[2].color, 0.0)
        _, em1 = f.lit(f.parts[2], 5.6, f.parts[2].color, 0.0)
        self.assertLess(em0, em1)

    def test_camera_targets_a_part_by_name(self):
        f = self.f
        f.extend({"id": "h", "camera": {"target": "aorta", "zoom": 1.6}}, 2.0)
        self.assertTrue(np.allclose(f.target, f._part_centre("aorta")))
        self.assertLess(f.target[0], -1.0)
        self.assertAlmostEqual(f.cam["zoom"], 1.6)

    def test_frame_renders_with_highlight(self):
        f = self.f
        f.extend({"id": "h", "highlight": ["aorta"]}, 1.0)
        fr = f.frame(2.0, 400, 300)
        self.assertIsNotNone(fr)

    def test_prompt_mentions_it(self):
        from merope.protocol import SYSTEM
        self.assertIn('"highlight":"<part name>"', SYSTEM)


if __name__ == "__main__":
    unittest.main()
