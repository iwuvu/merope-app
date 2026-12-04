"""Welcome tour + launch motion tests (offscreen, stub app; never touches config.json).

    .venv\\Scripts\\python -m unittest tests.test_ui_onboarding -v

Covers: the step list (plugins / no mic / live hotkey names / no "!"), each step passing on its real event
(level updates, ptt down/up + chat end, highlight + turn, typed turn, dictated text), skip / finish / replay and
onboarding_done, the first-run trigger in extras, and the droplet controller (notch rect, open/close, reduced
motion). Fails on any QML warning.
"""
import copy
import os
import sys
import time
import unittest
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ.setdefault("QT_QPA_FONTDIR", os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PySide6.QtCore import QEventLoop, QRectF, QTimer, QtMsgType, qInstallMessageHandler  # noqa: E402

from merope import extras, proactive  # noqa: E402
from merope.config import ROOT  # noqa: E402
from merope.ui import create_shell, make_qt_app  # noqa: E402
from merope.ui import onboarding as ob  # noqa: E402
from merope.ui.preview import DEFAULT_CFG, StubApp  # noqa: E402

ALLOWED = ("SetProcessDpiAwarenessContext", "DPI awareness", "QWindowsContext", "propagateSizeHints",
           "This plugin does not support")
MESSAGES: list[str] = []
CONFIG = ROOT / "config.json"


def _handler(mode, ctx, msg):
    if mode in (QtMsgType.QtWarningMsg, QtMsgType.QtCriticalMsg, QtMsgType.QtFatalMsg):
        if not any(a in msg for a in ALLOWED):
            MESSAGES.append(f"{msg} ({ctx.file}:{ctx.line})" if ctx.file else msg)


def pump(ms=40):
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec()


class FakeProbe:
    instances = []

    def __init__(self, on_level):
        self.on_level, self.running, self.rec = on_level, False, object()
        FakeProbe.instances.append(self)

    def start(self):
        self.running = True

    def stop(self):
        self.running = False


def stub(plugins=("highlighter", "dictation", "drive"), need_mic=True, hotkeys=None):
    cfg = copy.deepcopy(DEFAULT_CFG)
    cfg["onboarding_done"] = False
    cfg["hotkey"] = "ctrl"
    cfg["hotkeys"] = dict(hotkeys or {"push_to_talk": "ctrl", "stop": "esc"})
    app = StubApp(cfg)
    app.plugins = {p: object() for p in plugins}
    app.need_mic = need_mic
    return app


GATE = {"perms": {"accessibility": True, "screen_recording": True, "input": True, "microphone": True},
        "signed": "claude_cli"}


def fake_gate(sid):
    from merope import firstrun
    if sid == "permissions":
        return firstrun.permission_rows(GATE["perms"], "darwin"), None
    return None, {k: {"installed": True, "signedIn": GATE["signed"] == k, "detail": ""}
                  for k in ("claude_cli", "codex_cli")}


class TourBase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        qInstallMessageHandler(_handler)
        cls.qt = make_qt_app()
        cls.config_mtime = CONFIG.stat().st_mtime if CONFIG.exists() else None
        cls.app = stub()
        cls.app.bridge._sys_reduced = False           # Windows "animation effects" off would mean reduced motion
        cls.shell = create_shell(cls.app, native=False)
        cls.tour = cls.shell.tour
        cls.tour._probe_factory = FakeProbe
        cls.tour.gate_check = fake_gate
        pump(80)

    @classmethod
    def tearDownClass(cls):
        cls.shell.close()
        pump(50)
        if cls.config_mtime is not None:
            assert CONFIG.stat().st_mtime == cls.config_mtime, "a test wrote config.json"

    def setUp(self):
        MESSAGES.clear()
        self.app.cfg["onboarding_done"] = False
        self.app.asked.clear()

    def tearDown(self):
        if self.shell.onboarding is not None:
            self.shell.onboarding.hide()
        pump(60)
        self.assertEqual(MESSAGES, [], "QML warnings:\n" + "\n".join(MESSAGES))

    def go(self, sid):
        self.tour.open(sid)
        pump(30)
        self.assertEqual(self.tour.step_id, sid)


class StepList(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = make_qt_app()

    def test_full_install(self):
        ids = [s["id"] for s in ob.build_steps(stub())]
        self.assertEqual(ids, ["welcome", "account", "color", "mic", "speaker", "say_hi", "show_me", "drive", "type",
                               "dictation", "finale"])

    def test_missing_plugins_are_skipped(self):
        ids = [s["id"] for s in ob.build_steps(stub(plugins=()))]
        self.assertEqual(ids, ["welcome", "account", "color", "mic", "speaker", "say_hi", "type", "finale"])

    def test_no_mic_skips_voice_steps(self):
        ids = [s["id"] for s in ob.build_steps(stub(need_mic=False))]
        self.assertEqual(ids, ["welcome", "account", "color", "speaker", "drive", "type", "finale"])

    def test_copy_uses_live_hotkeys_and_no_exclamation(self):
        app = stub(hotkeys={"push_to_talk": "right ctrl", "stop": "esc", "dictation": "f9"})
        steps = {s["id"]: s for s in ob.build_steps(app)}
        self.assertIn("Hold Right Ctrl", steps["say_hi"]["body"])
        self.assertIn("hold F9", steps["dictation"]["body"])
        self.assertEqual(steps["say_hi"]["keys"], "right ctrl")
        for s in steps.values():
            self.assertNotIn("!", s["title"] + s["body"], s["id"])
        self.assertIn("Hold Ctrl", ob.build_steps(stub())[5]["body"])

    def test_permissions_first_brings_the_wall_back(self):
        app = stub()
        app.cfg["tour"] = {"permissions_first": True}
        self.assertEqual([s["id"] for s in ob.build_steps(app)][:3], ["welcome", "permissions", "account"])

    def test_pretty_key(self):
        self.assertEqual(ob.pretty_key("ctrl"), "Ctrl")
        self.assertEqual(ob.pretty_key("right ctrl"), "Right Ctrl")
        self.assertEqual(ob.pretty_key("ctrl+shift+a"), "Ctrl+Shift+A")
        self.assertEqual(ob.pretty_key("f8"), "F8")

    def test_spoken_tour_and_greetings_have_no_exclamation(self):
        app = stub()
        lines = [t for t, _ in extras.tour_steps(app)]
        self.assertTrue(any("Hold Ctrl" in t for t in lines))
        self.assertTrue(any("move the cursor over it" in t for t in lines))
        for t in lines + proactive.GREETINGS:
            self.assertNotIn("!", t)


class Steps(TourBase):
    def test_window_loads(self):
        self.assertIsNotNone(self.shell.onboarding)
        self.assertIsNotNone(self.shell.droplet)
        self.assertEqual(self.shell.onboarding.title(), "Welcome to Merope")

    def test_walk_every_step_renders(self):
        self.tour.open()
        for _ in range(self.tour._get_count()):
            pump(60)
            if self.tour.step_id != "finale":
                self.tour.later()
        self.assertEqual(self.tour.step_id, "finale")

    def test_welcome_passes_on_next_and_back_works(self):
        self.go("welcome")
        self.assertTrue(self.tour.passed)
        self.tour.next()
        self.assertEqual(self.tour.step_id, "account")   # no permission wall: asked when first needed
        self.assertFalse(self.tour.passed)
        self.tour.back()
        self.assertEqual(self.tour.step_id, "welcome")
        self.tour.back()
        self.assertEqual(self.tour.step_id, "welcome")

    def test_color_sets_overlay_color_and_flies(self):
        self.go("color")
        before = self.app.applied
        self.tour.pickColor("#6fe3c8")
        self.assertTrue(self.tour.passed)
        self.assertEqual(self.app.cfg["overlay"]["color"], "#6FE3C8")
        self.tour.flyFrom(200.0, 300.0)
        pump(200)   # the apply hook (60 ms) and, offscreen, the droplet's star flight
        self.assertGreater(self.app.applied, before)
        self.assertIn("star", self.shell.launch.log)
        self.app.config_bridge.set("overlay.color", "#9DB8FF")

    def test_mic_passes_after_half_a_second_of_voice(self):
        FakeProbe.instances.clear()
        self.go("mic")
        probe = FakeProbe.instances[-1]
        self.assertTrue(probe.running)
        t = 100.0
        self.tour.handle_level(0.05, t)
        self.tour.handle_level(0.004, t + 0.1)       # a short dip between syllables
        self.tour.handle_level(0.05, t + 0.2)
        self.assertFalse(self.tour.passed)
        self.tour.handle_level(0.06, t + 0.55)
        self.assertTrue(self.tour.passed)
        self.assertEqual(self.tour.status, "Merope can hear you.")
        # it moves on by itself and stops the probe
        self.tour._advance.setInterval(1)
        pump(80)
        self.assertEqual(self.tour.step_id, "speaker")
        self.assertFalse(probe.running)

    def test_mic_quiet_resets(self):
        self.go("mic")
        t = 50.0
        self.tour.handle_level(0.05, t)
        self.tour.handle_level(0.001, t + 0.1)
        self.tour.handle_level(0.001, t + 0.4)       # quiet for 0.3 s: start over
        self.tour.handle_level(0.05, t + 0.5)
        self.tour.handle_level(0.05, t + 0.9)
        self.assertFalse(self.tour.passed)
        self.tour.handle_level(0.05, t + 1.01)
        self.assertTrue(self.tour.passed)

    def test_mic_level_from_probe_thread(self):
        FakeProbe.instances.clear()
        self.go("mic")
        FakeProbe.instances[-1].on_level(0.3)        # what the audio thread does
        pump(40)
        self.assertAlmostEqual(self.tour.level, 0.3)

    def test_speaker(self):
        self.go("speaker")
        self.tour.playTest()
        pump(80)
        self.assertIn(("merope", ob.SPEAKER_LINE), self.app.logs)
        self.assertEqual(self.tour.phase, "played")
        self.tour.heard(True)
        self.assertEqual(self.tour.step_id, "say_hi")

    def test_speaker_not_heard_opens_voice_settings(self):
        self.go("speaker")
        opened = []
        self.shell.open = lambda page=None, **a: opened.append(page)
        try:
            self.tour.heard(False)
            pump(40)
        finally:
            del self.shell.open
        self.assertEqual(opened, ["settings/voice"])
        self.assertEqual(self.tour.step_id, "speaker")
        self.assertTrue(self.tour.passed)

    def test_say_hi_passes_on_a_completed_ptt_turn(self):
        self.go("say_hi")
        self.app.emit("chat", kind="end", text="")    # a turn that this step didn't start
        pump()
        self.assertFalse(self.tour.passed)
        self.app.emit("ptt", down=True)
        pump()
        self.assertEqual(self.tour.phase, "listening")
        self.app.emit("ptt", down=False)
        self.app.emit("state", state="transcribing", detail="")
        self.app.emit("chat", kind="user", text="hi")
        self.app.emit("state", state="speaking", detail="")
        self.app.emit("chat", kind="say", text="Hi.")
        pump()
        self.assertEqual(self.tour.phase, "answering")
        self.assertFalse(self.tour.passed)
        self.app.emit("chat", kind="stats", text="Last turn")
        self.app.emit("state", state="idle", detail="")
        pump()
        self.assertTrue(self.tour.passed)
        self.assertEqual(self.tour.statusTone, "success")

    def test_say_hi_heard_nothing(self):
        self.go("say_hi")
        self.app.emit("ptt", down=True)
        self.app.emit("ptt", down=False)
        self.app.emit("state", state="transcribing", detail="")
        self.app.emit("state", state="idle", detail="")
        pump()
        self.assertEqual(self.tour.phase, "missed")
        self.assertFalse(self.tour.passed)
        self.assertIn("Hold Ctrl", self.tour.status)

    def test_show_me_needs_a_highlight(self):
        self.go("show_me")
        self.app.emit("ptt", down=True)
        self.app.emit("ptt", down=False)
        self.app.emit("chat", kind="user", text="what is this")
        self.app.emit("chat", kind="end", text="")
        pump()
        self.assertEqual(self.tour.phase, "untraced")
        self.assertFalse(self.tour.passed)
        # now with the highlighter: pending while held, the strokes on release, then the turn
        self.app.emit("ptt", down=True)
        pump()
        self.app.fx_event({"event": "highlight_pending"})
        pump()
        self.assertEqual(self.tour.phase, "tracing")
        self.app.emit("ptt", down=False)
        self.app.fx_event({"event": "highlight", "strokes": [[[1, 2], [30, 4]]], "bbox": [1, 2, 30, 4]})
        self.app.emit("chat", kind="user", text="what is this")
        self.app.emit("chat", kind="end", text="")
        pump()
        self.assertTrue(self.tour.passed)

    def test_drive_is_explained_only(self):
        self.go("drive")
        self.assertTrue(self.tour.passed)
        self.assertEqual(self.tour.step["keys"], "esc")

    def test_type_sends_a_turn_and_passes_on_its_end(self):
        self.go("type")
        self.tour.sendTyped("  what can you do  ")
        self.assertEqual(self.app.asked, ["what can you do"])
        self.assertEqual(self.tour.phase, "thinking")
        self.tour.sendTyped("again")                 # one at a time
        self.assertEqual(len(self.app.asked), 1)
        self.app.emit("chat", kind="user", text="what can you do")
        self.app.emit("chat", kind="say", text="I can see your screen.")
        self.app.emit("chat", kind="say", text="And point at things.")
        pump()
        self.assertEqual(self.tour.reply, "I can see your screen. And point at things.")
        self.assertFalse(self.tour.passed)
        self.app.emit("chat", kind="end", text="")
        pump()
        self.assertTrue(self.tour.passed)

    def test_dictation_passes_when_text_is_pasted(self):
        self.go("dictation")
        self.tour.dictationChanged("h")              # typing one key at a time doesn't count
        self.assertFalse(self.tour.passed)
        self.assertEqual(self.tour.phase, "typed")
        self.tour.dictationChanged("h Remind me to call Sam")
        self.assertTrue(self.tour.passed)

    def test_events_ignored_when_closed(self):
        self.go("say_hi")
        self.tour.skip()
        self.app.emit("ptt", down=True)
        pump()
        self.assertEqual(self.tour.phase, "")


class Lifecycle(TourBase):
    def test_finish_sets_onboarding_done(self):
        saves = self.app.saves
        self.go("finale")
        self.tour.finish()
        self.assertTrue(self.app.cfg["onboarding_done"])
        self.assertFalse(self.tour.active)
        pump(400)                                    # the debounced save (the stub never writes a file)
        self.assertGreater(self.app.saves, saves)

    def test_skip_sets_onboarding_done(self):
        self.go("color")
        self.tour.skip()
        self.assertTrue(self.app.cfg["onboarding_done"])
        self.assertFalse(self.tour.active)

    def test_replay_from_bridge_and_help(self):
        self.app.cfg["onboarding_done"] = True
        self.app.bridge.replayTour()
        pump()
        self.assertTrue(self.tour.active)
        self.assertEqual(self.tour.step_id, "welcome")
        self.assertTrue(self.shell.onboarding.isVisible())
        self.tour.openHelp()
        self.assertFalse(self.tour.active)
        pump()
        self.assertFalse(self.shell.onboarding.isVisible())

    def test_open_restarts_and_clears_progress(self):
        self.go("type")
        self.tour.sendTyped("hi")
        self.app.emit("chat", kind="user", text="hi")
        self.app.emit("chat", kind="end", text="")
        pump()
        self.assertTrue(self.tour.passed)
        self.go("type")
        self.assertFalse(self.tour.passed)

    def test_first_run_trigger_waits_for_quiet(self):
        calls = []
        real = proactive.quiet_reason
        answers = iter(["busy", "fullscreen", None])
        proactive.quiet_reason = lambda app, meeting=False: next(answers)
        try:
            ok = extras._tour_when_ready(self.app, delay_s=0, sleep=calls.append, tries=5)
        finally:
            proactive.quiet_reason = real
        self.assertTrue(ok)
        self.assertEqual(calls, [0, 1, 1])
        pump()
        self.assertTrue(self.tour.active)
        self.tour.skip()

    def test_first_run_trigger_respects_done(self):
        self.app.cfg["onboarding_done"] = True
        real = proactive.quiet_reason
        proactive.quiet_reason = lambda app, meeting=False: None
        try:
            self.assertFalse(extras._tour_when_ready(self.app, delay_s=0, sleep=lambda s: None, tries=3))
        finally:
            proactive.quiet_reason = real


class Launch(TourBase):
    def setUp(self):
        super().setUp()
        self.shell.main.hide()
        self.shell.main.setOpacity(1.0)
        self.app.cfg["ui"]["reduce_motion"] = False
        self.app.cfg["ui"]["surface"] = "window"  # these tests cover the window's droplet, not the island
        self.app.bridge.motionChanged.emit()

    def test_notch_rect_from_fx_event(self):
        launch = self.shell.launch
        self.assertIsNone(launch.take_notch())
        self.app.fx_event({"event": "notch_click", "rect": {"x": 900, "y": 0, "w": 120, "h": 8}})
        r = launch.take_notch()
        self.assertIsNotNone(r)
        self.assertGreater(r.width(), 0)
        self.assertIsNone(launch.take_notch())     # consumed
        self.app.fx_event({"event": "notch_click"})  # no rect yet: top-centre 60x8
        r = launch.take_notch()
        self.assertEqual((round(r.width()), round(r.height()), r.y()), (60, 8, r.y()))

    def test_open_from_notch_flies_and_fades_in(self):
        launch = self.shell.launch
        launch.log.clear()
        self.app.fx_event({"event": "notch_click"})
        self.shell.open("chat")
        pump(120)
        self.assertEqual(launch.log, ["open"])
        self.assertTrue(self.shell.main.isVisible())
        self.assertTrue(self.shell.droplet.isVisible())
        deadline = time.time() + 3
        while self.shell.droplet.isVisible() and time.time() < deadline:
            pump(50)
        self.assertFalse(self.shell.droplet.isVisible())
        pump(350)
        self.assertAlmostEqual(self.shell.main.opacity(), 1.0, places=2)
        # hiding flies back into the notch at 60 % speed, then hides the window
        self.shell.hide()
        self.assertEqual(launch.log, ["open", "close"])
        deadline = time.time() + 3
        while self.shell.main.isVisible() and time.time() < deadline:
            pump(50)
        self.assertFalse(self.shell.main.isVisible())
        self.assertAlmostEqual(self.shell.main.opacity(), 1.0, places=2)

    def test_plain_open_has_no_droplet(self):
        launch = self.shell.launch
        launch.log.clear()
        self.shell.open("chat")
        pump(120)
        self.assertEqual(launch.log, [])
        self.assertTrue(self.shell.main.isVisible())
        self.shell.hide()
        self.assertFalse(self.shell.main.isVisible())

    def test_reduced_motion_fades(self):
        launch = self.shell.launch
        launch.log.clear()
        self.app.cfg["ui"]["reduce_motion"] = True
        self.app.bridge.motionChanged.emit()
        self.app.fx_event({"event": "notch_click"})
        self.shell.open("chat")
        pump(300)
        self.assertEqual(launch.log, ["fade"])
        self.assertFalse(self.shell.droplet.isVisible())
        self.assertAlmostEqual(self.shell.main.opacity(), 1.0, places=2)
        self.shell.hide()
        pump(300)
        self.assertEqual(launch.log, ["fade", "fade-out"])
        self.assertFalse(self.shell.main.isVisible())

    def test_physical_to_logical_round_trip(self):
        from merope.ui.droplet import notch_logical_rect
        r = notch_logical_rect(None)
        self.assertIsInstance(r, QRectF)
        self.assertEqual((r.width(), r.height()), (60, 8))


if __name__ == "__main__":
    unittest.main(verbosity=2)
