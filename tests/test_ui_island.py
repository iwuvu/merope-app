"""The island (merope/ui/island.py + qml/Island.qml, builder I). Offscreen, stub app; never writes config.json.

    .venv\\Scripts\\python -m unittest tests.test_ui_island -v

Fails on any QML warning. Covers: Island.qml loads, tab switching (sizes, compact pages, args), the open/close state
machine (notch click, second click, Esc, hover dwell 0.45 s, hover exit 0.35 s with the 24 DIP margin, a held
button, click outside, re-arm), ui.surface routing (island vs window), fold into the window, Home data, the model
quick switch, and the settings page.
"""
import os
import sys
import time
import unittest
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ.setdefault("QT_QPA_FONTDIR", os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PySide6.QtCore import QEventLoop, QObject, QPointF, QTimer, QtMsgType, qInstallMessageHandler  # noqa: E402
from PySide6.QtGui import QGuiApplication  # noqa: E402

from merope.ui import create_shell, make_qt_app  # noqa: E402
from merope.ui import island as isl  # noqa: E402
from merope.ui.preview import fake_chat, make_app  # noqa: E402

ALLOWED = ("SetProcessDpiAwarenessContext", "DPI awareness", "QWindowsContext", "propagateSizeHints",
           "This plugin does not support", "FT_New_Face")
MESSAGES: list[str] = []


def _handler(mode, ctx, msg):
    if mode in (QtMsgType.QtWarningMsg, QtMsgType.QtCriticalMsg, QtMsgType.QtFatalMsg):
        if not any(a in msg for a in ALLOWED):
            MESSAGES.append(f"{msg} ({ctx.file}:{ctx.line})" if ctx.file else msg)


def pump(ms=50, until=None, timeout=5.0):
    end = time.time() + timeout
    while True:
        loop = QEventLoop()
        QTimer.singleShot(ms, loop.quit)
        loop.exec()
        if until is None or until() or time.time() > end:
            return


class FakeInput:
    """Cursor, clock and mouse buttons for the hover state machine."""

    def __init__(self):
        self.pos = QPointF(-5000, -5000)
        self.now = 1000.0
        self.pressed = False
        self.esc = False


class Island(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        qInstallMessageHandler(_handler)
        cls.qt = make_qt_app()
        cls.app = make_app()
        cls.app.cfg.setdefault("ui", {}).pop("surface", None)
        cls.app.cfg["ui"].pop("island_hover", None)
        cls.shell = create_shell(cls.app, native=False)
        cls.ctl = cls.shell.island
        cls.win = cls.shell.island_window
        cls.ctl.timer.stop()   # the tests drive tick() themselves
        fake_chat(cls.app)
        pump(100)

    def setUp(self):
        MESSAGES.clear()
        self.fake = FakeInput()
        self.ctl.cursor = lambda: QPointF(self.fake.pos)
        self.ctl.clock = lambda: self.fake.now
        self.ctl.buttons = lambda: self.fake.pressed
        self.ctl.escape = lambda: self.fake.esc
        self.ctl._rearm = False
        self.ctl._closed_at = -1e9

    def tearDown(self):
        self.close_now()
        if self.shell.main.isVisible():
            self.shell.launch._opened_from_notch = None
            self.shell.main.hide()
        pump(60)
        self.assertEqual(MESSAGES, [], "QML warnings:\n" + "\n".join(MESSAGES))

    # ------------------------------------------------------------------ helpers
    def close_now(self):
        if self.ctl.isOpen:
            self.ctl.close_island("test")
        pump(40, until=lambda: not self.win.isVisible(), timeout=3)

    def wait_open(self):
        pump(40, until=lambda: self.win.property("motion") == "open" and self.win.property("t") > 0.6, timeout=3)

    def notch(self):
        return self.ctl.notch_rect(QGuiApplication.primaryScreen())

    def tab_item(self, tab):
        return self.win.findChild(QObject, "islandTab-" + tab)

    # ------------------------------------------------------------------ loading and tabs
    def test_loaded(self):
        self.assertIsNotNone(self.win, "Island.qml failed to load")
        self.assertIn(self.win, self.shell.windows)    # capture-excluded with the others
        self.assertFalse(self.win.isVisible())
        self.assertEqual(self.ctl.surface, "island")   # default
        self.assertTrue(self.ctl.hoverOpens)           # default

    def test_tabs_sizes_and_compact_pages(self):
        self.ctl.open_island("home", "click")
        self.wait_open()
        self.assertTrue(self.win.isVisible())
        # compact like HeyClicky (v1.5.7): narrow light pages, wide only for Settings and Jobs; no side rail
        sizes = {"chat": 560, "memory": 560, "help": 560, "integrations": 560, "settings": 720, "jobs": 720}
        for tab, width in sizes.items():
            self.ctl.showTab(tab)
            pump(60)
            pump(40, until=lambda: self.win.property("t") > 0.6, timeout=3)
            self.assertEqual(self.ctl.tab, tab)
            self.assertEqual(self.win.property("toW"), width, tab)
            item = self.tab_item(tab)
            self.assertTrue(item.property("active"), tab)
            if tab != "integrations":
                page = item.property("page")
                self.assertIsNotNone(page, f"{tab} page not loaded")
                self.assertTrue(page.property("compact"), f"{tab} page should be compact")
                self.assertGreater(page.property("width"), 400, tab)
        # Home is as tall as its content (rows 58 / * / 44) and shows the fake jobs with their agents
        self.ctl.showTab("home")
        pump(200)
        self.win.grabWindow()   # offscreen: lay out the columns
        pump(200, until=lambda: self.win.property("t") > 0.5)
        self.assertEqual(self.win.property("toW"), 536)
        self.assertGreater(self.win.property("toH"), 300)   # three running jobs
        self.assertLess(self.win.property("toH"), 560)      # but no empty space below them
        running = self.tab_item("home").property("running")
        self.assertTrue(running, "Home should list running jobs")

    def test_tab_args_reach_the_page(self):
        self.ctl.open_island("jobs", "click", {"select": "job-2"})
        pump(200)
        jb = self.app.pages.backend("jobs")
        self.assertEqual(jb.selectedId, "job-2")
        self.ctl.showTabWith("settings", {"sub": "models"})
        pump(200)
        page = self.tab_item("settings").property("page")
        self.assertEqual(page.property("currentSub"), "models")

    @unittest.skip("tabs moved to the side rail; the top capsule is gone")
    def test_capsule_follows_selection(self):
        self.ctl.open_island("home", "click")
        self.wait_open()
        sw = self.win.findChild(QObject, "islandTabs")
        x0 = sw.property("capsuleX")
        self.ctl.showTab("memory")
        pump(80)
        self.assertGreater(sw.property("capsuleX"), x0)
        self.ctl.showTab("help")
        pump(80)
        self.assertGreater(sw.property("capsuleX"), sw.property("width") / 2)

    # ------------------------------------------------------------------ click / Esc / routing
    def test_notch_click_opens_island_and_second_click_closes(self):
        self.app.fx_event({"event": "notch_click", "rect": {"x": 930, "y": 4, "w": 60, "h": 8}})
        self.app.open_page("chat")   # what main.py does for notch_click
        pump(80, until=lambda: self.ctl.isOpen)
        self.assertTrue(self.ctl.isOpen)
        self.assertEqual(self.ctl.openedBy, "click")
        self.assertEqual(self.ctl.tab, "home")
        self.assertFalse(self.shell.main.isVisible(), "the window must not open with ui.surface = island")
        self.wait_open()
        self.app.fx_event({"event": "notch_click"})
        self.app.open_page("chat")
        pump(60)
        self.assertFalse(self.ctl.isOpen)
        self.assertEqual(self.ctl.log[-1], ("close", "notch"))
        pump(40, until=lambda: not self.win.isVisible(), timeout=3)
        self.assertFalse(self.win.isVisible(), "the close motion should hide the window")

    def test_tray_click_and_page_target(self):
        self.app.fx_event({"event": "tray_open"})
        self.app.open_page("settings/voice")
        pump(80, until=lambda: self.ctl.isOpen)
        self.assertTrue(self.ctl.isOpen)
        self.assertEqual(self.ctl.tab, "settings")
        pump(200)
        self.assertEqual(self.tab_item("settings").property("page").property("currentSub"), "voice")

    def test_escape_closes(self):
        self.ctl.open_island("chat", "click")
        self.wait_open()
        self.ctl.escapePressed()
        self.assertFalse(self.ctl.isOpen)
        self.assertEqual(self.ctl.log[-1], ("close", "escape"))

    def test_open_page_while_open_stays_in_the_island(self):
        self.ctl.open_island("home", "click")
        self.wait_open()
        self.app.open_page("memory")
        pump(80)
        self.assertEqual(self.ctl.tab, "memory")
        self.assertFalse(self.shell.main.isVisible())

    def test_surface_window_routes_to_the_window(self):
        self.app.config_bridge.set("ui.surface", "window")
        try:
            self.assertEqual(self.ctl.surface, "window")
            self.app.fx_event({"event": "notch_click"})
            self.app.open_page("chat")
            pump(80, until=lambda: self.shell.main.isVisible())
            self.assertTrue(self.shell.main.isVisible())
            self.assertFalse(self.ctl.isOpen)
            # hover never opens the island either
            n = self.notch()
            self.fake.pos = n.center()
            for _ in range(8):
                self.ctl.tick()
                self.fake.now += 0.1
            self.assertFalse(self.ctl.isOpen)
        finally:
            self.app.config_bridge.set("ui.surface", "island")

    def test_fold_into_window(self):
        self.ctl.open_island("memory", "click")
        self.wait_open()
        self.ctl.foldToWindow()
        self.assertFalse(self.ctl.isOpen)
        self.assertIn(("fold", "memory"), self.ctl.log)
        pump(80, until=lambda: self.shell.main.isVisible())
        self.assertTrue(self.shell.main.isVisible())

    # ------------------------------------------------------------------ hover
    def test_hover_dwell_opens_and_exit_delay_closes(self):
        n = self.notch()
        self.fake.pos = n.center()
        self.ctl.tick()                        # dwell starts
        self.fake.now += 0.30
        self.ctl.tick()
        self.assertFalse(self.ctl.isOpen, "opens only after 0.45 s")
        self.fake.now += 0.16
        self.ctl.tick()
        self.assertTrue(self.ctl.isOpen)
        self.assertEqual(self.ctl.openedBy, "hover")
        self.assertTrue(self.win.property("_q_showWithoutActivating"))
        self.wait_open()
        panel = self.ctl.panel_rect()
        self.assertAlmostEqual(panel.width(), 560, delta=2)   # reopens the last tab (chat)
        # inside the 24 DIP keep-open margin: stays
        self.fake.pos = QPointF(panel.right() + 20, panel.center().y())
        self.fake.now += 1
        self.ctl.tick()
        self.fake.now += 1
        self.ctl.tick()
        self.assertTrue(self.ctl.isOpen)
        # outside: closes 0.35 s later
        self.fake.pos = QPointF(panel.right() + 60, panel.center().y())
        self.ctl.tick()
        self.fake.now += 0.30
        self.ctl.tick()
        self.assertTrue(self.ctl.isOpen)
        self.fake.now += 0.06
        self.ctl.tick()
        self.assertFalse(self.ctl.isOpen)
        self.assertEqual(self.ctl.log[-1], ("close", "hover-exit"))
        pump(40, until=lambda: not self.win.isVisible(), timeout=3)

    def test_hover_reentry_rearm_and_held_button(self):
        n = self.notch()
        self.ctl.open_island(None, "hover")
        self.wait_open()
        panel = self.ctl.panel_rect()
        # a held mouse button keeps it open even outside (drag)
        self.fake.pos = QPointF(panel.right() + 80, panel.bottom() + 80)
        self.fake.pressed = True
        self.ctl._own_window_at = lambda p: True   # pretend the press is in one of Merope's windows
        for _ in range(5):
            self.fake.now += 0.2
            self.ctl.tick()
        self.assertTrue(self.ctl.isOpen)
        del self.ctl._own_window_at
        self.fake.pressed = False
        # leave and come back within the delay: stays open
        self.ctl.tick()
        self.fake.now += 0.2
        self.fake.pos = panel.center()
        self.ctl.tick()
        self.fake.now += 0.5
        self.ctl.tick()
        self.assertTrue(self.ctl.isOpen)
        # Esc folds a hover-opened island (polled, it has no focus)
        self.fake.esc = True
        self.ctl.tick()
        self.fake.esc = False
        self.assertFalse(self.ctl.isOpen)
        pump(40, until=lambda: not self.win.isVisible(), timeout=3)
        # re-arm: still on the notch -> no new dwell until the pointer leaves
        self.fake.pos = n.center()
        for _ in range(8):
            self.fake.now += 0.1
            self.ctl.tick()
        self.assertFalse(self.ctl.isOpen)
        self.fake.pos = QPointF(n.center().x(), n.bottom() + 300)
        self.ctl.tick()
        self.fake.pos = n.center()
        for _ in range(6):
            self.fake.now += 0.1
            self.ctl.tick()
        self.assertTrue(self.ctl.isOpen)

    def test_click_outside_closes(self):
        self.ctl.open_island("home", "click")
        self.wait_open()
        panel = self.ctl.panel_rect()
        self.fake.pos = panel.center()
        self.fake.pressed = True
        self.ctl.tick()
        self.assertTrue(self.ctl.isOpen, "a press inside keeps it")
        self.fake.pos = QPointF(panel.left() - 40, panel.bottom() + 120)
        self.ctl.tick()
        self.assertFalse(self.ctl.isOpen)
        self.assertEqual(self.ctl.log[-1], ("close", "click-outside"))

    def test_hover_off_setting(self):
        self.app.config_bridge.set("ui.island_hover", False)
        try:
            self.fake.pos = self.notch().center()
            for _ in range(8):
                self.fake.now += 0.1
                self.ctl.tick()
            self.assertFalse(self.ctl.isOpen)
        finally:
            self.app.config_bridge.set("ui.island_hover", True)

    def test_clicking_into_a_hover_island_pins_it(self):
        self.ctl.open_island("home", "hover")
        self.wait_open()
        self.assertEqual(self.ctl.openedBy, "hover")
        self.ctl.pin()   # Island.qml: a press anywhere on the panel
        self.assertEqual(self.ctl.openedBy, "click")
        self.fake.pos = QPointF(-4000, -4000)
        for _ in range(6):
            self.fake.now += 0.2
            self.ctl.tick()
        self.assertTrue(self.ctl.isOpen, "a pinned island ignores hover exit")

    # ------------------------------------------------------------------ data, model pill, settings
    def test_home_data(self):
        d = self.ctl.home_data()
        self.assertIn(d["greeting"], ("Good morning", "Good afternoon", "Good evening"))
        self.assertTrue(d["running"], "fake jobs should be running")
        self.assertTrue(all("agentName" in r for r in d["running"]))
        self.assertEqual(d["running"][0]["state"], "NeedsYou")   # needs-you first
        self.assertIn("run", d["answer"])
        self.assertEqual(len(d["next"]), 3)
        self.assertTrue(d["recent"])
        self.assertTrue(d["status"])

    def test_ask_goes_to_chat(self):
        self.ctl.open_island("home", "click")
        self.ctl.ask("What about Sunday?")
        self.assertEqual(self.ctl.tab, "chat")
        self.assertIn("What about Sunday?", self.app.asked)

    def test_model_pill_and_quick_switch(self):
        cfg = self.app.cfg
        old = (cfg.get("provider"), dict(cfg.get("providers", {}).get(isl.CLAUDE_SUB, {})))
        try:
            models = self.ctl.models
            claude = [m for m in models if m["provider"] == isl.CLAUDE_SUB]
            self.assertEqual([m["label"] for m in claude], ["Haiku", "Sonnet", "Opus"])
            self.ctl.pickModel(isl.CLAUDE_SUB, "opus")
            self.assertEqual(cfg["provider"], isl.CLAUDE_SUB)
            self.assertEqual(self.ctl.modelLabel, "Opus")
            self.assertTrue(any(m["current"] and m["model"] == "opus" for m in self.ctl.models))
        finally:
            cfg["provider"] = old[0]
            cfg.setdefault("providers", {})[isl.CLAUDE_SUB] = old[1]
            if not old[1]:
                cfg["providers"].pop(isl.CLAUDE_SUB, None)

    def test_helpers(self):
        self.assertEqual(isl.short_model("x", "claude-opus-5-5"), "Opus")
        self.assertEqual(isl.short_model("x", "sonnet"), "Sonnet")
        self.assertEqual(isl.short_model("x", "qwen/qwen3-vl-32b-instruct"), "qwen3-vl-32b-inst…")
        self.assertEqual(isl.tab_for_page("settings/voice"), ("settings", {"sub": "voice"}))
        self.assertEqual(isl.tab_for_page("settings/integrations"), ("integrations", {}))
        self.assertEqual(isl.tab_for_page("gallery"), ("chat", {}))
        self.assertEqual(isl.page_for_tab("home"), "chat")
        self.assertEqual(isl.greeting(9), "Good morning")
        self.assertEqual(isl.greeting(16), "Good afternoon")
        self.assertEqual(isl.greeting(20), "Good evening")

    def test_settings_page_registered(self):
        self.assertIn("appearance", self.app.pages.ids("settings"))
        entry = self.app.pages.entry("appearance")
        keys = [r.get("key") for g in entry["schema"] for r in g["rows"]]
        self.assertIn("ui.surface", keys)
        self.assertIn("ui.island_hover", keys)
        self.assertIs(self.app.pages.backend("appearance"), self.ctl)
        self.shell.main.resize(1100, 720)
        self.app.open_page("settings/appearance")
        pump(250)


if __name__ == "__main__":
    unittest.main()
