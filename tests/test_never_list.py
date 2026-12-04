"""The never-list for screen control (merope/never_list.py) and the "Your turn" hand-over in the drive: terminals,
script editors, password managers, OS settings and Merope's own windows are never driven; the user is asked to do
that step and the drive carries on. Also the sign-in / captcha / 2FA walls (merope/walls.py). Fakes only."""
import sys
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from merope import drive, never_list as NL, walls as W  # noqa: E402
from merope.plat.base import Element  # noqa: E402
from tests.test_drive_ax import App, FakePlat, Patched, make  # noqa: E402


class FakeAsker:
    """askuser.Asks stand-in: scripted answers; answer() ends a waiting ask."""

    def __init__(self, answers=(), on_ask=None):
        self.answers = list(answers)
        self.questions = []
        self.on_ask = on_ask
        self.done = threading.Event()
        self.box = {}

    def ask(self, q, options=(), cancelled=None, speak=True):
        self.questions.append((q, list(options)))
        if self.on_ask is not None:
            self.on_ask()
        if self.answers:
            return self.answers.pop(0)
        self.done.wait(5)
        self.done.clear()
        return self.box.pop("r", None)

    def answer(self, text):
        self.box["r"] = text
        self.done.set()
        return True


class Check(unittest.TestCase):
    def test_windows_processes_classes_and_frames(self):
        self.assertEqual(NL.check({"app": "cmd.exe", "pid": 5}, set()).category, "terminal")
        self.assertEqual(NL.check({"app": "WindowsTerminal.exe", "pid": 5}, set()).app, "Windows Terminal")
        self.assertEqual(NL.check({"app": "x.exe", "cls": "ConsoleWindowClass"}, set()).category, "terminal")
        self.assertEqual(NL.check({"app": "powershell_ise.exe"}, set()).category, "script")
        self.assertEqual(NL.check({"app": "KeePassXC.exe"}, set()).category, "passwords")
        self.assertEqual(NL.check({"app": "1Password.exe"}, set()).category, "passwords")
        self.assertEqual(NL.check({"app": "regedit.exe"}, set()).category, "settings")
        b = NL.check({"app": "ApplicationFrameHost.exe", "host": "SystemSettings.exe", "title": "Settings"}, set())
        self.assertEqual((b.category, b.app), ("settings", "Settings"))
        self.assertEqual(NL.check({"app": "explorer.exe", "cls": "CabinetWClass", "title": "Control Panel"},
                                  set()).category, "settings")

    def test_mac_bundle_ids(self):
        self.assertEqual(NL.check({"app": "Terminal", "bundle": "com.apple.Terminal"}, set()).category, "terminal")
        self.assertEqual(NL.check({"app": "iTerm2", "bundle": "com.googlecode.iterm2"}, set()).category, "terminal")
        self.assertEqual(NL.check({"bundle": "com.apple.ScriptEditor2"}, set()).category, "script")
        self.assertEqual(NL.check({"bundle": "com.apple.keychainaccess"}, set()).category, "passwords")
        self.assertEqual(NL.check({"bundle": "com.apple.systempreferences"}, set()).category, "settings")
        self.assertEqual(NL.check({"bundle": "com.apple.preference.security"}, set()).category, "settings")

    def test_own_windows_and_ordinary_apps(self):
        self.assertEqual(NL.check({"app": "python.exe", "pid": 42}, {42}).category, "self")
        self.assertEqual(NL.check({"app": "anything", "own": True}, set()).category, "self")
        self.assertIsNone(NL.check({"app": "notepad.exe", "pid": 7}, set()))
        # words alone never block: a browser tab about PowerShell is fine
        self.assertIsNone(NL.check({"app": "chrome.exe", "title": "PowerShell tutorial - Google Chrome"}, set()))
        self.assertIsNone(NL.check({"app": "Safari", "bundle": "com.apple.Safari"}, set()))
        self.assertIsNone(NL.check({}, set()))

    def test_launch_targets(self):
        self.assertEqual(NL.check_launch("PowerShell").category, "terminal")
        self.assertEqual(NL.check_launch("Terminal.app").category, "terminal")
        self.assertEqual(NL.check_launch("ms-settings:display").category, "settings")
        self.assertEqual(NL.check_launch("x-apple.systempreferences:com.apple.preference.security").category,
                         "settings")
        self.assertEqual(NL.check_launch("C:/tools/setup.ps1").category, "script")
        self.assertEqual(NL.check_launch("Bitwarden").category, "passwords")
        self.assertIsNone(NL.check_launch("Notepad"))
        self.assertIsNone(NL.check_launch("https://example.com/settings"))
        self.assertIsNone(NL.check_launch(""))

    def test_card_says_your_turn_and_the_step(self):
        t = NL.your_turn(NL.check({"app": "cmd.exe"}, set()), "Run the installer")
        self.assertTrue(t.startswith("Your turn: Command Prompt is off limits to me (it runs shell commands)"))
        self.assertIn("Please do this step yourself: Run the installer.", t)


