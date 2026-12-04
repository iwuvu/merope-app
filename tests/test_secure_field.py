"""Dictation's secure-field guard: password / one-time-code fields and password managers are never dictated into
and nothing is read from them; recording doesn't start there. Windows and macOS props. Fakes only."""
import ast
import time
import unittest
from pathlib import Path

from merope import dictation_field as DF
from tests.dictation_fakes import Patched, make, patch_winput


class SecureReasonTest(unittest.TestCase):
    def test_platform_facts(self):
        self.assertEqual(DF.secure_reason({"role": "Edit", "is_password": True}), "password box")      # UIA
        self.assertEqual(DF.secure_reason({"role": "AXTextField", "subrole": "AXSecureTextField"}), "password box")
        self.assertEqual(DF.secure_reason({"role": "AXSecureTextField"}), "password box")
        self.assertEqual(DF.secure_reason({"role": "Edit", "aria_props": "autocomplete=one-time-code"}),
                         "one-time code")
        self.assertEqual(DF.secure_reason({"role": "AXTextField", "autocomplete": "current-password"}),
                         "password box")

    def test_labels(self):
        for name in ("Password", "Enter your PIN", "Verification code", "One-time code", "2FA code",
                     "Authentication code", "CVV"):
            self.assertTrue(DF.secure_reason({"role": "Edit", "name": name}), name)
        self.assertTrue(DF.secure_reason({"role": "Edit", "automation_id": "otp_input"}))
        page = "Sign in to continue. Forgot password? Create an account and read the help pages " * 2
        self.assertEqual(DF.secure_reason({"role": "Document", "name": page}), "")   # a region's text, not a label
        for name in ("Message", "Search", "Pinterest board", "Subject", "Passport country? no: Comment"):
            self.assertEqual(DF.secure_reason({"role": "Edit", "name": name}), "", name)

    def test_password_manager_apps(self):
        self.assertEqual(DF.secure_reason({"app": "KeePassXC", "exe": "keepassxc.exe", "role": "Edit"}),
                         "password manager")
        self.assertEqual(DF.secure_reason({"app": "1Password", "bundle": "com.1password.1password",
                                           "role": "AXTextField"}), "password manager")
        self.assertEqual(DF.secure_reason({"app": "notepad", "exe": "notepad.exe", "role": "Edit"}), "")


PW = {"app": "chrome", "pid": 4242, "role": "Edit", "is_password": True, "secure": "password box"}


class GuardTest(unittest.TestCase):
    def test_recording_does_not_start_in_a_password_field(self):
        app, d = make({"learn": False})
        ps, pasted = patch_winput(PW)
        with Patched(ps):
            d.on_press()
            d.on_release()
            time.sleep(0.05)
        self.assertEqual(d.rec.started, 0)
        self.assertFalse(d.recording)
        self.assertIn(DF.SECURE_LINE, app.spoken)
        self.assertIn(DF.SECURE_LINE, app.fx.chips)
        self.assertEqual(pasted, [])

    def test_hands_free_double_tap_also_refused(self):
        app, d = make({"learn": False})
        ps, _ = patch_winput(PW)
        with Patched(ps):
            d.last_tap_at = time.time()
            d.on_press()
            d.on_release()
        self.assertFalse(d.hands_free)
        self.assertEqual(d.rec.started, 0)

    def test_ordinary_field_records(self):
        app, d = make({"learn": False, "live": False})
        ps, _ = patch_winput({"app": "notepad", "pid": 4242, "role": "Edit"})
        with Patched(ps):
            d.on_press()
        self.assertEqual(d.rec.started, 1)
        self.assertTrue(d.recording)
        d.recording = False

    def test_paste_refused_when_focus_lands_on_a_secure_field(self):
        app, d = make({"cleanup": True, "learn": False})
        ps, pasted = patch_winput(PW)
        with Patched(ps):
            d._finish(None, {"hwnd": 101, "pid": 4242, "title": "Example"}, 0)
        self.assertEqual(pasted, [])
        self.assertEqual(app.prompts, [])                 # nothing about it went to the model
        self.assertIn(DF.SECURE_LINE, app.spoken)

    def test_insert_rechecks_right_before_paste(self):
        app, d = make({"learn": False})
        ps, pasted = patch_winput(PW)
        with Patched(ps):
            d._insert("hello there", {"hwnd": 101, "pid": 4242})
        self.assertEqual(pasted, [])

    def test_watch_reads_nothing_from_a_secure_field(self):
        app, d = make()
        ps, _ = patch_winput(PW, text_after="hunter-two")
        with Patched(ps):
            self.assertIsNone(d._read_field_text(4242))


class ParityTest(unittest.TestCase):
    def test_both_platforms_have_focused_field(self):
        root = Path(__file__).resolve().parent.parent / "merope"
        sigs = {}
        for name in ("winput.py", "winput_mac.py"):
            tree = ast.parse((root / name).read_text(encoding="utf-8"))
            fn = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "focused_field"]
            self.assertEqual(len(fn), 1, name)
            sigs[name] = [a.arg for a in fn[0].args.args]
            src = ast.get_source_segment((root / name).read_text(encoding="utf-8"), fn[0])
            self.assertIn("secure_reason", src)
        self.assertEqual(sigs["winput.py"], sigs["winput_mac.py"])


if __name__ == "__main__":
    unittest.main()
