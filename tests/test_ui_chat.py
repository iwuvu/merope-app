"""Chat events, chat sessions and the Doctor (builder A). Offscreen, fakes only: no model, microphone, overlay or
network, and nothing is written outside a temporary folder.

    .venv\\Scripts\\python -m unittest tests.test_ui_chat -v
"""
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ.setdefault("QT_QPA_FONTDIR", os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PySide6.QtCore import QEventLoop, QMetaObject, QTimer, QtMsgType, qInstallMessageHandler  # noqa: E402

from merope import capture  # noqa: E402
from merope import main as M  # noqa: E402
from merope.tools import Tool, ToolRegistry  # noqa: E402
from merope.ui import create_shell, doctor, make_qt_app  # noqa: E402
from merope.ui.chat import IDLE_NEW_SESSION_S, ChatBackend, ChatStore, history_from  # noqa: E402
from merope.ui.models import DictListModel  # noqa: E402
from merope.ui.preview import make_app  # noqa: E402

ALLOWED = ("SetProcessDpiAwarenessContext", "DPI awareness", "QWindowsContext", "propagateSizeHints",
           "This plugin does not support")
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


# ================================================================================================ fakes
class FakeFx:
    def __init__(self):
        self.sent = []
        self.proc = None

    def __getattr__(self, name):
        return lambda *a, **k: self.sent.append((name, a, k))


class FakeSpeaker:
    """Speaks instantly (on_start runs at once); after_all callbacks run at once unless hold=True."""

    def __init__(self, hold=False):
        self.said, self.hold, self.held = [], hold, []
        self.kokoro, self.desc = object(), "kokoro (test)"

    def say(self, text, on_start=None):
        self.said.append(text)
        if on_start:
            on_start()

    def after_all(self, cb):
        if self.hold:
            self.held.append(cb)
        else:
            cb()

    def interrupt(self):
        self.held.clear()


class FakeProvider:
    """rounds: a list of text replies, one per model round. on_piece(i): called before piece i is yielded."""

    def __init__(self, rounds, on_piece=None):
        self.rounds = list(rounds)
        self.on_piece = on_piece
        self.s = {"coords": "norm1000", "model": "fake"}
        self.usage = {"in": 120, "out": 12}
        self.calls = []

    def stream(self, system, history, text, images, cancelled):
        self.calls.append({"history": list(history), "text": text})
        reply = self.rounds.pop(0) if self.rounds else ""
        for i, line in enumerate(reply.splitlines(keepends=True)):
            if self.on_piece:
                self.on_piece(i)
            if cancelled():
                return
            yield line

    def close(self):
        pass


def make_turn_app(tmp, provider, speaker=None, read_aloud=True):
    """A real merope.main.App without __init__ (no overlay, audio or plugins): turn() and cancel() as shipped."""
    app = M.App.__new__(M.App)
    app.cfg = {"capture": {"max_width": 1280, "jpeg_quality": 80}, "vision": {"mode": "full", "snap_to_controls": False},
               "chat": {"read_aloud": read_aloud}, "overlay": {"color": "#9DB8FF", "clear_after_s": 12}}
    app.chat_dir = Path(tmp)
    app.need_mic = False
    app.init_ui()
    app.fx = FakeFx()
    app.speaker = speaker or FakeSpeaker()
    app.provider = provider
    app.tools = ToolRegistry(app)
    app._context, app._context_labels, app._shot_hooks, app._prompt_extras = [], {}, [], []
    app._hotkeys, app._fx_handlers = {}, []
    app._chat_end = None
    app.history, app.turn_id, app.busy = [], 0, threading.Lock()
    app.last_activity, app.paused, app.recorder, app.stt = time.time(), False, None, None
    return app


def fake_grab(mode, width, quality, hooks=()):
    return capture.Shot(images=[("b64", "screen")] if mode != "text" else [], left=0, top=0, width=1920,
                        height=1080, img_w=1000, img_h=1000)


class Clock:
    def __init__(self, t=1_700_000_000.0):
        self.t = t

    def __call__(self):
        return self.t


# ================================================================================================ tests
class ChatEvents(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        qInstallMessageHandler(_handler)
        cls.qt = make_qt_app()
        cls.grab = mock.patch.object(M.capture, "grab", fake_grab)
        cls.grab.start()

    @classmethod
    def tearDownClass(cls):
        cls.grab.stop()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        pump(30)
        self.tmp.cleanup()

    def events(self, app):
        got = []
        app.on("chat", lambda **kw: got.append(kw))
        return got

    def test_turn_event_sequence(self):
        prov = FakeProvider(['SAY: Hello there.\nMARK: {"type":"ring","x":500,"y":500,"r":40}\n'
                             'TOOL: {"name":"echo","args":{}}\n',
                             "SAY: Done with the tool.\n"])
        app = make_turn_app(self.tmp.name, prov)
        app.tools.register(Tool("echo", "test tool", "{}", "safe", lambda a, c: "ok"))
        app.add_context(lambda text, shot: "page text here", label="Read the page")
        app.add_context(lambda text, shot: None, label="Never shown")
        got = self.events(app)
        app.turn("What is this?", stt_s=0.4)
        kinds = [(e["kind"], e.get("text")) for e in got]
        self.assertEqual(kinds, [
            ("user", "What is this?"), ("activity", "Looked at your screen"), ("activity", "Read the page"),
            ("say", "Hello there."), ("activity", "Used echo"), ("say", "Done with the tool."),
            ("marks", None), ("lesson", None), ("end", None)])
        self.assertTrue(all(e.get("turn") == 1 for e in got))
        self.assertEqual(got[0]["source"], "voice")
        self.assertEqual(got[-3]["count"], 1)
        les = got[-2]["lesson"]   # the turn's beats, kept for Replay (merope/lessons.py)
        self.assertEqual([b["say"] for b in les["beats"]], ["Hello there.", "Done with the tool."])
        self.assertEqual(sum(len(b["marks"]) for b in les["beats"]), 1)
        end = got[-1]
        self.assertFalse(end["cancelled"])
        self.assertEqual((end["tokens_in"], end["tokens_out"]), (120, 12))
        self.assertIsNone(app._chat_end)
        # the store turned it into one user message and one reply
        msgs = app.chats.messages()
        self.assertEqual([m["role"] for m in msgs], ["user", "assistant"])
        reply = msgs[1]
        self.assertEqual(reply["text"], "Hello there. Done with the tool.")
        self.assertEqual([a["text"] for a in reply["activities"]],
                         ["Looked at your screen", "Read the page", "Used echo"])
        self.assertEqual(reply["marks"], 1)
        self.assertFalse(reply["streaming"])
        self.assertIn("120 in / 12 out", reply["stats"])
        self.assertEqual(app.history[-1], {"role": "assistant", "content": "Hello there. Done with the tool."})

    def test_cancelled_mid_stream(self):
        app = None

        def on_piece(i):
            if i == 1:
                app.cancel()  # Esc while the model streams
        prov = FakeProvider(["SAY: First line.\nSAY: Never said.\nSAY: Nor this.\n"], on_piece)
        app = make_turn_app(self.tmp.name, prov)
        got = self.events(app)
        app.turn("Long question", typed=True)
        ends = [e for e in got if e["kind"] == "end"]
        self.assertEqual(len(ends), 1, got)
        self.assertTrue(ends[0]["cancelled"])
        self.assertEqual([e["text"] for e in got if e["kind"] == "say"], ["First line."])
        self.assertEqual(got[0]["source"], "typed")
        reply = app.chats.messages()[1]
        self.assertTrue(reply["cancelled"])
        self.assertFalse(reply["streaming"])
        self.assertIsNone(app.chats.active_turn)
        self.assertFalse(app.busy.locked())

    def test_cancel_while_speaking_ends_once(self):
        speaker = FakeSpeaker(hold=True)   # the last line is still being spoken when Esc comes
        app = make_turn_app(self.tmp.name, FakeProvider(["SAY: Speaking now.\n"]), speaker)
        got = self.events(app)
        app.turn("Hi")
        self.assertEqual([e for e in got if e["kind"] == "end"], [])
        done = list(speaker.held)
        app.cancel()
        for cb in done:   # a late callback (already dequeued) must not end the turn twice
            cb()
        ends = [e for e in got if e["kind"] == "end"]
        self.assertEqual(len(ends), 1)
        self.assertTrue(ends[0]["cancelled"])

    def test_model_error_and_exception_paths(self):
        class Boom(FakeProvider):
            def stream(self, *a, **k):
                raise RuntimeError("server said no")
                yield ""  # noqa: unreachable
        app = make_turn_app(self.tmp.name, Boom([]))
        got = self.events(app)
        app.turn("Hi")
        self.assertEqual([e["kind"] for e in got], ["user", "activity", "error", "end"])
        self.assertIn("server said no", got[2]["text"])
        self.assertIn("error", got[3])
        # an unexpected exception inside the turn still ends it (try/finally)
        app2 = make_turn_app(self.tmp.name, FakeProvider(["SAY: x\n"]))
        got2 = self.events(app2)
        with mock.patch.object(M.capture, "grab", side_effect=OSError("no screen")):
            with self.assertRaises(OSError):
                app2.turn("Hi")
        self.assertEqual([e["kind"] for e in got2], ["user", "end"])
        self.assertFalse(app2.busy.locked())

    def test_typed_turn_read_aloud_off(self):
        speaker = FakeSpeaker()
        app = make_turn_app(self.tmp.name, FakeProvider(["SAY: Quiet answer.\n"]), speaker, read_aloud=False)
        got = self.events(app)
        app.turn("Hi", typed=True)
        self.assertEqual(speaker.said, [])
        self.assertIn(("say", (), {}), [(n, (), {}) for n, a, k in app.fx.sent if n == "say"])
        self.assertEqual(got[-1]["kind"], "end")
        speaker2 = FakeSpeaker()
        app2 = make_turn_app(self.tmp.name, FakeProvider(["SAY: Loud answer.\n"]), speaker2, read_aloud=False)
        app2.turn("Hi")  # a voice turn always speaks
        self.assertEqual(speaker2.said, ["Loud answer."])

    def test_log_routing(self):
        app = make_turn_app(self.tmp.name, FakeProvider([]))
        got = self.events(app)
        app.log("sys", "")
        app.log("sys", "Listening paused.")
        app.log("merope", "Good morning.")
        app.log("you", "(dictated) hello")
        self.assertEqual([(e["kind"], e["text"]) for e in got],
                         [("note", "Listening paused."), ("say", "Good morning."), ("user", "(dictated) hello")])


class Sessions(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.folder = Path(self.tmp.name) / "chats"
        self.clock = Clock()

        class App:
            history = []
        self.app = App()

    def tearDown(self):
        self.tmp.cleanup()

    def store(self):
        return ChatStore(self.app, self.folder, clock=self.clock)

    def say_turn(self, st, turn, q, a):
        st.handle("user", turn=turn, text=q, source="typed")
        st.handle("activity", turn=turn, text="Looked at your screen", icon="eye")
        st.handle("say", turn=turn, text=a)
        st.handle("end", turn=turn, total=1.0)

    def test_persist_reload_and_continue(self):
        st = self.store()
        self.say_turn(st, 1, "What is the capital of Peru", "Lima.")
        self.say_turn(st, 2, "And of Chile", "Santiago.")
        sid = st.session["id"]
        path = self.folder / f"{sid}.json"
        self.assertTrue(path.exists())
        self.assertFalse(list(self.folder.glob("*.tmp")), "atomic write leaves no temp file")
        st.new_session()
        self.assertEqual(self.app.history, [])
        st2 = self.store()   # a fresh start reads the index
        sessions = st2.sessions()
        self.assertEqual([s["id"] for s in sessions], [sid])
        self.assertEqual(sessions[0]["title"], "What is the capital of Peru")
        self.assertTrue(st2.open_session(sid))
        self.assertEqual(self.app.history, [
            {"role": "user", "content": "What is the capital of Peru"}, {"role": "assistant", "content": "Lima."},
            {"role": "user", "content": "And of Chile"}, {"role": "assistant", "content": "Santiago."}])
        self.assertEqual(len(st2.messages()), 4)
        # continuing appends to the same file
        self.clock.t += 60
        self.say_turn(st2, 7, "And Bolivia", "Sucre.")
        self.assertEqual(st2.session["id"], sid)
        self.assertEqual(len(self.store()._read(sid)["messages"]), 6)

    def test_idle_starts_a_new_session(self):
        st = self.store()
        self.say_turn(st, 1, "First", "One.")
        first = st.session["id"]
        self.app.history = [{"role": "user", "content": "First"}, {"role": "assistant", "content": "One."}]
        self.clock.t += IDLE_NEW_SESSION_S - 5
        self.say_turn(st, 2, "Still here", "Yes.")
        self.assertEqual(st.session["id"], first)
        self.clock.t += IDLE_NEW_SESSION_S + 5
        st.handle("user", turn=3, text="Much later", source="voice")
        self.assertNotEqual(st.session["id"], first)
        self.assertEqual(self.app.history, [], "the model starts fresh with the new session")
        self.assertEqual(len(st.sessions()), 2)

    def test_speak_lines_merge_and_notes(self):
        st = self.store()
        st.handle("say", text="Good morning.")
        st.handle("say", text="You have a meeting at ten.")
        self.clock.t += 120
        st.handle("say", text="Later line.")
        st.handle("note", text="")
        st.handle("note", text="Job done: report")
        roles = [(m["role"], m["text"]) for m in st.messages()]
        self.assertEqual(roles, [("assistant", "Good morning. You have a meeting at ten."),
                                 ("assistant", "Later line."), ("note", "Job done: report")])

    def test_delete_and_history_from(self):
        st = self.store()
        self.say_turn(st, 1, "Q", "A")
        sid = st.session["id"]
        st.delete_session(sid)
        self.assertFalse((self.folder / f"{sid}.json").exists())
        self.assertEqual(st.sessions(), [])
        self.assertEqual(history_from([{"role": "user", "text": "q"}, {"role": "assistant", "text": ""},
                                       {"role": "user", "text": "q2"}, {"role": "assistant", "text": "a2"}]),
                         [{"role": "user", "content": "q2"}, {"role": "assistant", "content": "a2"}])

    def test_new_turn_closes_unfinished_reply(self):
        st = self.store()
        st.handle("user", turn=1, text="One")
        st.handle("say", turn=1, text="Half")
        st.handle("user", turn=2, text="Two")
        msgs = st.messages()
        self.assertFalse(msgs[1]["streaming"])
        self.assertTrue(msgs[3]["streaming"])
        self.assertEqual(st.active_turn, 2)


class ChatUi(unittest.TestCase):
    """The backend models and the real Chat / Help pages with content (no QML warnings)."""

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

    def test_backend_models_follow_events(self):
        be = self.app.pages.backend("chat")
        self.assertIsInstance(be, ChatBackend)
        be.newChat()
        pump(50)
        self.assertEqual(be.messages.count, 0)
        threading.Thread(target=lambda: (self.app.chat("user", turn=50, text="Hello"),
                                         self.app.chat("say", turn=50, text="Hi."))).start()
        pump(50, until=lambda: be.messages.count == 2)
        self.assertEqual(be.messages.count, 2)
        self.assertTrue(be.busy)
        self.assertEqual(be.messages.get(1)["text"], "Hi.")
        self.app.chat("end", turn=50)
        pump(50, until=lambda: not be.busy)
        self.assertFalse(be.busy)
        self.assertEqual(be.sessions.count, 1)
        self.assertTrue(be.sessions.get(0)["current"])
        be.send("typed question")
        self.assertEqual(self.app.asked[-1], "typed question")

    def test_drawing_replay_button_and_photo(self):
        """A kept drawing shows a Replay button that asks the backend to replay it; a photo shows with its credit."""
        from merope import lessons
        win = self.shell.main
        win.resize(1100, 720)
        win.show()
        self.app.open_page("chat")
        be = self.app.pages.backend("chat")
        be.newChat()
        with tempfile.TemporaryDirectory() as d:
            img = Path(d) / "panda.jpg"
            from PIL import Image
            Image.new("RGB", (60, 40), (200, 90, 40)).save(img)
            photo = {"type": "photo", "x": 600, "y": 100, "w": 300, "h": 300, "file": "panda.jpg", "path": str(img),
                     "caption": "A red panda", "credit": "Photo: A · CC0 · Wikimedia Commons", "beat": "80.0"}
            ring = {"type": "ring", "x": 100, "y": 100, "w": 50, "h": 50, "beat": "80.0"}
            self.app.chat("user", turn=80, text="Show me a red panda", source="voice")
            self.app.chat("say", turn=80, text="Here's a red panda.")
            self.app.chat("marks", turn=80, count=2, marks=[ring, photo])
            self.app.chat("lesson", turn=80, lesson=lessons.build(["Here's a red panda."], {}, [ring, photo], 80))
            self.app.chat("end", turn=80)
            with mock.patch("merope.photos.CACHE", Path(d)):
                be.refresh()
                pump(300)
                msgs = [be.messages.get(i) for i in range(be.messages.count)]
                reply = [m for m in msgs if m["role"] == "assistant"][-1]
                self.assertTrue(reply["drawing"]["lesson"])
                self.assertTrue(reply["drawing"]["photos"][0]["url"].startswith("file:"))
                def items(it, name):   # ListView delegates aren't QObject children
                    return ([it] if it.objectName() == name else []) + [x for c in it.childItems() for x in items(c, name)]
                buttons = [o for o in items(win.contentItem(), "replayButton") if o.isVisible()]
                self.assertTrue(buttons)
                ran = []
                self.app.replay_lesson = lambda les, folder: ran.append(les)
                QMetaObject.invokeMethod(buttons[-1], "clicked")
                pump(50, until=lambda: ran)
                self.assertEqual(ran[0]["beats"][0]["say"], "Here's a red panda.")
                del self.app.replay_lesson
                win.grabWindow()
        self.shell.hide()

    def test_chat_and_help_pages_render_content(self):
        win = self.shell.main
        win.resize(1100, 720)
        win.show()
        self.app.open_page("chat")
        pump(200)
        for t in range(60, 64):
            self.app.chat("user", turn=t, text=f"Question {t}", source="voice")
            self.app.chat("activity", turn=t, text="Looked at your screen", icon="eye")
            self.app.chat("say", turn=t, text="An answer " * 12)
            self.app.chat("marks", turn=t, count=2)
            self.app.chat("end", turn=t, total=1.5, tokens_in=10, tokens_out=5)
        self.app.chat("note", text="Listening paused.")
        self.app.chat("user", turn=70, text="Still thinking", source="typed")
        pump(400)
        self.assertGreater(win.grabWindow().width(), 0)
        self.app.open_page("chat", draft="Start a background job to research ")
        pump(200)
        help_be = self.app.pages.backend("help")
        help_be.checks.set_items([{**help_be.checks.get(i), "state": s, "detail": "d", "fix": "x", "fixLabel": "Fix it",
                                   "progress": 0.4 if s == "warn" else -1.0, "busy": s == "warn"}
                                  for i, s in enumerate(["ok", "warn", "fail", "skip", "running", "idle",
                                                         "ok", "ok", "ok"])])
        self.app.open_page("help", section="doctor")
        pump(300)
        self.assertEqual(win.property("currentId"), "help")
        win.grabWindow()
        self.app.chat("end", turn=70)
        self.shell.hide()


class DoctorChecks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = make_qt_app()

    def make(self, provider_name="Local (Ollama)", **attrs):
        app = make_app()
        app.cfg["provider"] = provider_name
        app.cfg["providers"] = {"Local (Ollama)": {"model": "qwen3-vl:8b-instruct",
                                                   "base_url": "http://localhost:11434/v1"}}
        for k, v in attrs.items():
            setattr(app, k, v)
        return app

    def run_checks(self, app, ids=None):
        model = DictListModel()
        checks = [c for c in doctor.CHECKS if ids is None or c[0] in ids]
        d = doctor.Doctor(app, model, checks=checks)
        for t in d.run_all():
            t.join(10)
        pump(50, until=lambda: not d.running)
        pump(30)
        return d, {x["id"]: x for x in model.items()}

    def test_ollama_down_then_started_and_model_pulled(self):
        state = {"up": False, "models": []}

        def http_get(url, timeout=2.0):
            if not state["up"]:
                raise ConnectionError("refused")
            return {"models": [{"name": n} for n in state["models"]]}

        def http_stream(url, body, timeout=30.0):
            for done in (0, 2e9, 4e9):
                yield {"status": "pulling", "total": 4e9, "completed": done}
            state["models"].append("qwen3-vl:8b-instruct")
            yield {"status": "success"}

        def start(app, progress):
            state["up"] = True
            return None
        app = self.make(reload_provider=lambda: None)
        with mock.patch.object(doctor, "http_get", http_get), mock.patch.object(doctor, "http_stream", http_stream), \
                mock.patch.object(doctor, "which", lambda n: "C:/ollama.exe"), \
                mock.patch.dict(doctor.FIXES, {"start_ollama": start}):
            d, rows = self.run_checks(app, {"ollama", "model_installed"})
            self.assertEqual(rows["ollama"]["state"], "fail")
            self.assertEqual(rows["ollama"]["fix"], "start_ollama")
            self.assertEqual(rows["model_installed"]["state"], "warn")
            d.fix("ollama").join(10)
            pump(50, until=lambda: not d.running)
            pump(30)
            rows = {x["id"]: x for x in d.model.items()}
            self.assertEqual(rows["ollama"]["state"], "ok")
            self.assertEqual(rows["model_installed"]["state"], "fail")
            self.assertEqual(rows["model_installed"]["fix"], "pull_model")
            seen = []
            d.model.dataChanged.connect(lambda *a: seen.append(d.model.items()[1]["progress"]))
            d.fix("model_installed").join(10)
            pump(50, until=lambda: not d.running)
            pump(30)
            rows = {x["id"]: x for x in d.model.items()}
            self.assertEqual(rows["model_installed"]["state"], "ok")
            self.assertIn(0.5, seen)

    def test_ollama_skipped_for_other_providers(self):
        app = self.make("Claude subscription (Claude Code)")
        with mock.patch.object(doctor, "which", lambda n: None):
            _, rows = self.run_checks(app, {"ollama", "model_installed", "claude_cli", "api_key"})
        self.assertEqual(rows["ollama"]["state"], "skip")
        self.assertEqual(rows["model_installed"]["state"], "skip")
        self.assertEqual(rows["claude_cli"]["state"], "fail")
        self.assertEqual(rows["claude_cli"]["fixLabel"], "Get Claude Code")
        self.assertEqual(rows["api_key"]["state"], "skip")

    def test_api_key(self):
        app = self.make("OpenRouter")
        with mock.patch("merope.secrets.get_key", lambda name: ""):
            _, rows = self.run_checks(app, {"api_key"})
        self.assertEqual((rows["api_key"]["state"], rows["api_key"]["fix"]), ("fail", "open_models"))
        with mock.patch("merope.secrets.get_key", lambda name: "sk-test"):
            _, rows = self.run_checks(app, {"api_key"})
        self.assertEqual(rows["api_key"]["state"], "ok")

    def test_model_answers(self):
        class P:
            s = {"model": "fake"}
        app = self.make("Claude subscription (Claude Code)", provider=P())
        app.complete = lambda system, text, max_chars=200: "Ready."
        _, rows = self.run_checks(app, {"model_answers"})
        self.assertEqual(rows["model_answers"]["state"], "ok")
        app.complete = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("rate limited"))
        _, rows = self.run_checks(app, {"model_answers"})
        self.assertEqual(rows["model_answers"]["state"], "fail")
        self.assertIn("rate limited", rows["model_answers"]["detail"])
        app.provider = None
        _, rows = self.run_checks(app, {"model_answers"})
        self.assertEqual(rows["model_answers"]["detail"], "No model is loaded")

    def test_microphone(self):
        class Rec:
            _stream = object()
        app = self.make(recorder=Rec())
        called = []
        with mock.patch.object(doctor, "record_audio", lambda s=1.0: called.append(s) or (0.01, 0.2, "Mic")):
            _, rows = self.run_checks(app, {"microphone"})
            self.assertEqual(rows["microphone"]["state"], "warn", "refuses while recording")
            self.assertEqual(called, [])
            app.recorder = None
            _, rows = self.run_checks(app, {"microphone"})
            self.assertEqual(rows["microphone"]["state"], "ok")
        with mock.patch.object(doctor, "record_audio", lambda s=1.0: (0.0, 0.0, "Mic")):
            _, rows = self.run_checks(app, {"microphone"})
        self.assertEqual((rows["microphone"]["state"], rows["microphone"]["fix"]), ("fail", "mic_privacy"))

    def test_speech_overlay_hotkeys(self):
        class Proc:
            def __init__(self, alive):
                self.alive = alive

            def poll(self):
                return None if self.alive else 1

        class Fx(FakeFx):
            def restart(self):
                self.proc = Proc(True)
        fx = Fx()
        fx.proc = Proc(False)
        app = self.make(speaker=FakeSpeaker(), stt=type("S", (), {"desc": "tiny on cpu"})(), fx=fx,
                        recorder=object())
        app.cfg["hotkeys"] = {"push_to_talk": "f8", "stop": "esc"}   # f8 is also dictation's default
        d, rows = self.run_checks(app, {"speech", "overlay", "hotkeys"})
        self.assertEqual(rows["speech"]["state"], "ok")
        self.assertIn("tiny on cpu", rows["speech"]["detail"])
        self.assertEqual(rows["overlay"]["state"], "fail")
        self.assertEqual(rows["hotkeys"]["state"], "fail")
        self.assertIn("both use f8", rows["hotkeys"]["detail"])
        d.fix("overlay").join(10)
        pump(50, until=lambda: not d.running)
        pump(30)
        self.assertEqual({x["id"]: x for x in d.model.items()}["overlay"]["state"], "ok")
        app.cfg["hotkeys"] = {"push_to_talk": "right ctrl", "stop": "esc"}
        _, rows = self.run_checks(app, {"hotkeys"})
        self.assertEqual(rows["hotkeys"]["state"], "ok")

    def test_broken_check_is_reported(self):
        app = self.make()
        model = DictListModel()

        def bad(app):
            raise ValueError("oops")
        d = doctor.Doctor(app, model, checks=[("bad", "Bad", "", bad)])
        d.run("bad").join(5)
        pump(50)
        self.assertEqual(model.items()[0]["state"], "fail")
        self.assertIn("oops", model.items()[0]["detail"])
        self.assertEqual(d.summary(), "1 thing to look at")

    def test_tours_and_bug_report(self):
        app = self.make()
        tours = doctor.guide_tours(app)
        for gid in ("talk", "highlight", "dictation", "jobs", "routines", "memory", "proactive", "models", "approvals"):
            self.assertIn(gid, tours)
            for line, marks in tours[gid]:
                self.assertNotIn("!", line)
        spoken = []
        app.speak = lambda text, marks=(): spoken.append((text, marks))
        self.assertTrue(doctor.run_tour(app, "talk"))
        self.assertEqual(len(spoken), 3)
        report = doctor.bug_report(app)
        self.assertIn("Python", report)
        self.assertIn("Log", report)


if __name__ == "__main__":
    unittest.main(verbosity=2)