def ident_seq(*idents):
    """never_ident fake: one ident per call, the last one repeats."""
    seq = list(idents)

    def f(w):
        return seq.pop(0) if len(seq) > 1 else seq[0]
    return f


class DriveHandsOver(Patched):
    def test_terminal_in_front_is_handed_over_then_she_goes_on(self):
        app = App(['{"action":"done","evidence":"Notepad shows the text"}'])
        d = make(app)
        d.asker = FakeAsker(["Done"])
        d.never_ident = ident_seq({"app": "WindowsTerminal.exe"}, {"app": "Notepad.exe"})
        out = d.run()
        self.assertTrue(out.startswith("ending: Finished"), out)
        q, opts = d.asker.questions[0]
        self.assertTrue(q.startswith("Your turn: Windows Terminal is off limits to me"), q)
        self.assertEqual(opts, [drive.DONE, drive.STOP])
        self.assertEqual(len([s for s, _ in app.prompts if s.startswith("You operate")]), 1)  # no look while blocked
        self.assertIn("the user did this step themselves", app.prompts[0][1])

    def test_stop_on_the_card_ends_the_drive(self):
        app = App(['{"action":"done","evidence":"x"}'])
        d = make(app)
        d.asker = FakeAsker(["Stop"])
        d.never_ident = lambda w: {"app": "KeePass.exe"}
        out = d.run()
        self.assertTrue(out.startswith("ending: UserTookOver"), out)
        self.assertEqual(app.prompts, [])

    def test_still_in_front_after_done_stops_safely(self):
        app = App([])
        d = make(app)
        d.asker = FakeAsker(["Done"])
        d.never_ident = lambda w: {"app": "regedit.exe"}
        out = d.run()
        self.assertTrue(out.startswith("ending: SafetyStop"), out)
        self.assertIn("you did the Registry Editor part yourself", out)
        self.assertEqual(len(d.asker.questions), 1)

    def test_launching_a_shell_asks_the_user_for_that_step(self):
        app = App(['{"action":"launch","app":"PowerShell","summary":"Open PowerShell and run the build"}',
                   '{"action":"done","evidence":"build output shown"}'])
        d = make(app)
        d.asker = FakeAsker(["Done"])
        out = d.run()
        self.assertTrue(out.startswith("ending: Finished"), out)
        self.assertIn("Please do this step yourself: Open PowerShell and run the build.", d.asker.questions[0][0])

    def test_a_click_landing_on_a_password_manager_is_handed_over(self):
        app = App(['{"action":"click","x":100,"y":100,"summary":"click Copy password"}',
                   '{"action":"done","evidence":"ok"}'])
        d = make(app)
        d.asker = FakeAsker(["Done"])
        d.point_ident = lambda x, y: {"app": "Bitwarden.exe"}
        p = d.p
        out = d.run()
        self.assertTrue(out.startswith("ending: Finished"), out)
        self.assertEqual(p.clicks, [])
        self.assertIn("Bitwarden is off limits", d.asker.questions[0][0])

    def test_a_click_on_merope_herself_is_refused_without_a_card(self):
        app = App(['{"action":"click","x":100,"y":100,"summary":"click the island"}',
                   '{"action":"done","evidence":"ok"}'])
        d = make(app)
        d.asker = FakeAsker([])
        d.point_ident = lambda x, y: {"app": "python.exe", "own": True}
        out = d.run()
        self.assertTrue(out.startswith("ending: Finished"), out)
        self.assertEqual(d.asker.questions, [])
        self.assertIn("Merope's own window", app.prompts[-2][1])

    def test_too_many_handovers_stop(self):
        app = App(['{"action":"launch","app":"cmd"}'] * 6)
        d = make(app)
        d.max_steps = 10
        d.asker = FakeAsker(["Done"] * 6)
        out = d.run()
        self.assertTrue(out.startswith("ending: SafetyStop"), out)
        self.assertIn("keeps needing you", out)


