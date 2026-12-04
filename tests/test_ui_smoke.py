"""Smoke tests for the Qt Quick shell (offscreen, stub app; never touches config.json).

    .venv\\Scripts\\python -m unittest tests.test_ui_smoke -v
    .venv\\Scripts\\python tests\\test_ui_smoke.py

Fails on any QML warning. Covers: every page and settings sub-page loads, consent round-trip from a worker
thread, app.ui ordering across threads, ConfigBridge set -> debounced save + apply hook (fake fx config op),
the event bus, and DictListModel diffing.
"""
import os
import sys
import threading
import time
import unittest
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ.setdefault("QT_QPA_FONTDIR", os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PySide6.QtCore import QEventLoop, QTimer, QtMsgType, qInstallMessageHandler  # noqa: E402

from merope.ui import create_shell, make_qt_app  # noqa: E402
from merope.ui.models import DictListModel  # noqa: E402
from merope.ui.preview import make_app  # noqa: E402

ALLOWED = ("SetProcessDpiAwarenessContext", "DPI awareness", "QWindowsContext", "propagateSizeHints",
           "This plugin does not support")  # platform noise, not QML problems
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


class UiSmoke(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        qInstallMessageHandler(_handler)
        cls.qt = make_qt_app()
        cls.app = make_app()
        cls.shell = create_shell(cls.app, native=False)
        pump(100)

    def setUp(self):
        MESSAGES.clear()

    def tearDown(self):
        pump(80)
        self.assertEqual(MESSAGES, [], "QML warnings:\n" + "\n".join(MESSAGES))

    # ------------------------------------------------------------------ pages
    def test_windows_loaded(self):
        self.assertIsNotNone(self.shell.main, "Main.qml failed to load")
        self.assertIsNotNone(self.shell.consent, "Consent.qml failed to load")

    def test_every_page_loads(self):
        win = self.shell.main
        win.resize(1100, 720)
        win.show()
        ids = self.app.pages.ids("main")
        for core in ("chat", "settings", "help", "jobs", "memory"):
            self.assertIn(core, ids)
        subs = self.app.pages.ids("settings")
        self.assertIn("general", subs)
        for pid in ids + [f"settings/{s}" for s in subs]:
            self.app.open_page(pid)
            pump(250)
            self.assertEqual(win.property("currentId"), pid.split("/")[0], pid)
            self.assertEqual(MESSAGES, [], f"warnings while opening {pid}:\n" + "\n".join(MESSAGES))
        img = win.grabWindow()
        self.assertGreater(img.width(), 0)
        self.shell.hide()

    def test_open_page_args(self):
        self.app.open_page("jobs", select="j7")
        pump(200)
        self.assertEqual(self.shell.main.property("currentId"), "jobs")
        self.shell.hide()

    # ------------------------------------------------------------------ consent
    def test_consent_round_trip_from_worker(self):
        box = {}

        def worker():
            box["r"] = self.app.consent("Run a command?", "Get-Date", "Run it", True)
        t = threading.Thread(target=worker)
        t.start()
        pump(50, until=lambda: self.app.consents.count == 1)
        self.assertEqual(self.app.consents.count, 1)
        cur = self.app.consents.current
        self.assertEqual(cur["title"], "Run a command?")
        self.assertTrue(self.shell.consent.isVisible())
        self.app.consents.answer(cur["id"], "always")
        t.join(3)
        self.assertFalse(t.is_alive())
        self.assertEqual(box.get("r"), "always")
        pump(50)
        self.assertFalse(self.shell.consent.isVisible())

    def test_consent_queue(self):
        res = []
        ts = [threading.Thread(target=lambda i=i: res.append((i, self.app.consent(f"Q{i}", "")))) for i in range(3)]
        for t in ts:
            t.start()
        pump(50, until=lambda: self.app.consents.count == 3)
        self.assertEqual(self.app.consents.waiting, 2)
        while self.app.consents.count:
            self.app.consents.answer(self.app.consents.current["id"], "deny")
            pump(20)
        for t in ts:
            t.join(3)
        self.assertEqual(sorted(r for _, r in res), ["deny"] * 3)

    # ------------------------------------------------------------------ app.ui ordering
    def test_ui_ordering_from_threads(self):
        seen = {k: [] for k in range(4)}
        gui = threading.get_ident()
        on_gui = []

        def record(k, i):
            on_gui.append(threading.get_ident() == gui)
            seen[k].append(i)

        def worker(k):
            for i in range(200):
                self.app.ui(record, k, i)
        ts = [threading.Thread(target=worker, args=(k,)) for k in range(4)]
        for t in ts:
            t.start()
        for t in ts:
            t.join()
        pump(50, until=lambda: all(len(v) == 200 for v in seen.values()))
        for k in range(4):
            self.assertEqual(seen[k], list(range(200)), f"thread {k} out of order")
        self.assertTrue(all(on_gui))

    # ------------------------------------------------------------------ config
    def test_config_set_saves_and_applies(self):
        cb = self.app.config_bridge
        saves, applied = self.app.saves, self.app.applied
        self.app.fx.sent.clear()
        cb.set("overlay.color", "#FFC95C")
        cb.set("overlay.clear_after_s", "20")   # coerced to the stored int
        self.assertEqual(self.app.cfg["overlay"]["color"], "#FFC95C")
        self.assertEqual(self.app.cfg["overlay"]["clear_after_s"], 20)
        self.assertIsInstance(self.app.cfg["overlay"]["clear_after_s"], int)
        pump(50, until=lambda: self.app.saves > saves, timeout=2)
        self.assertEqual(self.app.saves, saves + 1, "debounced: one save")
        self.assertEqual(self.app.applied, applied + 1, "one apply for both overlay keys")
        cfg_ops = [c for c in self.app.fx.sent if c.get("op") == "config"]
        self.assertEqual(cfg_ops[-1]["color"], "#FFC95C")
        self.app.cfg["overlay"]["pen_sounds"] = True
        cb.set("overlay.pen_sounds", "false")
        self.assertIs(self.app.cfg["overlay"]["pen_sounds"], False)
        cb.set("new.section.flag", True)
        self.assertIs(cb.get("new.section.flag"), True)
        self.assertIsNone(cb.get("missing.key"))
        self.assertEqual(cb.get("missing.key", 5), 5)

    def test_hotkey_hook(self):
        bound = self.app.bound
        self.app.recorder = object()  # bind_keys only runs when a recorder exists
        try:
            self.app.config_bridge.set("hotkeys.push_to_talk", "f9")
            pump(50, until=lambda: self.app.bound > bound, timeout=2)
            self.assertEqual(self.app.cfg["hotkey"], "f9")
            self.assertEqual(self.app.bridge.hotkeys["push_to_talk"], "f9")
            self.assertGreater(self.app.bound, bound)
        finally:
            self.app.recorder = None
            self.app.config_bridge.set("hotkeys.push_to_talk", "right ctrl")
            pump(400)

    # ------------------------------------------------------------------ bus, shim, models
    def test_bus(self):
        got, gui_got = [], []
        self.app.on("ptt", lambda down: got.append(down))
        self.app.on("ptt", lambda down: gui_got.append(threading.get_ident()), ui=True)
        t = threading.Thread(target=self.app.emit, args=("ptt",), kwargs={"down": True})
        t.start()
        t.join()
        pump(50, until=lambda: gui_got)
        self.assertEqual(got, [True])
        self.assertEqual(gui_got, [threading.get_ident()])

    def test_panel_shim(self):
        self.assertIsNone(self.app.panel.add_tab("Old", lambda f: None))
        stats = []
        self.app.on("chat", lambda **kw: stats.append(kw))
        self.app.panel.set_stats("Last turn: 1s")
        self.assertEqual(stats[-1], {"kind": "stats", "text": "Last turn: 1s"})

    def test_dict_list_model(self):
        m = DictListModel()
        m.set_items([{"id": "a", "t": 1}, {"id": "b", "t": 2}, {"id": "c", "t": 3}])
        self.assertEqual(m.count, 3)
        m.set_items([{"id": "c", "t": 3}, {"id": "a", "t": 9}, {"id": "d", "t": 4}])
        self.assertEqual([x["id"] for x in m.items()], ["c", "a", "d"])
        self.assertEqual(m.get(1)["t"], 9)
        self.assertEqual(m.indexOf("d"), 2)
        m.upsert({"id": "e", "t": 5})
        m.remove("c")
        self.assertEqual([x["id"] for x in m.items()], ["a", "d", "e"])

    def test_star_path(self):
        p = self.app.bridge.starPath
        self.assertTrue(p.startswith("M ") and p.endswith("Z") and " C " in p)


if __name__ == "__main__":
    unittest.main(verbosity=2)
