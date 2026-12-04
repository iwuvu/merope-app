"""drive.py checks every action with a new screenshot and retries (merope/driveverify.py). No real input is sent."""
import base64
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from merope import capture, drive, driveverify as V, winput  # noqa: E402

PX = base64.b64encode(b"\xff\xd8fake").decode()


def shot():
    return capture.Shot(images=[(PX, "s")], left=0, top=0, width=1000, height=1000, img_w=1000, img_h=1000)


class App:
    cfg = {"drive": {"preview_s": 0}}
    provider = None

    def __init__(self, verdicts=()):
        self.verdicts = list(verdicts)
        self.calls = 0

    def complete(self, *a, **k):
        self.calls += 1
        return self.verdicts.pop(0) if self.verdicts else '{"ok":true,"why":"looks right"}'


def make(app, goal="focus the WhatsApp search bar"):
    d = drive.Driver(app, goal, 5, lambda: False)
    d.vlog = V.StepLog("t-" + str(id(d)), Path(tempfile.mkdtemp()))
    d.width, d.quality = 1000, 80
    d.last_xy = (500, 100)
    return d


EDIT = {"ok": True, "control_type": 50004, "name": "Search", "rect": (400, 80, 700, 120)}
PANE = {"ok": True, "control_type": 50033, "name": "chat list", "rect": (0, 0, 300, 900)}


class Verify(unittest.TestCase):
    def setUp(self):
        self.p = [mock.patch.object(capture, "grab", lambda *a, **k: shot()),
                  mock.patch.object(drive.time, "sleep", lambda s: None)]
        for p in self.p:
            p.start()

    def tearDown(self):
        for p in self.p:
            p.stop()

    def click(self):
        return drive.parse_action('{"action":"click","x":500,"y":100,"summary":"click the search bar",'
                                  '"expect":"search box has a caret","alt_keys":["ctrl+f","ctrl+alt+/"]}')

    def test_failed_click_is_caught_and_retried_three_times(self):
        d = make(App())
        d.focus_info = lambda: PANE
        sent = []
        with mock.patch.object(drive.winput if hasattr(drive, "winput") else winput, "send", lambda i: 2 if len(i) == 2 else len(i)), \
                mock.patch.object(winput, "move_to", lambda *a, **k: None), \
                mock.patch.object(winput, "wait_modifiers_released", lambda *a, **k: True), \
                mock.patch.object(winput, "press_combo", lambda k: sent.append(k) or 1):
            ok, why = d._check(self.click(), shot(), 1)
        self.assertFalse(ok)
        self.assertIn("no text field", why)
        self.assertEqual(sent, ["ctrl+f", "ctrl+alt+/"])          # retry 2 and 3 are the keyboard ways
        self.assertEqual(len(d.log), 3)

    def test_click_that_works_passes_without_a_model_call(self):
        app = App()
        d = make(app)
        d.focus_info = lambda: EDIT
        ok, why = d._check(self.click(), shot(), 1)
        self.assertTrue(ok)
        self.assertEqual(app.calls, 0)
        self.assertTrue(any(p.name.endswith("after.jpg") for p in d.vlog.dir.iterdir()))
        self.assertTrue(any(p.name.endswith("before.jpg") for p in d.vlog.dir.iterdir()))

    def test_retry_succeeds_after_the_keyboard_way(self):
        d = make(App())
        seq = iter([PANE, EDIT])
        d.focus_info = lambda: next(seq)
        with mock.patch.object(winput, "send", lambda i: len(i)), mock.patch.object(winput, "move_to", lambda *a, **k: None):
            ok, _ = d._check(self.click(), shot(), 1)
        self.assertTrue(ok)

    def test_copy_checks_clipboard_and_ends_with_direct_method(self):
        a = drive.parse_action('{"action":"key","keys":"ctrl+c","path":"C:\\\\x\\\\a.pdf","expect":"file copied"}')
        d = make(App())
        state = {"has": False}
        d.clip_has = lambda p: state["has"]
        calls = []

        def direct(path):
            calls.append(path)
            state["has"] = True
            return True
        with mock.patch.object(V, "set_clipboard_files", direct), mock.patch.object(winput, "send", lambda i: len(i)), \
                mock.patch.object(winput, "move_to", lambda *a, **k: None), \
                mock.patch.object(winput, "wait_modifiers_released", lambda *a, **k: True), \
                mock.patch.object(winput, "press_combo", lambda k: 1):
            ok, why = d._check(a, shot(), 2)
        self.assertTrue(ok)
        self.assertEqual(calls, ["C:\\x\\a.pdf"])                  # only the 3rd retry goes direct

    def test_paste_preview_uses_model_verdict(self):
        a = drive.parse_action('{"action":"key","keys":"ctrl+v","expect":"attachment preview"}')
        app = App(['{"ok":false,"why":"no preview"}', '{"ok":true,"why":"preview shown"}'])
        d = make(app)
        with mock.patch.object(winput, "send", lambda i: len(i)), mock.patch.object(winput, "move_to", lambda *a, **k: None), \
                mock.patch.object(winput, "wait_modifiers_released", lambda *a, **k: True), \
                mock.patch.object(winput, "press_combo", lambda k: 1):
            ok, why = d._check(a, shot(), 3)
        self.assertTrue(ok)
        self.assertEqual(app.calls, 2)

    def test_parse_keeps_interface_and_new_fields(self):
        a = drive.parse_action('{"action":"copy_file","path":"C:\\\\a.txt"}')
        self.assertEqual(a["path"], "C:\\a.txt")
        self.assertEqual(drive.parse_action('{"action":"click","x":1,"y":2}')["alt_keys"], [])


class Live(unittest.TestCase):
    def test_clipboard_roundtrip(self):
        f = Path(tempfile.mkdtemp()) / "merope-test.txt"
        f.write_text("x")
        self.assertTrue(V.set_clipboard_files(str(f)))
        self.assertTrue(V.clipboard_has(str(f)))
        self.assertFalse(V.clipboard_has(str(f) + ".nope"))


if __name__ == "__main__":
    unittest.main()
