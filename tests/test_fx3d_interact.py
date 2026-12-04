"""3D models you can handle (merope/fx.py FigureMark / Canvas, merope/fx3d.py, merope/assets3d.py, merope/main.py):
drag with inertia, wheel / Ctrl+wheel / pinch zoom, double-click reset, and clicks on named parts of a real model
(its named nodes, or Merope's "parts" for it) or on named procedural parts, which tell Merope what was clicked.
Made-up example data only (a toy model built here with trimesh).

    .venv\\Scripts\\python -m unittest tests.test_fx3d_interact -v
"""
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QPoint, QPointF, Qt  # noqa: E402
from PySide6.QtGui import QImage, QMouseEvent, QPainter, QWheelEvent  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from merope import assets3d, fx3d  # noqa: E402
from merope import fx as F  # noqa: E402
from tests.test_fx_persist import Events, canvas  # noqa: E402


def toy_model(path: Path):
    """A made-up three-piece model: two named pieces and one generic one ("Cube.003")."""
    import trimesh
    sc = trimesh.Scene()
    a = trimesh.creation.box(extents=[1.0, 1.0, 1.0])
    a.apply_translation([-1.2, 0, 0])
    b = trimesh.creation.cylinder(radius=0.3, height=1.4)
    b.apply_translation([1.0, 0.6, 0])
    c = trimesh.creation.box(extents=[0.4, 0.4, 0.4])
    c.apply_translation([0, -0.8, 0])
    sc.add_geometry(a, node_name="Left_Ventricle", geom_name="Left_Ventricle")
    sc.add_geometry(b, node_name="Aorta_001", geom_name="Aorta_001")
    sc.add_geometry(c, node_name="Cube.003", geom_name="Cube.003")
    path.write_bytes(sc.export(file_type="glb"))
    return path


def _mouse(kind, pt, buttons=Qt.LeftButton):
    p = QPointF(*pt)
    return QMouseEvent(kind, p, p, p, Qt.LeftButton, buttons, Qt.NoModifier)


def _paint(m):
    img = QImage(1600, 1000, QImage.Format_ARGB32_Premultiplied)
    img.fill(0)
    p = QPainter(img)
    m.paint(p, time.perf_counter(), 1.0)
    p.end()


class Names(unittest.TestCase):
    def test_clean_name(self):
        self.assertEqual(assets3d.clean_name("Left_Ventricle.001"), "left ventricle")
        self.assertEqual(assets3d.clean_name("LeftAtrium"), "left atrium")
        for junk in ("Cube.003", "mesh_0", "Node", "Material.002", "12"):
            self.assertEqual(assets3d.clean_name(junk), "", junk)

    def test_named_for_people(self):
        self.assertTrue(fx3d.named_for_people("crank"))
        self.assertTrue(fx3d.named_for_people("left wing"))
        for auto in ("p3", "model0", "g1", "part_2", "x"):
            self.assertFalse(fx3d.named_for_people(auto), auto)

    def test_model_targets_match_her_words(self):
        nodes = [("left ventricle", [-1, 0, 0], 0.5), ("aorta", [1, 0.6, 0], 0.4)]
        self.assertEqual([t[0] for t in fx3d.model_targets(nodes)], ["left ventricle", "aorta"])
        got = fx3d.model_targets(nodes, ["the left ventricle", "valve", {"name": "apex", "at": [0, -1, 0]}])
        self.assertEqual([t[0] for t in got], ["the left ventricle", "apex"], "an unknown name is dropped")
        self.assertEqual(got[0][1], [-1.0, 0.0, 0.0])


