"""CC0 3D models on demand (merope/assets3d.py) and their use in figures (fx3d.expand_models)."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from merope import assets3d as A  # noqa: E402
from merope import fx3d  # noqa: E402


class Index(unittest.TestCase):
    def test_all_cc0_and_pinned(self):
        import json
        data = json.loads(A.INDEX.read_text(encoding="utf-8"))
        self.assertIn("CC0", data["license"])
        self.assertGreater(len(data["models"]), 1000)
        self.assertTrue(all(data["commit"] in m["url"] for m in data["models"]))
        self.assertTrue(all(m["source"] in ("Kenney", "Quaternius") for m in data["models"]))

    def test_find(self):
        self.assertEqual(A.find("police car")["name"], "k-car-police")
        self.assertIn("taxi", A.find("taxi")["name"])
        self.assertIn("fridge", A.find("refrigerator")["name"])
        self.assertIsNone(A.find("dog"))            # no animals: drawn from shapes, not a corn dog
        self.assertIsNone(A.find("qwertyuiop"))


class Fetch(unittest.TestCase):
    def test_ensure_checks_and_caches(self):
        old = A.CACHE
        with tempfile.TemporaryDirectory() as d:
            A.CACHE = Path(d)
            try:
                m = {"name": "x", "url": "https://example.invalid/x.glb"}
                self.assertIsNone(A.ensure(m, fetch=lambda u: b"<html>not a model"))
                calls = []
                p = A.ensure(m, fetch=lambda u: calls.append(u) or b"glTF" + b"\0" * 20)
                self.assertTrue(p.exists())
                A.ensure(m, fetch=lambda u: calls.append(u) or b"glTF")
                self.assertEqual(len(calls), 1)      # second time: from the cache
            finally:
                A.CACHE = old


class Figures(unittest.TestCase):
    def test_unknown_model_is_a_labelled_box(self):
        out = fx3d.expand_models([{"model": "qwertyuiop", "pos": [1, 0, 0]}])
        self.assertEqual(out[0]["shape"], "box")
        self.assertEqual(out[0]["label"], "qwertyuiop")

    def test_cached_model_becomes_colour_groups(self):
        m = A.find("police car")
        if not A.path_for(m).exists():
            self.skipTest("model not downloaded on this machine")
        out = fx3d.expand_models([{"model": "police car", "size": 2, "label": "cop", "model_path": str(A.path_for(m))}])
        self.assertEqual(out[0]["shape"], "group")
        self.assertEqual(out[0]["label"], "cop")
        raws = [d for d in out if d.get("shape") == "raw"]
        self.assertGreater(len(raws), 2)
        self.assertTrue(all(d["parent"] == out[0]["name"] for d in raws))
        fig = fx3d.Figure({"parts": [{"model": "police car", "model_path": str(A.path_for(m))}]})
        self.assertGreater(fig.tris, 500)
        ext = max(float(p.size.max()) for p in fig.parts if p.shape == "raw")
        self.assertLessEqual(ext, 2.05)


if __name__ == "__main__":
    unittest.main()
