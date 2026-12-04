"""3D figures you can grab: drag to orbit, wheel to zoom, double-click to reset, click a labelled part to ask about
it (merope/fx3d.py Figure camera, merope/fx.py FigureMark / Canvas, merope/main.py figure_pick).

    .venv\\Scripts\\python -m unittest tests.test_fx3d_orbit -v
"""
import os
import sys
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QPointF, QRectF, Qt  # noqa: E402
from PySide6.QtGui import QImage, QMouseEvent, QPainter  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from merope import fx as F  # noqa: E402
from merope import fx3d  # noqa: E402
from tests.test_fx_persist import Events, canvas  # noqa: E402

SPEC = {"title": "Cell", "spin": True, "parts": [
    {"shape": "sphere", "size": 1.0, "label": "Nucleus"},
    {"shape": "box", "pos": [2.2, 0, 0], "size": 0.5, "label": "Ribosome"}]}


class Camera(unittest.TestCase):
    def setUp(self):
        self.f = fx3d.Figure(dict(SPEC))

    def test_drag_turns_and_tips_and_holds_the_auto_turn(self):
        f, t = self.f, 3.0
        y0, tilt0 = f.yaw(t), f.camera(t)["tilt"]
        f.orbit(30, 10, t)
        self.assertAlmostEqual(f.yaw(t), y0 + 30, places=6)
        self.assertAlmostEqual(f.camera(t)["tilt"], tilt0 + 10, places=6)
        self.assertAlmostEqual(f.yaw(t + 5), f.yaw(t), places=6, msg="the auto-turn holds while it is in hand")

    def test_pitch_and_zoom_are_clamped(self):
        f, t = self.f, 1.0
        f.orbit(0, 500, t)
        self.assertLessEqual(f.camera(t)["tilt"], fx3d.TILT_MAX + 1e-9)
        f.orbit(0, -2000, t)
        self.assertGreaterEqual(f.camera(t)["tilt"], -fx3d.TILT_MAX - 1e-9)
        z0 = f.camera(t)["zoom"]
        f.zoom_by(1.12, t)
        self.assertAlmostEqual(f.camera(t)["zoom"], z0 * 1.12, places=6)
        for _ in range(60):
            f.zoom_by(1.5, t)
        self.assertAlmostEqual(f.user["zoom"], fx3d.USER_ZOOM[1])

    def test_reset_glides_back_and_the_turn_carries_on_smoothly(self):
        f, t = self.f, 2.0
        base_tilt = f.camera(t)["tilt"]
        f.orbit(40, 20, t)
        f.zoom_by(2.0, t)
        held = f.yaw(t + 1)
        f.reset_view(t + 1)
        self.assertAlmostEqual(f.yaw(t + 1), held, places=6, msg="no jump at the moment of the reset")
        self.assertTrue(f.moving(t + 1.2))
        end = t + 1 + fx3d.USER_RESET_S + 0.01
        self.assertAlmostEqual(f.camera(end)["tilt"], base_tilt, places=6)
        self.assertEqual(f.user, fx3d.USER_VIEW)
        self.assertGreater(f.yaw(end + 2), f.yaw(end), "the slow turn resumed")

    def test_a_new_view_from_the_model_keeps_the_users_offsets_separate(self):
        f, t = self.f, 1.0
        f.orbit(0, 15, t)
        f.extend({"camera": {"tilt": 40}}, t)
        self.assertAlmostEqual(f.cam["tilt"], 40)
        self.assertAlmostEqual(f.camera(t + 2)["tilt"], 55)

    def test_both_renderers_use_the_same_camera(self):
        f, t = self.f, 1.5
        img = QImage(300, 300, QImage.Format_ARGB32_Premultiplied)
        img.fill(0)
        p = QPainter(img)
        f.render(p, 300, 300, t)
        p.end()
        a0 = list(f.last["anchors"][1])
        f.orbit(90, 0, t)
        p = QPainter(img)
        f.render(p, 300, 300, t)
        p.end()
        self.assertNotEqual([round(v) for v in a0], [round(v) for v in f.last["anchors"][1]])
        # the GPU renderer (fx3d_gl) draws from gl_scene: its view matrix turns with the user's orbit too
        g0 = f.gl_scene(t, 300, 300, 1.0)["world_to_view"].copy()
        f.orbit(45, 0, t)
        g1 = f.gl_scene(t, 300, 300, 1.0)["world_to_view"]
        self.assertGreater(float(abs(g1 - g0).max()), 0.1)


