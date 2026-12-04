"""The "sketch" card piece and its doodle library (merope/doodles.py, fx_board.p_sketch): every doodle draws inside
its box, names and aliases resolve, unknown names fall back to a labelled box, freehand paths work, the pen is
paced to the voice, and a row of sketches on a card never overlaps."""
import os
import random
import sys
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PySide6.QtCore import QRectF  # noqa: E402
from PySide6.QtGui import QColor, QGuiApplication  # noqa: E402

from merope import doodles as DD  # noqa: E402
from merope import fx_board as B  # noqa: E402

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


def build(c, m, start=0.0):
    return B.build(c, m, start, random.Random(1))


def ops_rect(ops, kinds=("stroke", "fill")):
    r = None
    for op in ops:
        if op.kind not in kinds:
            continue
        b = B._ops_box([op])
        r = b if r is None else r.united(b)
    return r


class Library(unittest.TestCase):
    def test_enough_doodles(self):
        self.assertGreaterEqual(len(DD.names()), 50)

    def test_every_doodle_draws_inside_its_box(self):
        for size in ((150, 150), (120, 220), (300, 140)):
            rect = (40.0, 60.0) + size
            for n in DD.names():
                parts = DD.render(n, rect)
                self.assertTrue(parts, n)
                lines = [p for p in parts if p["kind"] == "line"]
                self.assertTrue(lines, n)
                for p in parts:
                    pts = p["pts"] if p["kind"] == "line" else [p.get("c") or p.get("at")]
                    for x, y in pts:
                        self.assertTrue(rect[0] - 2 <= x <= rect[0] + rect[2] + 2 and
                                        rect[1] - 2 <= y <= rect[1] + rect[3] + 2, (n, size, x, y))

    def test_deterministic(self):
        a = DD.render("kidney", (0, 0, 150, 150))
        b = DD.render("kidney", (0, 0, 150, 150))
        self.assertEqual(a[0]["pts"], b[0]["pts"])

    def test_aliases_resolve(self):
        cases = {"kidneys": "kidney", "renal": "kidney", "Nephrotoxic": "kidney", "nephrotoxicity": "kidney",
                 "ototoxic": "ear", "Ototoxicity": "ear", "teratogenic": "fetus", "neuromuscular blockade": "nmj",
                 "Neuromuscular-blockade": "nmj", "hepatotoxic": "liver", "cardiotoxic": "heart",
                 "hemolysis": "bite cell", "red blood cell": "rbc", "bacteria": "bacterium", "30S": "ribosome",
                 "peripheral neuropathy": "neuron", "QT prolongation": "ecg", "severe nephrotoxicity": "kidney",
                 "heart failure": "heart", "photosensitivity": "sun", "pills": "pill"}
        for name, want in cases.items():
            self.assertEqual(DD.resolve(name), want, name)

    def test_unknown_names(self):
        for name in ("spleen", "", None, "xyzzy", "12345"):
            self.assertIsNone(DD.resolve(name), name)
            self.assertIsNone(DD.render(name, (0, 0, 100, 100)))


