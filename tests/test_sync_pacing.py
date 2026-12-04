"""Voice and pen in step: pieces stretch to their share of the spoken line; a second topic's card never lands on
the first (2026-11-29: the G6PD flow finished in ~2 s while Merope kept talking, then the aminoglycoside card
covered it)."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import numpy as np

from merope import calm
from merope.fx_board import pace


class _Op:
    def __init__(self, t0, dur):
        self.t0, self.dur = t0, dur


class _BM:
    def __init__(self, start, dur, ops):
        self.start, self.dur, self.ops = start, dur, ops


class Pace(unittest.TestCase):
    def piece(self):
        ops = [_Op(0.0, 0.5), _Op(0.4, 0.5)]
        return [_BM(10.0, 0.9, ops), _BM(10.9, 0.6, [_Op(0.0, 0.6)])]   # natural length 1.5 s from start 10

    def test_stretches_to_the_line(self):
        bms = self.piece()
        pace(bms, 10.0, 4.5)
        self.assertAlmostEqual(max(b.start + b.dur for b in bms) - 10.0, 4.5, places=5)
        self.assertAlmostEqual(bms[1].start, 10.0 + 0.9 * 3, places=5)
        self.assertAlmostEqual(bms[0].ops[1].t0, 1.2, places=5)

    def test_speeds_up_floors_and_caps(self):
        # v1.5.3 (0a1ca75) made pace() speed up as well as slow down, down to PACE_MIN of the natural speed
        bms = self.piece()
        pace(bms, 10.0, 1.0)              # shorter than natural: squeezed to fit the line
        self.assertAlmostEqual(bms[1].start + bms[1].dur, 11.0)
        bms = self.piece()
        pace(bms, 10.0, 1.0, faster=False)   # svg pieces fit themselves: never sped up here
        self.assertAlmostEqual(bms[1].start + bms[1].dur, 11.5)
        bms = self.piece()
        pace(bms, 10.0, 0.1)              # floored at 0.4x the natural length
        self.assertAlmostEqual(max(b.start + b.dur for b in bms) - 10.0, 0.6, places=5)
        bms = self.piece()
        pace(bms, 10.0, 60.0)             # capped at 4x
        self.assertAlmostEqual(max(b.start + b.dur for b in bms) - 10.0, 6.0, places=5)

    def test_no_pace_is_a_no_op(self):
        bms = self.piece()
        for v in (None, 0, "x"):
            pace(bms, 10.0, v)
        self.assertAlmostEqual(bms[1].start + bms[1].dur, 11.5)


class CardsDontStack(unittest.TestCase):
    def test_second_card_avoids_the_first(self):
        gray = np.full((720, 1280), 128, dtype=np.uint8)        # a flat (calm) 1280x720 screenshot
        x1, y1, _ = calm.calm_spot(gray, 0.44, 0.64)
        first = (x1, y1, 440, 640)
        x2, y2, _ = calm.calm_spot(gray, 0.44, 0.64, avoid=[first])
        overlap_w = min(x1 + 440, x2 + 440) - max(x1, x2)
        overlap_h = min(y1 + 640, y2 + 640) - max(y1, y2)
        self.assertFalse(overlap_w > 20 and overlap_h > 20, f"cards overlap: {first} vs {(x2, y2)}")

    def test_place_card_passes_avoid(self):
        class Shot:
            images = []
        m = calm.place_card({"type": "card", "id": "c2"}, Shot(), avoid=[(540, 80, 440, 640)])
        self.assertLess(m["x"] + m["w"], 540 + 1)


if __name__ == "__main__":
    unittest.main()
