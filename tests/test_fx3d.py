"""Overlay additions: the software 3D renderer (merope/fx3d.py), scroll-shift estimation (merope/fx_scroll.py),
the Clear pill visibility rule, target colours and job-card agents (merope/fx.py).

    .venv\\Scripts\\python -m unittest tests.test_fx3d
"""
import math
import os
import sys
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np  # noqa: E402
from PySide6.QtCore import QRectF  # noqa: E402
from PySide6.QtGui import QColor, QImage, QPainter  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from merope import fx3d  # noqa: E402
from merope import fx_scroll as FS  # noqa: E402


def _closed_outward(V, F, ref=None):
    """Signed volume > 0 and every face normal pointing away from ref(centroid)."""
    n = fx3d.face_normals(V, F)
    cen = V[F].mean(1)
    out = cen - (ref(cen) if ref else 0.0)
    return np.einsum("ij,ij->i", n, out)


class Meshes(unittest.TestCase):
    def test_convex_shapes_wind_outward_and_fit_unit_box(self):
        for shape in ("box", "sphere", "cylinder", "cone", "capsule"):
            V, F, two = fx3d.mesh(shape, aspect=2.0 if shape == "capsule" else 1.0)
            self.assertFalse(two, shape)
            self.assertTrue(np.all(np.abs(V) <= 0.5 + 1e-9), shape)
            self.assertTrue(np.all(_closed_outward(V, F) > -1e-9), shape)
            E, EF = fx3d.edges_of(F, len(V))
            self.assertTrue(np.all(EF[:, 1] >= 0), f"{shape} is closed (every edge has two faces)")
            self.assertEqual(len(V) - len(E) + len(F), 2, f"{shape}: Euler characteristic of a sphere")

    def test_torus_outward_from_its_tube_and_closed(self):
        V, F, _ = fx3d.mesh("torus", thick=0.3)
        R = 0.5 - 0.15

        def tube_centre(c):
            r = np.linalg.norm(c[:, [0, 2]], axis=1, keepdims=True)
            return np.concatenate([c[:, :1] / r * R, np.zeros((len(c), 1)), c[:, 2:] / r * R], 1)
        self.assertTrue(np.all(_closed_outward(V, F, tube_centre) > 0))
        E, EF = fx3d.edges_of(F, len(V))
        self.assertTrue(np.all(EF[:, 1] >= 0))
        self.assertEqual(len(V) - len(E) + len(F), 0, "torus: Euler characteristic 0")

    def test_arrow_points_up_and_plane_is_two_sided(self):
        V, F, _ = fx3d.mesh("arrow")
        self.assertAlmostEqual(V[:, 1].max(), 0.5)
        self.assertTrue(np.all(_closed_outward(V, F, lambda c: np.stack([np.zeros(len(c)), c[:, 1], np.zeros(len(c))], 1)
                                               ) > -0.2))
        self.assertTrue(fx3d.mesh("plane")[2])

    def test_detail_scales_triangle_count(self):
        lo = len(fx3d.mesh("sphere", detail=0.4)[1])
        hi = len(fx3d.mesh("sphere", detail=1.0)[1])
        self.assertLess(lo, hi)


class Transforms(unittest.TestCase):
    def test_rotations_are_orthonormal(self):
        for deg in ([0, 0, 0], [30, 45, 60], [90, 0, 0], [-120, 15, 200]):
            R = fx3d.rot_matrix(deg)
            self.assertTrue(np.allclose(R @ R.T, np.eye(3)))
            self.assertAlmostEqual(np.linalg.det(R), 1.0)

    def test_align_y(self):
        for d in ([1, 0, 0], [0, -1, 0], [1, 2, 3], [0, 1, 0]):
            R = fx3d.align_y(d)
            v = R @ np.array([0, 1.0, 0])
            self.assertTrue(np.allclose(v, np.array(d) / np.linalg.norm(d)))

    def test_projection_centre_scale_and_depth(self):
        V = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0], [0, 0, 1], [0, 0, -1]], float)
        xy, depth = fx3d.project(V, 10.0, 100.0, 50.0, 60.0)
        self.assertTrue(np.allclose(xy[0], [50, 60]))
        self.assertAlmostEqual(xy[1, 0], 60.0)   # +x is right: f * 1 / 10
        self.assertAlmostEqual(xy[2, 1], 50.0)   # +y is up (screen y down)
        self.assertLess(depth[3], depth[0])      # +z is nearer the camera
        self.assertGreater(depth[4], depth[0])
        # nearer things look bigger
        a, _ = fx3d.project(np.array([[1, 0, 2.0]]), 10, 100, 0, 0)
        b, _ = fx3d.project(np.array([[1, 0, -2.0]]), 10, 100, 0, 0)
        self.assertGreater(a[0, 0], b[0, 0])

    def test_painter_order_far_to_near(self):
        d = np.array([3.0, 9.0, 1.0, 5.0])
        self.assertEqual(fx3d.painter_order(d).tolist(), [1, 3, 0, 2])

    def test_backface_culling_keeps_about_half_a_sphere(self):
        V, F, _ = fx3d.mesh("sphere")
        n, front, _ = fx3d.facing(V, F, 5.0)
        frac = front.mean()
        self.assertTrue(0.35 < frac < 0.6, frac)
        # front faces face +z (towards the camera)
        self.assertTrue(np.all(n[front][:, 2] > -0.35))

    def test_shading_lit_side_is_brighter(self):
        base = np.array([[0.6, 0.7, 1.0]] * 2)
        n = np.array([fx3d.KEY, -fx3d.KEY])
        eye = np.array([[0, 0, 1.0]] * 2)
        for style in ("studio", "illustrated"):
            c = fx3d.shade(base, n, eye, style)
            self.assertGreater(c[0].sum(), c[1].sum(), style)
            self.assertTrue(np.all((c >= 0) & (c <= 1)))


