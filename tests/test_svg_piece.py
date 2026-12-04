"""The "svg" card piece (merope/fx_svg.py): a schematic the model writes as SVG, drawn by Merope's pen. The path
parser (every command, relative forms, arcs), transforms, colours, the caps, the never-crash fallback, layers
that share an id, pacing to the voice, registration and the prompt line."""
import math
import os
import random
import sys
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PySide6.QtCore import QRectF  # noqa: E402
from PySide6.QtGui import QColor, QGuiApplication  # noqa: E402

from merope import fx_board as B  # noqa: E402
from merope import fx_svg as S  # noqa: E402

app = QGuiApplication.instance() or QGuiApplication([])


class FakeFx:
    color = QColor("#9DB8FF")


class FakeCanvas:
    def __init__(self, w=2000, h=1200):
        self._w, self._h, self.fx = w, h, FakeFx()

    def width(self):
        return self._w

    def height(self):
        return self._h


def build(c, m, start=0.0):
    return B.build(c, m, start, random.Random(1))


def ends(subs):
    """(start, end) of every flattened subpath."""
    return [(sp["pts"][0], sp["pts"][-1]) for sp in subs]


def close(a, b, tol=1e-6):
    return math.dist(a, b) <= tol


class PathParser(unittest.TestCase):
    def flat(self, d):
        return S.flatten(S.parse_path(d), S.IDENT, 1.0)

    def test_lines_absolute_and_relative(self):
        (sp,) = self.flat("M10 10 L20 10 H30 V20 l-10 0 h-5 v-5 Z")
        pts = sp["pts"]
        want = [(10, 10), (20, 10), (30, 10), (30, 20), (20, 20), (15, 20), (15, 15), (10, 10)]
        self.assertEqual(len(pts), len(want))
        for p, q in zip(pts, want):
            self.assertTrue(close(p, q), (p, q))
        self.assertTrue(sp["closed"])
        self.assertTrue(all(sp["straight"]))

    def test_implicit_lineto_after_moveto(self):
        (sp,) = self.flat("m 5 5 10 0 0 10")
        self.assertTrue(close(sp["pts"][-1], (15, 15)))
        self.assertEqual(len(sp["pts"]), 3)

    def test_compact_numbers(self):
        (sp,) = self.flat("M0,0L1.5.5-2-3e1")
        self.assertTrue(close(sp["pts"][1], (1.5, 0.5)))
        self.assertTrue(close(sp["pts"][2], (-2, -30)))

    def test_cubic_and_smooth_cubic(self):
        (a,) = self.flat("M0 0 C 0 10, 10 10, 10 0 S 20 -10, 20 0")
        (b,) = self.flat("M0 0 c 0 10 10 10 10 0 s 10 -10 10 0")
        self.assertTrue(close(a["pts"][-1], (20, 0)))
        self.assertTrue(close(b["pts"][-1], (20, 0)))
        # S reflects the last control point: the second hump bulges the other way
        self.assertLess(min(p[1] for p in a["pts"] if p[0] > 12), -5)
        self.assertGreater(max(p[1] for p in a["pts"] if p[0] < 8), 5)
        for p, q in zip(a["pts"], b["pts"]):
            self.assertTrue(close(p, q, 1e-9))

    def test_quadratic_and_smooth_quadratic(self):
        (a,) = self.flat("M0 0 Q 5 10 10 0 T 20 0")
        (b,) = self.flat("M0 0 q 5 10 10 0 t 10 0")
        self.assertTrue(close(a["pts"][-1], (20, 0)))
        mid = min(a["pts"], key=lambda p: abs(p[0] - 5))
        self.assertAlmostEqual(mid[1], 5.0, delta=0.4)        # a quadratic's peak is half its control height
        self.assertLess(min(p[1] for p in a["pts"] if 12 < p[0] < 18), -3)   # T mirrors it below
        for p, q in zip(a["pts"], b["pts"]):
            self.assertTrue(close(p, q, 1e-9))

    def test_arc_is_on_its_circle(self):
        for d in ("M 0 50 A 50 50 0 0 1 100 50", "M 0 50 a 50 50 0 0 1 100 0", "M0 50a50 50 0 01100 0"):
            (sp,) = self.flat(d)
            self.assertTrue(close(sp["pts"][-1], (100, 50), 1e-6), d)
            for p in sp["pts"]:
                self.assertAlmostEqual(math.dist(p, (50, 50)), 50, delta=0.1)
            self.assertLess(min(p[1] for p in sp["pts"]), 1)    # sweep 1 goes over the top (y down)

    def test_arc_flags_pick_the_big_arc(self):
        (small,) = self.flat("M 0 0 A 10 10 0 0 1 10 10")
        (big,) = self.flat("M 0 0 A 10 10 0 1 1 10 10")
        L = lambda pts: sum(math.dist(a, b) for a, b in zip(pts, pts[1:]))  # noqa: E731
        self.assertAlmostEqual(L(small["pts"]), math.pi * 10 / 2, delta=0.3)
        self.assertAlmostEqual(L(big["pts"]), math.pi * 10 * 1.5, delta=0.6)

    def test_arc_radius_too_small_is_scaled_up(self):
        (sp,) = self.flat("M0 0 A 1 1 0 0 1 100 0")
        self.assertTrue(close(sp["pts"][-1], (100, 0)))
        for p in sp["pts"]:
            self.assertAlmostEqual(math.dist(p, (50, 0)), 50, delta=0.1)

    def test_several_pieces(self):
        subs = self.flat("M0 0 L10 0 M 20 0 l 10 0 z m 5 5 h 5")
        self.assertEqual(len(subs), 3)
        self.assertTrue(close(subs[2]["pts"][0], (25, 5)))   # relative m after z starts from the closed point

    def test_bad_path_data(self):
        for d in ("L 10 10", "M 0 0 X 5", "M 0 0 L 5", "M 0 0 A 5 5 0 2 1 4 4"):
            with self.assertRaises(ValueError, msg=d):
                S.parse_path(d)


