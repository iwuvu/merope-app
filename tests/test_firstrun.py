"""First run: permissions, sign-in choice, on-screen demos and the Mac icon font fallback."""
import os
import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from merope import accounts, firstrun  # noqa: E402

QML = Path(__file__).resolve().parents[1] / "merope" / "ui" / "qml"
MON = {"left": 0, "top": 0, "width": 1920, "height": 1080}


class Permissions(unittest.TestCase):
    def test_mac_needs_four(self):
        rows = firstrun.permission_rows({"accessibility": True, "screen_recording": False, "input": False,
                                         "microphone": True}, "darwin")
        self.assertEqual([r["id"] for r in rows], ["accessibility", "screen_recording", "input", "microphone"])
        self.assertFalse(firstrun.all_granted(rows))
        self.assertEqual({r["id"] for r in rows if r["restart"]}, {"screen_recording", "input"})

    def test_windows_only_mic(self):
        rows = firstrun.permission_rows({"microphone": True}, "win32")
        self.assertEqual([r["id"] for r in rows], ["microphone"])
        self.assertTrue(firstrun.all_granted(rows))

    def test_unknown_mic_does_not_block(self):
        rows = firstrun.permission_rows({"microphone": None}, "win32")
        self.assertTrue(firstrun.all_granted(rows))
        self.assertTrue(rows[0]["unknown"])


class Account(unittest.TestCase):
    def test_signed_in_kind_prefers_claude(self):
        self.assertEqual(firstrun.signed_in_kind({"claude_cli": {"signedIn": True},
                                                  "codex_cli": {"signedIn": True}}), "claude_cli")
        self.assertEqual(firstrun.signed_in_kind({"codex_cli": {"signedIn": True}}), "codex_cli")
        self.assertIsNone(firstrun.signed_in_kind({}))

    def test_providers_exist(self):
        from merope.providers import PRESETS
        for name in firstrun.PROVIDER_FOR.values():
            self.assertIn(name, PRESETS)

    def test_claude_installs_without_npm(self):
        self.assertTrue(accounts.INSTALL["claude_cli"])
        self.assertNotIn("claude_cli", accounts.NEEDS_NPM)
        self.assertIn("claude.ai/install", accounts.INSTALL["claude_cli"])


class Demos(unittest.TestCase):
    def test_every_demo_step_has_a_plan_on_screen(self):
        for mac in (True, False):
            for sid in firstrun.DEMO_STEPS:
                plan = firstrun.demo_plan(sid, MON, mac, (100, 100))
                self.assertTrue(plan, sid)
                for a in plan:
                    if a[0] == "move":
                        self.assertTrue(0 <= a[1] <= 1920 and 0 <= a[2] <= 1080, (sid, a))
                    if a[0] == "draw":
                        m = a[1]
                        for k in ("x", "y", "x1", "y1", "x2", "y2"):
                            if k in m:
                                self.assertTrue(0 <= m[k] <= 1000, (sid, m))

    def test_demos_never_really_click_and_go_home(self):
        for sid in ("show_me", "drive", "type", "dictation"):
            plan = firstrun.demo_plan(sid, MON, False, (321, 654))
            self.assertNotIn("real_click", [a[0] for a in plan])
            moves = [a for a in plan if a[0] == "move"]
            self.assertEqual(moves[-1][1:3], (321, 654), sid)
            acts = [a[1] for a in plan if a[0] == "act"]
            if acts:
                self.assertEqual(acts[-1], False)

    def test_no_plan_for_gate_steps(self):
        self.assertEqual(firstrun.demo_plan("permissions", MON, True), [])


class IconFont(unittest.TestCase):
    def test_every_icon_has_a_fluent_fallback(self):
        theme = (QML / "Theme.qml").read_text(encoding="utf-8")
        seg = theme[theme.index("property var icons:"):theme.index("})", theme.index("property var icons:"))]
        flu = theme[theme.index("property var fluentIcons:"):theme.index("})", theme.index("property var fluentIcons:"))]
        names = set(re.findall(r"(\w+):\s*\"", seg))
        self.assertTrue(names)
        self.assertEqual(names - set(re.findall(r"(\w+):\s*\"", flu)), set())
        self.assertTrue((QML / "fonts" / "FluentSystemIcons-Regular.ttf").exists())


if __name__ == "__main__":
    unittest.main()