class Figures(unittest.TestCase):
    def test_presets_build_under_cap_and_render(self):
        for name in ("atom", "solar", "molecule"):
            for style in ("studio", "illustrated"):
                fig = fx3d.Figure({"preset": name, "style": style})
                self.assertLessEqual(fig.tris, fig.tri_cap)
                self.assertTrue(fig.title)
                self.assertTrue(fig.labels())
                img = QImage(240, 240, QImage.Format_ARGB32_Premultiplied)
                img.fill(0)
                p = QPainter(img)
                t0 = time.perf_counter()
                fr = fig.render(p, 240, 240, fig.duration + 1.0)
                dt = time.perf_counter() - t0
                p.end()
                self.assertLess(dt, 0.2, f"{name}/{style} frame took {dt:.3f} s")
                drawn = sum(fr["counts"])
                self.assertGreater(drawn, 0)
                # something was drawn near the middle
                self.assertGreater(QColor(img.pixel(120, 112)).alpha() + QColor(img.pixel(110, 120)).alpha(), 0)
                self.assertTrue(all(a is not None for a in fr["anchors"]))

    def test_cap_lowers_detail(self):
        parts = [{"shape": "torus", "pos": [i * 0.1, 0, 0], "size": 2, "thick": 0.4} for i in range(30)]
        fig = fx3d.Figure({"parts": parts})
        self.assertLessEqual(fig.tris, fig.tri_cap)

    def test_grow_order_and_motion(self):
        fig = fx3d.Figure({"parts": [{"shape": "box"}, {"shape": "cone", "pos": [2, 0, 0], "motion": "orbit"}],
                           "turn": False})
        self.assertEqual(fig.grow(0, 0.0), 0.0)
        self.assertGreater(fig.grow(0, fx3d.GROW["lead"] + 0.3), fig.grow(1, fx3d.GROW["lead"] + 0.3))
        self.assertEqual(fig.grow(1, fig.duration), 1.0)
        self.assertIsNone(fig.pose(fig.parts[1], 0.0))
        g, p1, _ = fig.pose(fig.parts[1], fig.duration + 0.0)
        g, p2, _ = fig.pose(fig.parts[1], fig.duration + 1.0)
        self.assertAlmostEqual(np.linalg.norm(p1), np.linalg.norm(p2), places=6)  # orbit keeps its radius
        self.assertFalse(np.allclose(p1, p2))
        self.assertTrue(fig.moving(fig.duration + 5))   # an orbiting part keeps it moving
        still = fx3d.Figure({"parts": [{"shape": "box"}], "turn": False})
        self.assertFalse(still.moving(still.duration + 1))  # static and not turning: no more frames

    def test_rod_between_points(self):
        part = fx3d.Part({"shape": "cylinder", "pos": [0, 0, 0], "to": [0, 0, 2], "size": 0.2}, 0)
        self.assertTrue(np.allclose(part.pos, [0, 0, 1]))
        self.assertAlmostEqual(part.size[1], 2.0)
        part.build(1.0, 2.0)
        self.assertAlmostEqual(part.V[:, 2].max() - part.V[:, 2].min(), 2.0, places=6)

    def test_bad_input_falls_back(self):
        fig = fx3d.Figure({"parts": [{"shape": "teapot", "size": "big", "rot": "x", "color": "nope",
                                      "motion": "dance"}]})
        self.assertEqual(fig.parts[0].shape, "box")
        self.assertEqual(fig.parts[0].motion, "none")
        fig = fx3d.Figure({})
        self.assertEqual(len(fig.parts), 1)

    def test_labels_sit_outside_the_model_and_do_not_overlap(self):
        anchors = [(100, 100), (130, 90), (70, 110), (101, 99)]
        sizes = [(60, 20)] * 4
        rects = fx3d.label_layout((100, 100), 50, anchors, sizes, exts=[10, 3, 3, 10])
        for i in range(len(rects)):
            for j in range(i + 1, len(rects)):
                self.assertFalse(rects[i].intersects(rects[j]), (i, j))
        r = rects[1]
        self.assertGreater(r.left(), 100 + 50)  # right of the model, past its radius


