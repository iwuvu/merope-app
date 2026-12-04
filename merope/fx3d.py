"""Merope's small software 3D renderer for the `figure` mark (no Qt 3D in PySide6 Essentials).

HeyClicky draws 3D in two looks: `figure()` parts in a lit "studio" look (PBR materials, key + rim light, shadow
map, ambient occlusion, ground contact shadow, glass) and `scene3d()` in an inked "illustrated" look (marker
colours, ink outline and seams, hatched cut faces). Every part is a procedural recipe (no asset meshes); parts grow
in beat by beat with the voice, the stage turns on its own, parts spin/bob/orbit/follow a path/pulse, tick()
scripts pose them every frame, and labels sit on paper flags at the end of leader capsules
(findings/5-ink-drawing.md 2.3, findings/10-3d.md). This module re-creates that behaviour on the CPU:

- procedural meshes: box, sphere (dome), cylinder (frustum, open), cone, torus, capsule, plane, ring, arrow (unit,
  or a flow arrow through points), tube (hollow cylinder), lathe (a profile revolved), pipe (a tube along a smooth
  curve), spring (helix), gear, extrude (a polygon pushed into depth), poly (platonic solids), blob (an organic
  lump), surface (a height field y = f(u, v)) and group (an empty parent);
- placement: pos/at, rot, axis, from/to, parents (groups), copies in a row, `around` an axis, `mirror`, `cut`;
- materials (`mat`): steel, alu, titanium, chrome, brass, copper, gold, iron, black, rubber, glass, water, wood,
  ceramic, paper, gloss, paint, plastic, soft, matte, metal, glow (with ":tint"); colour names are real tones;
- a perspective camera that frames the whole figure (motions included) and turns slowly; tilt, turn, zoom, fov,
  spin speed and swing, tweened when a later mark changes them;
- motions spin/bob/orbit/path/pulse, glides (`move`), and `tick` expressions in t evaluated per frame (8 ms budget);
- growth scheduled across the spoken line (`beat` numbers group parts), later marks with the same `id` add parts;
- painter's-algorithm depth sort (numpy: transform, normals, culling, shading and projection are vectorised; only
  the final QPainter polygon loop is Python), <= 3200 triangles per figure;
- "studio": hemisphere ambient, wrapped key, GGX-ish spec, procedural softbox environment for metals, fresnel glass,
  starlight rim, ambient-occlusion-ish darkening and per-part projected ground shadows;
  "illustrated": three flat marker bands, hatching on the shadow side and cut faces, night ink outline.

Pure numpy except the render functions (QPainter). Coordinates: x right, y up, z towards the viewer.
"""
import ast
import math
import re
import time

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QImage, QPainter, QPainterPath, QPen, QPixmap, QPolygonF, QRadialGradient

from . import brand

TRI_CAP = 3200          # triangles per figure (after the detail fit below), CPU renderer
TRI_CAP_GPU = 90000     # ... and on the GPU (fx3d_gl): smooth curves, no facets
DETAIL_GPU = 2.6
MAX_PARTS = 48          # parts as written
MAX_PLACED = 160        # parts after copies / around / mirror
FPS = 30.0              # a turning figure re-renders at most this often
BUDGET_MS = 8.0         # per-frame target (tick scripts are switched off past it)
SHAPES = ("raw", "box", "sphere", "cylinder", "cone", "torus", "capsule", "plane", "arrow", "tube", "lathe", "pipe",
          "spring", "gear", "extrude", "poly", "blob", "surface", "washer", "group")
ALIASES = {"cube": "box", "ball": "sphere", "cyl": "cylinder", "rod": "cylinder", "disc": "cylinder",
           "disk": "cylinder", "pyramid": "cone", "donut": "torus", "pill": "capsule", "quad": "plane",
           "floor": "plane", "hose": "pipe", "wire": "pipe", "curve": "pipe", "helix": "spring", "coil": "spring",
           "cog": "gear", "prism": "extrude", "gem": "poly", "crystal": "poly", "rock": "blob", "cloud": "blob",
           "cell": "blob", "terrain": "surface", "sheet": "surface", "annulus": "washer", "flat ring": "washer",
           "empty": "group", "pivot": "group", "vase": "lathe", "hollow": "tube"}
# torus for "ring" keeps older programs (orbits) working; a flat ring is "washer" ("annulus")
ALIASES["ring"] = "torus"
ABSOLUTE = ("lathe", "pipe", "spring", "gear", "extrude", "raw")   # built in world units (size, if given, fits the bbox)
SMOOTH = ("sphere", "capsule", "torus", "pipe", "spring", "blob", "surface", "lathe")   # no ink creases inside
STANDS_ALONG = {"gear": (0, 0, 1), "extrude": (0, 0, 1)}  # natural axis (others: y)
MOTIONS = ("none", "spin", "bob", "orbit", "path", "pulse")
# parts without a colour take these in turn (Merope's palette as solid materials: starlight, mist, a soft violet
# and a soft cyan; gold is left for the one thing the model wants to point out)
PART_COLORS = [brand.STARLIGHT, "#C9D6F5", "#B7A6FF", "#8FE3FF", "#F4F8FF", "#7F96E8"]
INK_RGB = (0.055, 0.067, 0.16)   # the illustrated outline: night ink
GROW = dict(lead=0.3, step=0.2, dur=0.62, hop=0.14, copy=0.035)
FOCUS = dict(secs=0.5, lift=0.18, glow=0.35, fade=0.6, grey=0.55)   # "highlight": lit parts, the rest fade back
TURN = dict(yaw0=-28.0, period=26.0, tilt=18.0, fov=34.0, swing=32.0)
USER_VIEW = dict(yaw=0.0, pitch=0.0, zoom=1.0)   # the user's orbit offsets, at rest
USER_ZOOM = (0.4, 4.0)       # the user's wheel zoom, as a factor on the figure's own
ZOOM_RANGE = (0.3, 4.5)      # total zoom
TILT_MAX = 85.0              # total tilt (degrees) either way
USER_RESET_S = 0.5           # double-click: glide back to the figure's own view

# Colour names as real things of that name look (studio) and as marker ink (illustrated). Merope's own values.
TONES = {
    "ink": ("#2B2D33", "#2B2D44"), "black": ("#232428", "#2B2D44"), "white": ("#E9E7E2", "#F7F7F2"),
    "grey": ("#8C8F95", "#A9AEBB"), "gray": ("#8C8F95", "#A9AEBB"), "silver": ("#B9BEC6", "#CDD3DE"),
    "red": ("#A9372F", "#FF6B5E"), "coral": ("#C2624F", "#FF8A73"), "orange": ("#C86B30", "#FF9F4A"),
    "peach": ("#D9A488", "#FFC2A1"), "yellow": ("#D4A93E", "#FFD45C"), "sun": ("#D4A93E", "#FFD45C"),
    "butter": ("#DFC57A", "#FFE58F"), "gold": ("#D9AE52", "#FFC95C"), "cream": ("#E3D9C3", "#FFF1CF"),
    "tan": ("#B8946F", "#E3BC8F"), "brown": ("#6E4B30", "#A9744B"), "wood": ("#8F6440", "#C08A5A"),
    "pink": ("#C8858F", "#FF9EC0"), "rose": ("#C4707F", "#FF8FB3"), "lilac": ("#9F93C1", "#C9B8FF"),
    "violet": ("#5E4E91", "#9B7BFF"), "purple": ("#5E4E91", "#9B7BFF"), "sky": ("#8BB0CD", "#8FD3FF"),
    "blue": ("#30578A", "#5C8FFF"), "navy": ("#22365C", "#3E5BB5"), "teal": ("#3E7F82", "#4FD1C5"),
    "cyan": ("#4A9DB5", "#52D6FF"), "mint": ("#95BDA3", "#7BE0B5"), "green": ("#54794B", "#6CCB6A"),
    "leaf": ("#54794B", "#6CCB6A"), "grass": ("#5F8A3C", "#86D45A"), "water": ("#4F86B8", "#5CB8FF"),
    "starlight": (brand.STARLIGHT, brand.STARLIGHT), "night": (brand.NIGHT, brand.INDIGO),
}

# name: (default colour or None, roughness, metalness, opacity, emissive, clearcoat)
MATERIALS = {
    "steel": ("#A8AFB8", 0.30, 1.0, 1.0, 0.0, 0.0), "alu": ("#C8CCD2", 0.38, 1.0, 1.0, 0.0, 0.0),
    "titanium": ("#999C9F", 0.36, 1.0, 1.0, 0.0, 0.0), "chrome": ("#E4E8EE", 0.07, 1.0, 1.0, 0.0, 0.0),
    "brass": ("#C8A05A", 0.28, 1.0, 1.0, 0.0, 0.0), "copper": ("#C6764D", 0.28, 1.0, 1.0, 0.0, 0.0),
    "gold": ("#E0B458", 0.2, 1.0, 1.0, 0.0, 0.0), "iron": ("#5D6066", 0.62, 1.0, 1.0, 0.0, 0.0),
    "metal": (None, 0.3, 1.0, 1.0, 0.0, 0.0), "black": ("#26282C", 0.42, 0.0, 1.0, 0.0, 0.5),
    "rubber": ("#2D2F33", 0.92, 0.0, 1.0, 0.0, 0.0), "glass": ("#DCEAF5", 0.04, 0.0, 0.26, 0.0, 1.0),
    "water": ("#5A9AD0", 0.05, 0.0, 0.45, 0.0, 1.0), "wood": ("#946843", 0.74, 0.0, 1.0, 0.0, 0.0),
    "ceramic": ("#EEEAE2", 0.24, 0.0, 1.0, 0.0, 0.8), "paper": ("#EDE6D6", 0.96, 0.0, 1.0, 0.0, 0.0),
    "gloss": (None, 0.18, 0.0, 1.0, 0.0, 0.8), "paint": (None, 0.34, 0.0, 1.0, 0.0, 0.5),
    "plastic": (None, 0.45, 0.0, 1.0, 0.0, 0.15), "soft": (None, 0.8, 0.0, 1.0, 0.0, 0.0),
    "matte": (None, 0.95, 0.0, 1.0, 0.0, 0.0), "glow": (None, 0.5, 0.0, 1.0, 1.0, 0.0),
}
MAT_ALIASES = {"aluminum": "alu", "aluminium": "alu", "stainless": "steel", "silver": "chrome", "porcelain": "ceramic",
               "lamp": "glow", "light": "glow", "neon": "glow", "emissive": "glow", "clay": "matte", "stone": "matte",
               "ice": "glass", "crystal": "glass", "plastic_gloss": "gloss", "lacquer": "gloss"}
DEFAULT_MAT = (None, 0.45, 0.0, 1.0, 0.0, 0.15)


def _gpu():
    """The OpenGL renderer (merope/fx3d_gl.py) or None (no moderngl / no GL 3.3 / MEROPE_3D=cpu)."""
    try:
        from . import fx3d_gl
    except Exception:  # noqa: BLE001
        return None
    return fx3d_gl.renderer()


# ---------------------------------------------------------------------------------------------- safe expressions
_FUNCS = {
    "sin": np.sin, "cos": np.cos, "tan": np.tan, "abs": np.abs, "exp": np.exp, "floor": np.floor, "sign": np.sign,
    "sqrt": lambda x: np.sqrt(np.abs(x)), "min": np.minimum, "max": np.maximum, "atan2": np.arctan2,
    "clamp": lambda x, a=0.0, b=1.0: np.clip(x, a, b), "mod": np.mod, "fract": lambda x: x - np.floor(x),
    "smooth": lambda x: np.clip(x, 0, 1) ** 2 * (3 - 2 * np.clip(x, 0, 1)), "log": lambda x: np.log(np.abs(x) + 1e-9),
    "_pow": lambda a, b: np.power(np.abs(np.asarray(a, np.float64)) if np.ndim(b) == 0 and float(b) % 1 else
                                  np.asarray(a, np.float64), np.clip(b, -12, 12)),
    "pi": math.pi, "tau": 2 * math.pi, "e": math.e,
}
_OK_NODES = (ast.Expression, ast.BinOp, ast.UnaryOp, ast.Constant, ast.Name, ast.Load, ast.Call, ast.Compare,
             ast.IfExp, ast.BoolOp, ast.Add, ast.Sub, ast.Mult, ast.Div, ast.Mod, ast.Pow, ast.USub, ast.UAdd,
             ast.Lt, ast.Gt, ast.LtE, ast.GtE, ast.Eq, ast.NotEq, ast.And, ast.Or, ast.Not, ast.FloorDiv)


class _PowToCall(ast.NodeTransformer):
    def visit_BinOp(self, node):
        self.generic_visit(node)
        if isinstance(node.op, ast.Pow):
            return ast.copy_location(ast.Call(func=ast.Name("_pow", ast.Load()), args=[node.left, node.right],
                                              keywords=[]), node)
        return node


def compile_expr(src, names=("t",)):
    """A tiny, safe expression in `names` (numbers, + - * / % **, comparisons, a if c else b, sin cos tan abs exp
    sqrt min max clamp mod fract smooth floor sign atan2 log, pi tau e) -> a function f(**values) or None.
    Numbers pass through as constants. Anything else (attributes, subscripts, other names) is refused."""
    if isinstance(src, bool):
        return None
    if isinstance(src, (int, float)):
        v = float(src)
        return lambda **_: v
    s = str(src or "").strip()
    if not s or len(s) > 240:
        return None
    try:
        tree = ast.parse(s, mode="eval")
    except SyntaxError:
        return None
    for node in ast.walk(tree):
        if not isinstance(node, _OK_NODES):
            return None
        if isinstance(node, ast.Name) and node.id not in names and node.id not in _FUNCS:
            return None
        if isinstance(node, ast.Call) and (not isinstance(node.func, ast.Name) or node.func.id not in _FUNCS
                                           or node.keywords or len(node.args) > 3):
            return None
        if isinstance(node, ast.Constant) and not isinstance(node.value, (int, float)):
            return None
        if isinstance(node, ast.Constant) and abs(node.value) > 1e6:
            return None
    tree = ast.fix_missing_locations(_PowToCall().visit(tree))
    code = compile(tree, "<figure>", "eval")
    env = {"__builtins__": {}}

    def f(**kw):
        with np.errstate(all="ignore"):
            return eval(code, env, {**_FUNCS, **kw})  # noqa: S307 - whitelisted AST above
    return f


# ---------------------------------------------------------------------------------------------- meshes
def lathe(profile, nu, closed=False):
    """Revolve a profile [(r, y), ...] (listed top to bottom on the outside) around the y axis.

    r == 0 at either end collapses that ring to a pole (so a cylinder profile (0,.5),(.5,.5),(.5,-.5),(0,-.5)
    gets flat caps). closed=True joins the last ring to the first (torus). Winding is outward by construction:
    the face normal of a profile step (dr, dy) is (-dy, dr) in the (r, y) plane."""
    prof = [(float(r), float(y)) for r, y in profile]
    th = np.linspace(0, 2 * np.pi, nu, endpoint=False)
    cos, sin = np.cos(th), np.sin(th)
    verts, rings = [], []
    for r, y in prof:
        if r <= 1e-9:
            rings.append(np.full(nu, len(verts)))
            verts.append((0.0, y, 0.0))
        else:
            rings.append(np.arange(len(verts), len(verts) + nu))
            verts.extend(zip(r * cos, np.full(nu, y), r * sin))
    if closed:
        rings.append(rings[0])
    faces = []
    j0 = np.arange(nu)
    j1 = (j0 + 1) % nu
    for k in range(len(rings) - 1):
        a, b, c, d = rings[k][j0], rings[k][j1], rings[k + 1][j1], rings[k + 1][j0]
        faces.append(np.stack([a, b, c], 1))
        faces.append(np.stack([a, c, d], 1))
    F = np.concatenate(faces).astype(np.int32) if faces else np.zeros((0, 3), np.int32)
    F = F[(F[:, 0] != F[:, 1]) & (F[:, 1] != F[:, 2]) & (F[:, 0] != F[:, 2])]
    return np.array(verts, np.float64).reshape(-1, 3), F


def box_mesh(div=1):
    """A unit cube; div > 1 splits each face into div x div quads (finer painter's sorting), vertices shared."""
    if div > 1:
        g = np.linspace(-.5, .5, div + 1)
        verts, faces = [], []
        for ax in range(3):
            for sgn in (-1, 1):
                u_ax, v_ax = [k for k in range(3) if k != ax]
                base = len(verts)
                for a in g:
                    for b in g:
                        p = [0.0, 0.0, 0.0]
                        p[ax], p[u_ax], p[v_ax] = sgn * .5, a, b
                        verts.append(p)
                for i in range(div):
                    for j in range(div):
                        q = [base + i * (div + 1) + j, base + (i + 1) * (div + 1) + j,
                             base + (i + 1) * (div + 1) + j + 1, base + i * (div + 1) + j + 1]
                        faces += [(q[0], q[1], q[2]), (q[0], q[2], q[3])]
        V = np.array(verts, np.float64)
        key = np.round(V * 1e6).astype(np.int64)
        _, first, inv = np.unique(key, axis=0, return_index=True, return_inverse=True)
        V = V[first]
        F = inv.ravel()[np.array(faces, np.int64)].astype(np.int32)
        return V, orient_convex(V, F, np.zeros(3))
    V = np.array([[x, y, z] for x in (-.5, .5) for y in (-.5, .5) for z in (-.5, .5)], np.float64)
    # index = 4*ix + 2*iy + iz
    quads = [(0, 1, 3, 2), (4, 6, 7, 5),   # -x, +x
             (0, 4, 5, 1), (2, 3, 7, 6),   # -y, +y
             (0, 2, 6, 4), (1, 5, 7, 3)]   # -z, +z
    F = []
    for a, b, c, d in quads:
        F += [(a, b, c), (a, c, d)]
    return V, np.array(F, np.int32)


def plane_mesh():
    V = np.array([[-.5, 0, -.5], [-.5, 0, .5], [.5, 0, .5], [.5, 0, -.5]], np.float64)
    return V, np.array([(0, 1, 2), (0, 2, 3)], np.int32)


def signed_volume(V, F):
    a, b, c = V[F[:, 0]], V[F[:, 1]], V[F[:, 2]]
    return float(np.einsum("ij,ij->i", a, np.cross(b, c)).sum() / 6.0)


def orient_closed(V, F):
    """Flip every face if the (closed) mesh is wound inside out."""
    if len(F) and signed_volume(V, F) < 0:
        F = F[:, ::-1].copy()
    return F


def orient_convex(V, F, centre=None):
    """Each face of a convex mesh wound to face away from its centre."""
    c = V.mean(0) if centre is None else centre
    n = np.cross(V[F[:, 1]] - V[F[:, 0]], V[F[:, 2]] - V[F[:, 0]])
    bad = np.einsum("ij,ij->i", n, V[F].mean(1) - c) < 0
    F = F.copy()
    F[bad] = F[bad][:, ::-1]
    return F


def merge(*meshes):
    Vs, Fs, off = [], [], 0
    for V, F in meshes:
        Vs.append(V)
        Fs.append(F + off)
        off += len(V)
    return np.concatenate(Vs), np.concatenate(Fs).astype(np.int32)