class Transforms(unittest.TestCase):
    def test_each_transform(self):
        P = lambda t, p: S.apply(S.parse_transform(t), p)  # noqa: E731
        self.assertTrue(close(P("translate(10 20)", (1, 1)), (11, 21)))
        self.assertTrue(close(P("translate(10)", (1, 1)), (11, 1)))
        self.assertTrue(close(P("scale(2 3)", (1, 1)), (2, 3)))
        self.assertTrue(close(P("rotate(90)", (1, 0)), (0, 1)))
        self.assertTrue(close(P("rotate(90 10 10)", (20, 10)), (10, 20)))
        self.assertTrue(close(P("matrix(1 0 0 1 5 6)", (1, 1)), (6, 7)))
        self.assertTrue(close(P("translate(10,0) scale(2)", (1, 1)), (12, 2)))   # right to left, like SVG
        self.assertTrue(close(P("skewX(45)", (0, 1)), (1, 1)))

    def test_nested_groups(self):
        doc = S.parse("<svg viewBox='0 0 100 100'><g transform='translate(10 10)'><g transform='scale(2)'>"
                      "<line x1='0' y1='0' x2='5' y2='0' stroke='red'/></g></g></svg>")
        (it,) = doc.items
        a, b = it["subs"][0]["pts"][0], it["subs"][0]["pts"][-1]
        self.assertTrue(close(a, (10, 10)) and close(b, (20, 10)))
        self.assertAlmostEqual(it["sw"], 2.0)   # the stroke scales with the group


