"""Merope as simple as Grok Bot (findings/18, rea-grokbot findings/5): settings sections, the Ask Merope bar, the short
tray menu's recent list, permissions asked when first needed, and human step labels."""
import os
import sys
import time
import unittest
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ.setdefault("QT_QPA_FONTDIR", os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts"))
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QEventLoop, QObject, QTimer  # noqa: E402

from merope import hotkeys, jit_perms, step_words  # noqa: E402
from merope.ui import bridge, quickask, tray_recent  # noqa: E402


def pump(ms=50, until=None, timeout=3.0):
    end = time.time() + timeout
    while True:
        loop = QEventLoop()
        QTimer.singleShot(ms, loop.quit)
        loop.exec()
        if until is None or until() or time.time() > end:
            return


class Sections(unittest.TestCase):
    PAGES = [{"id": i, "title": i.title()} for i in
             ("general", "appearance", "models", "voice", "companions", "microphone", "dictation", "shortcuts",
              "cursor", "calling", "telegram", "agents", "routines", "integrations", "updates", "heyclicky",
              "telescope", "privacy", "about")]

    def test_eight_sections_and_plugin_pages(self):
        secs = bridge.settings_sections(self.PAGES)
        ids = [s["id"] for s in secs]
        self.assertEqual(ids, ["general", "listening", "look", "helpers", "connections", "telescope", "privacy",
                               "shortcuts", "about"])   # 8 + the plugin's own, before Privacy
        self.assertEqual(sorted(p for s in secs for p in s["pages"]), sorted(p["id"] for p in self.PAGES))
        self.assertEqual(secs[0]["pages"], ["general", "models", "updates"])

    def test_missing_pages_drop_empty_sections(self):
        secs = bridge.settings_sections([{"id": "general", "title": "General"}, {"id": "about", "title": "About"}])
        self.assertEqual([s["id"] for s in secs], ["general", "about"])


class StepWords(unittest.TestCase):
    def test_tools(self):
        t = step_words.tool_step
        self.assertEqual(t("Read", {"file_path": r"C:\x\notes.md"}), "Reading notes.md")
        self.assertEqual(t("mcp__computer-use__screenshot", {}), "Looking around")
        self.assertEqual(t("mcp__playwright__browser_click", {}), "Clicking around")
        self.assertEqual(t("mcp__playwright__browser_type", {}), "Typing")
        self.assertEqual(t("mcp__google-calendar__list_events", {}), "Reading Google Calendar")
        self.assertEqual(t("Bash", {"command": "rm -rf x"}), "Running a few commands")   # never the raw command
        self.assertEqual(t("Bash", {"command": "ls", "description": "List the folder"}), "List the folder")
        self.assertEqual(t("AskUserQuestion", {}), "Waiting for you")
        self.assertEqual(t("SomethingNew", {}), "Getting it done")
        for name in ("mcp__a__b", "Task", "Glob", "WebFetch"):
            self.assertNotIn("__", t(name, {}))

    def test_jobs_and_drive_use_them(self):
        from merope import drive, jobs_core
        self.assertEqual(jobs_core.describe_tool("mcp__computer-use__left_click", {}), "Clicking around")
        self.assertEqual(drive._step_label({"action": "click_element", "id": 7}), "Clicking around")
        self.assertEqual(drive._step_label({"action": "wait"}), "Waiting for it to load")


class TrayRecent(unittest.TestCase):
    def test_build_items(self):
        chats = [{"id": "s1", "title": "Old chat", "updated": 100.0}, {"id": "s2", "title": "New reply", "updated": 300.0}]
        jobs = [{"id": "j1", "title": "Flights", "state": "Working", "updated": 50.0},
                {"id": "j2", "title": "Tidy", "state": "NeedsYou", "updated": 60.0},
                {"id": "j3", "title": "Report", "state": "Done", "updated": 400.0}]
        items = tray_recent.build_items(chats, jobs, seen_at=200.0)
        self.assertLessEqual(len(items), 5)
        by = {i["id"]: i for i in items}
        self.assertTrue(by["s2"]["unread"])
        self.assertFalse(by["s1"]["unread"])
        self.assertTrue(by["j1"]["working"])
        self.assertTrue(by["j2"]["unread"])
        self.assertTrue(by["j3"]["unread"])
        self.assertEqual(by["j1"]["kind"], "job")

    def test_at_most_five(self):
        chats = [{"id": f"s{i}", "title": "c", "updated": i} for i in range(9)]
        self.assertEqual(len(tray_recent.build_items(chats, [], seen_at=0)), 5)

    def test_tray_menu_text(self):
        from merope import fx
        self.assertTrue(fx.recent_text({"title": "Flights", "unread": True}).startswith("●"))
        self.assertIn("working", fx.recent_text({"title": "Flights", "working": True}))


class JustInTime(unittest.TestCase):
    def setUp(self):
        jit_perms.reset()

    def test_panes(self):
        self.assertEqual(jit_perms.pane("microphone", "win32"), "ms-settings:privacy-microphone")
        self.assertTrue(jit_perms.pane("screen_recording", "darwin").startswith("x-apple.systempreferences:"))
        self.assertIn("Privacy_Accessibility", jit_perms.pane("accessibility", "darwin"))
        for pid in jit_perms.PERMS:
            title, detail = jit_perms.card_text(pid)
            self.assertTrue(title.startswith("Allow"))
            self.assertEqual(jit_perms.PERMS[pid][1].count(". "), 0, "one sentence")   # one reason each

    def test_need_asks_once_when_denied(self):
        class Plat:
            def permissions(self):
                return {"accessibility": False, "screen_recording": True, "input": True}

        class Queue:
            def __init__(self):
                self.cards = []

            def request_async(self, title, detail, allow_label="Allow", can_always=True, live=None):
                import threading
                self.cards.append((title, allow_label))
                return "id", threading.Event(), {}

        class App:
            consents = Queue()

        app = App()
        self.assertTrue(jit_perms.need("screen_recording", app, "darwin", Plat()))
        self.assertFalse(jit_perms.need("accessibility", app, "darwin", Plat()))
        time.sleep(0.05)
        self.assertEqual(app.consents.cards, [("Allow Accessibility?", "Open Settings")])
        jit_perms.need("accessibility", app, "darwin", Plat())     # asked already: no second card
        time.sleep(0.05)
        self.assertEqual(len(app.consents.cards), 1)

    def test_windows_needs_no_screen_grant(self):
        self.assertTrue(jit_perms.need("screen_recording", None, "win32"))
        self.assertTrue(jit_perms.need("accessibility", None, "win32"))


class MacCombo(unittest.TestCase):
    def test_option_space(self):
        try:
            groups, codes = hotkeys.mac_combo("option+space")
        except (ValueError, ImportError, AttributeError):
            self.skipTest("no Mac key table here")
        self.assertEqual(groups, [(58, 61)])
        hk = hotkeys.MacHotkeys()
        hits = []
        hk.bindings.append({"name": "quick_ask", "codes": set(codes), "mod": False, "on_press": lambda: hits.append(1),
                            "on_release": None, "ptt": None, "need": groups})
        hk.handle("down", codes[0])          # Space alone: nothing
        hk.handle("up", codes[0])
        self.assertEqual(hits, [])
        hk.handle("flags", 58, 0x20)         # Left Option down
        hk.handle("down", codes[0])
        self.assertEqual(hits, [1])

    def test_bad_combos(self):
        for bad in ("space", "space+option", "a+b"):
            with self.assertRaises(Exception):
                hotkeys.mac_combo(bad)


class QuickAskBar(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from merope.ui import create_shell, make_qt_app
        from merope.ui.preview import make_app
        cls.qt = make_qt_app()
        cls.app = make_app()
        cls.asked = []
        cls.app.ask = lambda text, typed=False: cls.asked.append(text)
        cls.shell = create_shell(cls.app, native=False)
        pump(100)

    def test_default_keys(self):
        self.assertEqual(quickask.default_key("darwin"), "option+space")
        self.assertEqual(quickask.default_key("win32"), "ctrl+alt+space")

    def test_registered_as_a_shortcut(self):
        self.assertIn("quick_ask", self.app._hotkeys)
        self.assertEqual(self.app._hotkey_titles.get("quick_ask"), "Ask Merope")
        self.assertIn(self.shell.quick_window, self.shell._parkable())   # parked off-screen while hidden

    def test_open_send_close(self):
        qa = self.shell.quick_ask
        w = self.shell.quick_window
        self.assertFalse(w.isVisible())
        qa.open()
        pump(60)
        self.assertTrue(w.isVisible())
        self.assertEqual(w.width(), 620)
        qa.send("  what's the weather  ")
        pump(40)
        self.assertFalse(w.isVisible())
        self.assertEqual(self.asked[-1], "what's the weather")
        qa.send("")   # nothing to send: nothing asked
        self.assertEqual(len(self.asked), 1)

    def test_field_exists(self):
        self.assertIsNotNone(self.shell.quick_window.findChild(QObject, "quickAskField"))


if __name__ == "__main__":
    unittest.main()
