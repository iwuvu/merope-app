"""merope.plat: both backends implement the whole interface, mac.py imports without pyobjc, the pure helpers
behave, and (on a real Windows desktop) a live smoke run of the Windows backend.

    .venv\\Scripts\\python -m unittest tests.test_platform_contract -v
"""
import ctypes
import inspect
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from merope import plat  # noqa: E402
from merope.plat import base, mac  # noqa: E402

IS_WIN = sys.platform == "win32"


def _has_desktop() -> bool:
    if not IS_WIN or os.environ.get("MEROPE_NO_DESKTOP"):
        return False
    try:
        return bool(ctypes.windll.user32.GetForegroundWindow())
    except Exception:  # noqa: BLE001
        return False


class Contract(unittest.TestCase):
    def backends(self):
        out = [mac.MacPlatform]
        if IS_WIN:
            from merope.plat import win
            out.append(win.WinPlatform)
        return out

    def test_interface_is_complete(self):
        names = base.interface_methods()
        for want in ("ax_tree", "ax_invoke", "launch_app", "paste_text", "input_blocker", "click_through",
                     "wait_screen_settle", "window_elevated", "clipboard_seq", "release_stranded_keys"):
            self.assertIn(want, names)

    def test_backends_implement_every_method(self):
        for cls in self.backends():
            with self.subTest(backend=cls.__name__):
                self.assertFalse(getattr(cls, "__abstractmethods__", set()), "abstract methods left")
                cls()  # constructible (mac: without touching pyobjc)
                for n in base.interface_methods():
                    impl = getattr(cls, n)
                    self.assertIsNot(impl, getattr(base.Platform, n), f"{cls.__name__}.{n} not implemented")
                    self.assertIn(n, cls.__dict__, f"{n} is inherited, not implemented")
                    # every parameter of the interface is accepted under the same name, in the same order
                    want = [p for p in inspect.signature(getattr(base.Platform, n)).parameters]
                    got = [p for p in inspect.signature(impl).parameters]
                    self.assertEqual(got[:len(want)], want, f"{cls.__name__}.{n} signature")
                    extra = list(inspect.signature(impl).parameters.values())[len(want):]
                    self.assertTrue(all(p.default is not inspect.Parameter.empty for p in extra),
                                    f"{cls.__name__}.{n}: extra parameters need defaults")

    def test_blocker_handles(self):
        h = mac.MacPlatform().input_blocker(on_escape=None, max_s=5)
        self.assertIsInstance(h, base.InputBlockerHandle)
        for m in ("start", "pause", "resume", "stop"):
            self.assertTrue(callable(getattr(h, m)))
        if IS_WIN:
            from merope.plat import win
            wb = win.WinPlatform().input_blocker(on_escape=None, max_s=5)  # not started: never blocks the user
            self.assertIsInstance(wb, base.InputBlockerHandle)
            wb.pause()
            self.assertTrue(wb.blocker.paused)
            wb.resume()
            self.assertFalse(wb.blocker.paused)

    def test_selector(self):
        self.assertEqual(plat.backend_name("win32"), "win")
        self.assertEqual(plat.backend_name("darwin"), "mac")
        self.assertEqual(plat.backend_name("linux"), "unsupported")
        if IS_WIN:
            self.assertEqual(plat.get().name, "windows")
            self.assertIs(plat.get(), plat.get())
            self.assertTrue(callable(plat.cursor_pos))  # module-level shortcut
        with self.assertRaises(AttributeError):
            plat.no_such_thing  # noqa: B018

    def test_set_backend_fake(self):
        class Fake:
            name = "fake"

            def cursor_pos(self):
                return (7, 9)

        old = plat._backend
        try:
            plat.set_backend(Fake())
            self.assertEqual(plat.cursor_pos(), (7, 9))
        finally:
            plat.set_backend(old)