class Piece(unittest.TestCase):
    def setUp(self):
        self.c = FakeCanvas()
        build(self.c, {"type": "card", "id": "c1", "x": 100, "y": 100, "w": 400, "h": 500, "heading": "Toxicity"})
        self.area = self.c._board["cards"]["c1"]

    def test_registered(self):
        self.assertIn("sketch", B.TYPES)
        self.assertIn("sketch", B._PIECES)
        from merope import fx
        self.assertIn("sketch", fx.PINNED_TYPES)
        from merope.wordsync import PACE_TYPES
        self.assertIn("sketch", PACE_TYPES)

    def test_sketch_on_a_card_stays_in_its_box(self):
        (mk,) = build(self.c, {"type": "sketch", "in": "c1", "x": 0, "y": 0, "w": 300, "h": 450, "of": "kidney",
                               "label": "Nephrotoxic", "mark": "cross", "color": "red"})
        box = self.c._board["sketches"][-1]
        self.assertTrue(box.adjusted(-3, -3, 3, 3).contains(ops_rect(mk.ops, ("stroke", "fill", "text"))))
        self.assertTrue(any(op.kind == "text" and op.d["words"] == "Nephrotoxic" for op in mk.ops))
        self.assertGreater(sum(op.kind == "stroke" for op in mk.ops), 5)

    def test_every_mark(self):
        for kind in ("cross", "warn", "zap", "drop", "arrow", "up", "check"):
            plain = build(self.c, {"type": "sketch", "in": "c1", "x": 0, "y": 0, "w": 300, "h": 400, "of": "ear"})[0]
            marked = build(self.c, {"type": "sketch", "in": "c1", "x": 0, "y": 0, "w": 300, "h": 400, "of": "ear",
                                    "mark": kind})[0]
            self.assertGreater(len(marked.ops), len(plain.ops), kind)

    def test_unknown_falls_back_to_a_labelled_box(self):
        (mk,) = build(self.c, {"type": "sketch", "in": "c1", "x": 0, "y": 0, "w": 300, "h": 400, "of": "spleen",
                               "label": "Splenic"})
        words = [op.d["words"] for op in mk.ops if op.kind == "text"]
        self.assertIn("spleen", words)
        self.assertIn("Splenic", words)

    def test_freehand_paths(self):
        paths = [[[100, 500], [500, 100], [900, 500], [500, 900], [100, 500]], [[300, 300], [700, 700]],
                 [[200, 200]], "junk", [[1, "x"], [5000, -40], [600, 600]]]
        (mk,) = build(self.c, {"type": "sketch", "in": "c1", "x": 0, "y": 0, "w": 400, "h": 400, "paths": paths})
        box = self.c._board["sketches"][-1]
        self.assertGreaterEqual(sum(op.kind == "stroke" for op in mk.ops), 3)
        self.assertTrue(box.adjusted(-1, -1, 1, 1).contains(ops_rect(mk.ops)))
        big = [[[i % 1000, (i * 7) % 1000] for i in range(500)] for _ in range(40)]
        parts = DD.freehand(big, (0, 0, 200, 200))
        self.assertLessEqual(len(parts), DD.MAX_PATHS)

    def test_on_the_screen_without_a_card(self):
        c = FakeCanvas()
        (mk,) = build(c, {"type": "sketch", "x": 600, "y": 200, "w": 100, "h": 200, "of": "heart",
                          "label": "Cardiotoxic", "mark": "zap"})
        self.assertTrue(any(op.kind == "stroke" and op.d["glow"] for op in mk.ops))
        self.assertTrue(any(op.kind == "pill" for op in mk.ops))
        self.assertTrue(QRectF(0, 0, 2560, 1440).contains(mk.rect))

    def test_pace_stretches_it(self):
        m = {"type": "sketch", "in": "c1", "x": 0, "y": 0, "w": 300, "h": 400, "of": "brain"}
        (natural,) = build(self.c, m, 10.0)
        (paced,) = build(self.c, {**m, "pace_s": natural.dur * 2.5}, 10.0)
        self.assertAlmostEqual(paced.dur, natural.dur * 2.5, delta=0.05)
        self.assertGreater(paced.ops[-1].t0, natural.ops[-1].t0 * 2)


class Row(unittest.TestCase):
    def test_four_sketches_in_a_row_dont_overlap(self):
        for auto in (False, True):
            c = FakeCanvas()
            build(c, {"type": "card", "id": "c1", "x": 80, "y": 60, "w": 460, "h": 560, "heading": "Aminoglycosides"})
            items = [("nephrotoxic", "Nephrotoxic", "cross"), ("ototoxic", "Ototoxic", "cross"),
                     ("neuromuscular blockade", "Neuromuscular blockade", "zap"), ("teratogenic", "Teratogenic", "warn")]
            rects = []
            for k, (of, lab, mark) in enumerate(items):
                m = {"type": "sketch", "in": "c1", "of": of, "label": lab, "mark": mark}
                if not auto:
                    m.update(x=k * 250, y=0, w=230, h=420)
                (mk,) = build(c, m)
                rects.append(ops_rect(mk.ops, ("stroke", "fill", "text")))
            area = c._board["cards"]["c1"]
            for i in range(4):
                self.assertTrue(area.adjusted(-4, -4, 4, 4).contains(rects[i]), (auto, i))
                for j in range(i + 1, 4):
                    self.assertFalse(rects[i].intersects(rects[j]), (auto, i, j, rects[i], rects[j]))


class Prompt(unittest.TestCase):
    def test_prompt_mentions_sketch(self):
        from merope import protocol
        for s in (protocol.SYSTEM_NORM, protocol.SYSTEM_PX):
            self.assertIn('"type":"sketch"', s)
            self.assertIn("side effects", s)


if __name__ == "__main__":
    unittest.main()