class Pick(unittest.TestCase):
    def test_label_pill_then_nearest_part(self):
        labels = [("Nucleus", QRectF(10, 10, 80, 20))]
        parts = [("Nucleus", (200, 200), 40.0), ("Ribosome", (300, 200), 10.0)]
        self.assertEqual(fx3d.pick_label(labels, parts, (20, 15)), "Nucleus")
        self.assertEqual(fx3d.pick_label(labels, parts, (230, 210)), "Nucleus")
        self.assertEqual(fx3d.pick_label(labels, parts, (305, 196)), "Ribosome")
        self.assertIsNone(fx3d.pick_label(labels, parts, (600, 600)))


def _mouse(kind, pt, buttons=Qt.LeftButton):
    p = QPointF(*pt)
    return QMouseEvent(kind, p, p, p, Qt.LeftButton, buttons, Qt.NoModifier)


class Hands(unittest.TestCase):
    def setUp(self):
        self.c = canvas()
        self.c.add({"type": "figure", "x": 300, "y": 200, "w": 400, "h": 500, **SPEC})
        self.m = next(m for m in self.c.marks if isinstance(m, F.FigureMark))
        self.m.start -= 30                       # grown in
        img = QImage(1600, 1000, QImage.Format_ARGB32_Premultiplied)
        img.fill(0)
        p = QPainter(img)
        self.m.paint(p, time.perf_counter(), 1.0)   # lays out the labels (hit targets)
        p.end()

    def tearDown(self):
        self.c.follow.close()
        self.c.deleteLater()

    def test_figure_is_a_hit_region_and_pinned(self):
        r = self.m.rect
        self.assertEqual(self.c.hit((r.center().x(), r.center().y()))[0], "figure")
        self.assertEqual(self.c.hit((r.center().x(), r.top() + 12))[0], "move", "the title moves it")
        self.assertTrue(self.m.pinned)
        self.assertFalse(self.c._groups())

    def test_drag_orbits(self):
        c, r = self.c, self.m.rect
        p0 = (r.center().x() + 50, r.center().y() + 60)
        y0 = self.m.fig.user["yaw"]
        c.mousePressEvent(_mouse(QEvent.MouseButtonPress, p0))
        c.mouseMoveEvent(_mouse(QEvent.MouseMove, (p0[0] + 40, p0[1])))
        c.mouseReleaseEvent(_mouse(QEvent.MouseButtonRelease, (p0[0] + 40, p0[1]), Qt.NoButton))
        self.assertAlmostEqual(self.m.fig.user["yaw"] - y0, 40 * F.ORBIT_DEG_PER_DIP, places=6)

    def test_click_on_a_label_emits_figure_pick(self):
        c = self.c
        text, rect = self.m.label_hits[0]
        pt = (rect.center().x(), rect.center().y())
        self.assertIn(c.hit(pt)[0], ("figure", "move"))
        if c.hit(pt)[0] != "figure":
            self.skipTest("label laid out under the title")
        with Events() as ev:
            c.mousePressEvent(_mouse(QEvent.MouseButtonPress, pt))
            c.mouseReleaseEvent(_mouse(QEvent.MouseButtonRelease, pt, Qt.NoButton))
        picks = [e for e in ev.got if e.get("event") == "figure_pick"]
        self.assertEqual(len(picks), 1)
        self.assertEqual(picks[0]["part"], text)
        self.assertEqual(picks[0]["figure"], "Cell")

    def test_double_click_resets(self):
        c, r = self.c, self.m.rect
        self.m.orbit(100, 30)
        pt = (r.center().x(), r.center().y())
        c.mouseDoubleClickEvent(_mouse(QEvent.MouseButtonDblClick, pt))
        self.assertEqual(self.m.fig.user, fx3d.USER_VIEW)


class MainHandler(unittest.TestCase):
    def test_figure_pick_starts_a_short_turn_about_the_part(self):
        from merope import main as M
        asked = []

        class App:
            paused = False
            last_activity = 0

            def ask(self, text, typed=False):
                asked.append(text)
        M.App._figure_pick(App(), {"event": "figure_pick", "part": "Ribosome", "figure": "Cell"})
        self.assertEqual(len(asked), 1)
        self.assertIn("the user clicked: Ribosome", asked[0])
        M.App._figure_pick(App(), {"event": "figure_pick", "part": ""})
        self.assertEqual(len(asked), 1)


if __name__ == "__main__":
    unittest.main()
