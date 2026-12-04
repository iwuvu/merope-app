"""Box conventions match HeyClicky: ring/box/highlight/frame are TOP-LEFT + w,h (2026-11-29: Merope's prompt said
"point at the exact centre" and never said top-left, so boxes landed half their width to the right)."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from merope import protocol  # noqa: E402
from merope.main import SNAP_TYPES, box_mark  # noqa: E402


class BoxMarks(unittest.TestCase):
    def test_prompt_states_top_left(self):
        p = protocol.SYSTEM_PX
        self.assertIn("TOP-LEFT", p)
        self.assertNotIn("Point at the exact centre of the thing", p)
        self.assertIn('{"type":"ring","x":,"y":,"w":,"h":}', p)

    def test_ring_box_stays_a_box(self):
        # v1.5.11: a ring keeps the thing's box; the overlay draws a round oval sized to it (not a big circle)
        for b in ({"type": "ring", "x": 100, "y": 200, "w": 50, "h": 89},
                  {"type": "ring", "x": 320, "y": 400, "w": 400, "h": 45, "label": "Early drawing fixed"}):
            m = box_mark(b, 16 / 9)
            self.assertEqual(m["type"], "ring")
            self.assertEqual({k: m[k] for k in "xywh"}, {k: b[k] for k in "xywh"})
            self.assertNotIn("r", m)

    def test_oval_hugs_the_thing(self):
        import random
        from merope import fx
        rng = random.Random(1)
        word = fx.oval_pts((100, 100, 40, 16), rng)      # a short word: a small oval
        line = fx.oval_pts((100, 100, 400, 16), rng)     # a long line: a long, flat oval
        def size(p):
            xs, ys = [a for a, _ in p], [b for _, b in p]
            return max(xs) - min(xs), max(ys) - min(ys)
        ww, wh = size(word)
        lw, lh = size(line)
        self.assertLess(ww, 90)
        self.assertGreater(lw, 400)          # goes round the ends
        self.assertLess(lh, 70)              # but stays thin, not a 400 px circle
        self.assertAlmostEqual(word[0][0], word[-1][0], delta=40)   # closes on itself (a bit past its start)
        for x, y in ((100, 100), (140, 116)):   # the thing's corners are inside the word oval
            cx, cy, rx, ry = 120, 108, ww / 2, wh / 2
            self.assertLessEqual(((x - cx) / rx) ** 2 + ((y - cy) / ry) ** 2, 1.05)

    def test_prompt_asks_for_find(self):
        self.assertIn('"find":"<its exact visible text or control name>"', protocol.SYSTEM_PX)

    def test_legacy_ring_and_box_untouched(self):
        self.assertEqual(box_mark({"type": "ring", "x": 1, "y": 2, "r": 3}, 1.7)["r"], 3)
        b = {"type": "box", "x": 531.2, "y": 402.8, "w": 421.9, "h": 47.2}
        self.assertEqual({k: box_mark(b, 1.7)[k] for k in "xywh"}, {k: b[k] for k in "xywh"})

    def test_text_is_a_label(self):
        m = box_mark({"type": "box", "x": 1, "y": 2, "w": 3, "h": 4, "text": "Early drawing fixed"}, 1.7)
        self.assertEqual(m["label"], "Early drawing fixed")

    def test_only_targets_snap(self):
        for t in ("ring", "box", "highlight", "point"):
            self.assertNotIn(t, SNAP_TYPES)


if __name__ == "__main__":
    unittest.main()