class Document(unittest.TestCase):
    def test_shapes_text_and_inheritance(self):
        doc = S.parse("""<svg viewBox='0 0 200 100'>
          <g fill='none' stroke='blue' stroke-width='3' font-size='20'>
            <rect x='10' y='10' width='50' height='30' rx='5'/>
            <circle cx='100' cy='50' r='20' fill='#ffe0e0'/>
            <ellipse cx='150' cy='50' rx='30' ry='10' style='stroke:green;stroke-opacity:.5'/>
            <polygon points='0,0 10,0 5,8'/>
            <polyline points='0 90 50 95 100 90'/>
            <text x='100' y='50' text-anchor='middle'>cell <tspan font-weight='bold'>body</tspan>
              <tspan x='100' dy='22'>second line</tspan></text>
          </g></svg>""")
        tags = [it.get("tag", it["kind"]) for it in doc.items]
        self.assertEqual(tags, ["rect", "circle", "ellipse", "polygon", "polyline", "text"])
        rect, circ, ell, poly, pl, txt = doc.items
        self.assertEqual(rect["stroke"], "blue")
        self.assertIsNone(rect["fill"])
        self.assertEqual(circ["fill"], "#ffe0e0")
        self.assertEqual(ell["stroke"], "green")
        self.assertAlmostEqual(ell["stroke_opacity"], 0.5)
        self.assertTrue(poly["subs"][0]["closed"])
        self.assertIsNone(pl["fill"])
        self.assertEqual([w for _, w in txt["lines"]], ["cell body", "second line"])
        self.assertAlmostEqual(txt["lines"][1][0][1], 72)
        self.assertEqual(txt["anchor"], "middle")
        self.assertEqual(txt["size"], 20)
        for p in circ["subs"][0]["pts"]:   # a hand-drawn circle stays within a few % of its radius
            self.assertAlmostEqual(math.dist(p, (100, 50)), 20, delta=20 * 0.05)

    def test_markers_and_gradients(self):
        doc = S.parse("<svg viewBox='0 0 10 10'><defs><marker id='a'><path d='M0 0 L10 5 L0 10z'/></marker>"
                      "<marker id='d'><circle r='3'/></marker><linearGradient id='g'><stop stop-color='orange'/>"
                      "</linearGradient></defs><path d='M0 0 L5 5' stroke='red' marker-end='url(#a)' "
                      "marker-start='url(#d)'/><line x1='0' y1='0' x2='1' y2='1' stroke='red' marker-end='url(#none)'/>"
                      "<rect width='4' height='4' fill='url(#g)'/></svg>")
        p, ln, r = doc.items
        self.assertEqual((p["marker_end"], p["marker_start"]), ("arrow", "dot"))
        self.assertEqual(ln["marker_end"], "arrow")    # an undefined marker still means an arrowhead
        self.assertEqual(r["fill"], "orange")

    def test_unknown_and_unsafe_parts_are_ignored(self):
        doc = S.parse("<svg viewBox='0 0 10 10'><script>alert(1)</script><foreignObject><div>x</div></foreignObject>"
                      "<image href='http://example.com/x.png' width='5' height='5'/><style>rect{fill:red}</style>"
                      "<use href='http://example.com/a.svg#b'/><blink/><rect width='5' height='5' fill='none' "
                      "stroke='red'/></svg>")
        self.assertEqual([it["tag"] for it in doc.items], ["rect"])

    def test_internal_use(self):
        doc = S.parse("<svg viewBox='0 0 50 50'><defs><circle id='v' r='3' fill='gold'/></defs>"
                      "<use href='#v' x='10' y='10'/><use xlink:href='#v' x='20' y='10'/></svg>")
        self.assertEqual(len(doc.items), 2)
        c = doc.items[1]["subs"][0]["pts"]
        self.assertAlmostEqual(sum(p[0] for p in c) / len(c), 20, delta=0.6)

    def test_caps(self):
        with self.assertRaises(ValueError):
            S.parse("<svg>" + "<!-- -->" * 3000 + "</svg>")   # over MAX_CHARS
        with self.assertRaises(ValueError):
            S.parse("<!DOCTYPE svg [<!ENTITY a 'b'>]><svg>&a;</svg>")
        many = "<svg viewBox='0 0 10 10'>" + "<line x2='1' stroke='red'/>" * 500 + "</svg>"
        doc = S.parse(many)
        self.assertEqual(len(doc.items), S.MAX_ELEMENTS)
        self.assertTrue(doc.truncated)

    def test_bare_shapes_are_wrapped(self):
        doc = S.parse("<circle cx='5' cy='5' r='2' fill='red'/>", viewbox=(0, 0, 10, 10))
        self.assertEqual(doc.viewbox, (0, 0, 10, 10))
        self.assertEqual(len(doc.items), 1)


SVG = ("<svg viewBox='0 0 400 300'><defs><marker id='a'><path d='M0 0L10 5L0 10z'/></marker></defs>"
       "<rect x='20' y='20' width='360' height='260' rx='40' fill='#E8F4EA' stroke='green' stroke-width='2'/>"
       "<circle cx='200' cy='150' r='40' fill='#C9D8F5' stroke='blue'/>"
       "<path d='M80 60 L170 130' stroke='black' stroke-width='2' marker-end='url(#a)'/>"
       "<text x='70' y='55' font-size='14' text-anchor='end'>porin</text></svg>")


