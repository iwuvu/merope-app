"""macOS: Merope never asks Accessibility about herself (a system-wide AX query answered by her own windows runs
Qt accessibility on the calling background thread and crashes), and the click gate (fx._gate_through) lets the
overlay take clicks only over its mask. Runs on any OS with a fake AX.

    .venv\\Scripts\\python -m unittest tests.test_mac_ax_self -v
"""
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from merope.plat import mac  # noqa: E402


class FakeAX:
    """Records every AX call; any call at all fails the self tests."""
    kAXValueCGPointType = 1

    def __init__(self):
        self.calls = []

    def __getattr__(self, name):
        def fn(*a, **k):
            self.calls.append(name)
            return (0, None) if name.startswith("AXUIElementCopy") else object()
        return fn


class SelfGuard(unittest.TestCase):
    def setUp(self):
        self.ax = FakeAX()
        self.p = mac.MacPlatform()
        patches = [mock.patch.object(mac, "AX", self.ax), mock.patch.object(mac, "HAVE_PYOBJC", True),
                   mock.patch.object(mac, "_front_is_self", lambda: True),
                   mock.patch.object(mac, "_point_is_self", lambda px, py: True),
                   mock.patch.object(mac, "screens", lambda: [(0, 0, 1440, 900, 2.0)]),
                   mock.patch.object(mac.MacPlatform, "foreground",
                                     lambda self: mac.Window(handle=1, pid=os.getpid()))]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def test_focused_queries_skip_ax_while_frontmost(self):
        self.assertIsNone(self.p.ax_focused())
        self.assertIsNone(self.p._focused_value())
        self.assertEqual(self.p.ax_selected_text(), "")
        self.assertEqual(self.ax.calls, [])

    def test_point_queries_skip_ax_over_own_window(self):
        self.assertIsNone(self.p.ax_element_at(100, 100))
        self.assertIsNone(self.p.ax_text_lines((0, 0, 200, 40)))
        self.assertEqual(self.ax.calls, [])

    def test_never_opens_own_app_element(self):
        self.assertIsNone(mac._ax_app(os.getpid()))
        self.assertIsNone(self.p._ax_focused_window(os.getpid()))
        self.assertEqual(self.p.ax_tree(), [])          # foreground is us: nothing to walk
        self.assertEqual(self.p.ax_window_text(os.getpid()), "")
        self.assertEqual(self.ax.calls, [])

    def test_other_apps_still_queried(self):
        with mock.patch.object(mac, "_front_is_self", lambda: False):
            mac._sys_wide()
        mac._ax_app(os.getpid() + 1)
        self.assertEqual(self.ax.calls, ["AXUIElementCreateSystemWide", "AXUIElementCreateApplication"])


class UnsureMeansSelf(unittest.TestCase):
    def test_errors_count_as_self(self):
        with mock.patch.object(mac, "AppKit", None), mock.patch.object(mac, "Quartz", None):
            self.assertTrue(mac._front_is_self())
            self.assertTrue(mac._point_is_self(10, 10))

    def test_point_uses_topmost_normal_window(self):
        me, other = os.getpid(), os.getpid() + 1

        class Q:
            kCGWindowListOptionOnScreenOnly = 1
            kCGWindowListExcludeDesktopElements = 2
            kCGNullWindowID = 0

            @staticmethod
            def CGWindowListCopyWindowInfo(opts, wid):
                return [
                    {"kCGWindowLayer": 1000, "kCGWindowOwnerPID": me,       # overlay: skipped
                     "kCGWindowBounds": {"X": 0, "Y": 0, "Width": 2000, "Height": 2000}},
                    {"kCGWindowLayer": 0, "kCGWindowAlpha": 0, "kCGWindowOwnerPID": me,   # invisible: skipped
                     "kCGWindowBounds": {"X": 0, "Y": 0, "Width": 2000, "Height": 2000}},
                    {"kCGWindowLayer": 0, "kCGWindowOwnerPID": me,
                     "kCGWindowBounds": {"X": 0, "Y": 0, "Width": 100, "Height": 100}},
                    {"kCGWindowLayer": 0, "kCGWindowOwnerPID": other,
                     "kCGWindowBounds": {"X": 0, "Y": 0, "Width": 2000, "Height": 2000}},
                ]
        with mock.patch.object(mac, "Quartz", Q):
            self.assertTrue(mac._point_is_self(50, 50))
            self.assertFalse(mac._point_is_self(500, 500))


class ClickGate(unittest.TestCase):
    def test_decision(self):
        from merope.fx import _gate_through
        self.assertTrue(_gate_through(False, True, True, True))      # hidden
        self.assertTrue(_gate_through(True, False, False, False))    # pointer elsewhere
        self.assertFalse(_gate_through(True, True, False, False))    # no mask: whole window
        self.assertFalse(_gate_through(True, True, True, True))      # over the mask
        self.assertTrue(_gate_through(True, True, True, False))      # inside the frame, outside the mask


if __name__ == "__main__":
    unittest.main()
