"""Clean annotation style (overlay.ink_style, default "clean", after poinky's on-screen pen): one crisp line with a
faint shadow, a smooth tilted pen loop, a plain box, one smooth arrow bend, a soft yellow rounded marker, one ink
colour. "starlight" keeps the old glowing look.

    .venv\Scripts\python -m unittest tests.test_clean_ink -v
"""
import math
import os
import random
import sys
import unittest
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PySide6.QtCore import QRectF  # noqa: E402
from PySide6.QtGui import QColor, QImage, QPainter  # noqa: E402

from merope.ui import make_qt_app  # noqa: E402

make_qt_app()
from merope import fx  # noqa: E402


class Clean(unittest.TestCase):
    def tearDown(self):
        fx.STYLE["ink"] = "clean"

    def test_default_is_clean(self):
        self.assertTrue(fx.clean())

    def test_ring_is_a_smooth_loop_that_closes(self):
        pts = fx.ring_pts(100, 100, 40, random.Random(1))
        d = [math.hypot(x - 100, y - 100) for x, y in pts]
        self.assertTrue(36 <= min(d) and max(d) <= 48)                       # an oval about the target
        self.assertLess(math.dist(pts[0], pts[-1]), 25)                       # ends near where it began
        steps = [math.dist(a, b) for a, b in zip(pts, pts[1:])]
        self.assertLess(max(steps) / (sum(steps) / len(steps)), 1.6)          # no jitter

    def test_arrow_has_no_tremor(self):
        pts = fx.line_pts((0, 0), (200, 0), random.Random(2), bulge=0.07)
        ys = [y for _, y in pts]
        diffs = [b - a for a, b in zip(ys, ys[1:])]
        flips = sum(1 for a, b in zip(diffs, diffs[1:]) if a * b < 0)
        self.assertLessEqual(flips, 1)                                         # one bend

    def test_starlight_still_available(self):
        fx.STYLE["ink"] = "starlight"
        self.assertFalse(fx.clean())

    def test_marks_paint(self):
        img = QImage(300, 200, QImage.Format_ARGB32_Premultiplied)
        img.fill(QColor("white"))
        p = QPainter(img)
        for m in (fx.Wash(QRectF(10, 10, 100, 20), 0, None, 3), fx.Marquee(QRectF(10, 60, 100, 30), 0, QColor("blue")),
                  fx.Stroke(fx.ring_pts(200, 100, 30, random.Random(4)), 0, QColor("blue"), 4.0, 1.0)):
            m.paint(p, 50.0, 1.0)
        p.end()
        self.assertNotEqual(img.pixelColor(60, 10).name(), "#ffffff")         # the marker's fill


if __name__ == "__main__":
    unittest.main()
