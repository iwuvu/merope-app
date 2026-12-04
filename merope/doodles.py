"""Merope's doodle library: quick, rough, hand-drawn sketches (a kidney, an ear, a fetus, a ribosome ...) that the
"sketch" card piece (merope/fx_board.py p_sketch) draws with the pen while Merope names them.

Each doodle is a short list of strokes authored by hand in a unit box (x 0..1 left to right, y 0..1 top to bottom).
At draw time a doodle is fitted into its box (aspect kept, centred) and every stroke is redrawn the way a hand
draws it, the same recipe as HeyClicky's pen (work/engine/Engine/clicky-draw-engine.js handSegments/ellipsePts/
catmull, findings/5): control points land a little off, straight edges bow once to one side, curves are
Catmull-Rom through the points, ellipses wobble in radius and overshoot their start a little. The noise is seeded
(by the doodle's name), so the same sketch always wobbles the same way.

Pure Python (no Qt): `render(name, (x, y, w, h))` returns pixel-space parts:
    {"kind": "line", "pts": [(x, y), ...], "ink": bool, "wash": bool, "w": float}   a pen stroke (wash: fill it)
    {"kind": "dot", "c": (x, y), "r": float, "ink": bool}                           a filled dot
    {"kind": "text", "at": (x, y), "s": str, "px": float, "ink": bool}               a handwritten word, centred
Parts are in drawing order (the order a person would sketch them: outline first, then the details).
"""
import math
import random
import zlib


# ============================================================================================ authoring helpers
class S:
    """One authored stroke in unit space."""
    __slots__ = ("k", "a", "ink", "wash", "w")

    def __init__(self, k, a, ink=False, wash=False, w=1.0):
        self.k, self.a, self.ink, self.wash, self.w = k, a, ink, wash, w


def C(*pts, closed=False, i=False, wash=False, w=1.0):
    """A smooth curve (Catmull-Rom) through pts."""
    return S("c", (tuple(pts), closed), i, wash, w)


def L(*pts, closed=False, i=False, wash=False, w=1.0):
    """Straight segments through pts (each bows a little by hand)."""
    return S("l", (tuple(pts), closed), i, wash, w)


def E(cx, cy, rx, ry=None, rot=0.0, i=False, wash=False, w=1.0):
    """An ellipse (rot in degrees)."""
    return S("e", (cx, cy, rx, rx if ry is None else ry, rot), i, wash, w)


def A(cx, cy, rx, ry, a0, a1, rot=0.0, i=False, w=1.0):
    """An elliptical arc from a0 to a1 degrees (0 = right, 90 = down)."""
    return S("a", (cx, cy, rx, ry, a0, a1, rot), i, False, w)


def SP(cx, cy, r0, r1, turns, a0=0.0, i=False, w=1.0):
    """A spiral from radius r0 out to r1 over `turns` turns, starting at angle a0 (degrees)."""
    return S("s", (cx, cy, r0, r1, turns, a0), i, False, w)


def DOT(cx, cy, r=0.018, i=False):
    return S("d", (cx, cy, r), i)


def T(x, y, s, size=0.12, i=True):
    """A handwritten word centred at (x, y); size is its height as a fraction of the doodle."""
    return S("t", (x, y, s, size), i)


def rot(strokes, deg, cx=0.5, cy=0.5):
    """The strokes turned by deg degrees about (cx, cy)."""
    a = math.radians(deg)
    ca, sa = math.cos(a), math.sin(a)

    def p(q):
        dx, dy = q[0] - cx, q[1] - cy
        return (cx + dx * ca - dy * sa, cy + dx * sa + dy * ca)
    out = []
    for s in strokes:
        if s.k in ("c", "l"):
            pts, closed = s.a
            out.append(S(s.k, (tuple(p(q) for q in pts), closed), s.ink, s.wash, s.w))
        elif s.k == "e":
            x, y, rx, ry, r = s.a
            x, y = p((x, y))
            out.append(S("e", (x, y, rx, ry, r + deg), s.ink, s.wash, s.w))
        elif s.k == "a":
            x, y, rx, ry, a0, a1, r = s.a
            x, y = p((x, y))
            out.append(S("a", (x, y, rx, ry, a0, a1, r + deg), s.ink, s.wash, s.w))
        elif s.k == "s":
            x, y, r0, r1, tu, a0 = s.a
            x, y = p((x, y))
            out.append(S("s", (x, y, r0, r1, tu, a0 + deg), s.ink, s.wash, s.w))
        elif s.k == "d":
            x, y, r = s.a
            x, y = p((x, y))
            out.append(S("d", (x, y, r), s.ink))
        elif s.k == "t":
            x, y, w, size = s.a
            x, y = p((x, y))
            out.append(S("t", (x, y, w, size), s.ink))
    return out


def mirror(strokes, cx=0.5):
    """The strokes flipped left to right about x = cx."""
    def p(q):
        return (2 * cx - q[0], q[1])
    out = []
    for s in strokes:
        if s.k in ("c", "l"):
            pts, closed = s.a
            out.append(S(s.k, (tuple(p(q) for q in pts), closed), s.ink, s.wash, s.w))
        elif s.k == "e":
            x, y, rx, ry, r = s.a
            out.append(S("e", (2 * cx - x, y, rx, ry, -r), s.ink, s.wash, s.w))
        elif s.k == "a":
            x, y, rx, ry, a0, a1, r = s.a
            out.append(S("a", (2 * cx - x, y, rx, ry, 180 - a1, 180 - a0, -r), s.ink, s.wash, s.w))
        elif s.k == "d":
            x, y, r = s.a
            out.append(S("d", (2 * cx - x, y, r), s.ink))
        else:
            out.append(s)
    return out


def wave(x0, x1, y, amp, n, pts_per=8):
    """Points of a sine wave from x0 to x1 with n full waves."""
    k = max(2, int(n * pts_per))
    return tuple((x0 + (x1 - x0) * j / k, y + amp * math.sin(2 * math.pi * n * j / k)) for j in range(k + 1))


def blob(cx, cy, rx, ry, bumps, depth, phase=0.0, n=None):
    """Points around a bumpy closed outline (a cloud, a brain): radius modulated by bumps."""
    n = n or max(24, bumps * 4)
    return tuple((cx + rx * (1 + depth * math.sin(bumps * a + phase)) * math.cos(a),
                  cy + ry * (1 + depth * math.sin(bumps * a + phase)) * math.sin(a))
                 for a in (2 * math.pi * j / n for j in range(n)))


# ============================================================================================ the doodles
# name -> (default tone, strokes). Tones are fx_board TONES names.
D = {}


def doodle(name, tone="ink"):
    def reg(fn):
        D[name] = (tone, fn())
        return fn
    return reg


# ---------------------------------------------------------------------------------------------- organs
@doodle("kidney", "coral")
def _kidney():
    return [
        C((0.52, 0.06), (0.74, 0.10), (0.88, 0.30), (0.90, 0.55), (0.80, 0.80), (0.60, 0.94), (0.42, 0.90),
          (0.30, 0.76), (0.34, 0.62), (0.44, 0.54), (0.44, 0.44), (0.32, 0.34), (0.30, 0.20), (0.38, 0.09),
          closed=True, wash=True),
        C((0.45, 0.42), (0.56, 0.40), (0.62, 0.49), (0.56, 0.58), (0.45, 0.57), i=True, w=0.85),
        L((0.58, 0.42), (0.68, 0.30), i=True, w=0.8),
        L((0.62, 0.49), (0.76, 0.50), i=True, w=0.8),
        L((0.58, 0.57), (0.68, 0.70), i=True, w=0.8),
        C((0.44, 0.57), (0.36, 0.70), (0.32, 0.86), (0.31, 1.02), i=True),
        L((0.43, 0.46), (0.18, 0.44), i=True, w=0.85),
    ]


@doodle("ear", "tan")
def _ear():
    return [
        C((0.40, 0.34), (0.38, 0.16), (0.52, 0.04), (0.72, 0.06), (0.86, 0.22), (0.86, 0.44), (0.76, 0.62),
          (0.66, 0.74), (0.64, 0.88), (0.54, 0.98), (0.44, 0.94), (0.42, 0.82)),
        C((0.50, 0.34), (0.56, 0.20), (0.70, 0.18), (0.76, 0.32), (0.70, 0.50), (0.60, 0.60), (0.58, 0.72),
          i=True, w=0.85),
        C((0.44, 0.54), (0.50, 0.60), (0.46, 0.68), i=True, w=0.85),
        L((0.42, 0.60), (0.22, 0.60), i=True, w=0.8),
        SP(0.13, 0.62, 0.012, 0.09, 2.0, 0, i=True, w=0.85),
    ]


