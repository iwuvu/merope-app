"""An idle overlay costs nothing: no full-speed timers, no paints, the canvas hidden; it wakes for work and rests
again afterwards. Also: Mac updates load at the next launch instead of a self-relaunch."""
import os
import sys
import time
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PySide6.QtWidgets import QApplication  # noqa: E402

from merope import fx, updater  # noqa: E402


def pump(app, s):
    end = time.perf_counter() + s
    while time.perf_counter() < end:
        app.processEvents()
        time.sleep(0.005)


class IdleOverlay(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.fx = fx.Fx(tray=False)

    def running(self):
        return {n: t.interval() for n, t in fx.FRAME_TIMERS if fx._alive(t) and t.isActive()}

    def settle(self):
        for _ in range(40):
            pump(self.app, 0.25)
            run = self.running()
            if "canvas" not in run and all(ms >= fx.IDLE_POLL_MS for ms in run.values()):
                return run
        return self.running()

    def test_idle_then_wake_then_idle(self):
        run = self.settle()
        self.assertNotIn("canvas", run)
        self.assertNotIn("star_home", run)
        self.assertTrue(all(ms >= fx.IDLE_POLL_MS for ms in run.values()), run)
        self.assertFalse(self.fx.canvas.isVisible())
        fx.FRAME_STATS["paints"] = 0
        pump(self.app, 1.0)
        self.assertEqual(fx.FRAME_STATS["paints"], 0)          # at rest nothing repaints

        self.fx.handle({"op": "draw", "mark": {"type": "ring", "x": 500, "y": 500, "r": 40}})
        self.fx.handle({"op": "say", "text": "hello there", "dur": 0.5})
        pump(self.app, 0.3)
        self.assertTrue(self.fx.canvas.isVisible())
        self.assertEqual(self.running().get("canvas"), fx.FRAME_MS)

        self.fx.handle({"op": "clear"})
        self.fx.handle({"op": "state", "state": "idle"})
        pump(self.app, 6.0)
        run = self.settle()
        self.assertNotIn("canvas", run)
        self.assertFalse(self.fx.canvas.isVisible())

    def test_idle_report_line(self):
        line = fx.idle_report()
        self.assertIn("frame timer(s) running", line)
        self.assertIn("paints", line)


class UpdateRestart(unittest.TestCase):
    def test_mac_defers_windows_restarts(self):
        self.assertEqual(updater.restart_mode({}, "darwin"), "next_launch")
        self.assertEqual(updater.restart_mode({}, "win32"), "idle")
        self.assertEqual(updater.restart_mode({"restart": "idle"}, "darwin"), "idle")


if __name__ == "__main__":
    unittest.main()
