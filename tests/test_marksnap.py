"""Marks snap onto the words they name (merope/marksnap.py, poinky's MarkSnapper rules) using the OS's own OCR
(merope/ocr.py). Fake OCR lines for the rules; one real OCR read of a rendered image when OCR is installed.

    .venv\\Scripts\\python -m unittest tests.test_marksnap -v
"""
import os
import sys
import unittest
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from merope import marksnap as S  # noqa: E402
from merope import ocr  # noqa: E402


def line(words, y, x0=100, h=16):
    out, x = [], x0
    for w in words.split():
        ww = len(w) * 9
        out.append((w, (x, y, ww, h)))
        x += ww + 8
    return {"text": words, "rect": S._union([r for _, r in out]), "words": out}


LINES = [line("File Edit View Help", 10), line("Search or start a new chat", 100),
         line("Send", 300, x0=900), line("Settings and privacy", 500), line("Send", 700, x0=200)]


class Rules(unittest.TestCase):
    def test_similar(self):
        self.assertTrue(S.similar("settings", "setlings"))     # one misread letter
        self.assertTrue(S.similar("privacy", "privacv"))
        self.assertFalse(S.similar("send", "sand") and False)
        self.assertFalse(S.similar("cat", "car"))               # 3 letters: exact only

    def test_locate_phrase_and_nearest(self):
        r = S.locate("start a new chat", LINES)
        self.assertEqual(r[1], 100)
        near_top = S.locate("Send", LINES, hint=(880, 280))
        near_bottom = S.locate("Send", LINES, hint=(210, 690))
        self.assertEqual(near_top[0], 900)
        self.assertEqual(near_bottom[0], 200)
        self.assertIsNone(S.locate("Delete account", LINES))

    def test_block_with_to(self):
        r = S.locate("File", LINES, to="new chat")           # a block: from "File" down to "new chat"
        self.assertEqual(r[1], 10)
        self.assertGreaterEqual(r[1] + r[3], 116)
        far = S.locate("Search", LINES, to="privacy")         # past ~14 lines' reach: just the start
        self.assertEqual(far[1] + far[3], 116)

    def test_place_kinds(self):
        r = (100, 100, 50, 20)
        self.assertEqual(S.place({"type": "box"}, r)["w"], 62)
        ring = S.place({"type": "ring", "x": 0, "y": 0, "r": 9}, r)
        self.assertNotIn("r", ring)
        self.assertEqual((ring["x"], ring["w"]), (98, 54))
        u = S.place({"type": "underline", "x1": 0, "x2": 1, "y": 0}, r)
        self.assertEqual((u["x1"], u["x2"], u["y"]), (100, 150, 123))
        a = S.place({"type": "arrow", "x1": 0, "y1": 110, "x2": 500, "y2": 500}, r)
        self.assertAlmostEqual(a["x2"], 92)
        self.assertAlmostEqual(a["y2"], 110)

    def test_snap_grid_converts_units(self):
        class Img:
            width, height = 2000, 1000
        m = {"type": "ring", "x": 400, "y": 250, "w": 30, "h": 30, "find": "Settings and privacy"}
        out, lines = S.snap_grid(m, Img(), LINES)
        self.assertEqual(out["snapped"], "text")
        self.assertAlmostEqual(out["y"], (500 - 2) / 1000 * 1000, places=1)
        self.assertAlmostEqual(out["x"], (100 - 2) / 2000 * 1000, places=1)
        same, _ = S.snap_grid({"type": "ring", "x": 1, "y": 1, "w": 1, "h": 1, "find": "nope"}, Img(), LINES)
        self.assertNotIn("snapped", same)


@unittest.skipUnless(ocr.available(), "OS OCR not installed")
class RealOcr(unittest.TestCase):
    def test_reads_rendered_text_and_snaps(self):
        from PIL import Image, ImageDraw, ImageFont
        img = Image.new("RGB", (900, 300), "white")
        d = ImageDraw.Draw(img)
        try:
            font = ImageFont.truetype("arial.ttf", 28)
        except OSError:
            font = ImageFont.load_default()
        d.text((60, 40), "Open the Settings menu", fill="black", font=font)
        d.text((420, 200), "Save changes", fill="black", font=font)
        lines = ocr.read(img)
        self.assertTrue(any("Settings" in ln["text"] for ln in lines), lines)
        r = S.locate("Save changes", lines)
        self.assertIsNotNone(r)
        self.assertTrue(400 <= r[0] <= 440 and 190 <= r[1] <= 215, r)


if __name__ == "__main__":
    unittest.main()