@doodle("cochlea", "tan")
def _cochlea():
    return [
        SP(0.62, 0.58, 0.03, 0.34, 2.4, 200, w=1.1),
        C((0.30, 0.48), (0.20, 0.44), (0.10, 0.46)),
        E(0.16, 0.24, 0.10, 0.13, i=True, w=0.85),
        E(0.32, 0.20, 0.08, 0.14, rot=30, i=True, w=0.85),
        E(0.08, 0.36, 0.06, 0.09, rot=-40, i=True, w=0.85),
    ]


@doodle("eye", "sky")
def _eye():
    return [
        C((0.04, 0.52), (0.30, 0.24), (0.70, 0.24), (0.96, 0.52)),
        C((0.04, 0.52), (0.30, 0.78), (0.70, 0.78), (0.96, 0.52)),
        E(0.50, 0.51, 0.19, 0.19, wash=True),
        DOT(0.50, 0.51, 0.08, i=True),
        L((0.32, 0.33), (0.27, 0.20), i=True, w=0.8),
        L((0.50, 0.27), (0.50, 0.13), i=True, w=0.8),
        L((0.68, 0.33), (0.73, 0.20), i=True, w=0.8),
    ]


@doodle("brain", "pink")
def _brain():
    outline = (
        (0.10, 0.62), (0.06, 0.48), (0.10, 0.32), (0.20, 0.20), (0.34, 0.12), (0.50, 0.09), (0.66, 0.11),
        (0.80, 0.18), (0.90, 0.30), (0.94, 0.46), (0.90, 0.60), (0.80, 0.66), (0.66, 0.68), (0.54, 0.72),
        (0.40, 0.72), (0.24, 0.70))
    return [
        C(*outline, closed=True, wash=True),
        C((0.46, 0.10), (0.42, 0.24), (0.50, 0.34), (0.44, 0.48), (0.48, 0.60), i=True, w=0.85),
        C((0.16, 0.44), (0.26, 0.38), (0.36, 0.46), (0.30, 0.56), i=True, w=0.85),
        C((0.22, 0.24), (0.30, 0.30), (0.26, 0.36), i=True, w=0.8),
        C((0.60, 0.20), (0.66, 0.30), (0.76, 0.28), (0.82, 0.38), i=True, w=0.8),
        C((0.58, 0.46), (0.68, 0.42), (0.80, 0.50), i=True, w=0.8),
        C((0.66, 0.68), (0.70, 0.82), (0.84, 0.82), (0.88, 0.66), i=True),
        L((0.72, 0.74), (0.82, 0.74), i=True, w=0.7),
        C((0.50, 0.72), (0.54, 0.84), (0.56, 0.98), i=True),
        C((0.60, 0.70), (0.62, 0.84), (0.64, 0.98), i=True),
    ]


@doodle("heart", "red")
def _heart():
    return [
        C((0.50, 0.30), (0.62, 0.20), (0.80, 0.22), (0.90, 0.38), (0.86, 0.58), (0.72, 0.76), (0.52, 0.94),
          (0.32, 0.78), (0.14, 0.60), (0.10, 0.40), (0.20, 0.24), (0.38, 0.22), closed=True, wash=True),
        C((0.40, 0.25), (0.40, 0.10), (0.54, 0.03), (0.68, 0.08), (0.72, 0.20), w=1.0),
        L((0.46, 0.06), (0.43, -0.03), i=True, w=0.8),
        L((0.54, 0.04), (0.55, -0.05), i=True, w=0.8),
        L((0.62, 0.05), (0.66, -0.03), i=True, w=0.8),
        C((0.62, 0.30), (0.56, 0.48), (0.58, 0.66), (0.52, 0.90), i=True, w=0.85),
    ]


@doodle("lungs", "pink")
def _lungs():
    right = C((0.42, 0.30), (0.32, 0.22), (0.18, 0.32), (0.10, 0.56), (0.10, 0.82), (0.20, 0.92), (0.36, 0.88),
              (0.44, 0.78), (0.44, 0.46), closed=True, wash=True)
    left = C((0.58, 0.30), (0.68, 0.22), (0.82, 0.32), (0.90, 0.56), (0.90, 0.82), (0.80, 0.92), (0.66, 0.90),
             (0.62, 0.78), (0.56, 0.72), (0.58, 0.60), (0.56, 0.46), closed=True, wash=True)
    return [
        L((0.47, 0.02), (0.47, 0.34), i=True), L((0.53, 0.02), (0.53, 0.34), i=True),
        right, left,
        C((0.47, 0.34), (0.40, 0.42), (0.32, 0.54), i=True, w=0.85),
        C((0.53, 0.34), (0.60, 0.42), (0.68, 0.54), i=True, w=0.85),
        L((0.38, 0.46), (0.30, 0.44), i=True, w=0.7), L((0.62, 0.46), (0.70, 0.44), i=True, w=0.7),
        L((0.47, 0.10), (0.53, 0.10), i=True, w=0.7), L((0.47, 0.18), (0.53, 0.18), i=True, w=0.7),
        L((0.47, 0.26), (0.53, 0.26), i=True, w=0.7),
    ]


@doodle("liver", "brown")
def _liver():
    return [
        C((0.06, 0.40), (0.24, 0.18), (0.50, 0.14), (0.76, 0.16), (0.96, 0.24), (0.88, 0.36), (0.66, 0.50),
          (0.42, 0.72), (0.22, 0.78), (0.08, 0.64), closed=True, wash=True),
        C((0.56, 0.15), (0.54, 0.30), (0.50, 0.46), i=True, w=0.85),
        C((0.38, 0.64), (0.36, 0.76), (0.42, 0.86), (0.50, 0.84), (0.52, 0.74), (0.48, 0.62), i=True,
          wash=False),
    ]


@doodle("stomach", "pink")
def _stomach():
    return [
        C((0.36, 0.02), (0.36, 0.20), (0.20, 0.34), (0.14, 0.58), (0.26, 0.84), (0.52, 0.90), (0.74, 0.78),
          (0.86, 0.70), (0.96, 0.72)),
        C((0.48, 0.02), (0.48, 0.24), (0.52, 0.48), (0.64, 0.60), (0.80, 0.58), (0.96, 0.60)),
        L((0.96, 0.60), (0.96, 0.72), i=True, w=0.8),
        C((0.30, 0.44), (0.36, 0.56), (0.32, 0.68), (0.40, 0.76), i=True, w=0.75),
        C((0.42, 0.62), (0.50, 0.70), (0.60, 0.72), (0.70, 0.68), i=True, w=0.75),
    ]


@doodle("intestine", "coral")
def _intestine():
    snake = []
    rows = 4
    for r in range(rows):
        y = 0.38 + r * 0.12
        xs = (0.30, 0.70) if r % 2 == 0 else (0.70, 0.30)
        for j in range(9):
            t = j / 8
            snake.append((xs[0] + (xs[1] - xs[0]) * t, y + 0.025 * math.sin(t * math.pi * 3)))
    return [
        C((0.22, 0.92), (0.14, 0.60), (0.14, 0.24), (0.24, 0.14), (0.50, 0.12), (0.78, 0.14), (0.88, 0.24),
          (0.88, 0.70), (0.76, 0.86), (0.60, 0.88), (0.56, 1.00), w=1.2),
        C((0.24, 0.84), (0.24, 0.30), (0.50, 0.24), (0.78, 0.30), (0.78, 0.72), (0.62, 0.78), i=True, w=0.7),
        C(*snake, i=False, w=0.9),
    ]


@doodle("pancreas", "butter")
def _pancreas():
    return [
        C((0.14, 0.40), (0.30, 0.36), (0.50, 0.34), (0.72, 0.26), (0.92, 0.22), (0.94, 0.30), (0.74, 0.40),
          (0.52, 0.48), (0.36, 0.56), (0.30, 0.72), (0.18, 0.72), (0.12, 0.56), closed=True, wash=True),
        C((0.20, 0.56), (0.40, 0.46), (0.62, 0.38), (0.88, 0.27), i=True, w=0.75),
        C((0.16, 0.20), (0.04, 0.34), (0.02, 0.62), (0.12, 0.84), (0.32, 0.86), i=True),
    ]


@doodle("bladder", "yellow")
def _bladder():
    return [
        C((0.50, 0.30), (0.74, 0.32), (0.86, 0.52), (0.78, 0.74), (0.58, 0.84), (0.42, 0.84), (0.22, 0.74),
          (0.14, 0.52), (0.26, 0.32), closed=True, wash=True),
        C((0.12, 0.02), (0.16, 0.18), (0.28, 0.36), i=True),
        C((0.88, 0.02), (0.84, 0.18), (0.72, 0.36), i=True),
        L((0.46, 0.84), (0.46, 1.00), i=True), L((0.54, 0.84), (0.54, 1.00), i=True),
        C((0.26, 0.56), (0.40, 0.52), (0.60, 0.58), (0.74, 0.54), i=True, w=0.7),
    ]