def catmull(P, per, closed=False):
    """Points along a uniform Catmull-Rom spline through P (per samples per span)."""
    P = np.asarray(P, np.float64)
    n = len(P)
    if n < 2:
        return P.copy()
    if n == 2 and not closed:
        return P[0] + (P[1] - P[0]) * np.linspace(0, 1, max(2, per + 1))[:, None]
    if closed:
        ext = np.vstack([P[-1], P, P[0], P[1]])
        spans = n
    else:
        ext = np.vstack([2 * P[0] - P[1], P, 2 * P[-1] - P[-2]])
        spans = n - 1
    u = np.linspace(0, 1, per, endpoint=False)[:, None]
    u2, u3 = u * u, u * u * u
    out = []
    for i in range(spans):
        p0, p1, p2, p3 = ext[i], ext[i + 1], ext[i + 2], ext[i + 3]
        out.append(0.5 * (2 * p1 + (-p0 + p2) * u + (2 * p0 - 5 * p1 + 4 * p2 - p3) * u2 + (-p0 + 3 * p1 - 3 * p2 + p3) * u3))
    C = np.concatenate(out)
    if not closed:
        C = np.vstack([C, P[-1]])
    return C


def _perp(t):
    a = np.array([0.0, 1.0, 0.0]) if abs(t[1]) < 0.9 else np.array([1.0, 0.0, 0.0])
    v = np.cross(t, a)
    return v / max(np.linalg.norm(v), 1e-12)


def sweep(C, radius, nseg, closed=False, caps=True):
    """A tube of radius (scalar or per point) along the polyline C with parallel-transport frames, end caps when
    open. Outward winding."""
    C = np.asarray(C, np.float64)
    n = len(C)
    r = np.broadcast_to(np.asarray(radius, np.float64), (n,)).copy()
    if closed:
        T = np.roll(C, -1, 0) - np.roll(C, 1, 0)
    else:
        T = np.gradient(C, axis=0)
    T /= np.maximum(np.linalg.norm(T, axis=1, keepdims=True), 1e-12)
    N = np.zeros_like(C)
    N[0] = _perp(T[0])
    for i in range(1, n):
        v = N[i - 1] - T[i] * float(np.dot(N[i - 1], T[i]))
        ln = np.linalg.norm(v)
        N[i] = v / ln if ln > 1e-9 else _perp(T[i])
    if closed and n > 2:  # spread the frame's twist round the loop so the seam closes
        v = N[-1] - T[0] * float(np.dot(N[-1], T[0]))
        v /= max(np.linalg.norm(v), 1e-12)
        ang = math.atan2(float(np.dot(np.cross(v, N[0]), T[0])), float(np.dot(v, N[0])))
        for i in range(n):
            N[i] = axis_angle(T[i], ang * i / n) @ N[i]
    B = np.cross(T, N)
    a = np.linspace(0, 2 * np.pi, nseg, endpoint=False)
    ca, sa = np.cos(a), np.sin(a)
    V = (C[:, None, :] + r[:, None, None] * (ca[None, :, None] * N[:, None, :] + sa[None, :, None] * B[:, None, :]))
    V = V.reshape(-1, 3)
    j0 = np.arange(nseg)
    j1 = (j0 + 1) % nseg
    rows = n if closed else n - 1
    faces = []
    for i in range(rows):
        k = (i + 1) % n
        A, Bq, Cq, D = i * nseg + j0, i * nseg + j1, k * nseg + j1, k * nseg + j0
        faces += [np.stack([A, Bq, Cq], 1), np.stack([A, Cq, D], 1)]
    F = np.concatenate(faces).astype(np.int32)
    # body orientation (normal away from the curve)
    nb = np.cross(V[F[:, 1]] - V[F[:, 0]], V[F[:, 2]] - V[F[:, 0]])
    ring_of = F[:, 0] // nseg
    if np.einsum("ij,ij->i", nb, V[F].mean(1) - C[ring_of]).sum() < 0:
        F = F[:, ::-1].copy()
    if not closed and caps:
        extra_v, extra_f = [], []
        for end, ring, out in ((0, 0, -T[0]), (n - 1, n - 1, T[-1])):
            ci = len(V) + len(extra_v)
            extra_v.append(C[end])
            idx = ring * nseg
            tri = np.stack([np.full(nseg, ci), idx + j0, idx + j1], 1)
            extra_f.append(tri)
        V = np.vstack([V, np.array(extra_v)])
        cf = np.concatenate(extra_f).astype(np.int32)
        nc = np.cross(V[cf[:, 1]] - V[cf[:, 0]], V[cf[:, 2]] - V[cf[:, 0]])
        outs = np.concatenate([np.broadcast_to(-T[0], (nseg, 3)), np.broadcast_to(T[-1], (nseg, 3))])
        bad = np.einsum("ij,ij->i", nc, outs) < 0
        cf[bad] = cf[bad][:, ::-1]
        F = np.concatenate([F, cf])
    return V, F


def _area2(P):
    x, y = P[:, 0], P[:, 1]
    return float(np.dot(x, np.roll(y, -1)) - np.dot(np.roll(x, -1), y))


def ear_clip(P):
    """Triangles (indices) of a simple polygon P (n, 2) wound counter-clockwise."""
    idx = list(range(len(P)))
    tris = []

    def inside(p, a, b, c):
        d1 = (b[0] - a[0]) * (p[1] - a[1]) - (b[1] - a[1]) * (p[0] - a[0])
        d2 = (c[0] - b[0]) * (p[1] - b[1]) - (c[1] - b[1]) * (p[0] - b[0])
        d3 = (a[0] - c[0]) * (p[1] - c[1]) - (a[1] - c[1]) * (p[0] - c[0])
        return d1 >= 0 and d2 >= 0 and d3 >= 0
    guard = 0
    while len(idx) > 3 and guard < 4 * len(P) * len(P):
        guard += 1
        for k in range(len(idx)):
            i0, i1, i2 = idx[k - 1], idx[k], idx[(k + 1) % len(idx)]
            a, b, c = P[i0], P[i1], P[i2]
            if (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0]) <= 1e-12:
                continue
            if any(inside(P[j], a, b, c) for j in idx if j not in (i0, i1, i2)):
                continue
            tris.append((i0, i1, i2))
            idx.pop(k)
            break
        else:
            break
    if len(idx) == 3:
        tris.append(tuple(idx))
    return np.array(tris, np.int32).reshape(-1, 3)


def prism(P, depth, cap_tris=None, hole=None):
    """A 2D outline P (n, 2, counter-clockwise) pushed into depth along z (centred). cap_tris: triangles of the cap
    (default: ear clipping); hole: an inner outline with as many points as P (a strip joins them; its wall faces
    the axis)."""
    n = len(P)
    h = depth / 2
    front = np.c_[P, np.full(n, h)]
    back = np.c_[P, np.full(n, -h)]
    i = np.arange(n)
    j = (i + 1) % n
    if hole is not None:
        hf = np.c_[hole, np.full(n, h)]
        hb = np.c_[hole, np.full(n, -h)]
        V = np.vstack([front, back, hf, hb])
        fo, bo, fi, bi = 0, n, 2 * n, 3 * n
        F = [np.stack([fi + i, fo + i, fo + j], 1), np.stack([fi + i, fo + j, fi + j], 1),      # front strip
             np.stack([bi + i, bo + j, bo + i], 1), np.stack([bi + i, bi + j, bo + j], 1),      # back strip
             np.stack([fo + i, bo + i, bo + j], 1), np.stack([fo + i, bo + j, fo + j], 1),      # outer wall
             np.stack([fi + i, fi + j, bi + j], 1), np.stack([fi + i, bi + j, bi + i], 1)]      # inner wall
        return V, np.concatenate(F).astype(np.int32)
    if cap_tris is None:
        cap_tris = ear_clip(P)
    if isinstance(cap_tris, str):  # "fan": star-shaped outlines (a gear) fan from their middle
        c = P.mean(0)
        V = np.vstack([front, back, [[c[0], c[1], h], [c[0], c[1], -h]]])
        cf, cb = 2 * n, 2 * n + 1
        F = [np.stack([np.full(n, cf), i, j], 1), np.stack([np.full(n, cb), n + j, n + i], 1)]
    else:
        V = np.vstack([front, back])
        F = [cap_tris, cap_tris[:, ::-1] + n]
    F += [np.stack([i, n + i, n + j], 1), np.stack([i, n + j, j], 1)]
    return V, np.concatenate(F).astype(np.int32)


def gear_outline(r, teeth, depth):
    """A spur gear's outline: trapezoid teeth (root, flank, top, flank), counter-clockwise."""
    pts = []
    for k in range(teeth):
        for off, rr in ((0.0, r - depth), (0.18, r), (0.5, r), (0.68, r - depth)):
            a = (k + off) / teeth * 2 * math.pi
            pts.append((rr * math.cos(a), rr * math.sin(a)))
    return np.array(pts)


def platonic(faces):
    """Tetra (4), cube (6), octa (8), dodeca (12) or icosahedron (20), circumradius 0.5."""
    g = (1 + 5 ** 0.5) / 2
    if faces == 6:
        V, F = box_mesh()
        return V, F
    if faces == 4:
        V = np.array([(1, 1, 1), (1, -1, -1), (-1, 1, -1), (-1, -1, 1)], np.float64)
    elif faces == 8:
        V = np.array([(1, 0, 0), (-1, 0, 0), (0, 1, 0), (0, -1, 0), (0, 0, 1), (0, 0, -1)], np.float64)
    else:
        V = np.array([(-1, g, 0), (1, g, 0), (-1, -g, 0), (1, -g, 0), (0, -1, g), (0, 1, g), (0, -1, -g), (0, 1, -g),
                      (g, 0, -1), (g, 0, 1), (-g, 0, -1), (-g, 0, 1)], np.float64)
    V = V / np.linalg.norm(V, axis=1, keepdims=True) * 0.5
    d = np.linalg.norm(V[:, None] - V[None], axis=2)
    e = d[d > 1e-9].min()
    near = d < e * 1.01
    F = [(a, b, c) for a in range(len(V)) for b in range(a + 1, len(V)) for c in range(b + 1, len(V))
         if near[a, b] and near[b, c] and near[a, c] and a != b]
    F = orient_convex(V, np.array(F, np.int32), np.zeros(3))
    if faces != 12:
        return V, F
    # dodecahedron: the icosahedron's dual (a vertex per face, a pentagon per vertex)
    cen = V[F].mean(1)
    cen = cen / np.linalg.norm(cen, axis=1, keepdims=True) * 0.5
    tris = []
    for vi in range(len(V)):
        ring = [k for k in range(len(F)) if vi in F[k]]
        axis = V[vi] / np.linalg.norm(V[vi])
        u = _perp(axis)
        w = np.cross(axis, u)
        ring.sort(key=lambda k: math.atan2(float(np.dot(cen[k], w)), float(np.dot(cen[k], u))))
        for k in range(1, len(ring) - 1):
            tris.append((ring[0], ring[k], ring[k + 1]))
    return cen, orient_convex(cen, np.array(tris, np.int32), np.zeros(3))


def _num(d, k, default, lo=None, hi=None):
    try:
        v = float(d.get(k, default)) if d.get(k) is not None else float(default)
    except (TypeError, ValueError):
        v = float(default)
    if not math.isfinite(v):
        v = float(default)
    if lo is not None:
        v = max(lo, v)
    if hi is not None:
        v = min(hi, v)
    return v


def _points(v, dim=3, cap=200):
    out = []
    for q in (v or [])[:cap] if isinstance(v, list) else []:
        try:
            a = [float(x) for x in list(q)[:dim]]
        except (TypeError, ValueError):
            continue
        if len(a) >= 2 and all(math.isfinite(x) for x in a):
            while len(a) < dim:
                a.append(0.0)
            out.append(a)
    return np.array(out, np.float64).reshape(-1, dim)