class WallPlat(FakePlat):
    def __init__(self):
        super().__init__()
        self.wall = True

    def ax_tree(self, window=None, max_nodes=150, visible_only=True):
        els = super().ax_tree(window, max_nodes, visible_only)
        if self.wall:
            els.append(Element("pw", "Password", "Edit", (100, 400, 300, 30), patterns=["value"], depth=2))
        return els


class Walls(unittest.TestCase):
    def test_detect(self):
        self.assertEqual(W.detect("", [("Edit", "Email"), ("Edit", "Password")]).kind, "login")
        self.assertEqual(W.detect("", [("AXSecureTextField", "")]).kind, "login")
        self.assertIsNone(W.detect("News", [("Button", "Sign in"), ("Link", "Home"), ("Text", "Headlines")]))
        self.assertEqual(W.detect("", [("CheckBox", "I'm not a robot")]).kind, "captcha")
        self.assertEqual(W.detect("Verify you are human", []).kind, "captcha")
        self.assertEqual(W.detect("", [("Text", "Enter the verification code"), ("Edit", "Code")]).kind, "2fa")
        self.assertEqual(W.detect("Sign in to continue Password Forgot?", []).kind, "login")   # OCR only
        self.assertIsNone(W.detect("Untitled - Notepad", [("Document", "Text editor")]))

    def test_card(self):
        t = W.Wall("captcha", "captcha").card("chrome")
        self.assertTrue(t.startswith("Your turn: this is a \"prove you're human\" check in chrome"))


class DriveWalls(Patched):
    def test_sign_in_is_handed_over_without_asking_the_model(self):
        app = App(['{"action":"done","evidence":"signed in, inbox shown"}'])
        p = WallPlat()
        d = make(app, p)

        def user_signs_in():
            p.wall = False
        d.asker = FakeAsker(["Done"], on_ask=user_signs_in)
        out = d.run()
        self.assertTrue(out.startswith("ending: Finished"), out)
        self.assertIn("sign-in page", d.asker.questions[0][0])
        self.assertEqual(len([s for s, _ in app.prompts if s.startswith("You operate")]), 1)  # only after the wall

    def test_she_goes_on_by_herself_when_the_wall_is_gone(self):
        app = App(['{"action":"done","evidence":"signed in"}'])
        p = WallPlat()
        d = make(app, p)
        d.wall_poll_s = 0.01
        d.asker = FakeAsker(on_ask=lambda: setattr(p, "wall", False))   # no Done: the poll answers
        out = d.run()
        self.assertTrue(out.startswith("ending: Finished"), out)
        self.assertEqual(len(d.asker.questions), 1)

    def test_wall_never_gone_and_stop(self):
        app = App([])
        d = make(app, WallPlat())
        d.asker = FakeAsker(["Stop"])
        out = d.run()
        self.assertTrue(out.startswith("ending: UserTookOver"), out)
        self.assertEqual(app.prompts, [])


if __name__ == "__main__":
    unittest.main()