@doodle("bone", "ink")
def _bone():
    s = [
        C((0.26, 0.44), (0.20, 0.30), (0.10, 0.30), (0.06, 0.42), (0.12, 0.50), (0.06, 0.58), (0.10, 0.70),
          (0.20, 0.70), (0.26, 0.56), (0.74, 0.56), (0.80, 0.70), (0.90, 0.70), (0.94, 0.58), (0.88, 0.50),
          (0.94, 0.42), (0.90, 0.30), (0.80, 0.30), (0.74, 0.44), closed=True, wash=True),
    ]
    return rot(s, -30)


@doodle("joint", "ink")
def _joint():
    return [
        C((0.34, 0.00), (0.34, 0.28), (0.24, 0.40), (0.26, 0.48), (0.40, 0.48), (0.50, 0.42), (0.60, 0.48),
          (0.74, 0.48), (0.76, 0.40), (0.66, 0.28), (0.66, 0.00), wash=True),
        C((0.24, 0.60), (0.50, 0.56), (0.76, 0.60), (0.70, 0.68), (0.62, 0.74), (0.62, 1.00)),
        C((0.24, 0.60), (0.30, 0.68), (0.38, 0.74), (0.38, 1.00)),
        A(0.50, 0.54, 0.34, 0.18, 120, 240, i=True, w=0.8),
        A(0.50, 0.54, 0.34, 0.18, -60, 60, i=True, w=0.8),
        C((0.30, 0.52), (0.50, 0.50), (0.70, 0.52), i=True, w=0.7),
    ]


@doodle("muscle", "red")
def _muscle():
    s = [
        C((0.18, 0.50), (0.34, 0.28), (0.50, 0.24), (0.66, 0.28), (0.82, 0.50), (0.66, 0.72), (0.50, 0.76),
          (0.34, 0.72), closed=True, wash=True),
        L((0.18, 0.50), (0.02, 0.50), i=True, w=1.2), L((0.82, 0.50), (0.98, 0.50), i=True, w=1.2),
        C((0.26, 0.44), (0.50, 0.34), (0.74, 0.44), i=True, w=0.7),
        C((0.24, 0.50), (0.50, 0.50), (0.76, 0.50), i=True, w=0.7),
        C((0.26, 0.56), (0.50, 0.66), (0.74, 0.56), i=True, w=0.7),
    ]
    return rot(s, -18)


@doodle("neuron", "violet")
def _neuron():
    return [
        C((0.16, 0.30), (0.26, 0.24), (0.34, 0.32), (0.32, 0.44), (0.20, 0.46), (0.12, 0.40), closed=True,
          wash=True),
        DOT(0.23, 0.36, 0.035, i=True),
        C((0.16, 0.30), (0.10, 0.18), (0.04, 0.12), i=True, w=0.8), L((0.10, 0.18), (0.14, 0.06), i=True, w=0.7),
        C((0.26, 0.24), (0.30, 0.12), (0.26, 0.02), i=True, w=0.8),
        C((0.12, 0.40), (0.04, 0.46), (0.00, 0.56), i=True, w=0.8),
        C((0.20, 0.46), (0.18, 0.58), (0.12, 0.66), i=True, w=0.8),
        C((0.33, 0.40), (0.48, 0.50), (0.66, 0.60), (0.84, 0.72)),
        E(0.46, 0.49, 0.06, 0.03, rot=33, i=True, w=0.8),
        E(0.60, 0.57, 0.06, 0.03, rot=30, i=True, w=0.8),
        E(0.74, 0.65, 0.06, 0.03, rot=30, i=True, w=0.8),
        C((0.84, 0.72), (0.92, 0.70), (0.98, 0.66)), C((0.84, 0.72), (0.92, 0.78), (0.96, 0.86)),
        C((0.84, 0.72), (0.86, 0.84), (0.84, 0.94)),
        DOT(0.98, 0.66, 0.02), DOT(0.96, 0.86, 0.02), DOT(0.84, 0.94, 0.02),
    ]


@doodle("nmj", "violet")
def _nmj():
    return [
        C((0.10, 0.00), (0.24, 0.12), (0.36, 0.26), (0.42, 0.34)),
        C((0.42, 0.34), (0.30, 0.42), (0.34, 0.56), (0.50, 0.60), (0.66, 0.56), (0.68, 0.42), (0.56, 0.32),
          (0.42, 0.34), wash=True),
        E(0.44, 0.48, 0.028, i=True, w=0.7), E(0.54, 0.44, 0.028, i=True, w=0.7),
        E(0.56, 0.53, 0.028, i=True, w=0.7), E(0.46, 0.38, 0.024, i=True, w=0.7),
        L((0.04, 0.66), (0.96, 0.66), i=True), L((0.04, 0.96), (0.96, 0.96), i=True),
        C(*wave(0.30, 0.70, 0.66, 0.02, 3), i=True, w=0.8),
        L((0.16, 0.72), (0.16, 0.90), i=True, w=0.6), L((0.84, 0.72), (0.84, 0.90), i=True, w=0.6),
        L((0.24, 0.72), (0.24, 0.90), i=True, w=0.6), L((0.76, 0.72), (0.76, 0.90), i=True, w=0.6),
        DOT(0.44, 0.63, 0.012), DOT(0.52, 0.64, 0.012), DOT(0.60, 0.62, 0.012),
    ]


@doodle("skin", "tan")
def _skin():
    return [
        C(*wave(0.02, 0.98, 0.26, 0.025, 2.5), w=1.1),
        C(*wave(0.02, 0.98, 0.40, 0.03, 4), i=True, w=0.8),
        L((0.02, 0.74), (0.98, 0.74), i=True, w=0.7),
        C((0.40, 0.70), (0.42, 0.50), (0.44, 0.30), (0.50, 0.10), (0.56, 0.00), w=0.9),
        E(0.40, 0.70, 0.04, 0.05, i=True, w=0.8),
        SP(0.76, 0.62, 0.01, 0.06, 2.0, 0, i=True, w=0.75),
        C((0.76, 0.56), (0.76, 0.40), (0.72, 0.27), i=True, w=0.75),
        E(0.16, 0.86, 0.06, 0.05, i=True, w=0.7), E(0.32, 0.88, 0.06, 0.05, i=True, w=0.7),
        E(0.62, 0.86, 0.06, 0.05, i=True, w=0.7), E(0.84, 0.88, 0.06, 0.05, i=True, w=0.7),
    ]


# ---------------------------------------------------------------------------------------------- people
@doodle("fetus", "pink")
def _fetus():
    return [
        E(0.50, 0.50, 0.46, 0.47, i=True, w=0.9),
        E(0.60, 0.30, 0.16, 0.15, wash=True),
        C((0.46, 0.38), (0.32, 0.46), (0.24, 0.62), (0.30, 0.80), (0.48, 0.86), (0.66, 0.80), (0.72, 0.64),
          (0.70, 0.46)),
        C((0.38, 0.72), (0.50, 0.66), (0.62, 0.72), (0.56, 0.80)),
        C((0.56, 0.46), (0.52, 0.56), (0.60, 0.60), i=True, w=0.85),
        A(0.66, 0.30, 0.035, 0.02, 0, 180, i=True, w=0.7),
        C((0.50, 0.66), (0.40, 0.58), (0.30, 0.36), (0.16, 0.30), i=True, w=0.8),
    ]


@doodle("pregnant", "pink")
def _pregnant():
    return [
        E(0.46, 0.11, 0.09, 0.10),
        C((0.46, 0.21), (0.44, 0.28), (0.52, 0.34), (0.54, 0.42), (0.70, 0.52), (0.74, 0.64), (0.64, 0.74),
          (0.52, 0.76)),
        C((0.40, 0.22), (0.36, 0.40), (0.38, 0.60), (0.40, 0.76)),
        C((0.52, 0.76), (0.50, 0.88), (0.52, 1.00)),
        C((0.40, 0.76), (0.40, 0.88), (0.40, 1.00)),
        C((0.42, 0.30), (0.46, 0.46), (0.58, 0.58), (0.68, 0.60), i=True, w=0.85),
        C((0.54, 0.54), (0.62, 0.60), (0.60, 0.68), (0.54, 0.66), i=True, w=0.7),
    ]


@doodle("person", "ink")
def _person():
    return [
        E(0.50, 0.14, 0.11, 0.12),
        L((0.50, 0.26), (0.50, 0.62)),
        L((0.24, 0.48), (0.50, 0.34), (0.76, 0.48)),
        L((0.32, 0.96), (0.50, 0.62), (0.68, 0.96)),
    ]


@doodle("head", "tan")
def _head():
    return [
        C((0.30, 0.94), (0.28, 0.74), (0.14, 0.56), (0.16, 0.30), (0.34, 0.08), (0.58, 0.06), (0.76, 0.18),
          (0.82, 0.36), (0.84, 0.46), (0.92, 0.56), (0.84, 0.60), (0.84, 0.70), (0.80, 0.76), (0.72, 0.78),
          (0.70, 0.94), wash=True),
        E(0.66, 0.38, 0.03, 0.02, i=True, w=0.8),
        C((0.76, 0.68), (0.80, 0.69), i=True, w=0.8),
        C((0.38, 0.42), (0.32, 0.40), (0.30, 0.48), (0.34, 0.56), i=True, w=0.8),
    ]


