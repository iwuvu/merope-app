"""Neatness checks for drawings: random flow diagrams, graphs, timelines and card pieces never overlap and stay
inside their area (merope/flow_layout.py, merope/fx_board.py)."""
import os
import random
import sys
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PySide6.QtGui import QColor, QGuiApplication  # noqa: E402

from merope import flow_layout as FL  # noqa: E402
from merope import fx_board as B  # noqa: E402

app = QGuiApplication.instance() or QGuiApplication([])


def measure(text, shape):
    w = min(200, 30 + 7.5 * len(text))
    lines = max(1, int(7.5 * len(text) // 170) + 1)
    h = 18 + 20 * min(lines, 3)
    return (w * 1.45, h * 1.6) if shape == "diamond" else (w, h)


def random_graph(rng):
    n = rng.randint(2, 9)
    nodes = [(f"n{i}", "step " * rng.randint(1, 6), rng.choice(["box", "box", "pill", "diamond"])) for i in range(n)]
    edges = []
    for _ in range(rng.randint(n - 1, n + 4)):
        a, b = rng.randrange(n), rng.randrange(n)
        if a != b:
            edges.append((f"n{a}", f"n{b}", rng.choice(["", "", "yes", "no"])))
    return nodes, edges


class FlowLayout(unittest.TestCase):
    def test_200_random_diagrams_are_clean(self):
        rng = random.Random(7)
        problems = []
        for case in range(200):
            nodes, edges = random_graph(rng)
            down = case % 3 != 0
            res = FL.layout(nodes, edges, measure, 1400, 1400, down)
            boxes = res["boxes"]
            ids = list(boxes)
            for i in range(len(ids)):
                for j in range(i + 1, len(ids)):
                    if FL.rects_overlap(boxes[ids[i]], boxes[ids[j]], gap=4):
                        problems.append((case, "boxes overlap", ids[i], ids[j]))
            for e in res["edges"]:
                for a, b in zip(e["pts"], e["pts"][1:]):
                    for k, r in boxes.items():
                        if FL.seg_hits_rect(a, b, r, shrink=3):
                            problems.append((case, "arrow through box", e["a"], e["b"], k))
                            break
            if res["fits"]:
                for k, (x, y, w, h) in boxes.items():
                    if x < -0.5 or y < -0.5 or x + w > 1400.5 or y + h > 1400.5:
                        problems.append((case, "outside area", k))
        self.assertEqual(problems[:10], [], f"{len(problems)} problems")

    def test_layers_go_down_and_back_edges_go_round(self):
        nodes = [("a", "start", "pill"), ("b", "work", "box"), ("c", "ok?", "diamond")]
        res = FL.layout(nodes, [("a", "b", ""), ("b", "c", ""), ("c", "b", "no")], measure, 800, 800, True)
        bx = res["boxes"]
        self.assertLess(bx["a"][1], bx["b"][1])
        self.assertLess(bx["b"][1], bx["c"][1])
        back = [e for e in res["edges"] if e["back"]]
        self.assertEqual(len(back), 1)
        right = max(x + w for x, y, w, h in bx.values())
        self.assertGreater(max(p[0] for p in back[0]["pts"]), right)   # its lane is outside every box

    def test_ports_spread(self):
        nodes = [("a", "a", "box"), ("b", "b", "box"), ("c", "c", "box"), ("d", "d", "box")]
        res = FL.layout(nodes, [("a", "d", ""), ("b", "d", ""), ("c", "d", "")], measure, 800, 800, True)
        ends = {round(e["pts"][-1][0]) for e in res["edges"]}
        self.assertEqual(len(ends), 3)


class FakeFx:
    color = QColor("#9DB8FF")


class FakeCanvas:
    def __init__(self):
        self.fx = FakeFx()

    def width(self):
        return 2560

    def height(self):
        return 1440


class Pieces(unittest.TestCase):
    def test_flow_on_a_card_stays_inside(self):
        rng = random.Random(3)
        for case in range(40):
            c = FakeCanvas()
            B.build(c, {"type": "card", "id": "c1", "x": 500, "y": 80, "w": 420, "h": 700}, 0, random.Random(0))
            area = c._board["cards"]["c1"]
            nodes, edges = random_graph(rng)
            m = {"type": "flow", "in": "c1", "x": 0, "y": 0, "w": 1000, "h": 1000,
                 "nodes": [{"id": i, "text": t, "shape": s} for i, t, s in nodes], "edges": [list(e) for e in edges]}
            (mk,) = B.build(c, m, 0, random.Random(case))
            r = mk.rect
            self.assertTrue(area.adjusted(-30, -30, 30, 30).contains(r), (case, r, area))

    def test_long_words_break(self):
        font = B.hand(20)
        lines = B.wrap("Supercalifragilisticexpialidocious", font, 120, 4)
        self.assertGreater(len(lines), 1)
        from PySide6.QtGui import QFontMetricsF
        self.assertTrue(all(QFontMetricsF(font).horizontalAdvance(ln) <= 121 for ln in lines))


if __name__ == "__main__":
    unittest.main()
