"""Explaining pieces (merope/fx_board.py), calm card placement (merope/calm.py), card-relative coordinates
(protocol.to_norm), and the drive input blocker's decisions (merope/inputblock.py)."""
import os
import random
import sys
import unittest
from pathlib import Path

import numpy as np

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PySide6.QtGui import QColor, QGuiApplication  # noqa: E402

from merope import calm  # noqa: E402
from merope import fx_board as B  # noqa: E402
from merope.protocol import LineParser, to_norm  # noqa: E402

app = QGuiApplication.instance() or QGuiApplication([])


class FakeFx:
    color = QColor("#9DB8FF")


class FakeCanvas:
    def __init__(self, w=2560, h=1440):
        self._w, self._h, self.fx = w, h, FakeFx()

    def width(self):
        return self._w

    def height(self):
        return self._h


def build(c, m):
    return B.build(c, m, 0.0, random.Random(1))


class Pieces(unittest.TestCase):
    def setUp(self):
        self.c = FakeCanvas()

    def test_card_registers_writing_area_and_children_map_into_it(self):
        (card,) = build(self.c, {"type": "card", "id": "c1", "x": 500, "y": 100, "w": 400, "h": 600, "heading": "Hi"})
        area = self.c._board["cards"]["c1"]
        self.assertTrue(card.rect.contains(area))
        (w,) = build(self.c, {"type": "write", "in": "c1", "x": 0, "y": 0, "text": "top left"})
        self.assertAlmostEqual(w.ops[0].d["x"], area.left(), delta=1)

    def test_graph_then_plot_reuses_its_scale(self):
        build(self.c, {"type": "card", "id": "c1", "x": 500, "y": 100, "w": 400, "h": 600})
        out = build(self.c, {"type": "graph", "in": "c1", "id": "g1", "xr": [0, 10], "yr": [0, 100],
                             "series": [{"points": [[0, 0], [10, 100]]}]})
        self.assertEqual(len(out), 2)          # axes, then the series right after
        g = self.c._board["graphs"]["g1"]
        self.assertAlmostEqual(g.Y(0), g.box.bottom())
        self.assertAlmostEqual(g.X(10), g.box.right())
        (more,) = build(self.c, {"type": "plot", "graph": "g1", "hlines": [[50, "half"]], "dots": [[5, 50, "mid"]]})
        self.assertTrue(any(op.kind == "text" and op.d["words"] == "mid" for op in more.ops))

    def test_bars_with_categories(self):
        (axes, bars) = build(self.c, {"type": "graph", "x": 100, "y": 100, "w": 400, "h": 400,
                                      "labels": ["A", "B", "C"], "bars": [1, 3, 2]})
        self.assertEqual(sum(op.kind == "fill" for op in bars.ops), 3)

    def test_pills_never_overlap(self):
        tgt = [100, 100, 40, 30]
        rects = []
        for i in range(4):
            (p,) = build(self.c, {"type": "label", "for": tgt, "text": f"name {i}"})
            rects.append(p.rect)
        for i in range(4):
            for j in range(i + 1, 4):
                self.assertFalse(rects[i].intersects(rects[j]), (i, j))

    def test_ring_label_comes_as_a_pill(self):
        lab = B.label_for(B.Ctx(self.c, {}, random.Random(0)), B.QRectF(500, 500, 60, 60), "Save", 0.0)
        self.assertEqual(lab.ops[0].kind, "pill")

    def test_timeline_spreads_close_dates(self):
        (t,) = build(self.c, {"type": "timeline", "x": 0, "y": 500, "w": 1000,
                              "events": [[2000, "a"], [2000.1, "b"], [2050, "c"]]})
        dots = [op.d["path"].boundingRect().center().x() for op in t.ops if op.kind == "fill"]
        self.assertGreater(dots[1] - dots[0], 40)

    def test_flow_layers_down(self):
        (f,) = build(self.c, {"type": "flow", "x": 0, "y": 0, "w": 1000, "h": 1000,
                              "nodes": [{"id": "a"}, {"id": "b"}, {"id": "c"}], "edges": [["a", "b"], ["b", "c"]]})
        tops = [op.d["path"].boundingRect().top() for op in f.ops if op.kind == "fill"]
        self.assertLess(tops[0], tops[1])
        self.assertLess(tops[1], tops[2])

    def test_free_words_step_off_a_graph(self):
        build(self.c, {"type": "graph", "x": 100, "y": 100, "w": 400, "h": 400})
        (w,) = build(self.c, {"type": "write", "x": 200, "y": 300, "text": "note"})
        g = self.c._board["solid"][0]
        self.assertGreater(w.ops[0].d["y"], g.bottom())

    def test_every_type_builds(self):
        for t in B.TYPES:
            m = {"type": t, "x": 100, "y": 100, "w": 300, "h": 300, "text": "x", "label": "x", "items": [["red", "a"]],
                 "nodes": [{"id": "a"}], "events": [[1, "a"]], "from": [1, 1], "to": [50, 50], "for": [1, 1, 5, 5]}
            if t == "steps":
                m["items"] = ["one", "two"]
            build(self.c, m)   # must not raise

    def test_pen_reveal_is_ordered(self):
        (card,) = build(self.c, {"type": "card", "id": "c1", "heading": "Hi"})
        starts = [op.t0 for op in card.ops]
        self.assertEqual(starts, sorted(starts))
        self.assertGreater(card.dur, 0.3)