@doodle("hand", "tan")
def _hand():
    return [
        C((0.30, 1.00), (0.29, 0.80), (0.18, 0.66), (0.06, 0.48), (0.06, 0.40), (0.12, 0.38), (0.22, 0.48),
          (0.30, 0.56),
          (0.30, 0.20), (0.34, 0.16), (0.38, 0.20), (0.40, 0.46), (0.42, 0.10), (0.46, 0.06), (0.50, 0.10),
          (0.52, 0.44), (0.56, 0.12), (0.60, 0.08), (0.64, 0.12), (0.64, 0.46), (0.70, 0.24), (0.74, 0.21),
          (0.78, 0.26), (0.74, 0.62), (0.66, 0.80), (0.66, 1.00), wash=True),
        C((0.40, 0.46), (0.40, 0.52), i=True, w=0.7), C((0.52, 0.44), (0.52, 0.50), i=True, w=0.7),
        C((0.64, 0.46), (0.64, 0.52), i=True, w=0.7),
    ]


# ---------------------------------------------------------------------------------------------- blood
_DROP = ((0.50, 0.04), (0.64, 0.30), (0.78, 0.54), (0.76, 0.78), (0.50, 0.96), (0.24, 0.78), (0.22, 0.54),
         (0.36, 0.30))


@doodle("blood", "red")
def _blood():
    return [C(*_DROP, closed=True, wash=True), C((0.34, 0.62), (0.34, 0.74), (0.42, 0.82), i=True, w=0.8)]


@doodle("water", "sky")
def _water():
    return [C(*_DROP, closed=True, wash=True), C((0.34, 0.62), (0.34, 0.74), (0.42, 0.82), i=True, w=0.8),
            A(0.50, 0.98, 0.40, 0.04, 200, 340, i=True, w=0.7)]


@doodle("rbc", "red")
def _rbc():
    return [
        E(0.42, 0.42, 0.36, 0.36, wash=True),
        E(0.42, 0.42, 0.15, 0.15, i=True, w=0.8),
        C((0.62, 0.84), (0.70, 0.76), (0.80, 0.80), (0.90, 0.76), (0.98, 0.84), (0.90, 0.92), (0.80, 0.88),
          (0.70, 0.92), closed=True, wash=True),
    ]


@doodle("bite cell", "red")
def _bite():
    return [
        A(0.48, 0.50, 0.40, 0.40, 40, 320, w=1.0),
        C((0.79, 0.24), (0.66, 0.30), (0.62, 0.50), (0.66, 0.70), (0.79, 0.76)),
        E(0.40, 0.50, 0.14, 0.14, i=True, w=0.8),
    ]


@doodle("white cell", "violet")
def _wbc():
    return [
        E(0.50, 0.50, 0.42, 0.42),
        E(0.36, 0.44, 0.10, 0.12, wash=True), E(0.52, 0.36, 0.11, 0.10, wash=True),
        E(0.60, 0.54, 0.10, 0.12, wash=True),
        C((0.44, 0.42), (0.47, 0.39), i=True, w=0.8), C((0.57, 0.44), (0.58, 0.47), i=True, w=0.8),
        DOT(0.30, 0.68, 0.018, i=True), DOT(0.44, 0.74, 0.018, i=True), DOT(0.62, 0.76, 0.018, i=True),
        DOT(0.76, 0.40, 0.018, i=True), DOT(0.72, 0.64, 0.018, i=True), DOT(0.30, 0.28, 0.018, i=True),
    ]


@doodle("platelet", "violet")
def _platelet():
    return [
        E(0.30, 0.34, 0.20, 0.12, rot=-15, wash=True),
        DOT(0.26, 0.34, 0.02, i=True), DOT(0.34, 0.32, 0.02, i=True),
        E(0.70, 0.30, 0.16, 0.10, rot=20, wash=True),
        DOT(0.70, 0.30, 0.02, i=True),
        C((0.52, 0.60), (0.58, 0.54), (0.62, 0.62), (0.74, 0.60), (0.70, 0.70), (0.80, 0.78), (0.66, 0.80),
          (0.62, 0.90), (0.54, 0.80), (0.40, 0.84), (0.44, 0.74), (0.34, 0.68), (0.46, 0.66), closed=True,
          wash=True),
        DOT(0.56, 0.72, 0.02, i=True), DOT(0.62, 0.74, 0.02, i=True),
    ]


# ---------------------------------------------------------------------------------------------- microbes, molecules
@doodle("bacterium", "green")
def _bacterium():
    body = [
        C((0.30, 0.38), (0.70, 0.38), (0.80, 0.42), (0.84, 0.50), (0.80, 0.58), (0.70, 0.62), (0.30, 0.62),
          (0.20, 0.58), (0.16, 0.50), (0.20, 0.42), closed=True, wash=True),
        C((0.30, 0.50), (0.38, 0.46), (0.46, 0.54), (0.54, 0.46), (0.62, 0.54), (0.70, 0.50), i=True, w=0.75),
        C((0.16, 0.48), (0.10, 0.42), (0.06, 0.48), (0.00, 0.40), w=0.75),
        C((0.17, 0.53), (0.10, 0.56), (0.06, 0.64), (0.00, 0.62), w=0.75),
        C((0.20, 0.42), (0.16, 0.32), (0.08, 0.30), (0.04, 0.22), w=0.75),
        L((0.40, 0.38), (0.40, 0.32), i=True, w=0.6), L((0.60, 0.38), (0.60, 0.32), i=True, w=0.6),
        L((0.50, 0.62), (0.50, 0.68), i=True, w=0.6), L((0.70, 0.62), (0.72, 0.68), i=True, w=0.6),
    ]
    return rot(body, -12)


@doodle("coccus", "violet")
def _coccus():
    return [E(x, y, 0.13, 0.13, wash=True) for x, y in
            ((0.36, 0.36), (0.62, 0.34), (0.24, 0.60), (0.50, 0.60), (0.76, 0.58), (0.40, 0.84), (0.66, 0.82))]


@doodle("virus", "red")
def _virus():
    out = [E(0.50, 0.50, 0.28, 0.28, wash=True)]
    for k in range(10):
        a = 2 * math.pi * k / 10 + 0.2
        x0, y0 = 0.5 + 0.28 * math.cos(a), 0.5 + 0.28 * math.sin(a)
        x1, y1 = 0.5 + 0.40 * math.cos(a), 0.5 + 0.40 * math.sin(a)
        out.append(L((x0, y0), (x1, y1), w=0.85))
        out.append(DOT(0.5 + 0.43 * math.cos(a), 0.5 + 0.43 * math.sin(a), 0.03))
    out.append(C((0.38, 0.44), (0.46, 0.38), (0.52, 0.48), (0.60, 0.42), (0.62, 0.54), (0.50, 0.60),
                 (0.42, 0.56), i=True, w=0.75))
    return out


@doodle("fungus", "tan")
def _fungus():
    return [
        C((0.06, 0.52), (0.14, 0.24), (0.36, 0.08), (0.64, 0.08), (0.86, 0.24), (0.94, 0.52), closed=True,
          wash=True),
        C((0.40, 0.52), (0.38, 0.72), (0.34, 0.96), (0.66, 0.96), (0.62, 0.72), (0.60, 0.52)),
        L((0.20, 0.52), (0.30, 0.58), (0.44, 0.60), i=True, w=0.7),
        L((0.80, 0.52), (0.70, 0.58), (0.56, 0.60), i=True, w=0.7),
        E(0.32, 0.30, 0.05, 0.04, i=True, w=0.8), E(0.58, 0.22, 0.06, 0.04, i=True, w=0.8),
        E(0.74, 0.38, 0.04, 0.03, i=True, w=0.8),
    ]


@doodle("ribosome", "orange")
def _ribosome():
    return [
        C((0.16, 0.44), (0.14, 0.24), (0.30, 0.08), (0.52, 0.06), (0.74, 0.10), (0.86, 0.26), (0.84, 0.44),
          (0.62, 0.48), (0.50, 0.40), (0.38, 0.48), closed=True, wash=True),
        C((0.24, 0.62), (0.40, 0.58), (0.60, 0.58), (0.76, 0.62), (0.74, 0.80), (0.50, 0.86), (0.26, 0.80),
          closed=True, wash=True),
        C(*wave(0.00, 1.00, 0.53, 0.015, 3.5), i=True, w=0.85),
        L((0.10, 0.53), (0.10, 0.58), i=True, w=0.6), L((0.90, 0.53), (0.90, 0.58), i=True, w=0.6),
        T(0.50, 0.26, "50S", 0.14), T(0.50, 0.73, "30S", 0.11),
        C((0.52, 0.06), (0.56, -0.04), (0.62, -0.08), (0.70, -0.06), i=True, w=0.8),
        DOT(0.56, -0.04, 0.02, i=True), DOT(0.62, -0.08, 0.02, i=True), DOT(0.70, -0.06, 0.02, i=True),
    ]