class NewShapes(unittest.TestCase):
    CLOSED = [("tube", {}), ("lathe", {"profile": [[0, 0], [0.5, 0], [0.4, 1], [0, 1.2]]}),
              ("lathe", {"profile": [[0, 1.2], [0.4, 1], [0.5, 0], [0, 0]]}),          # either profile order
              ("pipe", {"points": [[0, 0, 0], [1, 1, 0], [2, 0, 1]]}),
              ("pipe", {"points": [[1, 0, 0], [0, 0, 1], [-1, 0, 0], [0, 0, -1]], "closed": True}),
              ("spring", {"coils": 3}), ("gear", {"teeth": 12}), ("gear", {"teeth": 12, "hole": 0.3}),
              ("extrude", {"pts": [[0, 0], [1, 0], [1, 1], [0.5, 0.4], [0, 1]]}),
              ("extrude", {"pts": [[0, 1], [0.5, 0.4], [1, 1], [1, 0], [0, 0]]}),   # clockwise input
              ("poly", {"faces": 4}), ("poly", {"faces": 8}), ("poly", {"faces": 12}), ("poly", {"faces": 20}),
              ("blob", {"seed": 3}), ("arrow", {"points": [[0, 0, 0], [1, 0.5, 0], [2, 0, 0]]}),
              ("sphere", {"dome": True}), ("cylinder", {"top": 0.4})]

    def test_closed_shapes_are_watertight_and_wound_outward(self):
        for shape, o in self.CLOSED:
            V, F, two = fx3d.mesh(shape, **o)
            self.assertFalse(two, (shape, o))
            self.assertGreater(len(F), 3, shape)
            self.assertGreater(fx3d.signed_volume(V, F), 0, f"{shape} {o}: wound inside out")
            E, EF = fx3d.edges_of(F, len(V))
            if shape not in ("arrow",):  # the flow arrow is a shaft + a separate cone: each closed
                self.assertTrue(np.all(EF[:, 1] >= 0), f"{shape} {o} has open edges")

    def test_pipe_faces_point_away_from_its_curve(self):
        V, F, _ = fx3d.mesh("pipe", points=[[0, -1, 0], [0, 0, 0], [0, 1, 0]], r=0.2)
        body = np.abs(fx3d.face_normals(V, F)[:, 1]) < 0.5
        c = V[F].mean(1)[body]
        radial = np.c_[c[:, 0], np.zeros(len(c)), c[:, 2]]
        self.assertTrue(np.all(np.einsum("ij,ij->i", fx3d.face_normals(V, F)[body], radial) > 0))

    def test_sheets_are_two_sided(self):
        for shape, o in (("surface", {"fn": "u*v"}), ("washer", {}), ("plane", {}), ("cylinder", {"open": True}),
                         ("lathe", {"profile": [[0.5, 1], [0.4, 0], [0, 0]]})):
            self.assertTrue(fx3d.mesh(shape, **o)[2], shape)

    def test_spring_and_gear_dimensions(self):
        V, _, _ = fx3d.mesh("spring", r=0.5, h=2.0, coils=4, wire=0.05)
        self.assertAlmostEqual(V[:, 1].max() - V[:, 1].min(), 2.1, places=1)
        self.assertAlmostEqual(V[:, 0].max(), 0.55, places=2)
        V, _, _ = fx3d.mesh("gear", r=1.0, teeth=10, w=0.3)
        self.assertAlmostEqual(np.linalg.norm(V[:, :2], axis=1).max(), 1.0, places=6)
        self.assertAlmostEqual(V[:, 2].max() - V[:, 2].min(), 0.3)

    def test_surface_formula_and_grid(self):
        V, F, _ = fx3d.mesh("surface", fn="0.5*u", res=10)
        self.assertAlmostEqual(V[:, 1].max(), 0.25, places=6)
        V, F, _ = fx3d.mesh("surface", grid=[[0, 1, 0], [1, 2, 1], [0, 1, 0]])
        self.assertEqual(len(V), 9)
        self.assertEqual(len(F), 8)
        V, F, _ = fx3d.mesh("surface", fn="__import__('os')")   # refused: a flat sheet
        self.assertTrue(np.allclose(V[:, 1], 0))