class Piece(unittest.TestCase):
    def setUp(self):
        self.c = FakeCanvas()
        build(self.c, {"type": "card", "id": "c1", "x": 100, "y": 100, "w": 500, "h": 700, "heading": "Cell"})
        self.area = self.c._board["cards"]["c1"]

    def test_registered(self):
        self.assertIn("svg", B.TYPES)
        self.assertIn("svg", B._PIECES)
        from merope import fx
        self.assertIn("svg", fx.PINNED_TYPES)
        from merope.wordsync import PACE_TYPES
        self.assertIn("svg", PACE_TYPES)

    def test_drawn_inside_its_box_with_aspect_kept(self):
        (mk,) = build(self.c, {"type": "svg", "in": "c1", "id": "s", "x": 0, "y": 0, "w": 1000, "h": 1000, "svg": SVG})
        box = self.c._board["svgs"]["s"]["box"]
        s, ox, oy = self.c._board["svgs"]["s"]["map"]
        self.assertAlmostEqual(s, min(box.width() / 400, box.height() / 300))
        self.assertTrue(box.adjusted(-12, -12, 12, 12).contains(B._ops_box(mk.ops)))
        kinds = [op.kind for op in mk.ops]
        self.assertIn("fill", kinds)
        self.assertIn("text", kinds)
        words = [op for op in mk.ops if op.kind == "text"]
        self.assertEqual(words[0].d["words"], "porin")
        # end anchor: the word ends at its x
        self.assertAlmostEqual(words[0].d["x"] + words[0].d["w"], ox + 70 * s, delta=1.0)

    def test_arrowhead_at_the_end_of_its_shaft(self):
        (mk,) = build(self.c, {"type": "svg", "in": "c1", "id": "s", "svg": SVG})
        s, ox, oy = self.c._board["svgs"]["s"]["map"]
        tip = (ox + 170 * s, oy + 130 * s)
        heads = [op for op in mk.ops if op.kind == "stroke" and len(op.d["pts"]) == 3]
        self.assertTrue(heads)
        self.assertTrue(any(math.dist(h.d["pts"][1], tip) < 2.0 for h in heads))

    def test_colours_go_through_tones(self):
        (mk,) = build(self.c, {"type": "svg", "in": "c1", "id": "s", "svg": SVG})
        strokes = {op.d["color"].name() for op in mk.ops if op.kind == "stroke"}
        self.assertIn(B.tone("green").name(), strokes)     # "green" is Merope's green, not #008000
        self.assertIn(B.tone("ink").name(), strokes)       # black is her ink

    def test_hand_wobble_is_small_and_deterministic(self):
        a = build(FakeCanvas(), {"type": "svg", "id": "s", "x": 100, "y": 100, "w": 600, "h": 450, "svg": SVG})[0]
        b = build(FakeCanvas(), {"type": "svg", "id": "s", "x": 100, "y": 100, "w": 600, "h": 450, "svg": SVG})[0]
        pa = [op.d["pts"] for op in a.ops if op.kind == "stroke"]
        pb = [op.d["pts"] for op in b.ops if op.kind == "stroke"]
        self.assertEqual(pa, pb)
        c = FakeCanvas()
        mk = build(c, {"type": "svg", "id": "s", "x": 100, "y": 100, "w": 600, "h": 450, "svg": SVG})[0]
        s, ox, oy = c._board["svgs"]["s"]["map"]
        ring = max((op for op in mk.ops if op.kind == "stroke"), key=lambda op: -abs(op.d["L"] - 2 * math.pi * 40 * s))
        for p in ring.d["pts"]:   # the circle stays a circle
            self.assertAlmostEqual(math.dist(p, (ox + 200 * s, oy + 150 * s)), 40 * s, delta=40 * s * 0.06)

    def test_layers_share_the_mapping(self):
        build(self.c, {"type": "svg", "in": "c1", "id": "s", "x": 0, "y": 0, "w": 1000, "h": 1000, "svg": SVG})
        lay = self.c._board["svgs"]["s"]
        m0 = lay["map"]
        # the next beat: bare shapes, a different box and viewBox asked for, all ignored for alignment
        (mk,) = build(self.c, {"type": "svg", "in": "c1", "id": "s", "x": 500, "y": 500, "w": 100, "h": 100,
                               "svg": "<svg viewBox='0 0 10 10'><circle cx='200' cy='150' r='5' fill='red'/></svg>"})
        self.assertEqual(lay["map"], m0)
        s, ox, oy = m0
        dot = next(op for op in mk.ops if op.kind == "fill")
        c = dot.d["path"].boundingRect().center()
        self.assertAlmostEqual(c.x(), ox + 200 * s, delta=1.5)
        self.assertAlmostEqual(c.y(), oy + 150 * s, delta=1.5)
        (mk2,) = build(self.c, {"type": "svg", "in": "c1", "id": "s",
                                "svg": "<text x='200' y='150' font-size='14'>porin</text>"})
        self.assertEqual(lay["layers"], 2)
        # a label that would land on the first layer's "porin"-free spot is fine; one on top of another steps aside
        (mk3,) = build(self.c, {"type": "svg", "in": "c1", "id": "s",
                                "svg": "<text x='200' y='150' font-size='14'>porin</text>"})
        r2 = B._ops_box([op for op in mk2.ops if op.kind == "text"])
        r3 = B._ops_box([op for op in mk3.ops if op.kind == "text"])
        self.assertFalse(r2.adjusted(2, r2.height() * 0.25, -2, -r2.height() * 0.25).intersects(
            r3.adjusted(2, r3.height() * 0.25, -2, -r3.height() * 0.25)))

    def test_malformed_svg_never_crashes(self):
        for bad in ("<svg><rect", "not svg at all <", "", None, 42, "<svg viewBox='0 0 1 1'></svg>",
                    "<svg><path d='M 0 0 Q'/></svg>", "<svg>" + "x" * (S.MAX_CHARS + 5) + "</svg>",
                    "<!DOCTYPE x [<!ENTITY e SYSTEM 'file:///c:/windows/win.ini'>]><svg>&e;</svg>"):
            out = build(self.c, {"type": "svg", "in": "c1", "id": "bad", "svg": bad})
            self.assertEqual(len(out), 1, bad)
            (op,) = out[0].ops
            self.assertEqual(op.kind, "text")
            self.assertEqual(op.d["words"], S.NOTE)

    def test_glyph_fallback(self):
        (mk,) = build(self.c, {"type": "svg", "in": "c1", "id": "g",
                               "svg": "<svg viewBox='0 0 100 50'><text x='5' y='20'>A → B</text></svg>"})
        words = "".join(op.d["words"] for op in mk.ops if op.kind == "text")
        self.assertTrue(words in ("A → B", "A -> B"), words)

    def test_on_the_screen(self):
        c = FakeCanvas()
        (mk,) = build(c, {"type": "svg", "id": "s", "x": 300, "y": 200, "w": 400, "h": 400, "svg": SVG})
        self.assertTrue(any(op.d.get("glow") for op in mk.ops if op.kind == "stroke"))
        self.assertTrue(c._board["svgs"]["s"]["box"].contains(QRectF(600, 240, 800, 480).center()))