@doodle("dna", "blue")
def _dna():
    n = 24
    a = [(0.5 + 0.26 * math.sin(2 * math.pi * 2 * j / n), j / n) for j in range(n + 1)]
    b = [(0.5 - 0.26 * math.sin(2 * math.pi * 2 * j / n), j / n) for j in range(n + 1)]
    out = [C(*a), C(*b)]
    for j in range(1, n, 2):
        if abs(a[j][0] - b[j][0]) > 0.12:
            out.append(L(a[j], b[j], i=True, w=0.7))
    return out


@doodle("mrna", "orange")
def _mrna():
    pts = wave(0.10, 0.82, 0.50, 0.07, 2.5)
    out = [E(0.06, 0.50, 0.04, 0.04, wash=True), C(*pts)]
    for j in range(2, len(pts) - 1, 3):
        x, y = pts[j]
        out.append(L((x, y), (x, y + 0.08), i=True, w=0.6))
    out.append(T(0.92, 0.50, "AAA", 0.12))
    return out


@doodle("protein", "teal")
def _protein():
    path = [(0.06, 0.70), (0.18, 0.84), (0.32, 0.80), (0.38, 0.64), (0.30, 0.50), (0.36, 0.36), (0.50, 0.30)]
    out = [C(*path, w=0.8)]
    for x, y in path:
        out.append(E(x, y, 0.035, 0.035, wash=True, w=0.8))
    coil = [(0.50 + 0.03 * math.cos(t) + (t / (2 * math.pi)) * 0.07, 0.30 - 0.07 * math.sin(t) + 0.0)
            for t in (k * math.pi / 6 for k in range(0, 61))]
    coil = [(x, y + (x - 0.50) * 0.10) for x, y in coil]
    out.append(C(*coil, w=0.9))
    return out


@doodle("cell", "mint")
def _cell():
    return [
        C(*blob(0.50, 0.50, 0.44, 0.40, 3, 0.05, 0.6), closed=True, wash=True),
        E(0.42, 0.46, 0.17, 0.15, rot=-10, i=True),
        DOT(0.45, 0.48, 0.025, i=True),
        A(0.42, 0.46, 0.23, 0.21, 20, 150, rot=-10, i=True, w=0.6),
        A(0.42, 0.46, 0.28, 0.26, 40, 130, rot=-10, i=True, w=0.6),
        E(0.74, 0.40, 0.10, 0.05, rot=-30, i=True, w=0.8),
        C((0.67, 0.43), (0.70, 0.38), (0.73, 0.43), (0.76, 0.37), (0.80, 0.39), i=True, w=0.55),
        DOT(0.70, 0.66, 0.015, i=True), DOT(0.24, 0.28, 0.015, i=True), DOT(0.80, 0.56, 0.015, i=True),
    ]


@doodle("mitochondrion", "orange")
def _mito():
    zig = [(0.18 + 0.64 * j / 10, 0.50 + (0.16 if j % 2 else -0.16)) for j in range(11)]
    return rot([E(0.50, 0.50, 0.44, 0.24, wash=True), C(*zig, i=True, w=0.8)], -15)


@doodle("enzyme", "yellow")
def _enzyme():
    return [
        A(0.40, 0.50, 0.34, 0.34, 35, 325),
        L((0.68, 0.30), (0.40, 0.50), (0.68, 0.70)),
        DOT(0.36, 0.30, 0.03, i=True),
        L((0.66, 0.50), (0.84, 0.38), (0.84, 0.62), closed=True, i=True, wash=True),
        L((0.92, 0.44), (1.00, 0.44), i=True, w=0.6), L((0.92, 0.56), (1.00, 0.56), i=True, w=0.6),
    ]


@doodle("receptor", "teal")
def _receptor():
    return [
        L((0.00, 0.62), (1.00, 0.62), i=True), L((0.00, 0.80), (1.00, 0.80), i=True),
        C((0.40, 0.92), (0.40, 0.60), (0.36, 0.44), (0.30, 0.34), (0.38, 0.30), (0.50, 0.46), (0.62, 0.30),
          (0.70, 0.34), (0.64, 0.44), (0.60, 0.60), (0.60, 0.92), closed=True, wash=True),
        E(0.50, 0.14, 0.08, 0.08),
        L((0.50, 0.24), (0.50, 0.32), i=True, w=0.7),
    ]


# ---------------------------------------------------------------------------------------------- equipment
@doodle("pill", "sky")
def _pill():
    return [
        E(0.50, 0.42, 0.40, 0.22, wash=True),
        C((0.10, 0.42), (0.10, 0.54), (0.30, 0.70), (0.70, 0.70), (0.90, 0.54), (0.90, 0.42)),
        L((0.22, 0.34), (0.78, 0.50), i=True, w=0.8),
    ]


@doodle("capsule", "orange")
def _capsule():
    s = [
        C((0.50, 0.36), (0.24, 0.36), (0.12, 0.42), (0.10, 0.50), (0.12, 0.58), (0.24, 0.64), (0.50, 0.64),
          closed=True, wash=True),
        C((0.50, 0.36), (0.76, 0.36), (0.88, 0.42), (0.90, 0.50), (0.88, 0.58), (0.76, 0.64), (0.50, 0.64)),
        C((0.62, 0.42), (0.78, 0.42), i=True, w=0.7),
    ]
    return rot(s, -35)


@doodle("syringe", "sky")
def _syringe():
    s = [
        L((0.30, 0.40), (0.72, 0.40), (0.72, 0.60), (0.30, 0.60), closed=True, wash=True),
        L((0.30, 0.50), (0.10, 0.50), w=1.1), L((0.10, 0.40), (0.10, 0.60), w=1.2),
        L((0.26, 0.36), (0.26, 0.64), i=True),
        L((0.72, 0.46), (0.78, 0.46), (0.78, 0.54), (0.72, 0.54), i=True),
        L((0.78, 0.50), (0.98, 0.50), i=True, w=0.7),
        L((0.42, 0.40), (0.42, 0.48), i=True, w=0.6), L((0.52, 0.40), (0.52, 0.48), i=True, w=0.6),
        L((0.62, 0.40), (0.62, 0.48), i=True, w=0.6),
    ]
    return rot(s, -32)


@doodle("iv bag", "sky")
def _ivbag():
    return [
        C((0.26, 0.10), (0.74, 0.10), (0.78, 0.20), (0.78, 0.52), (0.64, 0.64), (0.36, 0.64), (0.22, 0.52),
          (0.22, 0.20), closed=True, wash=True),
        E(0.50, 0.04, 0.05, 0.03, i=True, w=0.8),
        C(*wave(0.26, 0.74, 0.28, 0.012, 2), i=True, w=0.7),
        L((0.46, 0.64), (0.46, 0.76), (0.54, 0.76), (0.54, 0.64), i=True),
        C((0.50, 0.76), (0.50, 0.88), (0.62, 0.94), (0.78, 0.92), (0.88, 1.00), i=True, w=0.8),
        L((0.32, 0.40), (0.40, 0.40), i=True, w=0.6), L((0.32, 0.48), (0.40, 0.48), i=True, w=0.6),
    ]


@doodle("stethoscope", "ink")
def _stetho():
    return [
        DOT(0.22, 0.04, 0.025, i=True), DOT(0.58, 0.04, 0.025, i=True),
        C((0.22, 0.04), (0.24, 0.24), (0.40, 0.40)),
        C((0.58, 0.04), (0.56, 0.24), (0.40, 0.40)),
        C((0.40, 0.40), (0.40, 0.66), (0.48, 0.84), (0.66, 0.86), (0.76, 0.70), (0.76, 0.56)),
        E(0.76, 0.48, 0.09, 0.09, wash=True),
        E(0.76, 0.48, 0.04, 0.04, i=True, w=0.7),
    ]


@doodle("thermometer", "red")
def _thermo():
    return [
        C((0.44, 0.76), (0.44, 0.10), (0.50, 0.04), (0.56, 0.10), (0.56, 0.76)),
        E(0.50, 0.84, 0.11, 0.11, wash=True),
        L((0.50, 0.80), (0.50, 0.36), w=1.4),
        L((0.58, 0.20), (0.64, 0.20), i=True, w=0.6), L((0.58, 0.32), (0.64, 0.32), i=True, w=0.6),
        L((0.58, 0.44), (0.64, 0.44), i=True, w=0.6), L((0.58, 0.56), (0.64, 0.56), i=True, w=0.6),
    ]