def mesh(shape, detail=1.0, aspect=1.0, thick=0.3, **o):
    """A part's mesh. Unit shapes are centred and fit [-.5, .5]^3 (scaled by the part's size later); the ABSOLUTE
    ones (lathe, pipe, spring, gear, extrude, arrow through points) are built in world units from their params.
    Returns (V, F, two_sided)."""
    shape = ALIASES.get(shape, shape)
    d = max(0.2, min(float(detail), 3.0))   # the GPU renderer asks for up to ~2.6
    nu = max(8, int(round(28 * d)))
    if shape == "raw":   # a downloaded model's colour group (merope/assets3d.py), already in world units
        V = np.asarray(o.get("rawV"), np.float64).reshape(-1, 3)
        F = np.asarray(o.get("rawF"), np.int64).reshape(-1, 3)
        return V, F, True
    if shape == "sphere":
        nv = max(5, int(round(16 * d)))
        if o.get("dome"):
            phi = np.linspace(0, np.pi / 2, max(3, nv // 2) + 1)
            V, F = lathe(list(zip(0.5 * np.sin(phi), 0.5 * np.cos(phi) - 0.25)) + [(0, -0.25)], nu)
            return V, F, False
        phi = np.linspace(0, np.pi, nv + 1)
        V, F = lathe(list(zip(0.5 * np.sin(phi), 0.5 * np.cos(phi))), nu)
    elif shape == "cylinder":
        top = 0.5 * min(max(float(o.get("top", 1.0)), 0.0), 4.0)
        if o.get("open"):
            V, F = lathe([(top, .5), (.5, -.5)], nu)
            return V, F, True
        rows = int(o.get("rows") or min(4, max(1, round(float(aspect) * 1.5))))   # tall walls in rows (depth sort)
        wall = [(top + (.5 - top) * k / rows, .5 - k / rows) for k in range(rows + 1)]
        V, F = lathe(([(0, .5)] if top > 1e-6 else []) + (wall if top > 1e-6 else wall[1:]) + [(0, -.5)], nu)
    elif shape == "cone":
        V, F = lathe([(0, .5), (.5, -.5), (0, -.5)], nu)
    elif shape == "tube":  # hollow cylinder: inner = inner radius / outer radius
        ri = 0.5 * min(max(float(o.get("inner", 0.8)), 0.05), 0.97)
        V, F = lathe([(.5, .5), (.5, -.5), (ri, -.5), (ri, .5)], nu, closed=True)
    elif shape == "washer":  # flat ring (annulus)
        ri = 0.5 * min(max(float(o.get("inner", 0.6)), 0.0), 0.97)
        V, F = lathe([(.5, 0), (ri, 0)], max(12, nu))
        return V, F, True
    elif shape == "arrow":
        pts = _points(o.get("points"))
        if len(pts) >= 2:
            return _flow_arrow(pts, o, d) + (False,)
        V, F = lathe([(0, .5), (.22, .1), (.085, .1), (.085, -.5), (0, -.5)], nu)  # points along +y
    elif shape == "capsule":  # aspect = height / diameter (>= 1): true hemispherical ends
        H = max(float(aspect), 1.0)
        nv = max(3, int(round(7 * d)))
        top = [(0.5 * math.sin(a), (H / 2 - .5) + 0.5 * math.cos(a)) for a in np.linspace(0, np.pi / 2, nv + 1)]
        bot = [(r, -y) for r, y in reversed(top)]
        V, F = lathe(top + bot, nu)
        V[:, 1] /= H
    elif shape == "torus":  # thick = tube diameter / outer diameter
        r = 0.5 * min(max(float(thick), 0.04), 0.9)
        R = 0.5 - r
        nv = max(3, int(round(10 * d * (0.5 + thick))))
        ph = np.linspace(np.pi / 2, np.pi / 2 - 2 * np.pi, nv, endpoint=False)  # clockwise: top, outer, bottom, inner
        V, F = lathe([(R + r * math.cos(a), r * math.sin(a)) for a in ph], max(12, int(round(44 * d))), closed=True)
    elif shape == "plane":
        V, F = plane_mesh()
        return V, F, True
    elif shape == "lathe":
        prof = _points(o.get("profile"), 2, 120)
        if len(prof) < 2:
            prof = np.array([[0, 0], [0.5, 0], [0.5, 1], [0, 1]], np.float64)
        prof[:, 0] = np.maximum(prof[:, 0], 0)
        if len(prof) > 2:  # smooth a few-point profile a little (a vase from five points)
            prof = catmull(prof, max(2, int(round(3 * d))))[:, :2] if o.get("smooth", True) and len(prof) <= 24 else prof
            prof[:, 0] = np.maximum(prof[:, 0], 0)
        V, F = lathe([(float(r), float(y)) for r, y in prof], max(10, int(round(26 * d))))
        open_ends = prof[0, 0] > 1e-6 or prof[-1, 0] > 1e-6
        F = orient_closed(V, F) if not open_ends else _orient_lathe(V, F)
        return V, F, bool(open_ends)
    elif shape == "pipe":
        pts = _points(o.get("points"))
        if len(pts) < 2:
            pts = np.array([[0, -.5, 0], [0, .5, 0]], np.float64)
        closed = bool(o.get("closed")) and len(pts) >= 3
        C = catmull(pts, max(1, int(round(8 * d * min(1.0, 10.0 / len(pts))))), closed)
        r = _num(o, "r", 0.08, 1e-3, 50)
        V, F = sweep(C, r, max(6, int(round(10 * d))), closed)
        return V, F, False
    elif shape == "spring":
        r = _num(o, "r", 0.5, 1e-3, 50)
        h = _num(o, "h", 2.0, 1e-3, 100)
        coils = _num(o, "coils", 8, 0.25, 40)
        wire = _num(o, "wire", 0.06 * max(r, 0.2) / 0.5, 1e-3, r)
        n = int(min(1200, max(16, coils * 14 * d)))
        s = np.linspace(0, 1, n)
        a = s * coils * 2 * np.pi
        C = np.stack([r * np.cos(a), -h / 2 + h * s, r * np.sin(a)], 1)
        V, F = sweep(C, wire, max(5, int(round(7 * d))))
        return V, F, False
    elif shape == "gear":
        r = _num(o, "r", 1.0, 1e-3, 50)
        teeth = int(_num(o, "teeth", 16, 6, 80))
        depth = _num(o, "tooth", r * 0.14, r * 0.02, r * 0.5)
        w = _num(o, "w", 0.3 * r, 1e-3, 50)
        P = gear_outline(r, teeth, depth)
        hole = _num(o, "hole", 0.0, 0.0, r - depth - 1e-3)
        if hole > 0:
            ang = np.arctan2(P[:, 1], P[:, 0])
            V, F = prism(P, w, hole=np.stack([hole * np.cos(ang), hole * np.sin(ang)], 1))
        else:
            V, F = prism(P, w, cap_tris="fan")
        return V, F, False
    elif shape == "extrude":
        P = _points(o.get("pts") if o.get("pts") is not None else o.get("shape_pts", o.get("outline")), 2, 64)
        if len(P) < 3:
            P = np.array([[-.5, -.5], [.5, -.5], [0, .5]], np.float64)
        if _area2(P) < 0:
            P = P[::-1].copy()
        V, F = prism(P, _num(o, "depth", 0.3, 1e-3, 50))
        return V, F, False
    elif shape == "poly":
        f = int(_num(o, "faces", 20))
        V, F = platonic(f if f in (4, 6, 8, 12, 20) else 20)
        return V, F, False
    elif shape == "blob":
        nv = max(6, int(round(14 * d)))
        phi = np.linspace(0, np.pi, nv + 1)
        V, F = lathe(list(zip(0.5 * np.sin(phi), 0.5 * np.cos(phi))), max(10, int(round(24 * d))))
        seed = _num(o, "seed", 1.0)
        lumps = _num(o, "lumps", 0.14, 0.0, 0.3)
        u = V / np.maximum(np.linalg.norm(V, axis=1, keepdims=True), 1e-9)
        noise = (np.sin(u[:, 0] * 3.1 + seed) * np.sin(u[:, 1] * 2.7 + seed * 1.7) * np.sin(u[:, 2] * 3.3 + seed * 0.6)
                 + 0.5 * np.sin(u[:, 0] * 5.3 - seed * 0.8) * np.sin(u[:, 2] * 4.9 + seed))
        V = V * (1 + lumps * noise)[:, None]
        V /= max(np.abs(V).max() * 2, 1e-9)
        return V, F, False
    elif shape == "surface":
        res = int(max(6, min(40, round(_num(o, "res", 22) * d))))
        u, v = np.meshgrid(np.linspace(-1, 1, res), np.linspace(-1, 1, res))
        grid = o.get("grid")
        y = None
        if isinstance(grid, list) and len(grid) >= 2:
            try:
                g = np.array([[float(x) for x in row] for row in grid[:40]], np.float64)
                if g.ndim == 2 and g.shape[0] >= 2 and g.shape[1] >= 2:
                    res_r, res_c = g.shape
                    u, v = np.meshgrid(np.linspace(-1, 1, res_c), np.linspace(-1, 1, res_r))
                    y = g
            except (TypeError, ValueError):
                y = None
        if y is None:
            f = compile_expr(o.get("fn", "0.4*sin(3*u)*cos(3*v)"), ("u", "v"))
            try:
                y = np.broadcast_to(np.asarray(f(u=u, v=v), np.float64), u.shape) if f else np.zeros_like(u)
            except Exception:  # noqa: BLE001 - a bad formula gives a flat sheet
                y = np.zeros_like(u)
            y = np.nan_to_num(y, nan=0.0, posinf=0.0, neginf=0.0)
        rows, cols = u.shape
        V = np.stack([u.ravel() * 0.5, np.clip(y.ravel(), -4, 4) * 0.5, v.ravel() * 0.5], 1)
        F = []
        for j in range(rows - 1):
            for i in range(cols - 1):
                a = j * cols + i
                F += [(a, a + cols, a + 1), (a + 1, a + cols, a + cols + 1)]
        return V, np.array(F, np.int32), True
    elif shape == "group":
        return np.zeros((0, 3)), np.zeros((0, 3), np.int32), False
    else:  # box (and anything unknown)
        V, F = box_mesh(3 if d >= 0.5 else 2)
    return V, F, False


def _orient_lathe(V, F):
    """An open lathe (a cup, a bell): faces wound to point away from the axis on average."""
    n = np.cross(V[F[:, 1]] - V[F[:, 0]], V[F[:, 2]] - V[F[:, 0]])
    c = V[F].mean(1)
    radial = np.c_[c[:, 0], np.zeros(len(c)), c[:, 2]]
    return F if np.einsum("ij,ij->i", n, radial).sum() >= 0 else F[:, ::-1].copy()


def _flow_arrow(pts, o, d):
    """A flow arrow through points: a tube along the smooth curve, a cone head at the last point."""
    C = catmull(pts, max(3, int(round(8 * d))))
    seg = np.linalg.norm(np.diff(C, axis=0), axis=1)
    L = float(seg.sum()) or 1.0
    r = _num(o, "r", max(0.02, L * 0.025), 1e-3, 50)
    head = min(_num(o, "head", r * 5, 1e-3, 100), L * 0.6)
    head_r = _num(o, "headR", r * 2.6, 1e-3, 100)
    cum = np.r_[0, np.cumsum(seg)]
    k = int(np.searchsorted(cum, L - head))
    k = max(1, min(k, len(C) - 1))
    u = (L - head - cum[k - 1]) / max(cum[k] - cum[k - 1], 1e-9)
    base = C[k - 1] + (C[k] - C[k - 1]) * min(max(u, 0), 1)
    shaft = np.vstack([C[:k], base])
    if len(shaft) < 2:
        shaft = np.vstack([C[0], base])
    Vs, Fs = sweep(shaft, r, max(6, int(round(9 * d))))
    tip = C[-1]
    dirv = tip - base
    if np.linalg.norm(dirv) < 1e-9:
        dirv = C[-1] - C[-2]
    Vc, Fc = lathe([(0, .5), (.5, -.5), (0, -.5)], max(10, int(round(18 * d))))
    Vc = (Vc * np.array([2 * head_r, head, 2 * head_r]) + np.array([0, head / 2, 0])) @ align_y(dirv).T + base
    return merge((Vs, Fs), (Vc, Fc))


def face_normals(V, F):
    n = np.cross(V[F[:, 1]] - V[F[:, 0]], V[F[:, 2]] - V[F[:, 0]])
    ln = np.linalg.norm(n, axis=1, keepdims=True)
    return n / np.maximum(ln, 1e-12)


def edges_of(F, n_verts):
    """Unique edges (k, 2), their two faces (k, 2; -1 = open edge)."""
    if len(F) == 0:
        return np.zeros((0, 2), np.int32), np.zeros((0, 2), np.int32)
    M = len(F)
    e = np.concatenate([F[:, [0, 1]], F[:, [1, 2]], F[:, [2, 0]]])
    fid = np.tile(np.arange(M), 3)
    lo, hi = e.min(1).astype(np.int64), e.max(1).astype(np.int64)
    code = lo * (n_verts + 1) + hi
    order = np.argsort(code, kind="stable")
    code, fid, lo, hi = code[order], fid[order], lo[order], hi[order]
    first = np.r_[True, code[1:] != code[:-1]]
    idx = np.nonzero(first)[0]
    nxt = np.minimum(idx + 1, len(code) - 1)
    has2 = (idx + 1 < len(code)) & (code[nxt] == code[idx]) & ~first[nxt]
    E = np.stack([lo[idx], hi[idx]], 1)
    EF = np.stack([fid[idx], np.where(has2, fid[nxt], -1)], 1)
    return E.astype(np.int32), EF.astype(np.int32)


# ---------------------------------------------------------------------------------------------- transforms
def rot_matrix(deg):
    """Rotation from Euler degrees [x, y, z], applied x first, then y, then z."""
    ax, ay, az = (math.radians(float(a)) for a in (list(deg) + [0, 0, 0])[:3])
    cx, sx, cy, sy, cz, sz = math.cos(ax), math.sin(ax), math.cos(ay), math.sin(ay), math.cos(az), math.sin(az)
    Rx = np.array([[1, 0, 0], [0, cx, -sx], [0, sx, cx]])
    Ry = np.array([[cy, 0, sy], [0, 1, 0], [-sy, 0, cy]])
    Rz = np.array([[cz, -sz, 0], [sz, cz, 0], [0, 0, 1]])
    return Rz @ Ry @ Rx


def axis_angle(axis, ang):
    a = np.asarray(axis, np.float64)
    n = np.linalg.norm(a)
    if n < 1e-12:
        return np.eye(3)
    x, y, z = a / n
    c, s, C = math.cos(ang), math.sin(ang), 1 - math.cos(ang)
    return np.array([[c + x * x * C, x * y * C - z * s, x * z * C + y * s],
                     [y * x * C + z * s, c + y * y * C, y * z * C - x * s],
                     [z * x * C - y * s, z * y * C + x * s, c + z * z * C]])


def align(src, direction):
    """Rotation taking unit vector src onto `direction`."""
    s = np.asarray(src, np.float64)
    s = s / max(np.linalg.norm(s), 1e-12)
    d = np.asarray(direction, np.float64)
    d = d / max(np.linalg.norm(d), 1e-12)
    c = float(np.dot(s, d))
    if c > 1 - 1e-9:
        return np.eye(3)
    if c < -1 + 1e-9:
        return axis_angle(_perp(s), math.pi)
    return axis_angle(np.cross(s, d), math.acos(c))


def align_y(direction):
    """Rotation taking +y onto `direction`."""
    d = np.asarray(direction, np.float64)
    d = d / max(np.linalg.norm(d), 1e-12)
    if float(d[1]) < -1 + 1e-9:
        return rot_matrix([180, 0, 0])
    return align([0, 1, 0], d)


def parse_axis(v, default=None):
    """'x', '-z', 'y' or [x, y, z] -> a unit vector (or default)."""
    if isinstance(v, str):
        s = v.strip().lower()
        sign = -1.0 if s.startswith("-") else 1.0
        s = s.lstrip("+-")
        if s in ("x", "y", "z"):
            out = np.zeros(3)
            out["xyz".index(s)] = sign
            return out
        return None if default is None else np.asarray(default, np.float64)
    if isinstance(v, (list, tuple)) and len(v) >= 3:
        try:
            a = np.array([float(x) for x in v[:3]])
        except (TypeError, ValueError):
            return None if default is None else np.asarray(default, np.float64)
        if np.linalg.norm(a) > 1e-9 and np.all(np.isfinite(a)):
            return a / np.linalg.norm(a)
    return None if default is None else np.asarray(default, np.float64)


def view_matrix(yaw_deg, tilt_deg):
    """World -> view: turn about y (yaw), then tip the top towards the camera (tilt)."""
    return rot_matrix([tilt_deg, 0, 0]) @ rot_matrix([0, yaw_deg, 0])


def project(Vv, D, f, cx, cy):
    """Perspective: camera on +z at distance D looking at the origin. Returns (xy (n, 2), depth (n,))."""
    depth = D - Vv[:, 2]
    s = f / np.maximum(depth, 1e-6)
    return np.stack([cx + Vv[:, 0] * s, cy - Vv[:, 1] * s], 1), depth


def facing(Vv, F, D):
    """Face normals and whether each face looks at the camera (eye at (0, 0, D))."""
    n = face_normals(Vv, F)
    cen = Vv[F].mean(1)
    to_eye = np.array([0.0, 0.0, D]) - cen
    return n, np.einsum("ij,ij->i", n, to_eye) > 0, cen


def painter_order(depth):
    """Far to near (painter's algorithm): indices sorting by depth, largest first."""
    return np.argsort(-np.asarray(depth), kind="stable")


def convex_hull(P):
    """Monotone chain hull of 2D points (n, 2) -> (k, 2), counter-clockwise."""
    pts = sorted(set(map(tuple, np.round(np.asarray(P, np.float64), 2).tolist())))
    if len(pts) <= 2:
        return np.array(pts, np.float64).reshape(-1, 2)

    def cross(o, a, b):
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])
    lower, upper = [], []
    for p in pts:
        while len(lower) >= 2 and cross(lower[-2], lower[-1], p) <= 0:
            lower.pop()
        lower.append(p)
    for p in reversed(pts):
        while len(upper) >= 2 and cross(upper[-2], upper[-1], p) <= 0:
            upper.pop()
        upper.append(p)
    return np.array(lower[:-1] + upper[:-1], np.float64)


def _norm(v):
    v = np.asarray(v, np.float64)
    return v / np.linalg.norm(v)


KEY = _norm([-0.45, 0.75, 0.55])
RIM = _norm([0.75, 0.3, -0.6])
RIM_TINT = np.array([0.62, 0.72, 1.0])
HALF = _norm(KEY + np.array([0, 0, 1.0]))
FILL = _norm([0.75, 0.05, 0.6])   # a soft fill from the right (studio)
SHADOW_LIGHT = _norm(KEY * 0.45 + np.array([0, 1.0, 0]))   # mostly from above: shadows stay under the model


def _tonemap(c):
    """Soft shoulder above 0.8 (highlights roll off instead of clipping flat)."""
    hi = c > 0.8
    out = np.where(hi, 0.8 + 0.2 * (1 - np.exp(-(c - 0.8) / 0.2)), c)
    return np.clip(out, 0, 1)


def shade_rgba(base, n, to_eye, style, glow=None, mat=None, ao=None):
    """Colours (m, 3) in 0..1 and opacity (m,) for faces with view-space normals n and eye vectors to_eye.
    mat: (m, 4) roughness, metalness, opacity, clearcoat per face (None: plastic)."""
    m = len(n)
    v = to_eye / np.maximum(np.linalg.norm(to_eye, axis=1, keepdims=True), 1e-9)
    if mat is None:
        rough, metal, opac, coat = (np.full(m, x) for x in (0.45, 0.0, 1.0, 0.15))
    else:
        rough, metal, opac, coat = mat[:, 0], mat[:, 1], mat[:, 2], mat[:, 3]
    ndl = n @ KEY
    ndh = np.clip(n @ HALF, 0, 1)
    ndv = np.clip(np.einsum("ij,ij->i", n, v), 0, 1)
    fres = 0.04 + 0.96 * (1 - ndv) ** 5
    if style == "illustrated":
        band = np.where(ndl < 0.0, 0.62, np.where(ndl < 0.55, 0.84, 1.0))
        if ao is not None:
            band = band * (0.82 + 0.18 * ao)
        col = base * band[:, None]
        shiny = (1 - rough) * np.maximum(metal, coat)
        hi = (ndh > 0.975 - 0.03 * shiny)[:, None]
        col = np.where(hi, col + (1 - col) * 0.45, col)
        # metals: a second, darker band where the floor reflects (reads as metal in marker)
        col = np.where(((metal > 0.5) & (ndl > 0.0) & (ndl < 0.25))[:, None], col * 0.8, col)
        alpha = np.clip(opac + (1 - opac) * fres * 1.2 + (1 - opac) * 0.1, 0, 1)
    else:
        wrap = 0.2 + 0.3 * rough
        diff = np.clip((ndl + wrap) / (1 + wrap), 0, 1) ** 1.2 * 0.8 + 0.2 * np.clip(n @ FILL, 0, 1)
        amb = 0.33 + 0.13 * n[:, 1]
        if ao is not None:
            amb = amb * ao
            diff = diff * (0.55 + 0.45 * ao)
        # procedural studio: a bright softbox where the key is, a lit ceiling, a dark floor
        r = 2 * ndv[:, None] * n - v
        softbox = np.exp(-(1 - np.clip(r @ KEY, -1, 1)) / (0.03 + 0.35 * rough))
        sky = np.clip((r[:, 1] + 0.25) / 0.9, 0, 1)
        env = 0.26 + 0.6 * sky * sky * (3 - 2 * sky) + 1.1 * softbox
        env = env * (1 - 0.55 * rough) + 0.3 * rough
        expo = 6 + 220 * (1 - rough) ** 3
        spec = ndh ** expo * (0.12 + 1.1 * (1 - rough) ** 2)
        rim = (1 - ndv) ** 2.4 * np.clip(n @ RIM + 0.35, 0, 1) * 0.55
        diel = (base * (amb + diff)[:, None] + spec[:, None] * 0.85 + (fres * coat * env * 0.8)[:, None]
                + rim[:, None] * RIM_TINT)
        met_f = base + (1 - base) * ((1 - ndv) ** 5)[:, None]
        met = (base * (0.12 * amb + 0.22 * diff)[:, None] + met_f * env[:, None] * 0.9 + spec[:, None] * base * 1.2
               + rim[:, None] * RIM_TINT * 0.45)
        k = np.clip(metal, 0, 1)[:, None]
        col = diel * (1 - k) + met * k
        glass = opac < 0.99
        if glass.any():
            gcol = base * (0.22 + 0.25 * diff)[:, None] + (fres * env)[:, None] * 1.1 + spec[:, None] * 1.3 + rim[:, None] * RIM_TINT
            col = np.where(glass[:, None], gcol, col)
        alpha = np.clip(opac + (1 - opac) * (fres * 1.6 + spec), 0, 1)
        col = _tonemap(col)
    if glow is not None and np.any(glow):
        g = np.clip(np.asarray(glow, np.float64), 0, 1)
        lit = base * (0.92 + 0.22 * np.clip(ndl, 0, 1))[:, None] + (ndh ** 20 * 0.3)[:, None]
        col = col * (1 - g[:, None]) + lit * g[:, None]
        alpha = np.maximum(alpha, g)
    return np.clip(col, 0, 1), alpha


def shade(base, n, to_eye, style, glow=None, mat=None, ao=None):
    """Colours (m, 3) in 0..1 (see shade_rgba)."""
    return shade_rgba(base, n, to_eye, style, glow, mat, ao)[0]


# ---------------------------------------------------------------------------------------------- presets
def _r(v):
    return [round(float(c), 4) for c in v]


def _atom():
    parts = []
    nuc = [(0, 0, 0), (.32, .1, .05), (-.25, .18, .12), (.05, -.3, .1), (-.1, .05, -.32), (.15, .25, -.2),
           (-.28, -.18, -.12)]
    for i, p in enumerate(nuc):
        parts.append({"shape": "sphere", "pos": list(p), "size": .42, "beat": 0,
                      "color": "#FFB38A" if i % 2 == 0 else "#C9D6F5",
                      "label": "nucleus" if i == 0 else ""})
    tilts = [(70, 0, 0), (70, 60, 0), (70, -60, 0)]
    for i, rot in enumerate(tilts):
        R = rot_matrix(rot)
        parts.append({"shape": "torus", "pos": [0, 0, 0], "size": [3.2, 3.2, 3.2], "thick": 0.04, "rot": list(rot),
                      "color": brand.STARLIGHT, "label": "orbital" if i == 0 else "", "beat": 1})
        parts.append({"shape": "sphere", "pos": _r(R @ np.array([1.6, 0, 0])), "size": .26,
                      "color": brand.NEBULA_CYAN, "motion": "orbit", "glow": True, "beat": 2,
                      "axis": _r(R @ np.array([0, 1.0, 0])), "period": 3.2 + i * 0.7,
                      "label": "electron" if i == 1 else ""})
    return {"title": "Atom", "parts": parts}


def _solar():
    parts = [{"shape": "sphere", "pos": [0, 0, 0], "size": 1.25, "color": brand.GOLD, "glow": True, "motion": "spin",
              "label": "Sun"}]
    planets = [("Mercury", 1.35, .3, "#C9C2B8"), ("Venus", 1.9, .42, "#F2D4A0"), ("Earth", 2.5, .46, "#6FA8FF"),
               ("Mars", 3.1, .36, "#FF8A66")]
    for i, (name, r, s, c) in enumerate(planets):
        parts.append({"shape": "torus", "pos": [0, 0, 0], "size": [2 * r, 2 * r, 2 * r], "thick": 0.01,
                      "color": brand.STARLIGHT})
        a = 1.1 + i * 1.7
        parts.append({"shape": "sphere", "pos": [round(r * math.cos(a), 4), 0, round(r * math.sin(a), 4)], "size": s,
                      "color": c, "motion": "orbit", "period": 5.0 * (r / 1.35) ** 1.5, "label": name})
    return {"title": "Inner solar system", "parts": parts, "tilt": 28}


def _molecule():
    dirs = [(1, 1, 1), (1, -1, -1), (-1, 1, -1), (-1, -1, 1)]
    parts = [{"shape": "sphere", "pos": [0, 0, 0], "size": 1.0, "color": "#5E6A8E", "label": "carbon", "mat": "gloss"}]
    for i, d in enumerate(dirs):
        u = np.array(d, np.float64) / math.sqrt(3)
        parts.append({"shape": "cylinder", "pos": _r(u * 0.42), "to": _r(u * 1.3), "size": .16, "color": "#C9D6F5",
                      "label": "bond" if i == 1 else ""})
        parts.append({"shape": "sphere", "pos": _r(u * 1.55), "size": .62, "color": "#F4F8FF", "mat": "gloss",
                      "label": "hydrogen" if i == 0 else ""})
    return {"title": "Methane (CHâ‚„)", "parts": parts}