class Model(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.path = toy_model(Path(cls.tmp.name) / "toy-heart.glb")

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_part_names_from_nodes(self):
        names = {n for n, _, _ in assets3d.part_names(self.path, 2.0)}
        self.assertEqual(names, {"left ventricle", "aorta"})
        lv = next(c for n, c, _ in assets3d.part_names(self.path, 2.0) if n == "left ventricle")
        self.assertLess(lv[0], 0, "in groups()' centred coordinates the ventricle sits on the left")

    def _figure_mark(self, parts=None):
        self.c = canvas()
        part = {"model": "toy heart", "model_path": str(self.path), "size": 3}
        if parts is not None:
            part["parts"] = parts
        self.c.add({"type": "figure", "id": "h1", "title": "Toy heart", "x": 300, "y": 150, "w": 400, "h": 600,
                    "spin": False, "parts": [part]})
        m = next(k for k in self.c.marks if isinstance(k, F.FigureMark))
        m.start -= 30
        _paint(m)
        return m

    def tearDown(self):
        c = getattr(self, "c", None)
        if c is not None:
            c.follow.close()
            c.deleteLater()

    def test_clicking_a_named_node_tells_merope(self):
        m = self._figure_mark()
        picks = {t: xy for t, xy, _ in m.fig.pick_targets()}
        self.assertEqual(set(picks), {"left ventricle", "aorta"})
        x, y = picks["left ventricle"]
        pt = (m.rect.left() + x, m.rect.top() + y)
        self.assertEqual(self.c.hit(pt)[0], "figure")
        self.assertEqual(m.pick(pt), "left ventricle")
        with Events() as ev:
            self.c.mousePressEvent(_mouse(QEvent.MouseButtonPress, pt))
            self.c.mouseReleaseEvent(_mouse(QEvent.MouseButtonRelease, pt, Qt.NoButton))
        picks = [e for e in ev.got if e.get("event") == "figure_pick"]
        self.assertEqual(len(picks), 1)
        self.assertEqual((picks[0]["part"], picks[0]["figure"], picks[0]["id"]), ("left ventricle", "Toy heart", "h1"))

    def test_her_parts_list_names_the_targets(self):
        m = self._figure_mark(["aorta"])
        self.assertEqual([t for t, _, _ in m.fig.pick_targets()], ["aorta"])

    def test_targets_turn_with_the_model(self):
        m = self._figure_mark()
        a0 = dict((t, xy) for t, xy, _ in m.fig.pick_targets())["left ventricle"]
        m.orbit(200, 0)
        _paint(m)
        a1 = dict((t, xy) for t, xy, _ in m.fig.pick_targets())["left ventricle"]
        self.assertGreater(abs(a1[0] - a0[0]) + abs(a1[1] - a0[1]), 5)


class NamedParts(unittest.TestCase):
    def test_a_named_unlabelled_part_is_clickable_but_an_index_is_not(self):
        c = canvas()
        try:
            c.add({"type": "figure", "x": 300, "y": 150, "w": 400, "h": 500, "spin": False, "parts": [
                {"shape": "cyl", "size": [0.4, 2, 0.4], "name": "crank"},
                {"shape": "box", "pos": [2, 0, 0], "size": 0.6, "name": "p3"}]})
            m = next(k for k in c.marks if isinstance(k, F.FigureMark))
            m.start -= 30
            _paint(m)
            self.assertEqual([t for t, _, _ in m.fig.pick_targets()], ["crank"])
        finally:
            c.follow.close()
            c.deleteLater()


SPEC = {"title": "Cell", "spin": False, "parts": [
    {"shape": "sphere", "size": 1.0, "label": "Nucleus"},
    {"shape": "box", "pos": [2.2, 0, 0], "size": 0.5, "label": "Ribosome"}]}


class Hands(unittest.TestCase):
    def setUp(self):
        self.c = canvas()
        self.c.add({"type": "figure", "x": 300, "y": 200, "w": 400, "h": 500, **SPEC})
        self.m = next(m for m in self.c.marks if isinstance(m, F.FigureMark))
        self.m.start -= 30
        _paint(self.m)
        self.t = [100.0]
        self.c._clock = lambda: self.t[0]

    def tearDown(self):
        self.c.follow.close()
        self.c.deleteLater()

    def test_only_the_figure_takes_the_pointer(self):
        r = self.m.rect
        self.assertEqual(self.c.hit((r.center().x(), r.center().y()))[0], "figure")
        self.assertIsNone(self.c.hit((r.right() + 300, r.center().y())), "the rest of the overlay stays click-through")
        self.assertIsNone(self.c.hit((5, 5)))

    def _drag(self, steps, dt, dx):
        r = self.m.rect
        p = [r.center().x(), r.center().y() + 60]
        self.c.mousePressEvent(_mouse(QEvent.MouseButtonPress, tuple(p)))
        for _ in range(steps):
            self.t[0] += dt
            p[0] += dx
            self.c.mouseMoveEvent(_mouse(QEvent.MouseMove, tuple(p)))
        return p

    def test_a_flick_keeps_turning_then_slows_to_a_stop(self):
        p = self._drag(5, 0.016, 12)          # 750 DIP/s
        self.t[0] += 0.01
        self.c.mouseReleaseEvent(_mouse(QEvent.MouseButtonRelease, tuple(p), Qt.NoButton))
        self.assertTrue(self.m.coasting())
        self.assertGreater(self.m.fling_v[0], 500)
        self.assertTrue(self.m.animating(time.perf_counter() + 999), "the canvas keeps painting while it coasts")
        y0 = self.m.fig.user["yaw"]
        self.m.coast(1 / 60)
        y1 = self.m.fig.user["yaw"]
        self.assertGreater(y1, y0)
        for _ in range(600):
            self.m.coast(1 / 60)
        self.assertFalse(self.m.coasting(), "friction stops it")
        total = self.m.fig.user["yaw"] - y0
        self.assertLess(total, 750 / F.FLING_FRICTION * F.ORBIT_DEG_PER_DIP * 1.05, "it coasts a bounded distance")

    def test_a_slow_release_or_a_pause_does_not_fling(self):
        p = self._drag(5, 0.05, 1)            # 20 DIP/s
        self.c.mouseReleaseEvent(_mouse(QEvent.MouseButtonRelease, tuple(p), Qt.NoButton))
        self.assertFalse(self.m.coasting())
        p = self._drag(5, 0.016, 12)
        self.t[0] += 0.3                       # held still before letting go
        self.c.mouseReleaseEvent(_mouse(QEvent.MouseButtonRelease, tuple(p), Qt.NoButton))
        self.assertFalse(self.m.coasting())

    def test_a_touch_stops_the_coast_and_double_click_resets(self):
        self.m.fling(800, 0)
        r = self.m.rect
        pt = (r.center().x(), r.center().y())
        self.c.mousePressEvent(_mouse(QEvent.MouseButtonPress, pt))
        self.assertFalse(self.m.coasting())
        self.c.mouseReleaseEvent(_mouse(QEvent.MouseButtonRelease, pt, Qt.NoButton))
        self.m.orbit(80, 20)
        self.m.fling(800, 0)
        self.c.mouseDoubleClickEvent(_mouse(QEvent.MouseButtonDblClick, pt))
        self.assertEqual(self.m.fig.user, fx3d.USER_VIEW)
        self.assertFalse(self.m.coasting())

    def test_wheel_and_ctrl_wheel_zoom(self):
        r = self.m.rect
        pos = QPointF(r.center().x(), r.center().y())
        z0 = self.m.fig.user["zoom"]
        for mods in (Qt.NoModifier, Qt.ControlModifier):   # a touchpad pinch on Windows arrives as Ctrl+wheel
            e = QWheelEvent(pos, pos, QPoint(0, 0), QPoint(0, 120), Qt.NoButton, mods, Qt.NoScrollPhase, False)
            self.c.wheelEvent(e)
        self.assertAlmostEqual(self.m.fig.user["zoom"], z0 * F.ZOOM_STEP ** 2, places=6)

    def test_pinch_zooms(self):
        try:
            from PySide6.QtGui import QNativeGestureEvent, QPointingDevice
            r = self.m.rect
            pos = QPointF(r.center().x(), r.center().y())
            e = QNativeGestureEvent(Qt.ZoomNativeGesture, QPointingDevice.primaryPointingDevice(), 2, pos, pos, pos,
                                    0.25, QPointF(0, 0), 1)
        except (ImportError, TypeError) as err:
            self.skipTest(f"no native gesture events here: {err}")
        z0 = self.m.fig.user["zoom"]
        self.assertTrue(self.c.event(e))
        self.assertAlmostEqual(self.m.fig.user["zoom"], z0 * 1.25, places=6)


class Merope(unittest.TestCase):
    def test_the_click_reaches_her_as_the_user_clicked(self):
        from merope import main as M
        asked = []

        class App:
            paused = False
            last_activity = 0

            def ask(self, text, typed=False):
                asked.append(text)
        M.App._figure_pick(App(), {"event": "figure_pick", "part": "left ventricle", "figure": "Toy heart",
                                   "id": "h1"})
        self.assertEqual(len(asked), 1)
        self.assertIn("(the user clicked: left ventricle on the Toy heart figure)", asked[0])
        self.assertIn('"id":"h1","highlight":"left ventricle"', asked[0])

    def test_the_prompt_teaches_parts_and_clicks(self):
        from merope import protocol
        s = protocol.SYSTEM_NORM
        self.assertIn('"parts":["wheel","door"]', s)
        self.assertIn("(the user clicked: X", s)
        self.assertIn('"highlight":"X"', s)


if __name__ == "__main__":
    unittest.main()