@doodle("microscope", "ink")
def _microscope():
    return [
        L((0.18, 0.94), (0.82, 0.94), (0.82, 0.86), (0.18, 0.86), closed=True, wash=True),
        C((0.66, 0.86), (0.74, 0.62), (0.70, 0.42), (0.58, 0.30)),
        L((0.28, 0.62), (0.70, 0.62), i=True),
        L((0.36, 0.08), (0.52, 0.04), (0.62, 0.40), (0.48, 0.44), closed=True, wash=True),
        L((0.49, 0.44), (0.46, 0.54), (0.54, 0.52), (0.55, 0.42), i=True, w=0.8),
        L((0.34, 0.02), (0.54, -0.04), i=True, w=1.1),
        E(0.70, 0.50, 0.04, 0.04, i=True, w=0.8),
    ]


# ---------------------------------------------------------------------------------------------- symbols
@doodle("sun", "yellow")
def _sun():
    out = [E(0.50, 0.50, 0.22, 0.22, wash=True)]
    for k in range(8):
        a = 2 * math.pi * k / 8
        out.append(L((0.5 + 0.30 * math.cos(a), 0.5 + 0.30 * math.sin(a)),
                     (0.5 + 0.44 * math.cos(a), 0.5 + 0.44 * math.sin(a)), w=0.9))
    return out


@doodle("flame", "orange")
def _flame():
    return [
        C((0.50, 0.96), (0.22, 0.88), (0.16, 0.62), (0.30, 0.40), (0.42, 0.30), (0.46, 0.04), (0.62, 0.24),
          (0.76, 0.42), (0.84, 0.64), (0.78, 0.88), closed=True, wash=True),
        C((0.50, 0.90), (0.36, 0.84), (0.36, 0.68), (0.48, 0.52), (0.56, 0.66), (0.64, 0.74), (0.62, 0.86),
          closed=True, i=True, w=0.8),
    ]


@doodle("lightning", "yellow")
def _lightning():
    return [L((0.58, 0.02), (0.22, 0.56), (0.48, 0.56), (0.36, 0.98), (0.80, 0.40), (0.54, 0.40), (0.70, 0.02),
              closed=True, wash=True)]


@doodle("clock", "ink")
def _clock():
    out = [E(0.50, 0.50, 0.44, 0.44, wash=True)]
    for k in range(12):
        a = 2 * math.pi * k / 12
        r0 = 0.34 if k % 3 else 0.30
        out.append(L((0.5 + r0 * math.cos(a), 0.5 + r0 * math.sin(a)),
                     (0.5 + 0.39 * math.cos(a), 0.5 + 0.39 * math.sin(a)), i=True, w=0.6))
    out += [L((0.50, 0.50), (0.50, 0.20), w=1.1), L((0.50, 0.50), (0.70, 0.58), w=1.1), DOT(0.50, 0.50, 0.025)]
    return out


@doodle("magnifier", "sky")
def _magnifier():
    return [E(0.40, 0.40, 0.28, 0.28, wash=True), L((0.60, 0.60), (0.92, 0.92), w=2.0),
            A(0.40, 0.40, 0.19, 0.19, 190, 260, i=True, w=0.8)]


@doodle("warning", "orange")
def _warning():
    return [L((0.50, 0.06), (0.96, 0.88), (0.04, 0.88), closed=True, wash=True),
            L((0.50, 0.34), (0.50, 0.64), i=True, w=1.3), DOT(0.50, 0.76, 0.035, i=True)]


@doodle("check", "green")
def _check():
    return [E(0.50, 0.50, 0.44, 0.44, wash=True), L((0.28, 0.52), (0.44, 0.68), (0.74, 0.32), w=1.4)]


@doodle("cross", "red")
def _cross():
    return [L((0.16, 0.16), (0.84, 0.84), w=1.5), L((0.84, 0.16), (0.16, 0.84), w=1.5)]


@doodle("arrow", "ink")
def _arrow():
    return [L((0.04, 0.42), (0.60, 0.42), (0.60, 0.24), (0.96, 0.50), (0.60, 0.76), (0.60, 0.58), (0.04, 0.58),
              closed=True, wash=True)]


@doodle("ecg", "green")
def _ecg():
    pts = [(0.00, 0.60), (0.10, 0.60), (0.14, 0.54), (0.18, 0.60), (0.24, 0.60), (0.27, 0.68), (0.31, 0.10),
           (0.35, 0.80), (0.38, 0.60), (0.46, 0.60), (0.52, 0.50), (0.58, 0.60), (0.66, 0.60), (0.70, 0.54),
           (0.74, 0.60), (0.78, 0.60), (0.81, 0.68), (0.85, 0.10), (0.89, 0.80), (0.92, 0.60), (1.00, 0.60)]
    return [L(*pts)]


# ============================================================================================ names
ALIASES = {
    "kidneys": "kidney", "renal": "kidney", "nephron": "kidney", "nephrotoxic": "kidney",
    "nephrotoxicity": "kidney", "aki": "kidney", "renal failure": "kidney",
    "ears": "ear", "ototoxic": "ear", "ototoxicity": "ear", "hearing": "ear", "hearing loss": "ear",
    "deafness": "ear", "tinnitus": "ear", "vestibular": "cochlea", "inner ear": "cochlea",
    "eyes": "eye", "vision": "eye", "retina": "eye", "ocular": "eye",
    "brain": "brain", "cns": "brain", "neurotoxic": "brain", "neurotoxicity": "brain", "seizure": "brain",
    "seizures": "brain", "cerebral": "brain",
    "hearts": "heart", "cardiac": "heart", "cardiotoxic": "heart", "cardiotoxicity": "heart",
    "cardiomyopathy": "heart", "arrhythmia": "ecg", "qt prolongation": "ecg", "qt": "ecg",
    "lung": "lungs", "pulmonary": "lungs", "pulmonary fibrosis": "lungs", "respiratory": "lungs",
    "hepatic": "liver", "hepatotoxic": "liver", "hepatotoxicity": "liver", "hepatitis": "liver",
    "gastric": "stomach", "gi": "stomach", "nausea": "stomach", "gi upset": "stomach", "ulcer": "stomach",
    "bowel": "intestine", "gut": "intestine", "colon": "intestine", "intestines": "intestine",
    "diarrhea": "intestine", "diarrhoea": "intestine",
    "pancreatitis": "pancreas", "insulin": "pancreas",
    "urinary bladder": "bladder", "cystitis": "bladder", "urine": "bladder", "hemorrhagic cystitis": "bladder",
    "bones": "bone", "osteoporosis": "bone", "fracture": "bone", "skeleton": "bone",
    "joints": "joint", "arthritis": "joint", "knee": "joint", "arthralgia": "joint", "cartilage": "joint",
    "tendon": "joint", "tendon rupture": "joint", "tendinopathy": "joint",
    "muscles": "muscle", "myopathy": "muscle", "rhabdomyolysis": "muscle", "myalgia": "muscle",
    "nerve": "neuron", "nerves": "neuron", "neuron": "neuron", "neurone": "neuron", "neuropathy": "neuron",
    "peripheral neuropathy": "neuron", "axon": "neuron",
    "neuromuscular junction": "nmj", "neuromuscular blockade": "nmj", "neuromuscular block": "nmj",
    "neuromuscular": "nmj", "synapse": "nmj", "paralysis": "nmj",
    "rash": "skin", "dermatitis": "skin", "skin rash": "skin", "photosensitivity": "sun",
    "baby": "fetus", "foetus": "fetus", "embryo": "fetus", "teratogenic": "fetus", "teratogen": "fetus",
    "teratogenicity": "fetus", "fetal": "fetus", "fetal harm": "fetus",
    "pregnancy": "pregnant", "pregnant belly": "pregnant", "pregnant woman": "pregnant",
    "blood drop": "blood", "bleeding": "blood", "hemorrhage": "blood", "haemorrhage": "blood",
    "red blood cell": "rbc", "red cell": "rbc", "erythrocyte": "rbc", "red blood cells": "rbc", "anemia": "rbc",
    "anaemia": "rbc", "hemolysis": "bite cell", "haemolysis": "bite cell", "hemolytic": "bite cell",
    "bite cells": "bite cell", "g6pd": "bite cell",
    "white blood cell": "white cell", "wbc": "white cell", "leukocyte": "white cell", "neutrophil": "white cell",
    "neutropenia": "white cell", "agranulocytosis": "white cell", "leukopenia": "white cell",
    "platelets": "platelet", "thrombocytopenia": "platelet", "clot": "platelet", "thrombocyte": "platelet",
    "bacteria": "bacterium", "bacillus": "bacterium", "rod": "bacterium", "e coli": "bacterium", "microbe": "bacterium",
    "cocci": "coccus", "staph": "coccus", "staphylococcus": "coccus", "streptococcus": "coccus", "strep": "coccus",
    "viruses": "virus", "viral": "virus", "covid": "virus", "coronavirus": "virus",
    "fungi": "fungus", "mushroom": "fungus", "yeast": "fungus", "candida": "fungus", "mold": "fungus",
    "ribosomes": "ribosome", "30s": "ribosome", "50s": "ribosome", "70s": "ribosome", "80s": "ribosome",
    "protein synthesis": "ribosome", "translation": "ribosome",
    "double helix": "dna", "gene": "dna", "genes": "dna", "chromosome": "dna", "mutagenic": "dna",
    "rna": "mrna", "messenger rna": "mrna", "transcription": "mrna",
    "protein chain": "protein", "peptide": "protein", "polypeptide": "protein", "amino acids": "protein",
    "proteins": "protein",
    "cells": "cell", "mitochondria": "mitochondrion", "mito": "mitochondrion",
    "enzymes": "enzyme", "pac man": "enzyme", "pacman": "enzyme", "enzyme inhibition": "enzyme",
    "receptors": "receptor", "binding": "receptor", "ligand": "receptor",
    "pills": "pill", "tablet": "pill", "drug": "pill", "medicine": "pill", "medication": "pill", "oral": "pill",
    "capsules": "capsule",
    "needle": "syringe", "injection": "syringe", "im": "syringe", "vaccine": "syringe",
    "iv": "iv bag", "drip": "iv bag", "infusion": "iv bag", "ivbag": "iv bag", "fluids": "iv bag",
    "fever": "thermometer", "temperature": "thermometer", "pyrexia": "thermometer",
    "lab": "microscope", "histology": "microscope",
    "patient": "person", "human": "person", "man": "person", "woman": "person", "people": "person",
    "face": "head", "headache": "head",
    "hands": "hand",
    "heat": "flame", "fire": "flame", "burn": "flame", "inflammation": "flame",
    "drop": "water", "water drop": "water", "dehydration": "water", "fluid": "water",
    "zap": "lightning", "electric": "lightning", "shock": "lightning", "bolt": "lightning",
    "time": "clock", "half life": "clock", "duration": "clock",
    "search": "magnifier", "magnifying glass": "magnifier", "look": "magnifier",
    "warn": "warning", "caution": "warning", "danger": "warning", "toxicity": "warning", "toxic": "warning",
    "tick": "check", "yes": "check", "ok": "check", "safe": "check",
    "x": "cross", "no": "cross", "contraindicated": "cross",
    "heart rate": "ecg", "heart rate line": "ecg", "ekg": "ecg", "heartbeat": "ecg", "pulse": "ecg",
}