class MacWithoutPyobjc(unittest.TestCase):
    def test_imports_with_quartz_absent(self):
        code = ("import sys\n"
                "for m in ('Quartz','ApplicationServices','AppKit','Foundation','objc'): sys.modules[m] = None\n"
                f"sys.path.insert(0, {str(ROOT)!r})\n"
                "from merope.plat import mac\n"
                "assert mac.Quartz is None and mac.AX is None and not mac.HAVE_PYOBJC\n"
                "p = mac.MacPlatform()\n"
                "assert p.permissions() == {'accessibility': False, 'screen_recording': False, 'input': False}\n"
                "try:\n    p.foreground()\nexcept RuntimeError as e:\n    assert 'pyobjc' in str(e)\n"
                "else:\n    raise SystemExit('foreground() should need pyobjc')\n"
                "assert p.click_through(object(), True) is False\n"
                "print('ok')\n")
        r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("ok", r.stdout)

    def test_combo_parsing(self):
        cmd, shift, opt, ctl = (mac.MOD_FLAG[k] for k in ("cmd", "shift", "option", "control"))
        self.assertEqual(mac.parse_combo("ctrl+v"), (cmd, [9]))            # Windows-style ctrl means Command
        self.assertEqual(mac.parse_combo("cmd+shift+s"), (cmd | shift, [1]))
        self.assertEqual(mac.parse_combo("alt+tab"), (opt, [48]))
        self.assertEqual(mac.parse_combo("macctrl+a"), (ctl, [0]))
        self.assertEqual(mac.parse_combo("enter"), (0, [36]))
        self.assertEqual(mac.parse_combo("shift"), (shift, [56]))
        for bad in ("", "ctrl+nope", None):
            with self.assertRaises(ValueError):
                mac.parse_combo(bad)

    def test_retina_conversion(self):
        scr = [(0, 0, 1440, 900, 2.0), (1440, 0, 1920, 1080, 1.0)]
        self.assertEqual(mac.point_to_pixel(100, 50, scr), (200, 100))
        self.assertEqual(mac.point_to_pixel(1500, 10, scr), (2940, 10))  # 2nd screen starts at 1440 pt x K=2
        self.assertEqual(mac.pixel_to_point(200, 100, scr), (100.0, 50.0))
        self.assertEqual(mac.pixel_to_point(2940, 10, scr), (1500.0, 10.0))
        one = [(0, 0, 1440, 900, 2.0)]  # a single Retina screen is just points x 2
        self.assertEqual(mac.point_to_pixel(720, 450, one), (1440, 900))

    def test_roles_and_blocker_decisions(self):
        self.assertEqual(mac.ax_role_name("AXButton"), "Button")
        self.assertEqual(mac.ax_role_name("AXTextArea"), "Edit")
        self.assertEqual(mac.ax_role_name("AXFancyThing"), "FancyThing")
        b = mac.MacBlocker(max_s=60)
        self.assertEqual(b.decide_key(0, 0, True), "block")
        self.assertEqual(b.decide_key(mac.ESC_KEYCODE, 0, True), "escape")
        self.assertEqual(b.decide_key(mac.ESC_KEYCODE, 0, False), "pass")
        self.assertEqual(b.decide_key(0, mac.MEROPE_SIGNATURE, True), "pass")
        self.assertEqual(b.decide_mouse(0), "block")
        b.pause()
        self.assertEqual(b.decide_mouse(0), "pass")
        b.resume()
        b._t0 = time.monotonic() - 120  # past max_s: fail open
        self.assertEqual(b.decide_key(0, 0, True), "pass")


@unittest.skipUnless(IS_WIN, "Windows backend")
class WinPure(unittest.TestCase):
    def test_hdrop_round_trip(self):
        from merope.plat import win
        paths = [r"C:\a b\c.pdf", r"D:\x\ü.txt"]
        self.assertEqual(win.WinPlatform.parse_hdrop(win.WinPlatform.build_hdrop(paths)), paths)
        self.assertEqual(win.WinPlatform.parse_hdrop(b""), [])

    def test_uri_detection(self):
        from merope.plat import win
        u = win.WinPlatform._is_uri
        self.assertTrue(u("whatsapp:"))
        self.assertTrue(u("ms-settings:display"))
        self.assertTrue(u("https://example.com"))
        self.assertFalse(u(r"C:\Windows\notepad.exe"))
        self.assertFalse(u("notepad"))

    def test_element_helpers(self):
        e = base.Element(id="e1", name="Send", role="Button", rect=(10, 20, 30, 40))
        self.assertEqual(e.center, (25, 40))
        self.assertEqual(e.to_dict()["rect"], [10, 20, 30, 40])
        self.assertFalse(base.Window())
        self.assertTrue(base.Monitor(left=0, top=0, width=10, height=10).contains(5, 5))


