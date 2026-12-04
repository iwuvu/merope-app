"""The buddy turns into an arrow pointer while Merope acts and stays the star otherwise (merope/fx_cursor.py).

    .venv\\Scripts\\python -m unittest tests.test_buddy_cursor -v
"""
import os
import sys
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPointF  # noqa: E402
from PySide6.QtGui import QColor, QImage, QPainter  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from merope import fx as F  # noqa: E402
from merope import fx_cursor as C  # noqa: E402

DT = 1 / 120


def run(form, t0, secs, raw=False, state="idle", enabled=True, reduced=False):
    t = t0
    while t < t0 + secs - 1e-9:
        t += DT
        form.step(t, DT, raw, state, enabled, reduced)
    return t


class Rules(unittest.TestCase):
    def test_idle_listening_thinking_stay_star(self):
        for st in ("idle", "listening", "thinking", "speaking", "transcribing"):
            f = C.CursorForm()
            run(f, 0.0, 1.0, raw=False, state=st)
            self.assertEqual(f.f, 0.0, st)

    def test_acting_turns_cursor_and_listening_wins(self):
        f = C.CursorForm()
        run(f, 0.0, 0.5, raw=True)
        self.assertEqual(f.f, 1.0)
        f2 = C.CursorForm()
        run(f2, 0.0, 0.5, raw=True, state="listening")   # the user talks: always the star
        self.assertEqual(f2.f, 0.0)

    def test_session_click_and_type_count_as_acting(self):
        f = C.CursorForm()
        f.session(True, 0.0)
        t = run(f, 0.0, 2.0, state="thinking")             # a drive's look step is still the drive
        self.assertEqual(f.f, 1.0)
        f.session(False, t)
        t = run(f, t, 0.55)
        self.assertEqual(f.f, 1.0)                          # 0.6 s tail
        run(f, t, 0.4)
        self.assertEqual(f.f, 0.0)
        g = C.CursorForm()
        g.typing(0.0, 1.0)
        run(g, 0.0, 0.5)
        self.assertEqual(g.f, 1.0)
        self.assertTrue(g.typing_on(0.5))
        self.assertFalse(g.typing_on(1.1))

    def test_morph_timing_and_tail(self):
        f = C.CursorForm()
        t = run(f, 0.0, C.CUR["morph"] / 2, raw=True)
        self.assertTrue(0.35 < f.f < 0.65, f.f)            # a cross-fade, never a pop
        t = run(f, t, C.CUR["morph"] / 2 + 0.02, raw=True)
        self.assertEqual(f.f, 1.0)
        self.assertTrue(0.18 <= C.CUR["morph"] <= 0.25)
        t = run(f, t, C.CUR["tail"] - 0.05)                 # action ended: still the cursor for 0.6 s
        self.assertEqual(f.f, 1.0)
        run(f, t, 0.05 + C.CUR["morph"] + 0.02)
        self.assertEqual(f.f, 0.0)

    def test_reduced_motion_switches_instantly(self):
        f = C.CursorForm()
        f.step(1.0, DT, True, reduced=True)
        self.assertEqual(f.f, 1.0)
        f.click(1.0)
        self.assertEqual(f.press(1.05, reduced=True), 1.0)
        self.assertIsNone(f.ripple(1.05, reduced=True))
        self.assertEqual(f.steer(2000, 0.5, reduced=True), 0.0)

    def test_config_flag_off_keeps_star(self):
        f = C.CursorForm()
        f.session(True, 0.0)
        run(f, 0.0, 1.0, raw=True, enabled=False)
        self.assertEqual(f.f, 0.0)

    def test_click_press_and_ripple(self):
        f = C.CursorForm()
        f.click(10.0)
        self.assertAlmostEqual(f.press(10.06), 0.9)
        self.assertLess(f.press(10.02), 1.0)
        self.assertEqual(f.press(10.3), 1.0)
        self.assertIsNotNone(f.ripple(10.1))
        self.assertIsNone(f.ripple(11.0))

    def test_tilt_follows_velocity(self):
        f = C.CursorForm()
        for _ in range(60):
            f.steer(800, DT)
        self.assertGreater(f.tilt, 5)
        self.assertLessEqual(f.tilt, C.CUR["tilt_max"])


class Hotspot(unittest.TestCase):
    def test_tip_is_the_path_origin(self):
        el = C.ARROW.elementAt(0)
        br = C.ARROW.boundingRect()
        self.assertLess(abs(br.left()), 0.5)
        self.assertLess(abs(br.top()), 0.5)
        self.assertTrue(C.ARROW.contains(QPointF(0.6, 1.5)))
        self.assertIsNotNone(el)

    def test_tip_rides_the_pen_point(self):
        # ride() parks the star centre at pen + pen_off; the arrow tip is drawn at centre + hotspot
        self.assertEqual(tuple(-v for v in C.CUR["hotspot"]), F.K["pen_off"])
        self.assertEqual(F.K["pen_off"], F.K["land_off"])   # pointing lands the tip on the target too

    def test_draws_pixels_at_tip(self):
        img = QImage(80, 80, QImage.Format_ARGB32_Premultiplied)
        img.fill(0)
        p = QPainter(img)
        p.setRenderHint(QPainter.Antialiasing)
        p.translate(20, 20)
        C.draw_cursor(p, QColor("#9DB8FF"), ripple=0.3, typing=1.0)
        p.end()
        self.assertGreater(img.pixelColor(22, 30).alpha(), 200)   # inside the arrow body near the tip
        self.assertEqual(img.pixelColor(19, 10).alpha() < 255, True)


class Fx(unittest.TestCase):
    def test_buddy_follows_ops(self):
        fx = F.Fx(tray=False)
        b = fx.buddy
        b.timer.stop()
        fx.handle({"op": "act", "on": True})
        self.assertTrue(b.form.in_session(time.perf_counter()))
        fx.handle({"op": "act", "kind": "click"})
        self.assertIsNotNone(b.form.ripple(time.perf_counter()))
        fx.handle({"op": "act", "on": False})
        self.assertFalse(b.form.in_session(time.perf_counter()))
        fx.handle({"op": "config", "cursor_when_acting": False, "reduce_motion": True})
        self.assertFalse(fx.cursor_when_acting)
        self.assertTrue(fx.reduce_motion)
        # a riding pen counts as acting; follow + idle doesn't
        b.mode = "ride"
        self.assertTrue(b._acting(time.perf_counter()))
        b.mode = "follow"
        fx.canvas.marks = []
        self.assertFalse(b._acting(time.perf_counter()))
        b.form.f = 0.5   # paints the morph midpoint without errors
        b.repaint()
        for w in (fx.buddy, fx.notch, fx.caption):
            w.close()


if __name__ == "__main__":
    unittest.main()