# word stems for names nothing above matches ("nephrotoxicity of X", "severe ototoxic effects" ...): first hit wins
STEMS = [
    ("neuromuscular", "nmj"), ("nephro", "kidney"), ("renal", "kidney"), ("kidney", "kidney"),
    ("oto", "ear"), ("cochlea", "cochlea"), ("ear", "ear"), ("hearing", "ear"),
    ("hepat", "liver"), ("liver", "liver"), ("cardi", "heart"), ("heart", "heart"),
    ("terato", "fetus"), ("fetus", "fetus"), ("foet", "fetus"), ("pregnan", "pregnant"),
    ("neuro", "neuron"), ("nerve", "neuron"), ("brain", "brain"), ("cereb", "brain"),
    ("pulmon", "lungs"), ("lung", "lungs"), ("gastr", "stomach"), ("stomach", "stomach"),
    ("intestin", "intestine"), ("bowel", "intestine"), ("pancrea", "pancreas"), ("bladder", "bladder"),
    ("osteo", "bone"), ("bone", "bone"), ("arthr", "joint"), ("joint", "joint"), ("tendon", "joint"),
    ("myo", "muscle"), ("muscle", "muscle"), ("derm", "skin"), ("skin", "skin"),
    ("hemoly", "bite cell"), ("haemoly", "bite cell"), ("bite", "bite cell"), ("erythro", "rbc"),
    ("red cell", "rbc"), ("anemi", "rbc"), ("anaemi", "rbc"), ("leuk", "white cell"), ("neutro", "white cell"),
    ("white", "white cell"), ("thrombo", "platelet"), ("platelet", "platelet"), ("bleed", "blood"),
    ("blood", "blood"), ("bacteri", "bacterium"), ("cocc", "coccus"), ("vir", "virus"), ("fung", "fungus"),
    ("ribosom", "ribosome"), ("dna", "dna"), ("rna", "mrna"), ("protein", "protein"), ("peptid", "protein"),
    ("mitochond", "mitochondrion"), ("enzym", "enzyme"), ("receptor", "receptor"), ("cell", "cell"),
    ("capsul", "capsule"), ("pill", "pill"), ("tablet", "pill"), ("syring", "syringe"), ("inject", "syringe"),
    ("infus", "iv bag"), ("stetho", "stethoscope"), ("thermo", "thermometer"), ("fever", "thermometer"),
    ("microscop", "microscope"), ("eye", "eye"), ("ocul", "eye"), ("retin", "eye"), ("optic", "eye"),
    ("photo", "sun"), ("sun", "sun"), ("flame", "flame"), ("fire", "flame"), ("water", "water"),
    ("lightning", "lightning"), ("clock", "clock"), ("warn", "warning"), ("toxic", "warning"),
    ("ecg", "ecg"), ("ekg", "ecg"), ("arrhythm", "ecg"), ("person", "person"), ("head", "head"), ("hand", "hand"),
]


def _norm(name):
    s = str(name or "").strip().lower()
    for ch in "-_/.,;:'\"()":
        s = s.replace(ch, " ")
    return " ".join(s.split())


def resolve(name):
    """The library name for name (an alias, a plural, a word that contains a known stem), or None."""
    s = _norm(name)
    if not s:
        return None
    if s in D:
        return s
    if s in ALIASES:
        return ALIASES[s]
    for cut in ("es", "s"):
        if s.endswith(cut) and s[:-len(cut)] in D:
            return s[:-len(cut)]
        if s.endswith(cut) and s[:-len(cut)] in ALIASES:
            return ALIASES[s[:-len(cut)]]
    for stem, key in STEMS:
        if len(stem) <= 3:   # short stems ("ear", "eye", "dna", "oto", "vir") only at the start of a word
            if any(w.startswith(stem) for w in s.split()):
                return key
        elif stem in s:
            return key
    return None


def default_tone(name):
    key = resolve(name)
    return D[key][0] if key else "ink"


# ============================================================================================ drawing by hand
def _seed(*parts):
    return zlib.crc32("|".join(str(p) for p in parts).encode())


def catmull(pts, closed=False, step=3.0):
    """A Catmull-Rom curve through pts (the same curve as HeyClicky's engine `catmull`), sampled about every
    `step` pixels."""
    pts = [tuple(p) for p in pts]
    if len(pts) < 2:
        return pts[:]
    if len(pts) == 2 and not closed:
        return densify(pts, step * 2)
    P = [pts[-1]] + pts + [pts[0], pts[1]] if closed else [pts[0]] + pts + [pts[-1]]
    out = []
    for i in range(1, len(P) - 2):
        p0, p1, p2, p3 = P[i - 1], P[i], P[i + 1], P[i + 2]
        n = max(2, min(40, int(math.ceil(math.dist(p1, p2) / step))))
        for s in range(n):
            t = s / n
            t2, t3 = t * t, t * t * t
            out.append(tuple(0.5 * (2 * p1[k] + (-p0[k] + p2[k]) * t + (2 * p0[k] - 5 * p1[k] + 4 * p2[k] - p3[k]) * t2
                                    + (-p0[k] + 3 * p1[k] - 3 * p2[k] + p3[k]) * t3) for k in (0, 1)))
    out.append(pts[0] if closed else pts[-1])
    return out


def densify(pts, step=6.0):
    out = [tuple(pts[0])]
    for a, b in zip(pts, pts[1:]):
        n = max(1, int(math.ceil(math.dist(a, b) / step)))
        for s in range(1, n + 1):
            out.append((a[0] + (b[0] - a[0]) * s / n, a[1] + (b[1] - a[1]) * s / n))
    return out


def hand_segments(pts, closed, rng, amt=1.0):
    """Straight edges drawn by hand: each bows once a little to one side (HeyClicky's handSegments)."""
    src = list(pts) + ([pts[0]] if closed else [])
    out = [src[0]]
    for a, b in zip(src, src[1:]):
        L = math.dist(a, b)
        n = max(2, int(math.ceil(L / 5)))
        bow = (rng.random() - 0.5) * min(3.2, L * 0.03) * amt
        nx, ny = -(b[1] - a[1]) / (L or 1), (b[0] - a[0]) / (L or 1)
        for s in range(1, n + 1):
            t = s / n
            k = math.sin(math.pi * t) * bow
            out.append((a[0] + (b[0] - a[0]) * t + nx * k, a[1] + (b[1] - a[1]) * t + ny * k))
    return out


