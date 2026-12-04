"""Builder Q: next-step pills, edit_typed, drawings kept in chat, "Not now (30 min)", follow-up screenshots.
Offscreen, fakes only: no model, microphone, overlay, real input or real screenshots; files only in temp folders.

    .venv\\Scripts\\python -m unittest tests.test_ui_next -v
"""
import base64
import io
import os
import sys
import tempfile
import threading
import time
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ.setdefault("QT_QPA_FONTDIR", os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PIL import Image  # noqa: E402
from PySide6.QtCore import QEventLoop, QTimer, QtMsgType, qInstallMessageHandler  # noqa: E402
from PySide6.QtQuick import QQuickItem  # noqa: E402

from merope import capture, followup, protocol, system_tools, winput  # noqa: E402
from merope import main as M  # noqa: E402
from merope.tools import NOT_NOW_S, Tool, ToolRegistry  # noqa: E402
from merope.ui import create_shell, make_qt_app  # noqa: E402
from merope.ui.chat import ChatBackend, ChatStore, normalize_marks  # noqa: E402
from merope.ui.preview import make_app  # noqa: E402

from tests.test_ui_chat import FakeProvider, FakeSpeaker, make_turn_app  # noqa: E402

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


def jpeg_b64(w=1280, h=720, color="#DDE3EE") -> str:
    buf = io.BytesIO()
    Image.new("RGB", (w, h), color).save(buf, "JPEG", quality=80)
    return base64.b64encode(buf.getvalue()).decode()


def real_grab(mode, width, quality, hooks=()):
    return capture.Shot(images=[(jpeg_b64(), "screen")] if mode != "text" else [], left=0, top=0, width=1920,
                        height=1080, img_w=1000, img_h=1000)


def find_items(item, name) -> list:
    """Every visual descendant with objectName name (ListView delegates aren't QObject children)."""
    out = [item] if item.objectName() == name else []
    for c in item.childItems():
        out += find_items(c, name)
    return out


class Clock:
    def __init__(self, t=1_700_000_000.0):
        self.t = t

    def __call__(self):
        return self.t


# ================================================================================================ 1. next steps
class NextSteps(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = make_qt_app()
        cls.grab = mock.patch.object(M.capture, "grab", real_grab)
        cls.grab.start()

    @classmethod
    def tearDownClass(cls):
        cls.grab.stop()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        pump(20)
        self.tmp.cleanup()

    def test_parser(self):
        p = protocol.LineParser()
        ev = p.feed("SAY: Here it is.\nNEXT: How do I *install* it?\nNEXT: \"Which Python?\"\n"
                    "- NEXT: how do i install it?\nNEXT: Show me the line\nNEXT: A fourth one\nNEXT:   \n")
        self.assertEqual(ev, [("say", "Here it is."), ("next", "How do I install it?"), ("next", "Which Python?"),
                              ("next", "Show me the line")])
        self.assertEqual(p.said, 1)  # NEXT lines are never spoken
        long = protocol.LineParser().feed("NEXT: " + "word " * 40 + "\n")
        self.assertLessEqual(len(long[0][1]), protocol.NEXT_CHARS)
        self.assertTrue(long[0][1].endswith("…"))

    def test_prompt_hint_follows_setting(self):
        self.assertIn("NEXT:", protocol.system_for("pixels", next_steps=True))
        self.assertNotIn("NEXT:", protocol.system_for("pixels"))
        self.assertLess(len(protocol.NEXT_HINT), 120)  # every turn pays for it

    def test_pill_layout(self):
        marks = M.next_pill_marks(["How do I install it?", "Which Python?", "Show me"], 1920)
        self.assertEqual([m["value"] for m in marks], ["How do I install it?", "Which Python?", "Show me"])
        self.assertTrue(all(m["type"] == "button" and m["action"] == "ask" and m["y"] == M.NEXT_PILL_Y
                            for m in marks))
        xs = [m["x"] for m in marks]
        self.assertEqual(xs, sorted(xs))
        self.assertTrue(all(0 < x < 1000 for x in xs))
        self.assertAlmostEqual((xs[0] + xs[-1]) / 2, 500, delta=60)  # centred under the notch

    def run_turn(self, reply, typed=False, next_steps=True):
        prov = FakeProvider([reply])
        app = make_turn_app(self.tmp.name, prov, FakeSpeaker(), read_aloud=True)
        app.cfg["chat"]["next_steps"] = next_steps
        seen = {}
        orig = prov.stream

        def stream(system, *a):
            seen["system"] = system
            return orig(system, *a)
        prov.stream = stream
        got = []
        app.on("chat", lambda **kw: got.append(kw))
        app.turn("Why does it fail?", typed=typed, stt_s=0 if typed else 0.3)
        return app, got, seen["system"]

    def test_voice_turn_pills_in_chat_and_under_notch(self):
        app, got, system = self.run_turn("SAY: requests is missing.\nNEXT: How do I install it?\n"
                                         "NEXT: Which Python am I using?\n")
        self.assertIn("NEXT:", system)
        nxt = [e for e in got if e["kind"] == "next"]
        self.assertEqual(nxt[0]["items"], ["How do I install it?", "Which Python am I using?"])
        self.assertEqual(got[-1]["kind"], "end")
        reply = app.chats.messages()[-1]
        self.assertEqual(reply["next"], ["How do I install it?", "Which Python am I using?"])
        self.assertEqual(app.history[-1]["content"], "requests is missing.")  # not in the model's history
        buttons = [k["mark"] if "mark" in k else a[0] for (name, a, k) in app.fx.sent if name == "draw"]
        buttons = [m for m in buttons if m.get("type") == "button"]
        self.assertEqual([b["value"] for b in buttons], ["How do I install it?", "Which Python am I using?"])
        self.assertTrue(all(b["action"] == "ask" for b in buttons))

    def test_typed_turn_and_setting_off(self):
        app, got, _ = self.run_turn("SAY: Sure.\nNEXT: Another?\n", typed=True)
        self.assertTrue(any(e["kind"] == "next" for e in got))
        self.assertFalse([a for (name, a, k) in app.fx.sent if name == "draw"])  # typed: pills only in Chat
        app, got, system = self.run_turn("SAY: Sure.\nNEXT: Another?\n", next_steps=False)
        self.assertNotIn("NEXT:", system)
        self.assertFalse(any(e["kind"] == "next" for e in got))

    def test_backend_shows_pills_only_under_newest_finished_reply(self):
        app = make_app()
        app.cfg.setdefault("chat", {})["next_steps"] = True   # off by default; this checks the pills when on
        store = ChatStore(app, None, clock=Clock())
        be = ChatBackend(app, store)
        for t in (1, 2):
            store.handle("user", turn=t, text=f"q{t}")
            store.handle("say", turn=t, text=f"a{t}")
            store.handle("next", turn=t, items=[f"more {t}", "", "x", "y", "z"])
            store.handle("end", turn=t)
        be.refresh()
        rows = [be.messages.get(i) for i in range(be.messages.count)]
        replies = [r for r in rows if r["role"] == "assistant"]
        self.assertEqual(replies[0]["next"], ["more 1", "x", "y"])
        self.assertEqual([r["showNext"] for r in replies], [False, True])
        store.handle("user", turn=3, text="q3")  # a new question: the old pills go away
        be.refresh()
        self.assertFalse(any(be.messages.get(i)["showNext"] for i in range(be.messages.count)))
        app.cfg.setdefault("chat", {})["next_steps"] = False
        store.handle("end", turn=3)
        be.refresh()
        self.assertFalse(any(be.messages.get(i)["showNext"] for i in range(be.messages.count)))

    def test_general_settings_toggle(self):
        from merope import extras
        rows = [r for g in extras.general_schema(make_app()) for r in g["rows"]]
        row = next(r for r in rows if r.get("key") == "chat.next_steps")
        self.assertEqual((row["type"], row["default"], row["title"]), ("toggle", False, "Suggest next steps"))


# ================================================================================================ 2. edit_typed
class FakeOps:
    def __init__(self, uia=False, caret=None, focus=True, paste_ok=True, press_ok=True):
        self.calls, self._uia, self._caret, self._focus = [], uia, caret, focus
        self.paste_ok, self.press_ok = paste_ok, press_ok

    def focus(self, hwnd):
        self.calls.append(("focus", hwnd))
        return self._focus

    def uia_select(self, text):
        self.calls.append(("uia", text))
        return self._uia

    def caret(self, hwnd):
        return self._caret

    def press(self, combo, times=1):
        self.calls.append(("press", combo, times))
        return self.press_ok

    def paste(self, text, hwnd):
        self.calls.append(("paste", text, hwnd))
        return {"ok": self.paste_ok, "error": None if self.paste_ok else "blocked", "window": "Notepad"}

    def sleep(self, s):
        pass


class EditTyped(unittest.TestCase):
    def setUp(self):
        winput.forget_insert()
        winput.record_insert(1234, "Thanks, see you Monday.", "insert_text", "Notepad", caret=(55, 100, 20))

    def tearDown(self):
        winput.forget_insert()

    def test_uia_selection_first(self):
        ops = FakeOps(uia=True, caret=(55, 100, 20))
        res = winput.replace_inserted(winput.last_insert(), "Thank you!", ops)
        self.assertTrue(res["ok"])
        self.assertEqual(res["method"], "uia")
        self.assertEqual(ops.calls, [("focus", 1234), ("uia", "Thanks, see you Monday."),
                                     ("paste", "Thank you!", 1234)])

    def test_shift_left_when_caret_unmoved(self):
        ops = FakeOps(caret=(55, 100, 20))
        res = winput.replace_inserted(winput.last_insert(), "Thank you!", ops)
        self.assertEqual(res["method"], "shift_left")
        self.assertIn(("press", "shift+left", len("Thanks, see you Monday.")), ops.calls)
        self.assertEqual(ops.calls[-1], ("paste", "Thank you!", 1234))

    def test_undo_when_caret_moved_or_unknown(self):
        for caret in ((55, 140, 20), None):
            ops = FakeOps(caret=caret)
            res = winput.replace_inserted(winput.last_insert(), "Thank you!", ops)
            self.assertEqual(res["method"], "undo")
            self.assertIn(("press", "ctrl+z", 1), ops.calls)
            self.assertNotIn("shift+left", str(ops.calls))

    def test_units_count_line_breaks_once_and_surrogates_twice(self):
        self.assertEqual(winput.text_units("a\r\nb"), 3)
        self.assertEqual(winput.text_units("a😀"), 3)

    def test_failures(self):
        self.assertIn("front", winput.replace_inserted(winput.last_insert(), "x", FakeOps(focus=False))["error"])
        res = winput.replace_inserted(winput.last_insert(), "x", FakeOps(uia=True, paste_ok=False))
        self.assertFalse(res["ok"])
        self.assertIn("no text", winput.replace_inserted({}, "x", FakeOps())["error"])
        res = winput.replace_inserted(winput.last_insert(), "x", FakeOps(press_ok=False))
        self.assertIn("undo", res["error"])

    def test_tool_describe_enable_and_record(self):
        self.assertTrue(system_tools._typed_recently())
        card = system_tools.edit_describe({"new_text": "Thank you so much!"})
        self.assertIn("Before:\nThanks, see you Monday.", card)
        self.assertIn("After:\nThank you so much!", card)
        self.assertIn("Notepad", card)
        hint = system_tools.edit_hint()
        self.assertIn("edit_typed", hint)
        self.assertIn("Thanks, see you Monday.", hint)
        out = system_tools.edit_typed({"new_text": "Thank you so much!"}, {}, ops=FakeOps(uia=True))
        self.assertTrue(out.startswith("replaced"), out)
        rec = winput.last_insert()
        self.assertEqual((rec["text"], rec["method"], rec["hwnd"]), ("Thank you so much!", "edit_typed", 1234))
        self.assertTrue(system_tools.edit_typed({"new_text": ""}, {}).startswith("error"))
        winput.forget_insert()
        self.assertFalse(system_tools._typed_recently())
        self.assertEqual(system_tools.edit_hint(), "")
        self.assertIn("insert_text", system_tools.edit_typed({"new_text": "x"}, {}, ops=FakeOps()))

    def test_old_inserts_expire(self):
        with mock.patch.object(winput.time, "time", return_value=time.time() + system_tools.EDIT_MAX_AGE_S + 5):
            self.assertEqual(winput.last_insert(system_tools.EDIT_MAX_AGE_S), {})

    def test_registered_as_ask_with_not_now(self):
        app = mock.Mock()
        app.tools = ToolRegistry(app)
        app.cfg = {}
        system_tools.setup(app)
        t = app.tools.tools["edit_typed"]
        self.assertEqual(t.risk, "ask")
        self.assertTrue(app.tools._can_later(t))
        self.assertTrue(app.tools._can_later(app.tools.tools["insert_text"]))
        self.assertFalse(app.tools._can_later(app.tools.tools["shell_exec"]))


# ================================================================================================ 3. drawings
class Drawings(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        qInstallMessageHandler(_handler)
        cls.qt = make_qt_app()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        pump(20)
        self.tmp.cleanup()

    def test_normalize(self):
        out = normalize_marks([{"type": "ring", "x": "500.04", "y": 300, "r": 40, "snapped": True},
                               {"type": "point", "x": 1, "y": 2, "frame": [1, 2, 3, 4]}, {"x": 1}, "junk",
                               {"type": "note", "x": 1, "y": 2, "text": "n" * 200}])
        self.assertEqual(out[0], {"type": "ring", "x": 500.0, "y": 300.0, "r": 40.0})
        self.assertEqual(out[1]["frame"], [1.0, 2.0, 3.0, 4.0])
        self.assertEqual(len(out), 3)
        self.assertEqual(len(out[2]["text"]), 60)

    def test_turn_keeps_its_drawing(self):
        with mock.patch.object(M.capture, "grab", real_grab):
            app = make_turn_app(self.tmp.name, FakeProvider([
                'SAY: Click Save.\nMARK: {"type":"ring","x":868,"y":833,"r":70}\n'
                'MARK: {"type":"arrow","x1":600,"y1":600,"x2":800,"y2":800}\n']))
            app.turn("Where do I save?", stt_s=0.2)
        reply = app.chats.messages()[-1]
        self.assertEqual(reply["marks"], 2)
        d = reply["drawing"]
        self.assertEqual([m["type"] for m in d["marks"]], ["ring", "arrow"])
        img = Path(self.tmp.name) / d["image"]
        self.assertTrue(img.exists())
        self.assertTrue(img.parent.name == "img" and img.suffix == ".jpg")
        with Image.open(img) as im:
            self.assertEqual(im.size, (480, 270))
        self.assertEqual((d["w"], d["h"]), (480, 270))
        # it survives a reload, and deleting the conversation deletes the picture
        sid = app.chats.session["id"]
        store2 = ChatStore(app, Path(self.tmp.name))
        self.assertTrue(store2.open_session(sid))
        self.assertEqual(store2.messages()[-1]["drawing"]["image"], d["image"])
        url = ChatBackend(app, store2).messages.get(1)["imageUrl"]
        self.assertTrue(url.startswith("file:///") and url.endswith(".jpg"))
        store2.delete_session(sid)
        self.assertFalse(img.exists())

    def test_bad_image_or_no_folder_keeps_marks_only(self):
        store = ChatStore(make_app(), Path(self.tmp.name))
        store.handle("user", turn=1, text="q")
        store.handle("marks", turn=1, count=1, marks=[{"type": "box", "x": 1, "y": 2, "w": 3, "h": 4}], image="b64")
        d = store.messages()[-1]["drawing"]
        self.assertEqual(d["image"], "")
        self.assertEqual(d["marks"][0]["type"], "box")
        mem = ChatStore(make_app(), None)
        mem.handle("user", turn=1, text="q")
        mem.handle("marks", turn=1, count=1, marks=[{"type": "ring", "x": 1, "y": 2}], image=jpeg_b64())
        self.assertEqual(mem.messages()[-1]["drawing"]["image"], "")
        mem.handle("marks", turn=1, count=2)  # the old form (no marks) still works
        self.assertEqual(mem.messages()[-1]["marks"], 2)

    def test_chat_page_renders_pills_card_and_viewer(self):
        MESSAGES.clear()
        app = make_app()
        app.cfg.setdefault("chat", {})["next_steps"] = True   # the pills are off by default
        app.chats.folder = Path(self.tmp.name)
        shell = create_shell(app, native=False)
        win = shell.main
        win.resize(1100, 720)
        win.show()
        app.open_page("chat")
        pump(200)
        app.chat("user", turn=5, text="Where do I save?", source="voice")
        app.chat("say", turn=5, text="Use the blue Save button.")
        marks = [{"type": t, "x": 500, "y": 500, "r": 40, "w": 100, "h": 50, "x1": 1, "y1": 2, "x2": 300, "y2": 400,
                  "text": "hi"} for t in ("ring", "box", "highlight", "arrow", "point", "text", "note", "button",
                                          "chart")]
        app.chat("marks", turn=5, count=len(marks), marks=marks, image=jpeg_b64())
        app.chat("end", turn=5, total=1.0)
        app.chat("next", turn=5, items=["Save as PDF", "What's the shortcut?"])
        pump(600)
        card = [c for c in find_items(win.contentItem(), "drawingCard") if c.isVisible()]
        self.assertEqual(len(card), 1)
        self.assertGreater(card[0].height(), 100)
        pills = [c for c in find_items(win.contentItem(), "nextSteps") if c.isVisible()]
        self.assertEqual(len(pills), 1)
        asked = []
        app.ask = lambda text, typed=False: asked.append(text)
        app.pages.backend("chat").send("Save as PDF")
        self.assertEqual(asked, ["Save as PDF"])
        viewer = win.findChild(QQuickItem, "drawingViewer")
        viewer.setProperty("drawing", app.chats.messages()[-1]["drawing"])
        viewer.setProperty("open", True)
        pump(300)
        self.assertTrue(viewer.isVisible())
        win.grabWindow()
        self.assertEqual(MESSAGES, [])
        shell.close()


# ================================================================================================ 4. Not now
class FakeConsentApp:
    def __init__(self, verdicts):
        self.verdicts = list(verdicts)
        self.asked = []
        self.cfg = {}

    def consent(self, title, detail, allow_label="Allow", can_always=True, can_later=None, later_key=None):
        # what merope.main.App.consent does with the registry's scope
        reg = self.tools
        key = later_key or reg.later_scope()
        if key and reg.blocked_until(key):
            reg.note_not_now(key, reg.blocked_until(key))
            return "notnow"
        self.asked.append((title, key))
        v = self.verdicts.pop(0)
        if v == "notnow":
            reg.note_not_now(key)
        return v

    def save_config(self):
        pass


class NotNow(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = make_qt_app()

    def make(self, verdicts):
        app = FakeConsentApp(verdicts)
        app.tools = reg = ToolRegistry(app)
        clock = Clock()
        reg.clock = clock
        ran = []
        reg.register(Tool("insert_text", "type", "{}", "ask", lambda a, c: ran.append(1) or "pasted"))
        reg.register(Tool("shell_exec", "run", "{}", "ask", lambda a, c: "ran"))

        def start_job(a, c):  # like jobs.start_job: a safe tool that asks inside
            v = app.consent("Start a background job", "task")
            return "ok: started" if v in ("allow", "always") else "error: the user did not allow this job"
        reg.register(Tool("start_job", "job", "{}", "safe", start_job))
        return app, reg, clock, ran

    def test_blocks_for_30_minutes_then_asks_again(self):
        app, reg, clock, ran = self.make(["notnow", "allow"])
        out = reg.run({"name": "insert_text", "args": {}}, {})
        until = datetime.fromtimestamp(clock.t + NOT_NOW_S).strftime("%H:%M")
        self.assertEqual(out, f"error: the user said not now; try again after {until}")
        self.assertEqual(reg.run({"name": "insert_text", "args": {}}, {}), out)  # no second card
        self.assertEqual(len(app.asked), 1)
        self.assertEqual(ran, [])
        clock.t += NOT_NOW_S - 1
        self.assertTrue(reg.blocked_until("insert_text"))
        clock.t += 2
        self.assertEqual(reg.run({"name": "insert_text", "args": {}}, {}), "pasted")
        self.assertEqual(len(app.asked), 2)

    def test_other_tools_unaffected_and_deny_does_not_block(self):
        app, reg, clock, ran = self.make(["deny", "allow"])
        self.assertEqual(reg.run({"name": "insert_text", "args": {}}, {}), "error: the user did not allow this")
        self.assertIsNone(reg.blocked_until("insert_text"))
        self.assertEqual(reg.run({"name": "insert_text", "args": {}}, {}), "pasted")

    def test_card_inside_a_tool_blocks_that_tool(self):
        app, reg, clock, ran = self.make(["notnow"])
        out = reg.run({"name": "start_job", "args": {}}, {})
        self.assertTrue(out.startswith("error: the user said not now; try again after"), out)
        self.assertEqual(app.asked, [("Start a background job", "start_job")])
        self.assertTrue(reg.run({"name": "start_job", "args": {}}, {}).startswith("error: the user said not now"))
        self.assertEqual(len(app.asked), 1)
        self.assertIsNone(reg.later_scope())  # the scope ends with the tool

    def test_real_app_consent_and_queue(self):
        app = make_app()
        app.tools = ToolRegistry(app)
        app.earcon = lambda name: None
        clock = Clock(time.time())
        app.tools.clock = clock
        res = {}
        # a card with an explicit key (a job's computer-use request)
        t = threading.Thread(target=lambda: res.update(v=M.App.consent(app, "Job wants the computer", "d",
                                                                      later_key="job:abc:computer")))
        t.start()
        pump(until=lambda: app.consents.count > 0)
        self.assertTrue(app.consents.current["canLater"])
        app.consents.answer(app.consents.current["id"], "notnow")
        t.join(5)
        self.assertEqual(res["v"], "notnow")
        self.assertTrue(app.tools.blocked_until("job:abc:computer"))
        # blocked: answered at once, no card
        self.assertEqual(M.App.consent(app, "Job wants the computer", "d", later_key="job:abc:computer"), "notnow")
        self.assertEqual(app.consents.count, 0)
        # a card that doesn't offer Not now can't be answered with it
        t = threading.Thread(target=lambda: res.update(v=M.App.consent(app, "Plain", "d")))
        t.start()
        pump(until=lambda: app.consents.count > 0)
        self.assertFalse(app.consents.current["canLater"])
        app.consents.answer(app.consents.current["id"], "notnow")
        t.join(5)
        self.assertEqual(res["v"], "deny")

    def test_consent_card_shows_not_now(self):
        MESSAGES.clear()
        qInstallMessageHandler(_handler)
        app = make_app()
        shell = create_shell(app, native=False)
        app.consents._push({"id": "n1", "title": "Merope wants to use insert_text", "detail": "Type this?",
                            "allowLabel": "Allow", "canAlways": True, "canLater": True})
        pump(300)
        btn = shell.consent.findChild(QQuickItem, "notNow")
        self.assertIsNotNone(btn)
        self.assertTrue(btn.isVisible())
        app.consents.answer("n1", "deny")
        app.consents._push({"id": "n2", "title": "Run", "detail": "x", "allowLabel": "Allow", "canAlways": True,
                            "canLater": False})
        pump(200)
        self.assertFalse(shell.consent.findChild(QQuickItem, "notNow").isVisible())
        app.consents.deny_all()
        self.assertEqual(MESSAGES, [])
        shell.close()


# ================================================================================================ 5. follow-ups
class FollowUpScreenshot(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.tmp.cleanup()

    def test_with_screen(self):
        app = mock.Mock(cfg={})
        text = followup.with_screen(app, self.tmp.name, "  Use the second one  ", grab=lambda a: b"\xff\xd8jpeg")
        files = list((Path(self.tmp.name) / "input").glob("screen-*.jpg"))
        self.assertEqual(len(files), 1)
        self.assertEqual(files[0].read_bytes(), b"\xff\xd8jpeg")
        self.assertTrue(text.startswith("Use the second one\n\n"))
        self.assertIn(str(Path("input") / files[0].name), text)
        # a second follow-up in the same second gets its own file
        followup.with_screen(app, self.tmp.name, "again", grab=lambda a: b"x")
        self.assertEqual(len(list((Path(self.tmp.name) / "input").glob("screen-*.jpg"))), 2)

    def test_off_or_failed_capture_sends_text_alone(self):
        off = mock.Mock(cfg={"jobs": {"followup_screenshot": False}})
        self.assertEqual(followup.with_screen(off, self.tmp.name, "hi", grab=lambda a: b"x"), "hi")
        self.assertEqual(followup.with_screen(mock.Mock(cfg={}), self.tmp.name, "hi", grab=lambda a: None), "hi")

        def boom(a):
            raise OSError("no screen")
        self.assertEqual(followup.with_screen(mock.Mock(cfg={}), self.tmp.name, "hi", grab=boom), "hi")

    def test_grab_jpeg_hides_merope(self):
        entered = []

        class Guard:
            def __enter__(self):
                entered.append(1)

            def __exit__(self, *a):
                return False
        app = mock.Mock(cfg={}, capture_guard=Guard)
        with mock.patch.object(capture, "grab", real_grab):
            data = followup.grab_jpeg(app)
        self.assertEqual(entered, [1])
        self.assertTrue(data.startswith(b"\xff\xd8"))

    def test_job_answer_attaches_screen(self):
        from merope import jobs
        app = mock.Mock()
        app.cfg = {}
        mgr = jobs.JobManager(app, "claude", Path(self.tmp.name))
        job = mgr.store.create("research", "Research", Path(self.tmp.name))
        mgr.store.update(job["id"], session_id="s1", state="NeedsYou", ask="Which one?")
        mgr.pump = lambda: None
        with mock.patch.object(followup, "grab_jpeg", lambda a: b"\xff\xd8shot"):
            out = mgr.answer(job["id"], "The one on my screen")
        self.assertTrue(out.startswith("ok"), out)
        prompt = mgr.pending[job["id"]]
        self.assertTrue(prompt.startswith("The one on my screen"))
        shots = list((Path(job["folder"]) / "input").glob("screen-*.jpg"))
        self.assertEqual(len(shots), 1)
        self.assertIn(shots[0].name, prompt)


if __name__ == "__main__":
    unittest.main()