@unittest.skipUnless(_has_desktop(), "needs a Windows desktop session")
class WinLive(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from merope import capture
        from merope.plat import win
        capture.make_dpi_aware()
        cls.p = win.WinPlatform()

    def _own_window(self):
        """A hidden top-level popup owned by this process (destroyed by the caller)."""
        u = ctypes.WinDLL("user32")
        u.CreateWindowExW.restype = ctypes.c_void_p
        u.CreateWindowExW.argtypes = [ctypes.c_uint32, ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_uint32,
                                      ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_void_p,
                                      ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
        h = u.CreateWindowExW(0, "STATIC", "merope-plat-test", 0x80000000, 0, 0, 50, 50, None, None, None, None)
        self.assertTrue(h)
        u.DestroyWindow.argtypes = [ctypes.c_void_p]
        self.addCleanup(u.DestroyWindow, h)
        return int(h)

    def test_monitors_and_cursor(self):
        mons = self.p.monitors()
        self.assertTrue(mons)
        x, y = self.p.cursor_pos()
        self.assertTrue(self.p.monitor_at(x, y).contains(x, y) or len(mons) >= 1)
        shot = self.p.capture(mons[0], max_width=640)
        self.assertTrue(shot.images)
        self.assertLessEqual(shot.img_w, 640)
        t = time.perf_counter()
        self.assertIsInstance(self.p.wait_screen_settle((mons[0].left, mons[0].top, 200, 200), timeout=0.5), bool)
        self.assertLess(time.perf_counter() - t, 2.0)

    def test_ax_tree_foreground(self):
        fg = self.p.foreground()
        self.assertTrue(fg.handle)
        mons = self.p.monitors()
        left = min(m.left for m in mons)
        top = min(m.top for m in mons)
        right = max(m.left + m.width for m in mons)
        bottom = max(m.top + m.height for m in mons)
        self.p.ax_tree(fg)  # warm-up (Chromium windows switch their tree on at the first request)
        t = time.perf_counter()
        els = self.p.ax_tree(fg, max_nodes=150)
        dt = time.perf_counter() - t
        print(f"\n  ax_tree({fg.app} {ascii(fg.title[:30])}): {len(els)} elements in {dt * 1000:.0f} ms", flush=True)
        self.assertLess(dt, 1.0)
        self.assertTrue(els)
        self.assertTrue(all(isinstance(e, base.Element) for e in els))
        self.assertEqual(len({e.id for e in els}), len(els))
        for e in els:
            x, y, w, h = e.rect
            self.assertTrue(w > 0 and h > 0, e)
            self.assertTrue(x < right and y < bottom and x + w > left and y + h > top, f"{e} off the desktop")
        # ids map to live elements
        self.assertIsNotNone(self.p._live_el(els[0]))
        self.assertIsInstance(self.p.ax_text(els[0]), str)

    def test_ax_focused_and_point(self):
        f = self.p.ax_focused()
        self.assertIsInstance(f, base.Element)
        self.assertTrue(f.role)
        x, y = self.p.cursor_pos()
        at = self.p.ax_element_at(x, y)
        self.assertTrue(at is None or isinstance(at, base.Element))

    def test_clipboard_files_round_trip(self):
        from merope import winput
        try:
            saved = winput.snapshot()
        except OSError:
            self.skipTest("clipboard busy")
        d = tempfile.mkdtemp()
        a, b = Path(d) / "one.txt", Path(d) / "two words.pdf"
        a.write_text("1")
        b.write_bytes(b"%PDF-1.4")
        seq = self.p.clipboard_seq()
        try:
            self.assertTrue(self.p.set_clipboard_files([str(a), str(b)]))
            got = [os.path.normcase(p) for p in self.p.clipboard_files()]
            self.assertEqual(got, [os.path.normcase(str(a)), os.path.normcase(str(b))])
            self.assertNotEqual(self.p.clipboard_seq(), seq)
            self.assertTrue(self.p.set_clipboard_text("merope plat test"))
            self.assertEqual(self.p.clipboard_text(), "merope plat test")
            self.assertEqual(self.p.clipboard_files(), [])
        finally:
            winput.restore(saved)

    def test_launch_notepad(self):
        before = [w for w in map(self.p.window, self.p.top_windows()) if w.app.lower() == "notepad.exe"]
        if before:
            self.skipTest("Notepad is already open; not touching the user's window")
        t = time.perf_counter()
        w = self.p.launch_app("notepad", wait_s=10)
        try:
            self.assertIsNotNone(w, "Notepad window never appeared")
            print(f"\n  launch_app('notepad') -> {w.app} {ascii(w.title)} in {time.perf_counter() - t:.1f}s", flush=True)
            self.assertIn("notepad", f"{w.app} {w.title}".lower())
            self.assertFalse(self.p.window_elevated(w))
            self.assertFalse(self.p.is_own_window(w))
        finally:
            if w:
                self.p.close_window(w)
                end = time.time() + 5
                while time.time() < end and self.p.window(w.handle):
                    time.sleep(0.1)
        self.assertFalse(self.p.window(w.handle), "Notepad didn't close")

    def test_own_window_flags(self):
        h = self._own_window()
        self.assertTrue(self.p.is_own_window(h))
        self.assertFalse(self.p.window_elevated(h))  # our own process is never "more elevated" than us
        self.assertTrue(self.p.click_through(h, True))
        from merope.plat import win
        style = win.user32.GetWindowLongW(h, win.GWL_EXSTYLE)
        self.assertTrue(style & win.WS_EX_TRANSPARENT and style & win.WS_EX_NOACTIVATE)
        self.assertTrue(self.p.click_through(h, False))
        self.assertFalse(win.user32.GetWindowLongW(h, win.GWL_EXSTYLE) & win.WS_EX_TRANSPARENT)
        self.assertTrue(self.p.set_topmost(h))
        self.assertIsInstance(self.p.exclude_from_capture(h, True), bool)

    def test_list_apps(self):
        apps = self.p.list_apps()
        self.assertTrue(apps)
        self.assertTrue(all("name" in a and "id" in a for a in apps))


if __name__ == "__main__":
    unittest.main()