def ellipse_pts(cx, cy, rx, ry, rot_deg, rng, wobble=1.0, overshoot=True, a0=None, a1=None):
    """A hand-drawn ellipse (or arc a0..a1 degrees): the radius breathes a little; a full one overshoots its
    start (HeyClicky's ellipsePts)."""
    full = a0 is None
    if full:
        start = rng.random() * 2 * math.pi
        span = 2 * math.pi * (1.06 if overshoot else 1.0)
    else:
        start, span = math.radians(a0), math.radians(a1 - a0)
    n = max(16, int(abs(span) / (2 * math.pi) * max(28, (rx + ry) / 2.2)))
    p1, p2 = rng.random() * 6, rng.random() * 6
    rr = math.radians(rot_deg)
    out = []
    for i in range(n + 1):
        a = start + span * i / n
        k = 1 + wobble * (0.018 * math.sin(a * 2 + p1) + 0.012 * math.sin(a * 3 + p2))
        if full and overshoot:
            k += 0.02 * wobble * i / n
        x, y = math.cos(a) * rx * k, math.sin(a) * ry * k
        out.append((cx + x * math.cos(rr) - y * math.sin(rr), cy + x * math.sin(rr) + y * math.cos(rr)))
    return out


def _unit_pts(s):
    """Rough unit-space points of a stroke (for the doodle's bounding box)."""
    if s.k in ("c", "l"):
        return list(s.a[0])
    if s.k == "e":
        x, y, rx, ry, r = s.a
        return _ellipse_raw(x, y, rx, ry, r, 0, 360)
    if s.k == "a":
        x, y, rx, ry, a0, a1, r = s.a
        return _ellipse_raw(x, y, rx, ry, r, a0, a1)
    if s.k == "s":
        return _spiral_raw(*s.a)
    if s.k == "d":
        x, y, r = s.a
        return [(x - r, y - r), (x + r, y + r)]
    if s.k == "t":
        x, y, w, size = s.a
        half = size * 0.3 * len(w)
        return [(x - half, y - size / 2), (x + half, y + size / 2)]
    return []


def _ellipse_raw(cx, cy, rx, ry, rot_deg, a0, a1, n=36):
    rr = math.radians(rot_deg)
    out = []
    for i in range(n + 1):
        a = math.radians(a0 + (a1 - a0) * i / n)
        x, y = math.cos(a) * rx, math.sin(a) * ry
        out.append((cx + x * math.cos(rr) - y * math.sin(rr), cy + x * math.sin(rr) + y * math.cos(rr)))
    return out


def _spiral_raw(cx, cy, r0, r1, turns, a0, n=None):
    n = n or max(24, int(turns * 36))
    out = []
    for i in range(n + 1):
        t = i / n
        a = math.radians(a0) + 2 * math.pi * turns * t
        r = r0 + (r1 - r0) * t
        out.append((cx + r * math.cos(a), cy + r * math.sin(a)))
    return out


def bbox(strokes):
    xs, ys = [], []
    for s in strokes:
        for x, y in _unit_pts(s):
            xs.append(x)
            ys.append(y)
    if not xs:
        return (0.0, 0.0, 1.0, 1.0)
    return (min(xs), min(ys), max(xs), max(ys))


def fit(strokes, rect, pad=0.06):
    """(scale, ox, oy) that maps the doodle's unit bounding box into rect (x, y, w, h), aspect kept, centred."""
    x, y, w, h = rect
    bx0, by0, bx1, by1 = bbox(strokes)
    bw, bh = max(bx1 - bx0, 1e-3), max(by1 - by0, 1e-3)
    iw, ih = w * (1 - 2 * pad), h * (1 - 2 * pad)
    s = min(iw / bw, ih / bh)
    ox = x + (w - bw * s) / 2 - bx0 * s
    oy = y + (h - bh * s) / 2 - by0 * s
    return s, ox, oy


def _draw(strokes, rect, rng, wobble=1.0, pad=0.06):
    s, ox, oy = fit(strokes, rect, pad)

    def P(q):
        return (ox + q[0] * s, oy + q[1] * s)
    size = min(rect[2], rect[3])
    jit = max(0.4, 0.008 * size) * wobble   # control points land up to this far off (pixels)

    def J(q):
        return (q[0] + (rng.random() * 2 - 1) * jit, q[1] + (rng.random() * 2 - 1) * jit)
    out = []
    for st in strokes:
        if st.k == "c":
            pts, closed = st.a
            ctrl = [J(P(q)) for q in pts]
            if closed and len(ctrl) > 2:
                line = catmull(ctrl, True)
            else:
                line = catmull(ctrl, False)
            out.append({"kind": "line", "pts": line, "ink": st.ink, "wash": st.wash and closed, "w": st.w})
        elif st.k == "l":
            pts, closed = st.a
            ctrl = [J(P(q)) for q in pts]
            line = hand_segments(ctrl, closed, rng, wobble) if len(ctrl) > 1 else ctrl
            out.append({"kind": "line", "pts": line, "ink": st.ink, "wash": st.wash and closed, "w": st.w})
        elif st.k == "e":
            x, y, rx, ry, r = st.a
            cx, cy = J(P((x, y)))
            line = ellipse_pts(cx, cy, rx * s, ry * s, r, rng, wobble)
            out.append({"kind": "line", "pts": line, "ink": st.ink, "wash": st.wash, "w": st.w})
        elif st.k == "a":
            x, y, rx, ry, a0, a1, r = st.a
            cx, cy = J(P((x, y)))
            line = ellipse_pts(cx, cy, rx * s, ry * s, r, rng, wobble, False, a0, a1)
            out.append({"kind": "line", "pts": line, "ink": st.ink, "wash": False, "w": st.w})
        elif st.k == "s":
            x, y, r0, r1, tu, a0 = st.a
            raw = _spiral_raw(x, y, r0, r1, tu, a0)
            ph = rng.random() * 6
            line = []
            for j, q in enumerate(raw):
                px, py = P(q)
                k = 0.5 * jit * math.sin(j * 0.35 + ph)
                line.append((px + k, py - k))
            out.append({"kind": "line", "pts": line, "ink": st.ink, "wash": False, "w": st.w})
        elif st.k == "d":
            x, y, r = st.a
            out.append({"kind": "dot", "c": J(P((x, y))), "r": max(1.6, r * s), "ink": st.ink})
        elif st.k == "t":
            x, y, w, size_u = st.a
            out.append({"kind": "text", "at": P((x, y)), "s": w, "px": max(10.0, size_u * s), "ink": st.ink})
    return out


def render(name, rect, wobble=1.0, seed=None):
    """The pixel-space parts of doodle `name` fitted into rect (x, y, w, h), drawn by hand; None when the name
    is not in the library (the caller draws its labelled-box fallback)."""
    key = resolve(name)
    if key is None:
        return None
    rng = random.Random(_seed(key, seed if seed is not None else ""))
    return _draw(D[key][1], rect, rng, wobble)


MAX_PATHS, MAX_PTS, MAX_TOTAL = 16, 80, 480


def freehand(paths, rect, wobble=1.0, seed=0):
    """A sketch the model invents: paths [[[x, y], ...], ...] in 0-1000 over rect (x, y, w, h). Points are
    capped (MAX_PATHS paths, MAX_PTS each, MAX_TOTAL in all), clamped to the box and smoothed with Catmull-Rom;
    a path that ends where it starts is closed. Returns parts like render()."""
    x, y, w, h = rect
    rng = random.Random(_seed("freehand", seed))
    size = min(w, h)
    jit = max(0.3, 0.004 * size) * wobble
    out, total = [], 0
    for path in (paths or [])[:MAX_PATHS]:
        if not isinstance(path, (list, tuple)):
            continue
        pts = []
        for q in path[:MAX_PTS]:
            try:
                px, py = float(q[0]), float(q[1])
            except (TypeError, ValueError, IndexError):
                continue
            if not (math.isfinite(px) and math.isfinite(py)):
                continue
            px, py = min(max(px, 0.0), 1000.0), min(max(py, 0.0), 1000.0)
            pts.append((x + px / 1000 * w + (rng.random() * 2 - 1) * jit, y + py / 1000 * h + (rng.random() * 2 - 1) * jit))
        if total + len(pts) > MAX_TOTAL:
            pts = pts[:MAX_TOTAL - total]
        if not pts:
            continue
        total += len(pts)
        if len(pts) == 1:
            out.append({"kind": "dot", "c": pts[0], "r": 2.2, "ink": False})
            continue
        closed = len(pts) > 2 and math.dist(pts[0], pts[-1]) < 0.03 * size
        if closed:
            pts = pts[:-1]
        line = catmull(pts, closed)
        line = [(min(max(px, x), x + w), min(max(py, y), y + h)) for px, py in line]
        out.append({"kind": "line", "pts": line, "ink": False, "wash": False, "w": 1.0})
        if total >= MAX_TOTAL:
            break
    return out


def names():
    return sorted(D)