def _dice():
    pips = {1: [(0, 0)], 2: [(-1, -1), (1, 1)], 3: [(-1, -1), (0, 0), (1, 1)], 4: [(-1, -1), (1, -1), (-1, 1), (1, 1)],
            5: [(-1, -1), (1, -1), (0, 0), (-1, 1), (1, 1)], 6: [(-1, -1), (-1, 0), (-1, 1), (1, -1), (1, 0), (1, 1)]}
    faces = {1: ((0, 1, 0), (1, 0, 0), (0, 0, 1)), 6: ((0, -1, 0), (1, 0, 0), (0, 0, 1)),
             2: ((0, 0, 1), (1, 0, 0), (0, 1, 0)), 5: ((0, 0, -1), (1, 0, 0), (0, 1, 0)),
             3: ((1, 0, 0), (0, 0, 1), (0, 1, 0)), 4: ((-1, 0, 0), (0, 0, 1), (0, 1, 0))}
    parts = [{"shape": "box", "size": 2.0, "mat": "ceramic", "color": "#F1EEE8", "name": "die", "label": "a six-sided die",
              "motion": "spin", "axis": [0.3, 1, 0.2], "period": 9}]
    for k, (nrm, a, b) in faces.items():
        for (i, j) in pips[k]:
            p = np.array(nrm) * 0.97 + np.array(a) * i * 0.5 + np.array(b) * j * 0.5
            parts.append({"shape": "sphere", "pos": _r(p), "size": 0.3 if k != 1 else 0.42, "parent": "die",
                          "color": "#C0392B" if k == 1 else "#26282C", "mat": "gloss", "beat": 1})
    return {"title": "Dice", "parts": parts, "tilt": 26}


def _globe():
    parts = [{"shape": "group", "name": "earth", "rot": [0, 0, 23.4], "motion": "spin", "period": 14},
             {"shape": "sphere", "size": 2.0, "parent": "earth", "mat": "gloss", "color": "#3F7FCB", "label": "Earth"}]
    for lat in (-60, -30, 0, 30, 60):
        rr = 2.02 * math.cos(math.radians(lat))
        parts.append({"shape": "torus", "pos": [0, round(1.01 * math.sin(math.radians(lat)), 4), 0], "parent": "earth",
                      "size": round(rr, 4), "thick": 0.012, "color": brand.GOLD if lat == 0 else "#DCE8FF",
                      "label": "equator" if lat == 0 else "", "beat": 1})
    for lon in range(0, 180, 30):
        parts.append({"shape": "torus", "size": 2.02, "thick": 0.012, "rot": [90, lon, 0], "parent": "earth",
                      "color": "#DCE8FF", "beat": 2, "label": "meridian" if lon == 0 else ""})
    parts.append({"shape": "cylinder", "from": [0, -1.35, 0], "to": [0, 1.35, 0], "size": 0.05, "parent": "earth",
                  "mat": "steel", "label": "axis", "beat": 2})
    return {"title": "Globe", "parts": parts, "tilt": 16}


