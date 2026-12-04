"""Drawing retention (merope/retention.py + fx.fade_beat / fx.clear_keep_badges): a walkthrough's clear keeps the
numbered badges, at most 3 beats stay live, and marks covering more than 35% of the monitor fade the oldest beat.

    .venv\\Scripts\\python -m unittest tests.test_mark_retention -v
"""
import os
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

os.environ["QT_QPA_PLATFORM"] = "offscreen"
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from merope.retention import Retention  # noqa: E402
from merope import protocol  # noqa: E402


class FakeFx:
    def __init__(self):
        self.ops = []

    def draw(self, m):
        self.ops.append(("draw", m))

    def clear(self):
        self.ops.append(("clear",))

    def send(self, **cmd):
        self.ops.append(("send", cmd))

    def sent(self, op):
        return [c for k, *c in self.ops if k == "send" for c in c if c.get("op") == op]


def ring(beat, x=100, y=100, w=40, h=30, **kw):
    return dict({"type": "ring", "x": x, "y": y, "w": w, "h": h, "beat": beat}, **kw)


class Retain(unittest.TestCase):
    def test_walkthrough_clear_keeps_badges(self):
        fx = FakeFx()
        r = Retention(fx)
        r.draw({"type": "num", "x": 100, "y": 100, "n": 1, "beat": "1.0"})
        r.draw(ring("1.0"))
        r.draw({"type": "clear", "keep": "badges", "beat": "1.1"})
        self.assertEqual(fx.sent("clear_keep"), [{"op": "clear_keep"}])
        self.assertNotIn(("clear",), fx.ops)          # not a full clear
        self.assertTrue(r.walkthrough)
        self.assertEqual(r.beats, [])
        r.draw({"type": "clear", "beat": "1.2"})       # a plain clear clears everything
        self.assertIn(("clear",), fx.ops)

    def test_three_beat_cap_fades_the_oldest(self):
        fx = FakeFx()
        r = Retention(fx)
        for b in ("1.0", "1.1", "1.2"):
            r.draw(ring(b))
        self.assertEqual(fx.sent("fade_beat"), [])
        r.draw(ring("1.3"))
        self.assertEqual(fx.sent("fade_beat"), [{"op": "fade_beat", "beat": "1.0"}])
        self.assertEqual(r.beats, ["1.1", "1.2", "1.3"])
        r.draw(ring("1.3", x=300))                     # more marks on a live beat: nothing new fades
        self.assertEqual(len(fx.sent("fade_beat")), 1)

    def test_keep_badges_and_board_pieces_never_count(self):
        fx = FakeFx()
        r = Retention(fx)
        r.draw({"type": "card", "id": "c1", "beat": "1.0"})
        r.draw(ring("1.0", keep=True))
        r.draw({"type": "num", "x": 1, "y": 1, "n": 1, "beat": "1.0"})
        for b in ("1.1", "1.2", "1.3"):
            r.draw(ring(b))
        self.assertEqual(fx.sent("fade_beat"), [])

    def test_crowding_cap_fades_the_oldest_beat(self):
        fx = FakeFx()
        r = Retention(fx)
        r.draw(ring("1.0", x=0, y=0, w=500, h=500))    # 25% of the screen
        self.assertEqual(fx.sent("fade_beat"), [])
        r.draw(ring("1.1", x=500, y=500, w=400, h=400))   # +16% = 41% > 35%
        self.assertEqual(fx.sent("fade_beat"), [{"op": "fade_beat", "beat": "1.0"}])
        self.assertLessEqual(r.cover(), 0.35)
        r2 = Retention(FakeFx())
        r2.draw(ring("2.0", x=0, y=0, w=800, h=800))   # one big beat alone is never faded
        self.assertEqual(r2.fx.sent("fade_beat"), [])

    def test_prompt_rules(self):
        for s in (protocol.SYSTEM_NORM, protocol.SYSTEM_PX):
            self.assertIn('{"type":"clear","keep":"badges"}', s)
            self.assertIn("at most 3 beats stay live", s)
            self.assertIn('"keep":true', s)


class Overlay(unittest.TestCase):
    """The fx side: pieces carry their beat; the two ops erase the right ones with the usual fade."""

    def canvas(self, pieces):
        erased = []
        c = SimpleNamespace(marks=pieces, _erase=lambda ms, now, why: erased.extend(ms) or len(ms))
        return c, erased

    def test_tag_fade_and_clear_keep(self):
        from merope import fx
        a, b, badge, kept = (SimpleNamespace(kind=k) for k in ("ring", "ring", "num", "box"))
        fx.retain_tag([a], {"beat": "1.0"})
        fx.retain_tag([b], {"beat": "1.1"})
        fx.retain_tag([badge], {"beat": "1.0"})
        fx.retain_tag([kept], {"beat": "1.0", "keep": True})
        c, erased = self.canvas([a, b, badge, kept])
        self.assertEqual(fx.fade_beat(c, "1.0"), 1)
        self.assertEqual(erased, [a])
        c, erased = self.canvas([a, b, badge, kept])
        fx.clear_keep_badges(c)
        self.assertEqual(erased, [a, b])


if __name__ == "__main__":
    unittest.main()