class Expressions(unittest.TestCase):
    def test_safe_and_useful(self):
        f = fx3d.compile_expr("0.5*sin(2*pi*t) + clamp(t, 0, 1)")
        self.assertAlmostEqual(float(f(t=0.25)), 0.75)
        self.assertEqual(float(fx3d.compile_expr(3)(t=9)), 3.0)
        self.assertAlmostEqual(float(fx3d.compile_expr("1 if t > 2 else 0")(t=3)), 1.0)
        for bad in ("__import__('os').system('x')", "t.__class__", "open('x')", "[1][0]", "x + 1", "lambda: 1",
                    "'a' * 3", "1e9 * 1e9 * 1e9 if 9 else 9e99"):
            self.assertIsNone(fx3d.compile_expr(bad), bad)
        t0 = time.perf_counter()
        v = fx3d.compile_expr("9**9**9**9")(t=0)   # powers are clamped, never hang
        self.assertLess(time.perf_counter() - t0, 0.5)
        self.assertTrue(np.isfinite(v) or np.isinf(v))


class Materials(unittest.TestCase):
    def test_parse(self):
        rgb, mat, emit, name = fx3d.parse_mat({"mat": "steel"}, 0, "studio")
        self.assertEqual((name, mat[1]), ("steel", 1.0))
        rgb, mat, emit, name = fx3d.parse_mat({"mat": "paint:red"}, 0, "studio")
        self.assertEqual(name, "paint")
        self.assertTrue(np.allclose(rgb, fx3d._rgb("red", 0)))
        rgb, mat, emit, name = fx3d.parse_mat({"mat": "red"}, 0, "studio")   # a bare colour = gloss
        self.assertEqual(name, "gloss")
        self.assertLess(fx3d.parse_mat({"mat": "glass"}, 0, "studio")[1][2], 1.0)
        self.assertEqual(fx3d.parse_mat({"mat": "glow:orange"}, 0, "studio")[2], 1.0)
        # real tones in studio, brighter marker tones in the illustrated look
        self.assertFalse(np.allclose(fx3d._rgb("red", 0, "studio"), fx3d._rgb("red", 0, "illustrated")))

    def test_shading_by_material(self):
        n = np.array([[0, 0, 1.0]] * 2)
        eye = np.array([[0, 0, 1.0]] * 2)
        base = np.array([[0.7, 0.7, 0.7]] * 2)
        mats = np.array([[0.45, 0.0, 1.0, 0.15], [0.05, 0.0, 0.26, 1.0]])   # plastic, glass
        col, alpha = fx3d.shade_rgba(base, n, eye, "studio", mat=mats)
        self.assertEqual(alpha[0], 1.0)
        self.assertLess(alpha[1], 0.8, "glass seen face-on is see-through")
        rim = fx3d.shade_rgba(base[:1], np.array([[0.99, 0, 0.14]]), eye[:1], "studio", mat=mats[1:])[1]
        self.assertGreater(rim[0], alpha[1], "glass is more opaque at grazing angles (fresnel)")
        steel = fx3d.shade(base[:1], n[:1], eye[:1], "studio", mat=np.array([[0.3, 1.0, 1.0, 0.0]]))
        self.assertFalse(np.allclose(steel, col[:1]))
        for style in ("studio", "illustrated"):
            c, a = fx3d.shade_rgba(base, n, eye, style, glow=np.array([0.0, 1.0]), mat=mats)
            self.assertTrue(np.all((c >= 0) & (c <= 1)) and np.all((a >= 0) & (a <= 1)))