def _dna():
    parts, n, turns, h, r = [], 40, 2.0, 4.0, 0.8
    s = np.linspace(0, 1, n)
    for k, (c, lab) in enumerate((("#7FA8FF", "backbone"), ("#FF9EC0", ""))):
        a = s * turns * 2 * np.pi + k * np.pi
        pts = np.stack([r * np.cos(a), -h / 2 + h * s, r * np.sin(a)], 1)
        parts.append({"shape": "pipe", "points": [_r(p) for p in pts], "r": 0.09, "color": c, "mat": "gloss",
                      "parent": "helix", "label": lab, "beat": 0})
    pair = [("#FFC95C", "#7BE0B5"), ("#FF8A73", "#8FD3FF")]
    for i in range(2, n - 1, 3):
        a = s[i] * turns * 2 * np.pi
        p0 = np.array([r * math.cos(a), -h / 2 + h * s[i], r * math.sin(a)])
        p1 = np.array([-p0[0], p0[1], -p0[2]])
        mid = (p0 + p1) / 2
        ca, cb = pair[(i // 3) % 2]
        parts.append({"shape": "cylinder", "from": _r(p0 * 0.92), "to": _r(mid), "size": 0.08, "color": ca,
                      "parent": "helix", "beat": 1, "label": "base pair" if i == 11 else ""})
        parts.append({"shape": "cylinder", "from": _r(mid), "to": _r(p1 * 0.92), "size": 0.08, "color": cb,
                      "parent": "helix", "beat": 1})
    parts.insert(0, {"shape": "group", "name": "helix", "motion": "spin", "period": 10})
    return {"title": "DNA double helix", "parts": parts, "tilt": 10}


def _gears():
    return {"title": "Gear train", "tilt": 24, "yaw": -20, "parts": [
        {"shape": "gear", "r": 1.0, "teeth": 18, "w": 0.32, "hole": 0.22, "mat": "steel", "pos": [-0.98, 0, 0],
         "motion": "spin", "axis": "z", "period": 6, "label": "driver"},
        {"shape": "gear", "r": 0.62, "teeth": 11, "w": 0.32, "hole": 0.14, "mat": "brass", "pos": [0.62, 0, 0],
         "rot": [0, 0, 8], "motion": "spin", "axis": "-z", "period": 6 * 11 / 18, "label": "driven"},
        {"shape": "cylinder", "from": [-0.98, 0, -0.5], "to": [-0.98, 0, 0.5], "size": 0.2, "mat": "chrome", "beat": 1,
         "label": "axle"},
        {"shape": "cylinder", "from": [0.62, 0, -0.5], "to": [0.62, 0, 0.5], "size": 0.13, "mat": "chrome", "beat": 1},
    ]}


def _arrows():
    parts = []
    for i, x in enumerate((-1.5, -0.5, 0.5, 1.5)):
        for j, z in enumerate((-1.5, -0.5, 0.5, 1.5)):
            v = np.array([-z, 0.25, x])            # a swirl (curl) field
            mag = float(np.linalg.norm(v))
            c = ["#8FD3FF", "#7FA8FF", "#B7A6FF", "#FF9EC0"][min(3, int(mag / 0.6))]
            parts.append({"shape": "arrow", "pos": [x, 0, z], "axis": _r(v), "size": [0.5, 0.35 + 0.25 * mag, 0.5],
                          "color": c, "beat": (i + j) // 2, "mat": "gloss"})
    parts[5]["label"] = "flow"
    parts.append({"shape": "plane", "size": [4.2, 1, 4.2], "pos": [0, -0.5, 0], "color": "#C9D6F5", "mat": "matte",
                  "opacity": 0.35, "beat": 0})
    return {"title": "Vector field", "parts": parts, "tilt": 32}


def _house():
    roof = [[-1.25, 0], [1.25, 0], [0, 0.95]]
    return {"title": "House", "tilt": 18, "yaw": -32, "parts": [
        {"shape": "box", "size": [2.2, 1.5, 1.8], "pos": [0, 0.75, 0], "color": "cream", "mat": "matte", "label": "walls"},
        {"shape": "extrude", "pts": roof, "depth": 2.1, "pos": [0, 1.5, 0], "color": "red", "mat": "paint",
         "label": "roof"},
        {"shape": "box", "size": [0.25, 0.7, 0.25], "pos": [0.6, 2.05, -0.3], "color": "brown", "mat": "matte"},
        {"shape": "box", "size": [0.5, 0.85, 0.06], "pos": [0, 0.43, 0.91], "color": "brown", "mat": "wood",
         "label": "door", "beat": 1},
        {"shape": "box", "size": [0.45, 0.4, 0.05], "pos": [-0.65, 0.95, 0.91], "mat": "glass", "color": "sky",
         "mirror": "x", "beat": 1, "label": "windows"},
        {"shape": "plane", "size": [3.6, 1, 3.0], "pos": [0, 0, 0.2], "color": "grass", "mat": "matte", "beat": 0},
    ]}


def _tree():
    return {"title": "Tree", "tilt": 14, "parts": [
        {"shape": "cylinder", "size": [0.32, 1.6, 0.32], "top": 0.65, "pos": [0, 0.8, 0], "mat": "wood", "label": "trunk"},
        {"shape": "blob", "size": [1.7, 1.4, 1.6], "pos": [0, 2.0, 0], "color": "leaf", "mat": "soft", "seed": 2,
         "label": "canopy", "beat": 1, "motion": "pulse", "amount": 0.025, "period": 3.2},
        {"shape": "blob", "size": [1.1, 0.95, 1.1], "pos": [-0.55, 1.65, 0.35], "color": "green", "mat": "soft",
         "seed": 5, "beat": 1},
        {"shape": "blob", "size": [1.0, 0.9, 1.0], "pos": [0.6, 1.7, -0.25], "color": "green", "mat": "soft",
         "seed": 8, "beat": 1},
        {"shape": "sphere", "size": 0.16, "pos": [0.35, 1.75, 0.68], "color": "red", "mat": "gloss", "beat": 2,
         "label": "apple", "around": {"count": 4, "axis": "y", "center": [0, 1.75, 0]}},
    ]}


def _cup():
    cup = [[0.62, 1.0], [0.58, 0.55], [0.48, 0.12], [0.4, 0.0], [0.0, 0.0]]
    saucer = [[0.0, 0.05], [0.55, 0.05], [0.95, 0.12], [1.0, 0.09], [0.6, 0.0], [0.0, -0.02]]
    steam = [[0, 1.1, 0], [0.08, 1.35, 0], [-0.06, 1.6, 0], [0.05, 1.85, 0]]
    return {"title": "Coffee cup", "tilt": 24, "yaw": -40, "parts": [
        {"shape": "lathe", "profile": saucer, "pos": [0, -0.08, 0], "mat": "ceramic", "label": "saucer"},
        {"shape": "lathe", "profile": cup, "mat": "ceramic", "color": "white", "label": "cup", "smooth": True},
        {"shape": "torus", "r": 0.24, "tube": 0.05, "pos": [0.64, 0.55, 0], "rot": [90, 0, 0], "mat": "ceramic"},
        {"shape": "cylinder", "r": 0.57, "h": 0.02, "pos": [0, 0.86, 0], "color": "#4A2C1C", "mat": "gloss",
         "label": "coffee", "beat": 1},
        {"shape": "pipe", "points": steam, "r": 0.035, "color": "white", "mat": "glass", "beat": 2, "motion": "bob",
         "amount": 0.05, "period": 2.6, "label": "steam"},
        {"shape": "pipe", "points": [[p[0] + 0.22, p[1] - 0.05, p[2]] for p in steam], "r": 0.03, "color": "white",
         "mat": "glass", "beat": 2, "motion": "bob", "amount": 0.05, "period": 3.1},
    ]}


def _spring():
    return {"title": "Spring", "tilt": 12, "parts": [
        {"shape": "spring", "r": 0.5, "h": 2.0, "coils": 7, "wire": 0.06, "mat": "steel", "label": "coil",
         "motion": "pulse", "amount": 0.06, "period": 1.4},
        {"shape": "cylinder", "r": 0.7, "h": 0.12, "pos": [0, -1.08, 0], "mat": "iron", "label": "base"},
        {"shape": "sphere", "r": 0.35, "pos": [0, 1.4, 0], "mat": "gloss", "color": "red", "label": "weight",
         "motion": "bob", "amount": 0.12, "period": 1.4},
    ]}


PRESETS = {"atom": _atom, "solar": _solar, "solar system": _solar, "solar_system": _solar,
           "molecule": _molecule, "methane": _molecule, "dice": _dice, "die": _dice, "cube": _dice,
           "globe": _globe, "earth": _globe, "dna": _dna, "helix": _dna, "gear": _gears, "gears": _gears,
           "arrows": _arrows, "arrow field": _arrows, "field": _arrows, "vector field": _arrows,
           "house": _house, "building": _house, "tree": _tree, "cup": _cup, "coffee": _cup, "coffee cup": _cup,
           "mug": _cup, "spring": _spring}


def expand(spec: dict) -> dict:
    """Merge a named preset ({"preset": "atom"}) under the mark's own fields."""
    name = str(spec.get("preset") or "").strip().lower().replace("-", " ")
    if name in PRESETS or name.replace(" ", "_") in PRESETS:
        base = PRESETS.get(name, PRESETS.get(name.replace(" ", "_")))()
        out = dict(base)
        out.update({k: v for k, v in spec.items() if k != "preset" and v not in (None, "", [])})
        if not spec.get("parts"):
            out["parts"] = base["parts"]
        return out
    return dict(spec)


# ---------------------------------------------------------------------------------------------- placement
def _vec3(v, default):
    if v is None:
        return None if default is None else np.array(default, np.float64)
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return np.array([float(v)] * 3)
    try:
        a = [float(x) for x in list(v)[:3]]
    except (TypeError, ValueError):
        return None if default is None else np.array(default, np.float64)
    if not a or not all(math.isfinite(x) for x in a):
        return None if default is None else np.array(default, np.float64)
    if len(a) == 1:
        a = a * 3
    dflt = default if default is not None else [0, 0, 0]
    while len(a) < 3:
        a.append(dflt[len(a)])
    return np.array(a, np.float64)


def _words(s) -> set:
    return {w.rstrip("s") for w in re.split(r"[^a-z0-9]+", str(s or "").lower()) if len(w) > 1}


def model_targets(nodes, parts=None) -> list:
    """Click targets of a real model: [(label, centre [x, y, z], radius)] in the model's own units.
    nodes: assets3d.part_names (its named nodes / meshes). parts (Merope's "parts" on the model part): names the user
    may click, matched to the nodes by their words ("left ventricle" -> node "LeftVentricle_low"), and/or
    {"name": "...", "at": [x, y, z], "r": 0.3} points of her own on the model. Without parts every named node is a
    target under its own (cleaned) name."""
    nodes = [(str(n), np.asarray(c, np.float64), float(r)) for n, c, r in (nodes or [])]
    if not parts:
        return [(n, c.tolist(), r) for n, c, r in nodes][:64]
    if isinstance(parts, (str, dict)):
        parts = [parts]
    out = []
    for q in list(parts)[:64]:
        if isinstance(q, dict):
            label = str(q.get("name") or q.get("label") or "")[:40]
            at = q.get("at", q.get("pos"))
            if label and isinstance(at, (list, tuple)) and len(at) == 3:
                try:
                    out.append((label, [float(v) for v in at], max(0.05, float(q.get("r", 0.35)))))
                except (TypeError, ValueError):
                    pass
                continue
            q = label
        label = str(q or "").strip()[:40]
        ws = _words(label)
        if not ws:
            continue
        best, best_s = None, 0.0
        for n, c, r in nodes:
            nw = _words(n)
            s = len(ws & nw) / max(len(ws | nw), 1)
            if s > best_s:
                best, best_s = (c, r), s
        if best is not None and best_s >= 0.34:
            out.append((label, best[0].tolist(), best[1]))
    return out


def expand_models(raw: list) -> list:
    """Parts with "model" (a few words, e.g. "police car") become the real CC0 model (merope/assets3d.py): a named
    group part carrying the position, turn, motion, label and beat, and one child part per colour. The main app
    downloads the model before the mark arrives ("model_path"); without it the part is a plain labelled box."""
    out = []
    for k, d in enumerate(raw):
        if not isinstance(d, dict) or not d.get("model"):
            out.append(d)
            continue
        path = d.get("model_path")
        groups = []
        try:
            from . import assets3d
            if not path:   # already downloaded earlier? (never downloads here: drawing must not wait)
                m = assets3d.find(str(d["model"]))
                if m is not None and assets3d.path_for(m).exists():
                    path = str(assets3d.path_for(m))
            if path:
                size = d.get("size")
                size = float(max(size)) if isinstance(size, (list, tuple)) and size else float(size or 2.0)
                base = _rgb(d.get("color"), k, "illustrated") if d.get("color") else None
                groups = assets3d.groups(path, size, base)
        except Exception:  # noqa: BLE001 - a broken file: the plain box below
            groups = []
        if not groups:
            fb = {kk: v for kk, v in d.items() if kk not in ("model", "model_path")}
            fb.setdefault("shape", "box")
            fb.setdefault("label", str(d["model"])[:40])
            out.append(fb)
            continue
        name = str(d.get("name") or f"model{k}")
        grp = {kk: v for kk, v in d.items() if kk not in ("model", "model_path", "shape", "size", "color", "mat",
                                                          "parts")}
        grp.update(shape="group", name=name)
        out.append(grp)
        try:
            nodes = assets3d.part_names(path, size)
        except Exception:  # noqa: BLE001
            nodes = []
        targets = model_targets(nodes, d.get("parts"))
        for j, (V, F, rgb) in enumerate(groups):
            hexc = "#%02X%02X%02X" % tuple(int(max(0, min(1, c)) * 255) for c in rgb)
            child = {"shape": "raw", "rawV": V, "rawF": F, "color": hexc, "parent": name}
            if j == 0 and targets:
                child["pick"] = targets
            if d.get("beat") is not None:
                child["beat"] = d["beat"]
            if d.get("mat"):
                child["mat"] = str(d["mat"]).split(":")[0] + ":" + hexc
            out.append(child)
    return out


def place(raw: list) -> list:
    """Expand copies {count, step, turn}, around {count, axis, center, arc} and mirror 'x' | ['x', 'z'] into
    placed part dicts (each copy gets _R (an extra turn), _mirror and _copy_of)."""
    out = []
    for ri, d in enumerate(raw):
        if not isinstance(d, dict):
            continue
        d = dict(d)
        d["_raw"] = ri
        shape = ALIASES.get(str(d.get("shape", "box")).lower(), str(d.get("shape", "box")).lower())
        pos = _vec3(d.get("pos", d.get("at")), [0, 0, 0])
        rod = d.get("to") is not None and shape in ("cylinder", "capsule", "cone", "tube", "box", "arrow", "spring")
        rot = _vec3(d.get("rot", d.get("rotate")), [0, 0, 0])
        ident = (lambda v: v)
        # each placement: (point map, rot, extra turn, mirror signs)
        places = [(ident, rot, np.eye(3), None)]
        cp = d.get("copies") if shape != "group" else None
        if isinstance(cp, dict):
            n = int(_num(cp, "count", 1, 1, 60))
            step = _vec3(cp.get("step"), [0, 0, 0])
            turn = _vec3(cp.get("turn"), [0, 0, 0])
            for i in range(1, n):
                places.append(((lambda v, o=step * i: v + o), rot + turn * i, np.eye(3), None))
        ar = d.get("around") if shape != "group" else None
        if isinstance(ar, dict):
            n = int(_num(ar, "count", 1, 1, 72))
            axis = parse_axis(ar.get("axis"), [0, 1, 0])
            center = _vec3(ar.get("center"), [0, 0, 0])
            arc = _num(ar, "arc", 360, -360, 360)
            gap = arc / n if abs(arc) >= 360 else arc / max(1, n - 1)
            row = list(places)
            for i in range(1, n):
                Ra = axis_angle(axis, math.radians(gap * i))
                for fn, r, R0, s in row:
                    places.append(((lambda v, fn=fn, Ra=Ra: Ra @ (fn(v) - center) + center), r, Ra @ R0, s))
        mirror = d.get("mirror") if shape != "group" else None
        axes = [str(a).strip().lower().lstrip("+-") for a in (mirror if isinstance(mirror, list) else [mirror] if mirror else [])]
        axes = [a for a in axes if a in ("x", "y", "z")]
        if axes:
            refl = []
            for mask in range(1, 1 << len(axes)):
                s = np.ones(3)
                for k, a in enumerate(axes):
                    if mask & (1 << k):
                        s["xyz".index(a)] = -1
                if not any(np.allclose(s, q) for q in refl):
                    refl.append(s)
            row = list(places)
            for s in refl:
                for fn, r, R0, _ in row:
                    places.append(((lambda v, fn=fn, s=s: fn(v) * s), r, R0, s))
        first = len(out)
        for k, (fn, r, R0, s) in enumerate(places):
            q = dict(d)
            q.pop("copies", None), q.pop("around", None), q.pop("mirror", None)
            if rod:   # a rod stands between its (moved) points
                a = _vec3(d.get("from", d.get("pos", d.get("at"))), [0, 0, 0])
                b = _vec3(d.get("to"), [0, 1, 0])
                q["from"], q["to"] = fn(a).tolist(), fn(b).tolist()
                q.pop("pos", None), q.pop("at", None)
                out.append(q)
            else:
                q["pos"] = fn(pos).tolist()
                q.pop("at", None)
                q["rot"] = r.tolist()
                q.pop("rotate", None)
                if not np.allclose(R0, np.eye(3)):
                    q["_R"] = R0
                if s is not None:
                    q["_mirror"] = s
                out.append(q)
            q = out.pop()
            if k:
                q["_copy_of"] = first
                q["_copy_k"] = k
                q["label"] = ""
                if q.get("name"):
                    q["name"] = f"{q['name']} {k + 1}"
            out.append(q)
            if len(out) >= MAX_PLACED:
                return out
    return out


def _rgb(c, i, style="studio"):
    if isinstance(c, str) and c.strip().lower() in TONES:
        q = QColor(TONES[c.strip().lower()][1 if style == "illustrated" else 0])
    else:
        q = QColor(str(c)) if c else QColor()
    if not q.isValid():
        q = QColor(PART_COLORS[i % len(PART_COLORS)])
    return np.array([q.redF(), q.greenF(), q.blueF()])


def parse_mat(d: dict, i: int, style: str):
    """-> (rgb, (rough, metal, opacity, coat), emissive 0..1, mat name)."""
    name, tint = "", None
    m = d.get("mat") or d.get("material")
    if isinstance(m, str) and m.strip():
        bits = [s.strip() for s in m.strip().lower().split(":")]
        name = MAT_ALIASES.get(bits[0], bits[0])
        tint = bits[1] if len(bits) > 1 and bits[1] else None
        if name not in MATERIALS:  # a bare colour ('red' = gloss red)
            tint, name = bits[0], "gloss"
    base = MATERIALS.get(name, DEFAULT_MAT)
    color = d.get("color") or tint or base[0]
    rgb = _rgb(color, i, style)
    rough, metal, opac, emit, coat = base[1], base[2], base[3], base[4], base[5]
    if d.get("rough") is not None or d.get("roughness") is not None:
        rough = _num(d, "rough" if d.get("rough") is not None else "roughness", rough, 0.02, 1)
    if d.get("metal") is not None or d.get("metalness") is not None:
        metal = _num(d, "metal" if d.get("metal") is not None else "metalness", metal, 0, 1)
    if d.get("opacity") is not None:
        opac = _num(d, "opacity", opac, 0.05, 1)
    g = d.get("glow")
    if g is True or (isinstance(g, (int, float)) and not isinstance(g, bool) and g > 0):
        emit = 1.0 if g is True else min(1.0, float(g))
    return rgb, (rough, metal, opac, coat), emit, name or "plastic"


class Motion:
    def __init__(self, kind, o: dict):
        self.kind = kind
        self.axis = parse_axis(o.get("axis"), [0, 1, 0])
        self.period = _num(o, "period", 0, 0, 600) or None
        self.speed = _num(o, "speed", 1.0, 0.05, 8.0)
        self.amount = _num(o, "amount", 0, -5, 50) if o.get("amount") is not None else None
        self.center = _vec3(o.get("center"), None)
        pts = _points(o.get("points"))
        self.closed = bool(o.get("closed", True)) and not o.get("once")
        self.once = bool(o.get("once"))
        self.path = catmull(pts, 12, self.closed) if len(pts) >= 2 else None
        if self.path is not None:
            seg = np.linalg.norm(np.diff(np.vstack([self.path, self.path[:1]]) if self.closed else self.path, axis=0), axis=1)
            self.cum = np.r_[0, np.cumsum(seg)]
            self.length = float(self.cum[-1]) or 1.0

    def at_path(self, s):
        """Point at arc-length fraction s (0..1) along the path."""
        P = np.vstack([self.path, self.path[:1]]) if self.closed else self.path
        L = s * self.length
        k = int(np.searchsorted(self.cum, L, side="right"))
        k = max(1, min(k, len(P) - 1))
        u = (L - self.cum[k - 1]) / max(self.cum[k] - self.cum[k - 1], 1e-9)
        return P[k - 1] + (P[k] - P[k - 1]) * min(max(u, 0.0), 1.0)


def parse_motions(d: dict):
    m = d.get("motion")
    items = []
    if isinstance(m, str):
        items = [(m, d)]
    elif isinstance(m, dict):
        if m.get("type") or m.get("kind"):
            items = [(m.get("type") or m.get("kind"), {**d, **m})]
        else:
            items = [(k, {**d, **(v if isinstance(v, dict) else {})}) for k, v in m.items()]
    elif isinstance(m, list):
        for x in m[:4]:
            if isinstance(x, str):
                items.append((x, d))
            elif isinstance(x, dict) and (x.get("type") or x.get("kind")):
                items.append((x.get("type") or x.get("kind"), {**d, **x}))
    if d.get("path") and isinstance(d.get("path"), list) and not any(str(k).lower() == "path" for k, _ in items):
        items.append(("path", {**d, "points": d["path"]}))
    out = []
    for k, o in items:
        k = str(k or "").lower().strip()
        if k in MOTIONS and k != "none":
            if k == "path":
                o = dict(o)
                if o.get("points") is None and isinstance(d.get("path"), list):
                    o["points"] = d["path"]
            out.append(Motion(k, o))
    return out


class Part:
    def __init__(self, d: dict, i: int, style="studio"):
        self.i = i
        raw_shape = str(d.get("shape", "box")).lower()
        self.shape = ALIASES.get(raw_shape, raw_shape)
        if self.shape not in SHAPES:
            self.shape = "box"
        self.name = str(d.get("name") or "")[:40]
        self.parent_ref = d.get("parent")
        self.parent = None
        self.pos = _vec3(d.get("pos", d.get("at")), [0, 0, 0])
        self.R = rot_matrix(_vec3(d.get("rot", d.get("rotate")), [0, 0, 0]))
        self.params = d
        self.mirror = np.asarray(d.get("_mirror"), np.float64) if d.get("_mirror") is not None else None
        self.copy_of = d.get("_copy_of")
        self.copy_k = int(d.get("_copy_k", 0) or 0)
        size = d.get("size")
        # which way the part points: "dir" (or "axis" when the part has no motion; with one, axis is its axis)
        axis = parse_axis(d.get("dir") if d.get("dir") is not None else None if d.get("motion") else d.get("axis"))
        natural = STANDS_ALONG.get(self.shape, (0, 1, 0))
        if axis is not None and self.shape not in ("pipe",) and not (self.shape == "arrow" and d.get("points")):
            self.R = self.R @ align(natural, axis)
        self.size_given = size is not None
        if d.get("from") is not None and d.get("to") is not None and self.shape in (
                "cylinder", "capsule", "cone", "tube", "box", "arrow", "spring"):
            a, b = _vec3(d.get("from"), [0, 0, 0]), _vec3(d.get("to"), [0, 1, 0])
            if d.get("_shift") is not None:
                a, b = a + np.asarray(d["_shift"]), b + np.asarray(d["_shift"])
            self._rod(a, b, size, d)
        elif d.get("to") is not None and self.shape in ("cylinder", "capsule", "cone", "tube", "box", "arrow", "spring"):
            self._rod(self.pos, _vec3(d.get("to"), [0, 1, 0]), size, d)
        else:
            self.size = self._size(size, d)
        if d.get("_R") is not None:
            self.R = np.asarray(d["_R"]) @ self.R
        self.color, self.mat, self.emit, self.mat_name = parse_mat(d, i, style)
        self.glow = self.emit > 0
        self.label = str(d.get("label") or "")[:40]
        self.motions = parse_motions(d)
        self.motion = self.motions[0].kind if self.motions else "none"
        self.axis = self.motions[0].axis if self.motions else np.array([0, 1.0, 0])
        self.speed = self.motions[0].speed if self.motions else 1.0
        self.period = self.motions[0].period if self.motions else None
        self.thick = float(_num(d, "thick", 0.3, 0.01, 0.95))
        if self.shape == "torus" and d.get("r") is not None and d.get("thick") is None and d.get("size") is None:
            r = _num(d, "r", 1, 1e-3)
            tb = _num(d, "tube", 0.25 * r, 1e-3)
            self.thick = min(0.95, tb / (r + tb))
        self.detail_hint = float(_num(d, "detail", 1.0, 0.25, 1.5))
        self.phase = (i * 0.618) % 1.0
        b = d.get("beat")
        self.beat = int(_num(d, "beat", 0, 0, 40)) if b is not None else None
        self.cut = self._cut(d.get("cut"))
        self.ticks = self._ticks(d.get("tick"))
        self.tweens = []
        self.g0, self.gdur = 0.0, GROW["dur"]
        self.V = self.F = self.E = self.EF = None
        self.kind = "mesh"
        self.cur = dict(show=True, glow=None, rgb=None)

    # ---- params -------------------------------------------------------------------------------------------
    def _rod(self, a, b, size, d):
        vec = b - a
        L = float(np.linalg.norm(vec)) or 1.0
        if isinstance(size, (int, float)) and not isinstance(size, bool):
            t = float(size)
        elif size is not None:
            t = float(_vec3(size, [.15, 1, .15])[0])
        elif d.get("r") is not None:
            t = 2 * _num(d, "r", 0.075, 1e-3)
        else:
            t = 0.15
        self.size = np.array([abs(t), L, abs(t)])
        self.R = align_y(vec)
        self.pos = (a + b) / 2
        self.size_given = True
        if self.shape == "spring":
            self.params = {**d, "h": L}
            self.size_given = False

    def _size(self, size, d):
        s = self.shape
        if size is not None:
            v = _vec3(size, [1, 1, 1])
            if s == "torus" and isinstance(size, (int, float)):
                v = np.array([float(size), float(size), float(size)])
            return np.maximum(np.abs(v), 1e-3)
        r = d.get("r")
        h = d.get("h")
        if r is not None or h is not None:
            rr = _num(d, "r", 0.5, 1e-3, 100)
            hh = _num(d, "h", 2 * rr if s not in ("cylinder", "cone", "tube", "capsule") else 1.0, 1e-3, 100)
            if s in ("sphere", "blob", "poly"):
                return np.array([2 * rr] * 3)
            if s == "torus":
                tb = _num(d, "tube", 0.25 * rr, 1e-3, 100)
                return np.array([2 * (rr + tb)] * 3)
            if s == "capsule":
                return np.array([2 * rr, hh + 2 * rr, 2 * rr])
            if s in ("cylinder", "cone", "tube", "washer"):
                return np.array([2 * rr, hh if s != "washer" else 1.0, 2 * rr])
            if s == "box":
                return np.array([2 * rr, hh, 2 * rr])
        if s == "box" and d.get("w") is not None:
            return np.array([_num(d, "w", 1, 1e-3), _num(d, "h", 1, 1e-3), _num(d, "d", 1, 1e-3)])
        return np.array([1.0, 1.0, 1.0])

    @staticmethod
    def _cut(c):
        if not c:
            return None
        if c is True:
            return np.array([0, 0, 1.0]), 0.0
        if isinstance(c, dict):
            n = parse_axis(c.get("axis"), [0, 0, 1])
            return n, _num(c, "at", 0.0)
        n = parse_axis(c)
        return (n, 0.0) if n is not None else None

    @staticmethod
    def _ticks(t):
        if not isinstance(t, dict):
            return None
        out = {}
        for k in ("pos", "rot"):
            v = t.get(k)
            if isinstance(v, list) and len(v) == 3:
                fs = [compile_expr(x) for x in v]
                if all(f is not None for f in fs):
                    out[k] = fs
        for k in ("scale", "show", "glow"):
            if t.get(k) is not None:
                f = compile_expr(t[k])
                if f is not None:
                    out[k] = f
        return out or None

    # ---- geometry -----------------------------------------------------------------------------------------
    def radius(self):
        return float(np.linalg.norm(self.pos)) + 0.5 * float(np.linalg.norm(self.size)) * 0.82

    def build(self, detail, fig_r):
        """Bake size and rotation into the part's geometry. Uniform spheres become shaded discs ("balls": an exact
        silhouette at any size, one item to sort); hairline tori become 3D polylines ("loops"). Returns the
        triangle count."""
        self.kind = "mesh"
        if self.shape == "group":
            self.kind = "group"
        elif (self.shape == "sphere" and self.size.max() / self.size.min() < 1.05 and self.cut is None
              and not self.params.get("dome")):
            self.kind = "ball"
        tube = 0.25 * min(max(self.thick, 0.0), 0.9) * float(self.size[[0, 2]].mean())
        if self.shape == "torus" and tube / fig_r < 0.012 and self.cut is None:
            self.kind = "loop"
            n = max(24, min(64, int(48 * detail)))
            a = np.linspace(0, 2 * np.pi, n, endpoint=False)
            rr = 0.5 - 0.5 * min(max(self.thick, 0.0), 0.9)
            self.loop = (np.stack([rr * np.cos(a), np.zeros(n), rr * np.sin(a)], 1) * self.size) @ self.R.T
            if self.mirror is not None:
                self.loop = self.loop * self.mirror
            self.tube = tube
        if self.kind != "mesh":
            self.V, self.F = np.zeros((0, 3)), np.zeros((0, 3), np.int32)
            self.two_sided = False
            self.E, self.EF = np.zeros((0, 2), np.int32), np.zeros((0, 2), np.int32)
            self.crease = self.open = np.zeros(0, bool)
            self.hull_idx = np.zeros(0, np.int64)
            self.cut_face = np.zeros(0, bool)
            return 0
        p = self.params
        if self.shape == "cylinder" and max(self.size[0], self.size[2]) < 0.2 * fig_r:
            p = {**p, "rows": 1}   # a thin rod needs no rows
        V, F, self.two_sided = mesh(self.shape, detail * self.detail_hint,
                                    aspect=self.size[1] / max(self.size[0], self.size[2]), thick=self.thick,
                                    **{k: p.get(k) for k in ("top", "open", "inner", "points", "profile", "closed", "r",
                                                             "h", "coils", "wire", "teeth", "tooth", "w", "hole",
                                                             "pts", "outline", "depth", "faces", "seed", "lumps",
                                                             "fn", "grid", "res", "dome", "head", "headR", "smooth", "rows", "rawV", "rawF")
                                       if p.get(k) is not None})
        if self.shape in ABSOLUTE or (self.shape == "arrow" and p.get("points")):
            if self.size_given and len(V):
                lo, hi = V.min(0), V.max(0)
                ext = np.maximum(hi - lo, 1e-6)
                V = (V - (lo + hi) / 2) / ext * self.size
            elif p.get("scale") is not None:
                V = V * _vec3(p.get("scale"), [1, 1, 1])
        else:
            V = V * self.size
            if p.get("scale") is not None:
                V = V * _vec3(p.get("scale"), [1, 1, 1])
        V = V @ self.R.T
        if (self.shape in ABSOLUTE or self.shape == "arrow" and p.get("points")) and not self.size_given and len(V):
            self.size = np.maximum(V.max(0) - V.min(0), 1e-3)   # its extent (labels, glows, detail)
        if self.mirror is not None:
            V = V * self.mirror
            if np.prod(self.mirror) < 0:
                F = F[:, ::-1].copy()
        self.cut_face = np.zeros(len(F), bool)
        if self.cut is not None and len(F):
            n, at = self.cut
            keep = (V[F].mean(1) @ n) <= at
            F = F[keep]
            self.two_sided = True
            self.cut_face = np.ones(len(F), bool)   # their insides show through the opening: hatched
        self.V, self.F = V, F
        self.E, self.EF = edges_of(F, len(V))
        n = face_normals(V, F) if len(F) else np.zeros((0, 3))
        two = self.EF[:, 1] >= 0
        cosang = np.where(two, np.einsum("ij,ij->i", n[self.EF[:, 0]], n[np.maximum(self.EF[:, 1], 0)]), -1) \
            if len(self.EF) else np.zeros(0)
        self.crease = two & (cosang < (0.35 if self.shape in SMOOTH else 0.8))
        self.open = ~two
        k = min(len(V), 48)
        self.hull_idx = np.unique(np.linspace(0, len(V) - 1, k).astype(np.int64)) if len(V) else np.zeros(0, np.int64)
        return len(F)

    def sample_points(self):
        """A few points of the part (its own frame, size and rotation baked) for framing and shadows."""
        if self.kind == "ball":
            r = 0.5 * float(self.size[0])
            return np.array([[r, 0, 0], [-r, 0, 0], [0, r, 0], [0, -r, 0], [0, 0, r], [0, 0, -r]], np.float64)
        if self.kind == "loop":
            return self.loop[::4]
        if self.kind == "group" or self.V is None or not len(self.V):
            return np.zeros((1, 3))
        return self.V[self.hull_idx]

    def low(self):
        """Lowest y the part reaches about its own centre (orbit not included)."""
        return float(self.sample_points()[:, 1].min())


# ---------------------------------------------------------------------------------------------- 2D helpers
_HATCH = {}


def hatch_brush(alpha=0.32, spacing=6):
    """A diagonal ink hatch (screen-anchored, like marker hatching on paper)."""
    key = (round(alpha, 2), spacing)
    b = _HATCH.get(key)
    if b is None:
        pm = QPixmap(spacing * 4, spacing * 4)
        pm.fill(Qt.transparent)
        q = QPainter(pm)
        q.setRenderHint(QPainter.Antialiasing)
        q.setPen(QPen(QColor.fromRgbF(*INK_RGB, alpha), 1.0))
        for k in range(-4, 9):
            x = k * spacing
            q.drawLine(QPointF(x, spacing * 4), QPointF(x + spacing * 4, 0))
        q.end()
        b = QBrush(pm)
        _HATCH[key] = b
    return b


def draw_ball(p: QPainter, x, y, r, rgb, style, glow=False, mat=None, alpha=1.0):
    """A lit sphere as a disc: studio = radial gradient lit from the key light plus a starlight rim (metals: a
    contrasty environment band; glass: a clear disc with a fresnel edge); illustrated = three flat marker tones,
    hatching on the shadow side and a night ink outline."""
    if r < 0.4:
        return
    rough, metal, opac, coat = mat if mat is not None else (0.45, 0.0, 1.0, 0.15)
    lx, ly = KEY[0] * r * 0.42, -KEY[1] * r * 0.42
    disc = QRectF(x - r, y - r, 2 * r, 2 * r)
    p.setPen(Qt.NoPen)
    glass = opac < 0.99

    def tone(k, add=0.0, a=1.0):
        return QColor.fromRgbF(*[min(1.0, max(0.0, float(v) * k + add)) for v in rgb], max(0.0, min(1.0, a * alpha)))

    if style == "illustrated":
        p.save()
        path = QPainterPath()
        path.addEllipse(disc)
        p.setClipPath(path, Qt.IntersectClip)
        a0 = opac if glass else 1.0
        p.setBrush(tone(0.62 if not glow else 0.9, a=a0))
        p.drawEllipse(disc)
        if not glow:
            p.setBrush(hatch_brush())
            p.drawEllipse(disc)
        p.setBrush(tone(0.84 if not glow else 1.0, a=a0))
        p.drawEllipse(QPointF(x + lx * 0.5, y + ly * 0.5), r * 0.93, r * 0.93)
        p.setBrush(tone(1.0, a=a0))
        p.drawEllipse(QPointF(x + lx * 0.95, y + ly * 0.95), r * 0.6, r * 0.6)
        p.setBrush(QColor(255, 255, 255, int(150 * alpha)))
        p.drawEllipse(QPointF(x + lx * 1.25, y + ly * 1.25), r * 0.16, r * 0.11)
        p.restore()
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(QColor.fromRgbF(*INK_RGB, 0.92 * alpha), 1.7))
        p.drawEllipse(disc)
        return
    if glass:
        g = QRadialGradient(QPointF(x, y), r)
        g.setColorAt(0.0, tone(0.5, 0.0, opac * 0.6))
        g.setColorAt(0.75, tone(0.7, 0.05, opac))
        g.setColorAt(1.0, tone(1.0, 0.35, min(1.0, opac + 0.55)))
        p.setBrush(QBrush(g))
        p.drawEllipse(disc)
        p.setBrush(QColor(255, 255, 255, int(200 * alpha)))
        p.drawEllipse(QPointF(x + lx * 1.15, y + ly * 1.15), r * 0.14, r * 0.09)
        return
    g = QRadialGradient(QPointF(x + lx, y + ly), r * 1.45, QPointF(x + lx, y + ly))
    if metal > 0.5:   # metal: a mirror of the studio, sharp highlight, dark horizon band, a lit floor bounce
        g.setColorAt(0.0, tone(1.0, 0.6))
        g.setColorAt(0.08 + 0.2 * rough, tone(1.0, 0.15))
        g.setColorAt(0.42, tone(0.62))
        g.setColorAt(0.7, tone(0.28))
        g.setColorAt(1.0, tone(0.55, 0.05))
    else:
        sharp = 0.1 + 0.25 * rough
        g.setColorAt(0.0, tone(1.08, 0.32 * (1 - rough * 0.6)))
        g.setColorAt(sharp, tone(1.05, 0.06))
        g.setColorAt(0.55, tone(0.82 if not glow else 1.0))
        g.setColorAt(1.0, tone(0.32 if not glow else 0.8))
    p.setBrush(QBrush(g))
    p.drawEllipse(disc)
    rim = QRadialGradient(QPointF(x, y), r)
    rim.setColorAt(0.78, QColor.fromRgbF(*RIM_TINT, 0.0))
    rim.setColorAt(1.0, QColor.fromRgbF(*RIM_TINT, (0.42 if not glow else 0.2) * alpha))
    p.setBrush(QBrush(rim))
    p.drawEllipse(disc)
    if coat > 0.3 and metal <= 0.5 and not glow:
        p.setBrush(QColor(255, 255, 255, int(170 * coat * alpha)))
        p.drawEllipse(QPointF(x + lx * 1.2, y + ly * 1.2), r * 0.13, r * 0.09)


# ---------------------------------------------------------------------------------------------- the figure
def _style_of(spec):
    """"illustrated" = the sketch look (flat pastel bands + hand-drawn ink; the default), "studio" = lit and real."""
    s = str(spec.get("look") or spec.get("style") or "sketch").lower()
    return "studio" if s in ("studio", "real", "realistic", "photo", "pbr", "lit") else "illustrated"


class Figure:
    """A figure mark's model: parts, camera and animation. `render` draws one frame with a QPainter.

    line: seconds left of the spoken line this figure arrives with (parts grow in across it)."""

    def __init__(self, spec: dict, default_color=brand.STARLIGHT, line=None):
        spec = expand(spec)
        self.id = str(spec.get("id") or "")[:40]
        self.title = str(spec.get("title") or "")[:60]
        self.style = _style_of(spec)
        self.default_color = default_color
        raw = [p for p in (spec.get("parts") or []) if isinstance(p, dict)][:MAX_PARTS]
        if not raw:
            raw = [{"shape": "box", "color": default_color, "rot": [0, 30, 0]}]
        self.parts = []
        self.tick_ok = True
        self.tick_ms = 0.0
        self.brushes: dict = {}
        self.last = None  # last frame: anchors etc. (for labels and stardust)
        self.free_labels = []
        self.readout = {}
        cam = spec.get("camera") or spec.get("view") or {}
        cam = cam if isinstance(cam, dict) else {}
        tilt = cam.get("tilt", spec.get("tilt", TURN["tilt"]))
        self.cam = dict(tilt=_num({"v": tilt}, "v", TURN["tilt"], -80, 80),
                        yaw=_num({"v": cam.get("yaw", spec.get("yaw", TURN["yaw0"]))}, "v", TURN["yaw0"]),
                        turn=_num(cam, "turn", 0.0, -180, 180),
                        zoom=_num({"v": cam.get("zoom", spec.get("zoom", 1.0))}, "v", 1.0, 0.5, 3.0),
                        fov=_num({"v": cam.get("fov", spec.get("fov", TURN["fov"]))}, "v", TURN["fov"], 10, 90))
        self.cam_from, self.cam_t0, self.cam_dur = dict(self.cam), -10.0, 0.9
        turn = cam.get("spin", spec.get("spin", spec.get("turn", True)))
        self.swing = str(turn).lower() == "swing"
        if turn in (False, 0, "false", "no", "off", "none", "still"):
            self.spin = 0.0
        elif isinstance(turn, (int, float)) and not isinstance(turn, bool):
            self.spin = min(max(float(turn), 0.25), 3.0)
        else:
            self.spin = 1.0
        self.turn = self.spin > 0
        self.yaw_base, self.yaw_t = 0.0, 0.0
        # the user's own view (drag to orbit, wheel to zoom, double-click to reset): offsets on top of the camera
        self.user = dict(USER_VIEW)
        self.user_from, self.user_t0 = None, -10.0   # a reset glides back from user_from
        self.held_yaw = None   # the auto-turn, frozen here while the user has the figure in hand
        tgt = cam.get("target", spec.get("target"))
        self.target = None if isinstance(tgt, str) else _vec3(tgt, None)
        self.focus, self.focus_t0, self.focus_from = frozenset(), -10.0, frozenset()   # highlighted parts
        self.fit_from = None
        # the GPU renderer (fx3d_gl) draws the studio look: many more triangles, smooth shading, real depth
        self.gpu = _gpu() is not None
        self.hatch = bool(spec.get("hatch"))
        self.detail = DETAIL_GPU if self.gpu else 1.0
        self.tri_cap = TRI_CAP_GPU if self.gpu else TRI_CAP
        self.labels_style = str(spec.get("labels") or ("flag" if self.style == "illustrated" else "pill")).lower()
        if self.labels_style not in ("flag", "pill"):
            self.labels_style = "flag" if self.style == "illustrated" else "pill"
        self._add_parts(raw, 0.0, line)
        self._extras(spec, 0.0)
        if isinstance(tgt, str):
            self.target = self._part_centre(tgt)
        self._focus(spec, 0.0)
        self._refit(0.0, animate=False)

    # ---- building ------------------------------------------------------------------------------------------
    def _add_parts(self, raw, t0, line):
        placed = place(expand_models(raw))
        base = len(self.parts)
        new = []
        for k, d in enumerate(placed[:max(0, MAX_PLACED - base)]):
            if d.get("_copy_of") is not None:
                d = {**d, "_copy_of": d["_copy_of"] + base}
            new.append(Part(d, base + k, self.style))
        names = {}
        for p in self.parts + new:
            if p.name and p.name not in names:
                names[p.name.lower()] = p.i
        raw_first = {}
        for p in new:
            raw_first.setdefault(p.params.get("_raw"), p.i)
        for p in new:
            ref = p.parent_ref
            idx = None
            if isinstance(ref, str) and ref.strip().lower() in names:
                idx = names[ref.strip().lower()]
            elif isinstance(ref, (int, float)) and not isinstance(ref, bool):
                idx = raw_first.get(int(ref))   # an index into the parts as written in this mark
            if idx is not None and idx < p.i:  # parents come first (no cycles)
                p.parent = idx
        self.parts.extend(new)
        # detail: big parts get more segments, tiny ones fewer; then fit the whole figure under TRI_CAP
        R = max(max(p.radius() for p in self.parts), 1e-3)
        old = sum(len(p.F) for p in self.parts[:base] if p.F is not None)
        detail = self.detail
        for _ in range(8):
            total = old + sum(p.build(detail * min(1.0, max(0.42, 0.42 + 0.9 * float(p.size.max()) / R)), R)
                              for p in new)
            if total <= self.tri_cap:
                break
            detail *= math.sqrt(max(self.tri_cap - old, 200) / max(total - old, 1)) * 0.95
        self.detail = min(self.detail, detail) if base else detail
        self.tris = sum(len(p.F) for p in self.parts)
        self._schedule(new, t0, line)

    def _schedule(self, new, t0, line):
        """Grow start times: beats spread across the spoken line (or a steady rhythm), parts within a beat one after
        another, copies right behind their original."""
        if not new:
            return
        originals = [p for p in new if p.copy_of is None]
        span = float(line) if line else 0.0
        lead, dur = GROW["lead"], GROW["dur"]
        beats = sorted({p.beat for p in originals if p.beat is not None})
        if beats:
            nb = max(beats) + 1
            per = (max(span - lead - dur, 0.0) / nb) if span > 1.0 else 0.75
            per = min(max(per, 0.35), 2.5)
            groups = {}
            for p in originals:
                groups.setdefault(p.beat or 0, []).append(p)
            for b, ps in groups.items():
                step = min(GROW["step"], per * 0.85 / max(len(ps), 1))
                for j, p in enumerate(ps):
                    p.g0 = t0 + lead + b * per + j * step
        else:
            n = len(originals)
            step = min(GROW["step"], 1.8 / max(n, 1))
            if span > 1.0 and n > 1:
                step = min(max((span - lead - dur) / (n - 1), 0.05), 0.6)
            for j, p in enumerate(originals):
                p.g0 = t0 + lead + j * step
        for p in new:
            if p.copy_of is not None:
                o = self.parts[p.copy_of]
                p.g0 = o.g0 + GROW["copy"] * p.copy_k
            p.gdur = dur
            if p.parent is not None:   # a child never lands before its parent
                p.g0 = max(p.g0, self.parts[p.parent].g0 + 0.1)
        self.duration = max(p.g0 + p.gdur for p in self.parts)

    def _extras(self, spec, t0):
        for lab in (spec.get("labels") if isinstance(spec.get("labels"), list) else [])[:16]:
            if not isinstance(lab, dict) or not str(lab.get("text") or "").strip():
                continue
            follow = lab.get("part", lab.get("follow"))
            fi = None
            if isinstance(follow, str):
                fi = next((p.i for p in self.parts if p.name.lower() == follow.strip().lower()), None)
            elif isinstance(follow, (int, float)) and not isinstance(follow, bool) and 0 <= int(follow) < len(self.parts):
                fi = int(follow)
            at = _vec3(lab.get("at", lab.get("point")), [0, 0, 0])
            beat = _num(lab, "beat", 0, 0, 40)
            appear = t0 + GROW["lead"] + 0.4 + beat * 0.75
            if fi is not None:
                appear = max(appear, self.parts[fi].g0 + self.parts[fi].gdur * 0.8)
            self.free_labels.append(dict(text=str(lab["text"]).strip()[:40], at=at, follow=fi, appear=appear,
                                         side=lab.get("side") if lab.get("side") in ("left", "right") else None))
        ro = spec.get("readout")
        if isinstance(ro, dict):
            for k in list(ro)[:6]:
                if ro[k] is None:
                    self.readout.pop(str(k)[:24], None)
                else:
                    self.readout[str(k)[:24]] = str(ro[k])[:32]
        moves = spec.get("move")
        for mv in (moves if isinstance(moves, list) else [moves] if isinstance(moves, dict) else [])[:12]:
            ref = mv.get("part")
            part = None
            if isinstance(ref, str):
                part = next((p for p in self.parts if p.name.lower() == ref.strip().lower()), None)
            elif isinstance(ref, (int, float)) and not isinstance(ref, bool) and 0 <= int(ref) < len(self.parts):
                part = self.parts[int(ref)]
            if part is None:
                continue
            to = _vec3(mv.get("to"), None)
            rot = _vec3(mv.get("rot"), None)
            if to is None and rot is None:
                continue
            part.tweens.append(dict(t0=t0 + _num(mv, "delay", 0.2, 0, 30), dur=_num(mv, "secs", 0.8, 0.05, 20),
                                    to=to, rot=rot))

    def extend(self, spec: dict, t, line=None):
        """A later mark with this figure's id: more parts (growing in now), a new view, labels, glides, readout."""
        spec = expand(spec)
        raw = [p for p in (spec.get("parts") or []) if isinstance(p, dict)][:MAX_PARTS]
        if raw:
            self._add_parts(raw, t, line)
        cam = spec.get("camera") or spec.get("view")
        if isinstance(cam, dict) or any(k in spec for k in ("tilt", "zoom", "yaw", "fov")):
            cam = cam if isinstance(cam, dict) else {}
            self.cam_from = self._cam_base(t)
            to = dict(self.cam_from)
            for k, lo, hi in (("tilt", -80, 80), ("turn", -180, 180), ("zoom", 0.5, 3.0), ("fov", 10, 90), ("yaw", -1e4, 1e4)):
                v = cam.get(k, spec.get(k) if k != "turn" else None)
                if v is not None:
                    to[k] = _num({"v": v}, "v", to[k], lo, hi)
            self.cam, self.cam_t0 = to, t
            sp = cam.get("spin", spec.get("spin"))
            if sp is not None:
                self.yaw_base, self.yaw_t = self._yaw_turned(t), t
                self.spin = 0.0 if sp in (False, 0, "off") else min(max(float(sp), 0.25), 3.0) \
                    if isinstance(sp, (int, float)) else 1.0
                self.turn = self.spin > 0
            tg = cam.get("target")
            if tg is not None:
                self.target = self._part_centre(tg) if isinstance(tg, str) else _vec3(tg, None)
        if isinstance(spec.get("target"), str) and not isinstance(cam, dict):
            self.target = self._part_centre(spec["target"])
        if spec.get("title"):
            self.title = str(spec["title"])[:60]
        self._extras(spec, t)
        self._focus(spec, t)
        self._refit(t, animate=True)
        self.duration = max([p.g0 + p.gdur for p in self.parts] + [self.cam_t0 + self.cam_dur, t])

    # ---- pointing at a part --------------------------------------------------------------------------------
    def _find(self, ref):
        """Indices of the part named `ref` (or numbered) and every part under it."""
        if isinstance(ref, bool) or ref is None:
            return set()
        if isinstance(ref, (int, float)):
            hit = {int(ref)} if 0 <= int(ref) < len(self.parts) else set()
        else:
            key = str(ref).strip().lower()

            def words(x):
                return set(x.lower().replace("_", " ").replace("-", " ").split())
            hit = {p.i for p in self.parts if key in (p.name.lower(), p.label.lower())}
            if not hit and len(key) >= 3:   # "left ventricle" ~ "ventricle_left" / label "Left ventricle wall"
                ws = words(key)
                hit = {p.i for p in self.parts if (p.name and ws <= words(p.name)) or (p.label and ws <= words(p.label))}
        grew = True
        while grew:
            more = {p.i for p in self.parts if p.parent in hit} - hit
            grew = bool(more)
            hit |= more
        return hit

    def _part_centre(self, ref):
        """The rest-pose world centre of a named part (camera target); None when not found."""
        idx = self._find(ref)
        if not idx:
            return None
        world = self._rest_world()
        pts = []
        for i in idx:
            Rw, tw, _ = world[i]
            S = self.parts[i].sample_points() @ Rw.T
            pts.append(S + tw if len(S) else np.array([tw]))
        P = np.vstack(pts)
        return (P.min(0) + P.max(0)) / 2

    def _focus(self, spec, t):
        """"highlight": a part name (or list) lights it and dims the rest; null / [] / "none" clears it."""
        if "highlight" not in spec:
            return
        h = spec.get("highlight")
        refs = h if isinstance(h, list) else [] if h in (None, False, "", "none", "off") else [h]
        idx = set()
        for r in refs[:8]:
            idx |= self._find(r)
        self.focus_from = self._focus_now(t)
        self.focus, self.focus_t0 = frozenset(idx), t

    def _focus_now(self, t):
        return self.focus if t - self.focus_t0 >= FOCUS["secs"] / 2 else self.focus_from

    def lit(self, p, t, rgb, em):
        """A part's colour and glow with the highlight on: the named parts glow, the rest fade back."""
        if not self.focus and not self.focus_from:
            return rgb, em
        u = min(max((t - self.focus_t0) / FOCUS["secs"], 0.0), 1.0)
        u = u * u * (3 - 2 * u)
        def w(s):
            return (1.0 if p.i in s else -1.0) if s else 0.0
        k = w(self.focus_from) * (1 - u) + w(self.focus) * u   # +1 lit, -1 dimmed, 0 normal
        rgb = np.asarray(rgb, np.float64)
        if k > 0:
            return np.clip(rgb + (1 - rgb) * FOCUS["lift"] * k, 0, 1), max(float(em), FOCUS["glow"] * k)
        grey = float(rgb.mean())
        return rgb + (grey * FOCUS["grey"] - rgb) * FOCUS["fade"] * -k, float(em) * (1 + k)

    # ---- framing -------------------------------------------------------------------------------------------
    def _rest_world(self):
        """Every part's world rotation and translation at rest (no motions, fully grown)."""
        out = []
        for p in self.parts:
            tl = p.pos.copy()
            if p.parent is not None:
                _, Pt, PF = out[p.parent]
                out.append((PF, PF @ tl + Pt, PF @ p.R))
            else:
                out.append((np.eye(3), tl, p.R))
        return out

    def _refit(self, t, animate):
        """Frame the figure: the centre of its extent (motion paths included) and the radius around it."""
        pts = []
        world = self._rest_world()
        for p, (Rw, tw, _) in zip(self.parts, world):
            S = p.sample_points() @ Rw.T
            ext = float(np.abs(S).max()) if len(S) else 0.0
            centres = [tw]
            for m in p.motions:
                if m.kind == "orbit":
                    c = m.center if m.center is not None else np.zeros(3)
                    centres += [axis_angle(m.axis, a) @ (tw - c) + c for a in np.linspace(0, 2 * np.pi, 8, endpoint=False)]
                elif m.kind == "path" and m.path is not None:
                    Pw = m.path
                    if p.parent is not None:
                        _, Pt, PF = world[p.parent]
                        Pw = m.path @ PF.T + Pt
                    centres += list(Pw[::3])
                elif m.kind == "bob":
                    centres += [tw + m.axis * (m.amount if m.amount is not None else 0.1)]
                elif m.kind == "spin" and p.kind != "ball":
                    S = np.vstack([S, S @ axis_angle(m.axis, math.pi / 2).T, S @ axis_angle(m.axis, math.pi).T])
            for tw2 in centres:
                pts.append(S + tw2)
            if p.tweens:
                for tw_ in p.tweens:
                    if tw_["to"] is not None:
                        pts.append(S + tw_["to"])
            if ext == 0 and p.kind == "group":
                pts.append(np.array([tw]))
        P = np.vstack(pts) if pts else np.zeros((1, 3))
        lo, hi = P.min(0), P.max(0)
        C = (lo + hi) / 2 if self.target is None else self.target
        R = max(float(np.linalg.norm(P - C, axis=1).max()), 1e-3)
        if any(m.kind == "bob" for p in self.parts for m in p.motions):
            R *= 1.04
        floor = float(lo[1]) - 0.06 * R
        new = (C, R, floor)
        if animate and getattr(self, "fit", None) is not None:
            self.fit_from = (self.fit_now(t), t)
        self.fit = new
        self.C, self.R, self.floor = C, R, floor
        self.D = self.R / math.sin(math.radians(self.cam["fov"]) / 2)

    def fit_now(self, t):
        if self.fit_from is None:
            return self.fit
        (C0, R0, f0), t0 = self.fit_from
        u = min(max((t - t0) / 0.8, 0.0), 1.0)
        u = u * u * (3 - 2 * u)
        C1, R1, f1 = self.fit
        return (C0 + (C1 - C0) * u, R0 + (R1 - R0) * u, f0 + (f1 - f0) * u)

    def _cam_base(self, t):
        u = min(max((t - self.cam_t0) / self.cam_dur, 0.0), 1.0)
        u = u * u * (3 - 2 * u)
        return {k: self.cam_from[k] + (self.cam[k] - self.cam_from[k]) * u for k in self.cam}

    def camera(self, t):
        """The camera at figure time t: the spec's (gliding between views) with the user's pitch and zoom on top."""
        c = self._cam_base(t)
        u = self.user_view(t)
        c["tilt"] = min(max(c["tilt"] + u["pitch"], -TILT_MAX), TILT_MAX)
        c["zoom"] = min(max(c["zoom"] * u["zoom"], ZOOM_RANGE[0]), ZOOM_RANGE[1])
        return c

    # ---- the user's hands on it (fx.py FigureMark / Canvas: drag, wheel, double-click) ------------------------
    def user_view(self, t):
        if self.user_from is None:
            return self.user
        u = min(max((t - self.user_t0) / USER_RESET_S, 0.0), 1.0)
        if u >= 1.0:
            self.user_from = None
            return self.user
        u = u * u * (3 - 2 * u)
        return {k: self.user_from[k] + (self.user[k] - self.user_from[k]) * u for k in self.user}

    def _auto_yaw(self, t):
        if self.swing and self.turn:
            return TURN["swing"] * math.sin(2 * math.pi * t * self.spin / 14.0)
        return self._yaw_turned(t)

    def orbit(self, dyaw, dpitch, t):
        """Turn the figure by dyaw degrees about the vertical and tip it by dpitch; the slow auto-turn holds still
        while the user has it in hand (until a double-click resets the view)."""
        if self.held_yaw is None:
            self.held_yaw = self._auto_yaw(t)
        cur = dict(self.user_view(t))
        self.user_from = None
        base_tilt = self._cam_base(t)["tilt"]
        cur["yaw"] += float(dyaw)
        cur["pitch"] = min(max(cur["pitch"] + float(dpitch), -TILT_MAX - base_tilt), TILT_MAX - base_tilt)
        self.user = cur

    def zoom_by(self, k, t):
        cur = dict(self.user_view(t))
        self.user_from = None
        cur["zoom"] = min(max(cur["zoom"] * float(k), USER_ZOOM[0]), USER_ZOOM[1])
        self.user = cur

    def reset_view(self, t):
        """Back to the figure's own view (a short glide) and the auto-turn carries on from where it was held."""
        self.user_from, self.user_t0 = dict(self.user_view(t)), t
        self.user = dict(USER_VIEW)
        if self.held_yaw is not None:
            if not self.swing:
                self.yaw_base, self.yaw_t = self.held_yaw, t
            self.held_yaw = None

    # ---- animation -----------------------------------------------------------------------------------------
    def grow(self, i, t):
        """Grow progress of part i at figure time t (0..1)."""
        p = self.parts[i]
        return min(max((t - p.g0) / p.gdur, 0.0), 1.0)

    def moving(self, t):
        return (t < self.duration + 0.05 or (self.turn and self.held_yaw is None)
                or (self.user_from is not None and t < self.user_t0 + USER_RESET_S + 0.05)
                or t < self.cam_t0 + self.cam_dur + 0.05
                or (self.fit_from is not None and t < self.fit_from[1] + 0.85)
                or any(p.motions or p.ticks for p in self.parts)
                or any(t < tw["t0"] + tw["dur"] + 0.05 for p in self.parts for tw in p.tweens))

    def _yaw_turned(self, t):
        if not self.turn:
            return self.yaw_base
        return self.yaw_base + 360.0 * (t - self.yaw_t) * self.spin / TURN["period"]

    def yaw(self, t):
        cam = self.camera(t)
        if self.held_yaw is not None or self.user_from is not None or self.user["yaw"]:
            auto = self.held_yaw if self.held_yaw is not None else self._auto_yaw(t)
            return cam["yaw"] + cam["turn"] + auto + self.user_view(t)["yaw"]
        if self.swing and self.turn:
            return cam["yaw"] + cam["turn"] + TURN["swing"] * math.sin(2 * math.pi * t * self.spin / 14.0)
        return cam["yaw"] + cam["turn"] + self._yaw_turned(t)

    def pose(self, p: Part, t):
        """(scale, position in its parent's frame, spin matrix or None) of part p at time t; None while it has not
        grown in (or a tick hides it). Growing parts overshoot a little (back-out) and hop once (Merope's hop)."""
        u = self.grow(p.i, t)
        if u <= 0:
            return None
        k = u - 1
        g = 1 + k * k * (2.5 * k + 1.5)
        hop = GROW["hop"] * self.R * math.sin(math.pi * u) * (1 - u * 0.4)
        pos = p.pos.copy()
        ts_life = max(t - p.g0, 0.0)
        Rs = None
        p.cur = dict(show=True, glow=None, rgb=None)
        for tw in p.tweens:  # glides (move): eased, then stays
            w = min(max((t - tw["t0"]) / tw["dur"], 0.0), 1.0)
            w = w * w * (3 - 2 * w)
            if w > 0 and tw["to"] is not None:
                pos = pos + (tw["to"] - pos) * w
            if w > 0 and tw["rot"] is not None:
                Rr = rot_matrix(tw["rot"] * w)
                Rs = Rr if Rs is None else Rr @ Rs
        for m in p.motions:
            ts = t * m.speed
            if m.kind == "path" and m.path is not None:
                per = m.period or 6.0
                s = ts_life * m.speed / per
                s = min(s, 1.0) if m.once else s % 1.0
                pos = m.at_path(s)
            elif m.kind == "orbit":
                c = m.center if m.center is not None else np.zeros(3)
                per = m.period or (4.0 + 1.5 * float(np.linalg.norm(pos - c)))
                pos = axis_angle(m.axis, 2 * math.pi * ts / per) @ (pos - c) + c
            elif m.kind == "bob":
                amt = m.amount if m.amount is not None else 0.07 * self.R
                pos = pos + m.axis * amt * math.sin(2 * math.pi * (ts / (m.period or 2.4) + p.phase))
            elif m.kind == "spin":
                Rm = axis_angle(m.axis, 2 * math.pi * ts / (m.period or 6.0))
                Rs = Rm if Rs is None else Rm @ Rs
            elif m.kind == "pulse":
                amt = m.amount if m.amount is not None else 0.07
                g *= 1 + amt * math.sin(2 * math.pi * (ts / (m.period or 1.6) + p.phase))
        if p.ticks and self.tick_ok:
            try:
                env = dict(t=ts_life)
                if "pos" in p.ticks:
                    pos = np.array([float(f(**env)) for f in p.ticks["pos"]])
                if "rot" in p.ticks:
                    Rt = rot_matrix([float(f(**env)) for f in p.ticks["rot"]])
                    Rs = Rt if Rs is None else Rt @ Rs
                if "scale" in p.ticks:
                    g *= max(0.0, min(float(p.ticks["scale"](**env)), 10.0))
                if "glow" in p.ticks:
                    p.cur["glow"] = max(0.0, min(float(p.ticks["glow"](**env)), 1.0))
                if "show" in p.ticks and not bool(p.ticks["show"](**env)):
                    p.cur["show"] = False
            except Exception:  # noqa: BLE001 - a bad tick freezes that part, never the figure
                p.ticks = None
            if not np.all(np.isfinite(pos)):
                pos = p.pos.copy()
        if not p.cur["show"]:
            return None
        pos = pos.copy()
        pos[1] += hop
        return g, pos, Rs

    def world(self, t):
        """Per part: None (not shown) or (Rv: rotation for its baked vertices, Rf: its frame for children,
        translation, scale) in figure coordinates."""
        out = []
        t0 = time.perf_counter()
        for p in self.parts:
            if p.parent is not None and out[p.parent] is None:
                out.append(None)
                continue
            st = self.pose(p, t)
            if st is None:
                out.append(None)
                continue
            g, pos, Rs = st
            Rs = np.eye(3) if Rs is None else Rs
            if p.parent is not None:
                _, PF, Pt, _ = out[p.parent]
                out.append((PF @ Rs, PF @ Rs @ p.R, PF @ pos + Pt, g))
            else:
                out.append((Rs, Rs @ p.R, pos, g))
        dt = (time.perf_counter() - t0) * 1000
        if any(p.ticks for p in self.parts):
            self.tick_ms = 0.8 * self.tick_ms + 0.2 * dt
            if self.tick_ms > BUDGET_MS:   # ticks are a nicety: past the frame budget they stop (parts stay put)
                self.tick_ok = False
        return out

    # ---- frame ---------------------------------------------------------------------------------------------
    def frame(self, t, w, h):
        """Everything one frame needs, vectorised. Returns a dict (also kept as self.last)."""
        cam = self.camera(t)
        C, R, floor = self.fit_now(t)
        D = R / math.sin(math.radians(cam["fov"]) / 2)
        fit = (0.39 if self.title else 0.42) * min(w, h) * cam["zoom"]
        f = fit * math.sqrt(max(D ** 2 - R ** 2, 1e-9)) / R
        cx, cy = w / 2, h * (0.53 if self.title else 0.47)   # clear of the title pill
        Vm = view_matrix(self.yaw(t), cam["tilt"])
        world = self.world(t)
        Vs, Fs, cols, glow, two, mats, cutf, anchors, edges, edge_kind = [], [], [], [], [], [], [], [], [], []
        balls, loops, ranges, shadow_pts = [], [], [], []
        voff = foff = 0
        illustrated = self.style == "illustrated"
        for p, wp in zip(self.parts, world):
            if wp is None:
                anchors.append(None)
                continue
            Rv, Rf, tw, g = wp
            tv = Vm @ (tw - C)
            anchors.append(tv)
            rgb = p.color if p.cur["rgb"] is None else p.cur["rgb"]
            em = p.emit if p.cur["glow"] is None else p.cur["glow"]
            rgb, em = self.lit(p, t, rgb, em)
            if p.kind == "group":
                continue
            if p.kind != "loop":
                shadow_pts.append(((p.sample_points() * g) @ Rv.T + tw, p))
            if p.kind == "ball":
                balls.append((tv, 0.5 * float(p.size[0]) * g, p, rgb, em))
                continue
            M = Vm @ Rv
            if p.kind == "loop":
                loops.append(((p.loop * g) @ M.T + tv, p, g, rgb))
                continue
            Vv = (p.V * g) @ M.T + tv
            ranges.append((p, voff, voff + len(Vv)))
            Vs.append(Vv)
            Fs.append(p.F + voff)
            cols.append(np.broadcast_to(rgb, (len(p.F), 3)))
            glow.append(np.full(len(p.F), em))
            two.append(np.full(len(p.F), p.two_sided))
            mats.append(np.broadcast_to(np.array(p.mat), (len(p.F), 4)))
            cutf.append(p.cut_face)
            if illustrated:
                edges.append(np.concatenate([p.E + voff, np.where(p.EF >= 0, p.EF + foff, -1)], 1))
                edge_kind.append(np.stack([p.crease, p.open], 1))
            voff += len(Vv)
            foff += len(p.F)
        out = dict(cx=cx, cy=cy, f=f, fit=fit, D=D, R=R)
        # triangles: cull back faces (two-sided parts keep theirs, lit from their visible side), shade
        if Vs:
            V = np.concatenate(Vs)
            F = np.concatenate(Fs)
            n, front, cen = facing(V, F, D)
            xy, depth = project(V, D, f, cx, cy)
            vis = front | np.concatenate(two)
            n_vis = np.where(front[:, None], n, -n)
            to_eye = np.array([0.0, 0.0, D]) - cen
            fidx = np.nonzero(vis)[0]
            # ambient-occlusion-ish: faces low near the floor and faces turned in (cavities, insides) are darker
            cw = cen[fidx] @ Vm + C
            wn = n_vis[fidx] @ Vm
            near_floor = np.exp(-np.maximum(cw[:, 1] - floor, 0) / (0.18 * R))
            ao = 1 - 0.38 * near_floor * np.clip(0.6 - wn[:, 1], 0, 1)
            inside = ~front[fidx]
            ao = np.where(inside, ao * 0.72, ao)
            col, alpha = shade_rgba(np.concatenate(cols)[fidx], n_vis[fidx], to_eye[fidx], self.style,
                                    np.concatenate(glow)[fidx], np.concatenate(mats)[fidx], ao)
            tri = xy[F[fidx]]
            tdepth = depth[F[fidx]].mean(1)
            ndl = n_vis[fidx] @ KEY
            cut_in = np.concatenate(cutf)[fidx] & inside
            hatch = cut_in | ((ndl < 0.0) & illustrated & (np.concatenate(glow)[fidx] <= 0))
        else:
            tri, tdepth, col, alpha, hatch = (np.zeros((0, 3, 2)), np.zeros(0), np.zeros((0, 3)), np.zeros(0),
                                              np.zeros(0, bool))
        # ink edges (illustrated): silhouettes, creases, open edges; sorted a hair nearer than their faces
        if edges and Vs:
            Ea = np.concatenate(edges)
            ek = np.concatenate(edge_kind)
            f0, f1 = Ea[:, 2], Ea[:, 3]
            fr0 = front[f0]
            fr1 = np.where(f1 >= 0, front[np.maximum(f1, 0)], ~fr0)
            draw = (fr0 != fr1) | (ek[:, 0] & (fr0 | fr1)) | ek[:, 1]
            Ed = Ea[draw]
            seg = xy[Ed[:, :2]]
            sdepth = depth[Ed[:, :2]].mean(1) - R * 0.015
        else:
            seg, sdepth = np.zeros((0, 2, 2)), np.zeros(0)
        # balls: one item each, at their centre's depth
        if balls:
            bc = np.array([b[0] for b in balls])
            bxy, bdepth = project(bc, D, f, cx, cy)
            bdepth = bdepth - 0.35 * np.array([b[1] for b in balls])  # its near half covers what pokes in
            brad = np.array([f * b[1] / max(math.sqrt(max(d * d - b[1] * b[1], 1e-9)), 1e-6)
                             for b, d in zip(balls, bdepth)])
        else:
            bxy, bdepth, brad = np.zeros((0, 2)), np.zeros(0), np.zeros(0)
        # loops: closed 3D polylines, one item per segment
        lseg, ldepth, linfo = [], [], []
        edge_anchor = {}
        for P, p, g, rgb in loops:
            pxy, pd = project(P, D, f, cx, cy)
            k = int(np.argmin(pxy[:, 0]))
            edge_anchor[p.i] = (float(pxy[k, 0]), float(pxy[k, 1]))
            nxt = np.r_[np.arange(1, len(P)), 0]
            lseg.append(np.stack([pxy, pxy[nxt]], 1))
            ldepth.append((pd + pd[nxt]) / 2 - 0.03 * R)   # a hair nearer: a ring on a surface stays whole
            wpx = max(1.3, 2 * f * p.tube * g / D)
            linfo += [(p, wpx, rgb)] * len(P)
        lseg = np.concatenate(lseg) if lseg else np.zeros((0, 2, 2))
        ldepth = np.concatenate(ldepth) if ldepth else np.zeros(0)
        order = painter_order(np.concatenate([tdepth, sdepth, bdepth, ldepth]))
        if Vs:  # rings are labelled at their outer (left) edge, not at their empty centre
            for p, v0, v1 in ranges:
                if p.shape == "torus":
                    k = v0 + int(np.argmin(xy[v0:v1, 0]))
                    edge_anchor[p.i] = (float(xy[k, 0]), float(xy[k, 1]))
        an, ext = [], []
        for p, a in zip(self.parts, anchors):
            if a is None:
                an.append(None)
                ext.append(0.0)
            elif p.i in edge_anchor:
                an.append(edge_anchor[p.i])
                ext.append(4.0)
            else:
                pa, pdp = project(a[None, :], D, f, cx, cy)
                an.append((float(pa[0, 0]), float(pa[0, 1])))
                ext.append(f * 0.5 * float(p.size.max()) / max(float(pdp[0]), 1e-6) if p.kind != "group" else 4.0)
        free = []
        for lab in self.free_labels:
            pt = lab["at"]
            if lab["follow"] is not None:
                wp = world[lab["follow"]]
                if wp is None:
                    free.append(None)
                    continue
                pt = wp[1] @ pt + wp[2]
            pa, _ = project((Vm @ (pt - C))[None, :], D, f, cx, cy)
            free.append((float(pa[0, 0]), float(pa[0, 1])))
        # ground: a contact shadow under the model and (studio) each part's shadow cast from above onto the floor
        Vl = view_matrix(0, cam["tilt"])
        gy, rr = floor, R * 0.72
        ring = (np.array([[0, gy, 0], [rr, gy, 0], [-rr, gy, 0], [0, gy, rr], [0, gy, -rr]]) - [0, C[1], 0]) @ Vl.T
        sp, _ = project(ring, D, f, cx, cy)
        hulls = []
        if shadow_pts:
            Lw = view_matrix(self.yaw(t), 0).T @ SHADOW_LIGHT   # turns with the camera, never tips with its tilt
            for P, p in shadow_pts:
                Q = P - np.outer((P[:, 1] - floor) / max(Lw[1], 0.2), Lw)
                hi = float(P[:, 1].min() - floor)
                q2, _ = project((Q - C) @ Vm.T, D, f, cx, cy)
                hull = convex_hull(q2)
                if len(hull) >= 3:
                    hulls.append((hull, max(0.0, 1.0 - hi / (1.2 * R)), p.mat[2]))
        out.update(tri=tri, col=col, alpha=alpha, hatch=hatch, seg=seg, bxy=bxy, brad=brad,
                   balls=[(b[2], b[3], b[4]) for b in balls], lseg=lseg, linfo=linfo, ldepth=ldepth, order=order,
                   anchors=an, ext=ext, free=free, n_tris=len(tri), counts=(len(tri), len(seg), len(bxy), len(lseg)),
                   shadow=(sp[0], abs(sp[1, 0] - sp[2, 0]) / 2, max(abs(sp[3, 1] - sp[4, 1]) / 2, 2.0)), hulls=hulls,
                   glows=[(an[p.i], p) for p in self.parts if p.glow and an[p.i] is not None and p.kind != "group"],
                   picks=self._picks(world, Vm, C, D, f, cx, cy))
        self.last = out
        return out

    # ---- drawing -------------------------------------------------------------------------------------------
    def _paint_brush(self, rgb, a=1.0):
        ai = int(a * 15.99)
        key = (int(rgb[0] * 255) >> 1 << 16) | (int(rgb[1] * 255) >> 1 << 8) | (int(rgb[2] * 255) >> 1) | (ai << 24)
        hit = self.brushes.get(key)
        if hit is None:
            c = QColor(int(rgb[0] * 255), int(rgb[1] * 255), int(rgb[2] * 255), int(255 * (ai + 0.5) / 16) if ai < 15 else 255)
            hit = (QBrush(c), QPen(c, 0.7, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin) if ai >= 15 else Qt.NoPen)
            if len(self.brushes) > 4096:
                self.brushes.clear()
            self.brushes[key] = hit
        return hit

    def _loop_pen(self, p: Part, wpx, near, rgb):
        key = ("loop", p.i, int(wpx * 4), int(near * 8))
        hit = self.brushes.get(key)
        if hit is None:
            k = 0.62 + 0.38 * near
            c = QColor.fromRgbF(*[min(1.0, float(v) * k) for v in rgb], 0.55 + 0.4 * near)
            hit = QPen(c, wpx, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
            self.brushes[key] = hit
        return hit

    def _ground(self, p, fr, vis):
        (sx, sy), rx, ry = fr["shadow"]
        g = QRadialGradient(QPointF(sx, sy), max(rx, 1.0))
        g.setColorAt(0, QColor(9, 12, 36, int(70 * vis)))
        g.setColorAt(0.5, QColor(21, 26, 68, int(30 * vis)))
        g.setColorAt(1, QColor(9, 12, 36, 0))
        p.save()
        p.translate(sx, sy)
        p.scale(1.0, ry / max(rx, 1.0))
        p.translate(-sx, -sy)
        p.setPen(Qt.NoPen)
        p.setBrush(QBrush(g))
        p.drawEllipse(QPointF(sx, sy), rx, rx)
        p.restore()
        # cast shadows: every part's hull in one path (overlaps do not darken twice), soft edge by two widened passes
        path = QPainterPath()
        path.setFillRule(Qt.WindingFill)
        amt = 0.0
        for hull, k, opac in fr["hulls"]:
            if k <= 0.02:
                continue
            path.addPolygon(QPolygonF([QPointF(x, y) for x, y in hull.tolist()]))
            path.closeSubpath()
            amt = max(amt, k * (0.4 + 0.6 * opac))
        if path.isEmpty():
            return
        a = vis * amt
        if self.style == "illustrated":
            p.setPen(Qt.NoPen)
            p.setBrush(QColor.fromRgbF(*INK_RGB, 0.12 * a))
            p.drawPath(path)
            p.setBrush(hatch_brush(0.2 * a + 0.05))
            p.drawPath(path)
            return
        p.setPen(QPen(QColor(9, 12, 36, int(255 * 0.05 * a)), 9.0, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.setBrush(QColor(9, 12, 36, int(255 * 0.05 * a)))
        p.drawPath(path)
        p.setPen(QPen(QColor(9, 12, 36, int(255 * 0.07 * a)), 4.0, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.drawPath(path.simplified())
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(9, 12, 36, int(255 * 0.13 * a)))
        p.drawPath(path)

    # ---- GPU path ------------------------------------------------------------------------------------------
    def gl_scene(self, t, w, h, dpr):
        """What the GPU renderer needs for one frame (matrices and materials per part, lights, floor), plus
        self.last (anchors, label sizes, free labels) for the overlay's labels and stardust."""
        cam = self.camera(t)
        C, R, floor = self.fit_now(t)
        D = R / math.sin(math.radians(cam["fov"]) / 2)
        fit = (0.39 if self.title else 0.42) * min(w, h) * cam["zoom"]
        f = fit * math.sqrt(max(D ** 2 - R ** 2, 1e-9)) / R
        cx, cy = w / 2, h * (0.53 if self.title else 0.47)
        yaw = self.yaw(t)
        Vm = view_matrix(yaw, cam["tilt"])
        world = self.world(t)
        items, anchors, edge_anchor = [], [], {}
        from .fx3d_gl import mat4
        for p, wp in zip(self.parts, world):
            if wp is None:
                anchors.append(None)
                continue
            Rv, Rf, tw, g = wp
            tv = Vm @ (tw - C)
            anchors.append(tv)
            if p.kind == "group":
                continue
            rgb = p.color if p.cur["rgb"] is None else p.cur["rgb"]
            em = p.emit if p.cur["glow"] is None else p.cur["glow"]
            rgb, em = self.lit(p, t, rgb, em)
            M = Vm @ Rv
            if p.kind == "ball":
                mv = mat4(np.eye(3), tv, float(p.size[0]) * g)
            else:
                mv = mat4(M, tv, g)
            if p.kind == "loop" or p.shape == "torus":
                P = ((p.loop if p.kind == "loop" else p.V) * g) @ M.T + tv
                if len(P):
                    pxy, _ = project(P, D, f, cx, cy)
                    k = int(np.argmin(pxy[:, 0]))
                    edge_anchor[p.i] = (float(pxy[k, 0]), float(pxy[k, 1]))
            items.append(dict(part=p, mv=mv, rgb=np.asarray(rgb, np.float64), rough=p.mat[0], metal=p.mat[1],
                              opac=p.mat[2], coat=p.mat[3], emit=float(em or 0.0), cut=p.cut is not None))
        an, ext = [], []
        for p, a in zip(self.parts, anchors):
            if a is None:
                an.append(None)
                ext.append(0.0)
            elif p.i in edge_anchor:
                an.append(edge_anchor[p.i])
                ext.append(4.0)
            else:
                pa, pdp = project(a[None, :], D, f, cx, cy)
                an.append((float(pa[0, 0]), float(pa[0, 1])))
                ext.append(f * 0.5 * float(p.size.max()) / max(float(pdp[0]), 1e-6) if p.kind != "group" else 4.0)
        free = []
        for lab in self.free_labels:
            pt = lab["at"]
            if lab["follow"] is not None:
                wp = world[lab["follow"]]
                if wp is None:
                    free.append(None)
                    continue
                pt = wp[1] @ pt + wp[2]
            pa, _ = project((Vm @ (pt - C))[None, :], D, f, cx, cy)
            free.append((float(pa[0, 0]), float(pa[0, 1])))
        self.last = dict(cx=cx, cy=cy, f=f, fit=fit, D=D, R=R, anchors=an, ext=ext, free=free,
                         picks=self._picks(world, Vm, C, D, f, cx, cy),
                         n_tris=self.tris, counts=(len(items), 0, 0, 0),
                         glows=[(an[p.i], p) for p in self.parts if p.glow and an[p.i] is not None and p.kind != "group"])
        Lw = view_matrix(yaw, 0).T @ SHADOW_LIGHT
        return dict(look="sketch" if self.style == "illustrated" else "studio", hatch=self.hatch, t=t,
                    ink_w=1.3 * dpr,
                    D=D, R=R, f=f * dpr, cx=cx * dpr, cy=cy * dpr, items=items, light_view=Vm @ Lw,
                    key=KEY, fill=FILL, rim=RIM, rim_tint=RIM_TINT, vinv=Vm.T, C=C, floor=floor,
                    world_to_view=mat4(Vm, -(Vm @ C), 1.0), ground_c=np.array([C[0], floor, C[2]]),
                    ground_vis=min(1.0, self.grow(0, t) * 1.4))

    def _render_gl(self, gl, p: QPainter, w, h, t, grown):
        dev = p.device()
        dpr = float(dev.devicePixelRatio()) if dev is not None else 1.0
        W, H = max(2, int(math.ceil(w * dpr))), max(2, int(math.ceil(h * dpr)))
        scene = self.gl_scene(t, w, h, dpr)
        scene["ground_vis"] *= grown
        data = gl.render(scene, W, H)
        fr = self.last
        p.setRenderHint(QPainter.Antialiasing)
        for (ax, ay), part in fr["glows"]:   # glows sit behind the model
            rad = fr["f"] * float(part.size.max()) / fr["D"] * 1.3
            c = QColor.fromRgbF(*[float(v) for v in part.color])
            g = QRadialGradient(QPointF(ax, ay), rad)
            g.setColorAt(0, brand.qc(c, 0.5))
            g.setColorAt(0.5, brand.qc(c, 0.16))
            g.setColorAt(1, brand.qc(brand.NEBULA_VIOLET, 0.0))
            p.setPen(Qt.NoPen)
            p.setBrush(QBrush(g))
            p.drawEllipse(QPointF(ax, ay), rad, rad)
        self._gl_buf = data   # QImage below doesn't copy; keep the bytes alive while it's drawn
        img = QImage(data, W, H, W * 4, QImage.Format_RGBA8888_Premultiplied)
        p.drawImage(QRectF(0, 0, w, h), img)
        return fr

    def render(self, p: QPainter, w, h, t, grown=1.0):
        """Draw the model into p (origin = top-left of a w x h area, logical units). Studio figures go to the GPU
        when it's available; the CPU renderer below is the fallback and the illustrated look."""
        if self.gpu:
            gl = _gpu()
            if gl is not None:
                try:
                    return self._render_gl(gl, p, w, h, t, grown)
                except Exception:  # noqa: BLE001 - any GPU trouble: this figure goes back to the CPU for good
                    import traceback
                    traceback.print_exc()
                    self.gpu = False
                    self.tri_cap = TRI_CAP
        fr = self.frame(t, w, h)
        p.setRenderHint(QPainter.Antialiasing)
        vis = min(1.0, self.grow(0, t) * 1.4) * grown
        if vis > 0:
            self._ground(p, fr, vis)
        for (ax, ay), part in fr["glows"]:
            rad = fr["f"] * float(part.size.max()) / fr["D"] * 1.3
            c = QColor.fromRgbF(*[float(v) for v in part.color])
            g = QRadialGradient(QPointF(ax, ay), rad)
            g.setColorAt(0, brand.qc(c, 0.5))
            g.setColorAt(0.5, brand.qc(c, 0.16))
            g.setColorAt(1, brand.qc(brand.NEBULA_VIOLET, 0.0))
            p.setPen(Qt.NoPen)
            p.setBrush(QBrush(g))
            p.drawEllipse(QPointF(ax, ay), rad, rad)
        nt, ne, nb, nl = fr["counts"]
        # brushes per triangle, vectorised: quantised colour + 16 alpha steps -> one QBrush/QPen per unique key
        if nt:
            q = (np.clip(fr["col"], 0, 1) * 127.99).astype(np.int64)
            ai = (np.clip(fr["alpha"], 0, 1) * 15.99).astype(np.int64)
            keys = (q[:, 0] << 14) | (q[:, 1] << 7) | q[:, 2] | (ai << 21)
            uk, inv = np.unique(keys, return_inverse=True)
            kinds = []
            for k in uk.tolist():
                hit = self.brushes.get(k)
                if hit is None:
                    r, g_, b_, a_ = ((k >> 14) & 127) * 2 + 1, ((k >> 7) & 127) * 2 + 1, (k & 127) * 2 + 1, (k >> 21)
                    c = QColor(r, g_, b_, 255 if a_ >= 15 else int(255 * (a_ + 0.5) / 16))
                    hit = (QBrush(c), QPen(c, 0.7, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin) if a_ >= 15 else QPen(Qt.NoPen))
                    if len(self.brushes) > 4096:
                        self.brushes.clear()
                    self.brushes[k] = hit
                kinds.append(hit)
            bi = inv.ravel().tolist()
        else:
            kinds, bi = [], []
        tri, hatch = fr["tri"].tolist(), fr["hatch"].tolist()
        seg, lseg = fr["seg"].tolist(), fr["lseg"].tolist()
        bxy, brad, balls, linfo = fr["bxy"].tolist(), fr["brad"].tolist(), fr["balls"], fr["linfo"]
        ldepth = fr["ldepth"]
        ink = QPen(QColor.fromRgbF(*INK_RGB, 0.92), 1.7, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
        hb = hatch_brush() if any(hatch) else None
        Pt = QPointF
        e0, b0, l0 = nt, nt + ne, nt + ne + nb
        R, D = fr["R"], fr["D"]
        cur = -1
        last_pen = None
        draw = p.drawConvexPolygon
        for j in fr["order"].tolist():
            if j < e0:
                k = bi[j]
                if k != cur:
                    b, pen = kinds[k]
                    p.setBrush(b)
                    p.setPen(pen)
                    cur = k
                (x0, y0), (x1, y1), (x2, y2) = tri[j]
                pts = [Pt(x0, y0), Pt(x1, y1), Pt(x2, y2)]
                draw(pts)
                if hatch[j]:
                    p.setPen(Qt.NoPen)
                    p.setBrush(hb)
                    draw(pts)
                    cur = -1
                continue
            cur = -1
            if j < l0:
                last_pen = None
            if j < b0:
                (x0, y0), (x1, y1) = seg[j - e0]
                p.setPen(ink)
                p.drawLine(Pt(x0, y0), Pt(x1, y1))
            elif j < l0:
                k = j - b0
                part, rgb, em = balls[k]
                draw_ball(p, bxy[k][0], bxy[k][1], brad[k], rgb, self.style, em > 0, part.mat)
            else:
                k = j - l0
                part, wpx, rgb = linfo[k]
                near = min(1.0, max(0.0, (D + R - float(ldepth[k])) / (2 * R)))
                pen = self._loop_pen(part, wpx, near, rgb)
                if pen is not last_pen:
                    p.setPen(pen)
                    last_pen = pen
                (x0, y0), (x1, y1) = lseg[k]
                p.drawLine(Pt(x0, y0), Pt(x1, y1))
        return fr

    def labels(self):
        """[(part, text)] for parts with labels."""
        return [(p, p.label) for p in self.parts if p.label]

    def _picks(self, world, Vm, C, D, f, cx, cy):
        """Click targets beyond the labels, on screen: [(text, (x, y), radius px)]. A real model's named nodes or
        Merope's "parts" for it (model_targets, carried by its first colour piece), and parts she named but did not
        label ("name":"crank")."""
        out = []
        for p, wp in zip(self.parts, world):
            if wp is None:
                continue
            Rv, _Rf, tw, g = wp
            tg = p.params.get("pick")
            if tg:
                P = np.array([c for _, c, _ in tg], np.float64) * g @ Rv.T + tw
                xy, dp = project((P - C) @ Vm.T, D, f, cx, cy)
                for (text, _, r), q, d in zip(tg, xy, dp):
                    out.append((text, (float(q[0]), float(q[1])), f * float(r) * g / max(float(d), 1e-6)))
            elif p.name and not p.label and p.copy_of is None and named_for_people(p.name):
                q, d = project((Vm @ (tw - C))[None, :], D, f, cx, cy)
                ext = f * 0.5 * float(p.size.max()) * g / max(float(d[0]), 1e-6) if p.kind != "group" else 4.0
                out.append((" ".join(p.name.replace("_", " ").split()), (float(q[0, 0]), float(q[0, 1])), ext))
        return out

    def pick_targets(self):
        """The last frame's extra click targets (see _picks)."""
        return list((self.last or {}).get("picks") or [])


_AUTO_NAME = re.compile(r"^(?:part|group|grp|g|p|model|piece|obj|node|n|s|shape)?[\s_-]*\d*$", re.I)


def named_for_people(name: str) -> bool:
    """A part name worth telling Merope about ("crank", "left wing"), not an index ("p3", "model0", "g1")."""
    n = str(name or "").strip()
    return len(re.sub(r"[^A-Za-z]", "", n)) >= 3 and not _AUTO_NAME.match(n)


def pick_label(label_hits, part_hits, pt, slack=6.0):
    """Which labelled part a click at pt (x, y) is on: a label pill [(text, QRectF)] first, else the nearest part
    anchor [(text, (x, y), its screen radius)] within that radius (at least 22 DIP) + slack. None: no labelled part."""
    x, y = float(pt[0]), float(pt[1])
    for text, r in reversed(list(label_hits or [])):
        if r.adjusted(-4, -4, 4, 4).contains(QPointF(x, y)):
            return text
    best, best_d = None, None
    for text, (ax, ay), ext in part_hits or []:
        d = math.hypot(x - ax, y - ay)
        if d <= max(float(ext or 0.0), 22.0) + slack and (best_d is None or d < best_d):
            best, best_d = text, d
    return best


def label_layout(center, radius, anchors, sizes, bounds: QRectF | None = None, gap=16.0, exts=None, sides=None,
                 avoid=None):
    """Place label pills outside the model: each pill sits on the ray from the model centre through its anchor,
    just past the model's radius. A part at the very centre (a nucleus, the sun) is labelled just outside
    itself instead (exts = each part's own screen radius), in the left margin at its height. sides: 'left'/'right'/
    None per label. Overlapping pills are then pushed apart vertically, and off the `avoid` rects (a title). anchors [(x, y)], sizes [(w, h)] -> rects [QRectF]."""
    cx, cy = center
    rects = []
    exts = exts or [0.0] * len(anchors)
    sides = sides or [None] * len(anchors)
    for (ax, ay), (w, h), e, side in zip(anchors, sizes, exts, sides):
        dx, dy = ax - cx, ay - cy
        L = math.hypot(dx, dy)
        if side in ("left", "right"):
            sgn = -1 if side == "left" else 1
            px = cx + sgn * (radius + gap + w / 2)
            rects.append(QRectF(px - w / 2, ay - h / 2, w, h))
            continue
        if L < radius * 0.25:  # central part: in the left margin, at its height
            px = min(ax - (e + gap * 0.8), cx - radius * 0.85 - gap) - w
            rects.append(QRectF(px, ay - e * 0.35 - h / 2, w, h))
            continue
        dx, dy = dx / L, dy / L
        px = cx + dx * (radius + gap) + (w / 2 if dx >= 0 else -w / 2) * min(1.0, abs(dx) * 2.2)
        py = cy + dy * (radius + gap) + h / 2 * dy
        rects.append(QRectF(px - w / 2, py - h / 2, w, h))
    for _ in range(16):
        moved = False
        for a in rects:
            for o in avoid or []:
                if a.adjusted(-2, -3, 2, 3).intersects(o):
                    a.moveTop(o.bottom() + 4)
                    moved = True
        for i in range(len(rects)):
            for j in range(i + 1, len(rects)):
                a, b = rects[i], rects[j]
                if a.adjusted(-2, -3, 2, 3).intersects(b):
                    push = (a.adjusted(-2, -3, 2, 3).intersected(b).height() + 1) / 2
                    if a.center().y() <= b.center().y():
                        a.translate(0, -push)
                        b.translate(0, push)
                    else:
                        a.translate(0, push)
                        b.translate(0, -push)
                    moved = True
        if not moved:
            break
    if bounds is not None:
        for r in rects:
            r.moveLeft(min(max(r.left(), bounds.left() + 4), bounds.right() - r.width() - 4))
            r.moveTop(min(max(r.top(), bounds.top() + 4), bounds.bottom() - r.height() - 4))
    return rects