class Calm(unittest.TestCase):
    def test_finds_the_empty_side(self):
        g = np.zeros((720, 1280), np.uint8)
        rng = np.random.default_rng(0)
        g[:, :700] = rng.integers(0, 255, (720, 700))     # busy left part (text, controls)
        x, y, share = calm.calm_spot(g, 0.4, 0.6)
        self.assertGreater(x, 540)
        self.assertLess(share, 0.05)

    def test_place_card_keeps_given_position(self):
        m = {"type": "card", "x": 10, "y": 20}
        self.assertIs(calm.place_card(m, None), m)


class Coords(unittest.TestCase):
    def test_card_children_are_not_converted(self):
        m = {"type": "write", "in": "c1", "x": 500, "y": 500}
        self.assertEqual(to_norm(m, 1280, 720), m)

    def test_connect_and_label_boxes_convert(self):
        m = to_norm({"type": "connect", "from": [640, 360], "to": [1280, 720]}, 1280, 720)
        self.assertEqual(m["from"], [500.0, 500.0])
        self.assertEqual(m["to"], [1000.0, 1000.0])
        m = to_norm({"type": "label", "for": [640, 360, 128, 72]}, 1280, 720)
        self.assertEqual(m["for"], [500.0, 500.0, 100.0, 100.0])

    def test_auto_card_keeps_only_its_size(self):
        m = to_norm({"type": "card", "w": 640, "h": 360}, 1280, 720)
        self.assertEqual((m.get("x"), m["w"], m["h"]), (None, 500.0, 500.0))

    def test_long_graph_mark_parses(self):
        p = LineParser()
        ev = p.feed('SAY: Here is how it cools.\nMARK: {"type":"graph","in":"c1","series":[{"points":[[0,90],[10,61]]}]}\n')
        self.assertIn(("mark", {"type": "graph", "in": "c1", "series": [{"points": [[0, 90], [10, 61]]}]}), ev)


class Blocker(unittest.TestCase):
    def test_decisions(self):
        from merope.inputblock import VK_ESCAPE, InputBlocker
        from merope.winput import MEROPE_SIGNATURE
        b = InputBlocker()
        self.assertEqual(b.decide_key(0x41, 0, True), "block")
        self.assertEqual(b.decide_key(VK_ESCAPE, 0, True), "escape")
        self.assertEqual(b.decide_key(VK_ESCAPE, 0, False), "pass")        # key-up never sticks
        self.assertEqual(b.decide_key(0x41, MEROPE_SIGNATURE, True), "pass")   # Merope's own typing
        self.assertEqual(b.decide_mouse(0), "block")
        self.assertEqual(b.decide_mouse(MEROPE_SIGNATURE), "pass")
        b.pause(True)
        self.assertEqual(b.decide_mouse(0), "pass")                        # a consent card needs clicks


if __name__ == "__main__":
    unittest.main()