class Placement(unittest.TestCase):
    def test_around_copies_mirror(self):
        placed = fx3d.place([{"shape": "box", "pos": [1, 0, 0], "around": {"count": 5, "axis": "y"}}])
        self.assertEqual(len(placed), 5)
        r = [np.linalg.norm(np.array(q["pos"])[[0, 2]]) for q in placed]
        self.assertTrue(np.allclose(r, 1.0))
        self.assertEqual(placed[3]["_copy_of"], 0)
        placed = fx3d.place([{"shape": "box", "pos": [0, 0, 0], "copies": {"count": 3, "step": [0, 1, 0]}}])
        self.assertEqual([q["pos"][1] for q in placed], [0, 1, 2])
        placed = fx3d.place([{"shape": "cone", "pos": [1, 0, 2], "mirror": ["x", "z"]}])
        self.assertEqual(len(placed), 4)
        self.assertIn([-1.0, 0.0, -2.0], [q["pos"] for q in placed])
        # a mirrored part stays wound outward
        part = fx3d.Part(placed[1], 1)
        part.build(1.0, 3.0)
        self.assertGreater(fx3d.signed_volume(part.V, part.F), 0)
        # rods move both their ends
        placed = fx3d.place([{"shape": "cyl", "from": [1, 0, 0], "to": [1, 1, 0], "around": {"count": 2, "axis": "y"}}])
        self.assertTrue(np.allclose(placed[1]["from"], [-1, 0, 0]))

    def test_axis_points_a_part_and_r_h_size_it(self):
        p = fx3d.Part({"shape": "cyl", "r": 0.25, "h": 2, "axis": "x"}, 0)
        p.build(1.0, 2.0)
        ext = p.V.max(0) - p.V.min(0)
        self.assertAlmostEqual(ext[0], 2.0, places=6)
        self.assertAlmostEqual(ext[1], 0.5, places=2)
        # with a motion, axis is the motion's axis and the part is not turned
        p = fx3d.Part({"shape": "cyl", "r": 0.25, "h": 2, "axis": "x", "motion": "spin"}, 0)
        p.build(1.0, 2.0)
        self.assertAlmostEqual(float(np.ptp(p.V[:, 1])), 2.0, places=6)
        self.assertTrue(np.allclose(p.motions[0].axis, [1, 0, 0]))

    def test_groups_carry_children(self):
        fig = fx3d.Figure({"turn": False, "parts": [
            {"shape": "group", "name": "arm", "motion": "spin", "axis": "y", "period": 4},
            {"shape": "sphere", "pos": [2, 0, 0], "parent": "arm"},
            {"shape": "box", "pos": [0, 1, 0], "parent": 0}]})
        self.assertEqual(fig.parts[1].parent, 0)
        self.assertEqual(fig.parts[2].parent, 0)
        t = fig.duration + 0.5
        a = fig.world(t)[1][2]
        b = fig.world(t + 1.0)[1][2]   # a quarter turn later
        self.assertAlmostEqual(np.linalg.norm(a[[0, 2]]), 2.0, places=5)
        self.assertAlmostEqual(abs(float(np.dot(a, b))), 0.0, places=4)

    def test_framing_centres_an_offset_model(self):
        fig = fx3d.Figure({"parts": [{"shape": "box", "pos": [10, 5, 0]}, {"shape": "box", "pos": [12, 5, 0]}]})
        self.assertTrue(np.allclose(fig.C, [11, 5, 0], atol=0.01))
        self.assertLess(fig.R, 3.0)


class Animation(unittest.TestCase):
    def test_beats_spread_across_the_line(self):
        parts = [{"shape": "box", "beat": b, "pos": [b, 0, 0]} for b in (0, 0, 1, 2)]
        short = fx3d.Figure({"parts": parts})
        long = fx3d.Figure({"parts": parts}, line=8.0)
        self.assertLess(short.parts[0].g0, short.parts[2].g0)
        self.assertLess(short.parts[2].g0, short.parts[3].g0)
        self.assertGreater(long.parts[3].g0, short.parts[3].g0, "a longer line spreads the beats out")
        self.assertLessEqual(long.duration, 8.0 + 0.01)
        # no beats: the parts still finish within the line
        fig = fx3d.Figure({"parts": [{"shape": "box"} for _ in range(6)]}, line=5.0)
        self.assertLessEqual(fig.duration, 5.0 + 0.01)
        self.assertGreater(fig.duration, 3.0)

    def test_motions_path_pulse_bob(self):
        fig = fx3d.Figure({"turn": False, "parts": [
            {"shape": "box", "motion": "path", "points": [[0, 0, 0], [2, 0, 0], [2, 2, 0]], "once": True, "period": 2},
            {"shape": "sphere", "pos": [3, 0, 0], "motion": "pulse", "amount": 0.2, "period": 1},
            {"shape": "sphere", "pos": [-3, 0, 0], "motion": "bob", "amount": 0.5, "period": 2}]})
        p0 = fig.parts[0]
        end = fig.pose(p0, p0.g0 + 10)[1]
        self.assertTrue(np.allclose(end, [2, 2, 0], atol=1e-6), "a one-way path stays at its end")
        gs = [fig.pose(fig.parts[1], fig.duration + k * 0.1)[0] for k in range(10)]
        self.assertGreater(max(gs) - min(gs), 0.2)
        ys = [fig.pose(fig.parts[2], fig.duration + k * 0.2)[1][1] for k in range(10)]
        self.assertGreater(max(ys) - min(ys), 0.6)

    def test_tick_expressions(self):
        fig = fx3d.Figure({"turn": False, "parts": [
            {"shape": "box", "tick": {"pos": ["0", "sin(t)", "0"], "rot": ["0", "90*t", "0"], "show": "t < 5"}},
            {"shape": "box", "tick": {"pos": ["boom(t)", "0", "0"]}}]})
        p = fig.parts[0]
        g, pos, Rs = fig.pose(p, p.g0 + 1.0)
        self.assertAlmostEqual(pos[1] - GROW_HOP(fig, p, p.g0 + 1.0), math.sin(1.0), places=5)
        self.assertIsNotNone(Rs)
        self.assertIsNone(fig.pose(p, p.g0 + 6.0), "show: false hides it")
        self.assertIsNone(fig.parts[1].ticks, "an unknown function is refused")
        self.assertTrue(fig.moving(fig.duration + 20))

    def test_extend_adds_parts_and_moves_the_camera(self):
        fig = fx3d.Figure({"id": "e", "parts": [{"shape": "box", "name": "base"}]})
        t = fig.duration + 2
        fig.extend({"parts": [{"shape": "sphere", "pos": [0, 2, 0]}], "camera": {"tilt": 50, "zoom": 1.5},
                    "move": [{"part": "base", "to": [1, 0, 0], "secs": 0.5}],
                    "labels": [{"at": [0, 3, 0], "text": "top"}]}, t, line=2.0)
        self.assertEqual(len(fig.parts), 2)
        self.assertEqual(fig.grow(1, t), 0.0)
        self.assertEqual(fig.grow(1, t + 2.0), 1.0)
        self.assertAlmostEqual(fig.camera(t)["tilt"], fx3d.TURN["tilt"])
        self.assertAlmostEqual(fig.camera(t + 5)["tilt"], 50)
        self.assertTrue(np.allclose(fig.pose(fig.parts[0], t + 3)[1], [1, 0, 0]))
        fr = fig.frame(t + 3, 300, 300)
        self.assertEqual(len(fr["free"]), 1)
        self.assertIsNotNone(fr["free"][0])

    def test_cut_opens_a_part_and_hatches_its_inside(self):
        fig = fx3d.Figure({"turn": False, "yaw": 0, "tilt": 10,
                           "parts": [{"shape": "cylinder", "size": [2, 2, 2], "cut": True}]})
        self.assertTrue(fig.parts[0].two_sided)
        fr = fig.frame(fig.duration + 1, 300, 300)
        self.assertTrue(np.any(fr["hatch"]), "the inside seen through the opening is hatched")