class Pacing(unittest.TestCase):
    def test_slowed_to_the_spoken_line(self):
        c = FakeCanvas()
        natural = build(FakeCanvas(), {"type": "svg", "id": "s", "svg": SVG})[0].dur
        (mk,) = build(c, {"type": "svg", "id": "s", "svg": SVG, "pace_s": natural * 2})
        self.assertAlmostEqual(mk.dur, natural * 2, delta=0.1)

    def test_sped_up_for_a_short_line_but_not_past_the_floor(self):
        big = "<svg viewBox='0 0 400 300'>" + "".join(
            f"<path d='M{10 + i * 6} 10 C {40 + i * 6} 200, {60 + i * 6} 100, {10 + i * 6} 290' stroke='blue' fill='none'/>"
            for i in range(12)) + "</svg>"
        natural = build(FakeCanvas(), {"type": "svg", "id": "s", "svg": big})[0].dur
        self.assertLessEqual(natural, S.LAYER_MAX_S + 0.01)
        quick = build(FakeCanvas(), {"type": "svg", "id": "s", "svg": big, "pace_s": 1.0})[0]
        self.assertLess(quick.dur, natural)
        self.assertGreaterEqual(quick.dur, natural * S.FIT_FAST - 0.01)   # never rushed past the floor

    def test_ops_stay_in_order_after_pacing(self):
        (mk,) = build(FakeCanvas(), {"type": "svg", "id": "s", "svg": SVG, "pace_s": 6.0})
        ends = [op.t0 + op.dur for op in mk.ops]
        self.assertLessEqual(max(ends), mk.dur + 1e-6)
        # a shape's wash is painted under its outline but comes after the outline starts
        fills = [op for op in mk.ops if op.kind == "fill"]
        strokes = [op for op in mk.ops if op.kind == "stroke"]
        self.assertTrue(all(any(st.t0 < f.t0 for st in strokes) for f in fills))


class Prompt(unittest.TestCase):
    def test_prompt_teaches_svg(self):
        from merope import protocol
        for s in (protocol.SYSTEM_NORM, protocol.SYSTEM_PX):
            line = next(ln for ln in s.splitlines() if '"type":"svg"' in ln)
            self.assertIn("SCHEMATIC", line)
            self.assertIn("marker-end", line)
            self.assertIn('same "id"', line)
            self.assertIn("over flow", line)
            self.assertIn("WHEN TO DRAW", s)
        line = next(ln for ln in protocol.SYSTEM_NORM.splitlines() if '"type":"svg"' in ln)
        self.assertTrue(line.startswith('{"type":"svg"'))   # the braces were doubled for str.format
        self.assertLess(len(line), 1000)                     # compact: every turn pays for the prompt


if __name__ == "__main__":
    unittest.main()