def GROW_HOP(fig, p, t):
    u = fig.grow(p.i, t)
    return fx3d.GROW["hop"] * fig.R * math.sin(math.pi * u) * (1 - u * 0.4)


class PresetsAndBudget(unittest.TestCase):
    def test_every_preset_builds_renders_and_stays_in_budget(self):
        names = {f.__name__: k for k, f in fx3d.PRESETS.items()}
        for name in names.values():
            for style in ("studio", "illustrated"):
                fig = fx3d.Figure({"preset": name, "style": style})
                self.assertLessEqual(fig.tris, fig.tri_cap, name)
                self.assertTrue(fig.title and fig.labels(), name)
                img = QImage(320, 320, QImage.Format_ARGB32_Premultiplied)
                ts = []
                for k in range(3):
                    img.fill(0)
                    p = QPainter(img)
                    t0 = time.perf_counter()
                    fig.render(p, 320, 320, fig.duration + 1 + k * 0.2)
                    ts.append(time.perf_counter() - t0)
                    p.end()
                # the CI box is slower than the 8 ms target; this only catches blow-ups
                self.assertLess(min(ts), 0.06, f"{name}/{style}: {min(ts) * 1000:.1f} ms")
                self.assertGreater(QColor(img.pixel(160, 150)).alpha() + QColor(img.pixel(150, 165)).alpha()
                                   + QColor(img.pixel(170, 140)).alpha(), 0, name)

    def test_illustrated_look_hatches_and_inks(self):
        fig = fx3d.Figure({"style": "illustrated", "parts": [{"shape": "gear", "r": 1, "teeth": 12},
                                                             {"shape": "sphere", "size": [2, 1.6, 2], "pos": [3, 0, 0]}]})
        fr = fig.frame(fig.duration + 1, 300, 300)
        self.assertGreater(len(fr["seg"]), 0)
        self.assertTrue(np.any(fr["hatch"]))
        studio = fx3d.Figure({"look": "studio", "parts": [{"shape": "gear", "r": 1, "teeth": 12}]})
        fr = studio.frame(studio.duration + 1, 300, 300)
        self.assertEqual(len(fr["seg"]), 0)
        self.assertFalse(np.any(fr["hatch"]))
        self.assertTrue(fr["hulls"], "studio casts part shadows on the floor")

    def test_labels_avoid_the_title_and_honour_sides(self):
        title = QRectF(80, 0, 120, 24)
        rects = fx3d.label_layout((140, 140), 60, [(140, 70), (140, 150)], [(60, 20), (60, 20)],
                                  sides=[None, "right"], avoid=[title])
        self.assertFalse(rects[0].intersects(title))
        self.assertGreater(rects[1].left(), 140 + 60)


class FigureMarkExtend(unittest.TestCase):
    def test_mark_extends_and_paints(self):
        from merope import fx as F

        class D:
            def puff(self, *a, **k):
                pass
        mk = F.FigureMark(QRectF(10, 10, 300, 300), {"id": "x", "preset": "house", "look": "illustrated"}, 0.0,
                          QColor("#9DB8FF"), D(), line=4.0)
        img = QImage(400, 400, QImage.Format_ARGB32_Premultiplied)
        img.fill(0)
        p = QPainter(img)
        mk.paint(p, 3.0, 1.0)
        mk.extend({"id": "x", "parts": [{"shape": "cone", "pos": [0, 3, 0]}]}, 5.0)
        self.assertGreaterEqual(mk.end(), 5.0)
        mk.paint(p, 7.0, 1.0)
        p.end()
        self.assertEqual(mk.fig.labels_style, "flag")
        self.assertTrue(mk.animating(7.0))


def _texture(h, w, seed=1):
    rng = np.random.default_rng(seed)
    a = rng.random((h // 4 + 1, w // 4 + 1)) * 255
    a = np.kron(a, np.ones((4, 4)))[:h, :w]  # blocky "text"
    return a.astype(np.float32)


class ScrollShift(unittest.TestCase):
    def test_vertical_shift_found(self):
        page = _texture(1400, 400)
        before, after = page[200:1000], page[340:1140]  # content moved up by 140 px
        r = FS.estimate_shift(before, after, 200, 400, 120, dir_y=-1)
        self.assertTrue(r["found"])
        self.assertEqual((r["dx"], r["dy"]), (0, -140))

    def test_down_and_unknown_direction(self):
        page = _texture(1400, 400, 3)
        before, after = page[300:1100], page[210:1010]  # moved down by 90
        r = FS.estimate_shift(before, after, 150, 500, 160)
        self.assertEqual(r["dy"], 90)

    def test_sidebar_stays_page_moves(self):
        page = _texture(1400, 600, 4)
        side = _texture(800, 200, 5)
        before = np.concatenate([side, page[0:800, 200:]], 1)
        after = np.concatenate([side, page[120:920, 200:]], 1)
        rs = FS.estimate_shift(before, after, 100, 400, 120, dir_y=-1)
        rp = FS.estimate_shift(before, after, 420, 400, 120, dir_y=-1)
        self.assertEqual((rs["dx"], rs["dy"]), (0, 0))
        self.assertFalse(rs["changed"])
        self.assertEqual(rp["dy"], -120)

    def test_horizontal_shift(self):
        page = _texture(800, 1400, 6)
        before, after = page[:, 300:900], page[:, 360:960]  # moved left by 60
        r = FS.estimate_shift(before, after, 300, 400, 120, max_dx=200, dir_x=-1)
        self.assertEqual((r["dx"], r["dy"]), (-60, 0))

    def test_scrolled_out_of_view_is_not_found_but_changed(self):
        page = _texture(3000, 400, 7)
        before, after = page[0:800], page[1500:2300]
        r = FS.estimate_shift(before, after, 200, 400, 120, dir_y=-1)
        self.assertFalse(r["found"])
        self.assertTrue(r["changed"])

    def test_flat_area_is_unknown(self):
        flat = np.full((600, 300), 240, np.float32)
        r = FS.estimate_shift(flat, flat, 150, 300)
        self.assertTrue(r["flat"])

    def test_measure_groups_and_lost(self):
        page = _texture(3000, 600, 8)
        base = (page[0:800].copy(), 100, 0, 600, 800)
        cur = (page[200:1000].copy(), 100, 0, 600, 800)
        res, moved = FS.Follower.measure(base, cur, {1: (400, 500, 120), 2: (400, 120, 120)}, {"dir_y": -1})
        self.assertTrue(moved)
        self.assertEqual(res[1], (0, -200, False))
        self.assertTrue(res[2][2], "an anchor pushed above the top is lost")


class OverlayLogic(unittest.TestCase):
    """Pure helpers in merope/fx.py (no overlay windows are created)."""

    @classmethod
    def setUpClass(cls):
        from merope import fx as F
        cls.F = F

    def test_clear_pill_visibility(self):
        F = self.F

        class M:
            def __init__(self, erased):
                self.erase_at = 1.0 if erased else None
        self.assertFalse(F.clear_pill_wanted([]))
        self.assertTrue(F.clear_pill_wanted([M(False)]))
        self.assertFalse(F.clear_pill_wanted([M(True), M(True)]), "fading marks: hide")
        self.assertTrue(F.clear_pill_wanted([M(True), M(False)]))
        self.assertFalse(F.clear_pill_wanted([M(False)], dock_open=True))

    def test_target_colours(self):
        F = self.F
        tc = F.TargetColors()
        primary = "#9db8ff"
        a = tc.pick(QRectF(0, 0, 50, 50), (25, 25), primary)
        b = tc.pick(QRectF(300, 0, 50, 50), (325, 25), primary)
        c = tc.pick(QRectF(600, 0, 50, 50), (625, 25), primary)
        self.assertEqual(a, primary)
        self.assertEqual(len({a, b, c}), 3)
        self.assertNotIn(F.brand.GOLD, (a, b, c))
        # an arrow pointing into b shares b's colour; a label next to c shares c's
        self.assertEqual(tc.pick(QRectF(310, 10, 10, 10), (315, 15), primary), b)
        self.assertEqual(tc.pick(QRectF(660, 60, 40, 20), (660, 70), primary, near=110), c)
        # explicit colour wins; gold only once for "important"
        self.assertEqual(tc.pick(QRectF(900, 0, 5, 5), (900, 0), primary, explicit="#123456"), "#123456")
        self.assertEqual(tc.pick(QRectF(0, 500, 5, 5), (0, 500), primary, important=True), F.brand.GOLD)
        self.assertNotEqual(tc.pick(QRectF(300, 500, 5, 5), (300, 500), primary, important=True), F.brand.GOLD)
        # multi_color off: always the user's colour
        self.assertEqual(F.TargetColors().pick(QRectF(0, 0, 1, 1), (0, 0), primary, enabled=False), primary)
        tc.reset()
        self.assertEqual(tc.pick(QRectF(300, 0, 50, 50), (325, 25), primary), primary)

    def test_job_agent(self):
        F = self.F
        self.assertIsNone(F.job_agent(None))
        a = F.job_agent({"key": "electra", "name": "Electra", "color": "#7BE0B5", "role": "writer"})
        self.assertEqual(a["color"], "#7be0b5")
        self.assertEqual(F.job_agent({"name": "X", "color": "bogus"})["color"], F.brand.STARLIGHT)


if __name__ == "__main__":
    unittest.main()


class GPU(unittest.TestCase):
    """The OpenGL renderer (merope/fx3d_gl.py): runs when the machine has GL 3.3, else it's skipped."""

    def setUp(self):
        from merope import fx3d_gl
        self.gl = fx3d_gl.renderer()
        if self.gl is None:
            self.skipTest("no OpenGL here: " + fx3d_gl._state["err"])

    def test_renders_pixels_and_labels(self):
        from PySide6.QtGui import QImage, QPainter
        fig = fx3d.Figure({"preset": "molecule"})
        self.assertTrue(fig.gpu)
        img = QImage(300, 300, QImage.Format_ARGB32_Premultiplied)
        img.fill(0)
        q = QPainter(img)
        fr = fig.render(q, 300, 300, fig.duration + 1)
        q.end()
        self.assertTrue(any(a for a in fr["anchors"]))
        covered = sum(1 for x in range(0, 300, 10) for y in range(0, 300, 10) if img.pixelColor(x, y).alpha() > 0)
        self.assertGreater(covered, 40)

    def test_crease_normals_keep_cube_edges_sharp(self):
        from merope.fx3d_gl import crease_normals
        V, F, _ = fx3d.mesh("box")
        P, N = crease_normals(V, F, 40)
        # every corner normal of a cube is an axis direction (no averaging across its 90 degree edges)
        self.assertTrue(np.allclose(np.abs(N).max(1), 1.0, atol=1e-3))

    def test_gpu_meshes_freed_with_their_figure(self):
        import gc
        from PySide6.QtGui import QImage, QPainter
        fig = fx3d.Figure({"preset": "dice"})
        img = QImage(120, 120, QImage.Format_ARGB32_Premultiplied)
        q = QPainter(img)
        fig.render(q, 120, 120, fig.duration + 1)
        q.end()
        n = len(self.gl.meshes)
        del fig
        gc.collect()
        self.gl._release_dead()
        self.assertLess(len(self.gl.meshes), n)


class SketchLook(unittest.TestCase):
    def test_default_is_sketch_with_ink(self):
        from merope import fx3d_gl
        if fx3d_gl.renderer() is None:
            self.skipTest("no OpenGL here")
        fig = fx3d.Figure({"preset": "house"})
        self.assertEqual(fig.style, "illustrated")
        img = QImage(320, 320, QImage.Format_ARGB32_Premultiplied)
        img.fill(0)
        p = QPainter(img)
        fig.render(p, 320, 320, fig.duration + 1)
        p.end()
        dark = sum(1 for x in range(0, 320, 2) for y in range(0, 320, 2)
                   if img.pixelColor(x, y).alpha() > 200 and img.pixelColor(x, y).lightness() < 70)
        self.assertGreater(dark, 30, "ink outlines are drawn")
        self.assertEqual(fx3d.Figure({"look": "studio", "preset": "atom"}).style, "studio")
