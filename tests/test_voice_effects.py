"""Voice-turn sends (WhatsApp / email macros, use_api connectors such as Telegram) write the effects ledger, so the
same voice command after a crash asks first instead of sending twice. Made-up chats, addresses and text only."""
import os
import sys
import tempfile
import unittest
from email.message import EmailMessage
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from merope import capabilities as C  # noqa: E402
from merope import effects as E  # noqa: E402
from merope import macros as M  # noqa: E402
from merope import permits as P  # noqa: E402
from merope.macros import mail as ML  # noqa: E402
from merope.macros import whatsapp as W  # noqa: E402

GONE_PID = 999_999_991          # no such process: a row it left "running" is a crash in the middle of a send


class App:
    def __init__(self, answers=("allow",)):
        self.answers = list(answers)
        self.cards = []

    def consent(self, title, detail="", **_kw):
        self.cards.append(title)
        return self.answers.pop(0) if self.answers else "deny"


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Path(self.tmp.name)
        P.use_folder(self.d / "permits")            # the voice ledger goes beside it: <tmp>/voice_effects
        os.environ.pop(E.ENV_DIR, None)

    def tearDown(self):
        P.use_folder(None)
        self.tmp.cleanup()

    def led(self):
        led = E.voice_ledger()
        self.assertEqual(led.folder, self.d / E.VOICE_DIR)
        return led

    def crashed(self, tool, inp):
        """Leave the row a crash leaves: "before" written, then the process died."""
        self.led().before(tool, inp, "send", run=GONE_PID, via="voice")


class Ledger(Base):
    def test_begin_and_end_write_before_and_after(self):
        inp = {"chat": "dana example", "text": "See you at 6"}
        k, why = E.voice_begin(W.TEXT_TOOL, inp, "send")
        self.assertIsNone(why)
        self.assertEqual(self.led().status(W.TEXT_TOOL, inp), "running")
        E.voice_end(k, True, "seen in the chat")
        self.assertEqual(self.led().status(W.TEXT_TOOL, inp), "done")

    def test_a_normal_repeat_does_not_ask(self):
        inp = {"chat": "dana example", "text": "See you at 6"}
        k, _ = E.voice_begin(W.TEXT_TOOL, inp, "send")
        E.voice_end(k, True)
        asked = []
        k2, why = E.voice_begin(W.TEXT_TOOL, inp, "send", ask=lambda q: asked.append(q) or True)
        self.assertTrue(k2)
        self.assertIsNone(why)
        self.assertEqual(asked, [])

    def test_a_send_left_running_by_a_dead_process_asks(self):
        inp = {"chat": "dana example", "text": "See you at 6"}
        self.crashed(W.TEXT_TOOL, inp)
        k, why = E.voice_begin(W.TEXT_TOOL, inp, "send", ask=lambda q: False)
        self.assertIsNone(k)
        self.assertIn("may already have gone out", why)
        asked = []
        k, why = E.voice_begin(W.TEXT_TOOL, inp, "send", ask=lambda q: asked.append(q) or True)
        self.assertTrue(k)
        self.assertIn("I stopped before I could tell", asked[0])
        self.assertEqual(self.led().status(W.TEXT_TOOL, inp), "running")

    def test_still_running_in_this_process_is_not_a_crash(self):
        inp = {"chat": "dana example", "text": "See you at 6"}
        self.led().before(W.TEXT_TOOL, inp, "send", run=os.getpid())
        self.assertIsNone(E.voice_pending(self.led(), W.TEXT_TOOL, inp))

    def test_inside_a_job_the_jobs_ledger_is_used_instead(self):
        os.environ[E.ENV_DIR] = str(self.d)
        try:
            self.assertIsNone(E.voice_ledger())
            self.assertEqual(E.voice_begin(W.TEXT_TOOL, {"chat": "x", "text": "y"}, "send"), (None, None))
        finally:
            os.environ.pop(E.ENV_DIR, None)


class WhatsApp(Base):
    def test_approve_after_a_crash_asks_even_with_the_request_as_approval(self):
        pargs = W.permit_args("Dana Example", "See you at 6")
        self.crashed(W.TEXT_TOOL, pargs)
        app = App(["deny"])
        ok, how = W.approve(M.Ctx(app), W.TEXT_TOOL, pargs, "Dana Example", "Send this to Dana Example?",
                            "text", "your request is the approval")
        self.assertFalse(ok)
        self.assertIn("I may already have sent this to Dana Example", app.cards[0])
        self.assertEqual(self.led().status(W.TEXT_TOOL, pargs), "running")     # still unresolved

    def test_yes_then_spend_and_end_records_the_new_send(self):
        pargs = W.permit_args("Dana Example", "See you at 6")
        self.crashed(W.TEXT_TOOL, pargs)
        ctx = M.Ctx(App(["allow"]))
        ok, _ = W.approve(ctx, W.TEXT_TOOL, pargs, "Dana Example", "Send this?", "text", "")
        self.assertTrue(ok)
        self.assertTrue(W.spend(ctx, W.TEXT_TOOL, pargs))
        self.assertEqual(self.led().status(W.TEXT_TOOL, pargs), "running")
        W.effect_end(ctx, True, "seen in the chat")
        self.assertEqual(self.led().status(W.TEXT_TOOL, pargs), "done")

    def test_pressed_send_but_unconfirmed_is_unknown_and_asks_next_time(self):
        pargs = W.permit_args("Dana Example", "See you at 6")
        ctx = M.Ctx(App(["allow"]))
        W.approve(ctx, W.TEXT_TOOL, pargs, "Dana Example", "Send this?", "text", "")
        W.spend(ctx, W.TEXT_TOOL, pargs)
        W._ledgered(ctx, M.failed("couldn't see it", pressed_send=True))
        self.assertEqual(self.led().status(W.TEXT_TOOL, pargs), "unknown")
        app = App(["deny"])
        W.approve(M.Ctx(app), W.TEXT_TOOL, pargs, "Dana Example", "Send this?", "text", "your request")
        self.assertIn("I may already have sent this", app.cards[0])

    def test_a_clean_failure_does_not_ask_next_time(self):
        pargs = W.permit_args("Dana Example", "See you at 6")
        ctx = M.Ctx(App(["allow"]))
        W.approve(ctx, W.TEXT_TOOL, pargs, "Dana Example", "Send this?", "text", "")
        W.spend(ctx, W.TEXT_TOOL, pargs)
        W._ledgered(ctx, M.failed("WhatsApp isn't open"))
        self.assertEqual(self.led().status(W.TEXT_TOOL, pargs), "failed")
        self.assertIsNone(E.voice_pending(self.led(), W.TEXT_TOOL, pargs))


class FakeMail:
    sent = []

    def compose(self, to, subject, body, cc="", in_reply_to=""):
        m = EmailMessage()
        m["To"], m["Subject"] = to, subject
        m.set_content(body)
        return m

    def draft(self, msg):
        pass

    def send(self, msg):
        FakeMail.sent.append(msg["To"])


class Mail(Base):
    def setUp(self):
        super().setUp()
        FakeMail.sent = []
        ML._mail_factory = FakeMail
        self.f = self.d / "report.txt"
        self.f.write_text("made-up report", encoding="utf-8")

    def tearDown(self):
        ML._mail_factory = None
        super().tearDown()

    def args(self):
        return {"to": "dana@example.com", "path": str(self.f), "send": True, "subject": "Report", "body": "Hi"}

    def test_send_is_recorded_and_a_crash_repeat_asks_first(self):
        r = ML.a_send_with_attachment(M.Ctx(App(), "send the report to dana"), self.args())
        self.assertTrue(r["ok"], r)
        self.assertEqual([e["status"] for e in self.led().state().values()], ["done"])
        # a crash in the middle of the next identical send, then the same voice command
        pargs = {"to": "dana@example.com", "subject": "Report", "file": str(self.f.resolve()), "body": "Hi", "cc": ""}
        self.led().resolve(E.key(ML.TOOL, pargs), False)
        self.crashed(ML.TOOL, pargs)
        app = App(["deny"])
        r = ML.a_send_with_attachment(M.Ctx(app, "send the report to dana"), self.args())
        self.assertFalse(r["ok"])
        self.assertIn("I may already have sent this", app.cards[0])
        self.assertEqual(FakeMail.sent, ["dana@example.com"])


class UseApi(Base):
    def caps(self, app):
        caps = C.Capabilities.__new__(C.Capabilities)
        caps.app = app
        caps.calls = []
        caps.is_read = lambda a: False
        caps.call = lambda s, t, a: caps.calls.append((s, t)) or f"OK {s}.{t}: sent"
        return caps

    def test_telegram_send_is_recorded_and_a_crash_repeat_asks(self):
        a = {"chat_id": "made-up-42", "text": "on my way"}
        caps = self.caps(App())
        self.assertTrue(caps.use({"server": "telegram", "tool": "send_message", "args": a}).startswith("OK"))
        self.assertEqual(self.led().status("telegram.send_message", a), "done")
        self.led().resolve(E.key("telegram.send_message", a), False)
        self.crashed("telegram.send_message", a)
        app = App(["deny"])
        caps = self.caps(app)
        out = caps.use({"server": "telegram", "tool": "send_message", "args": a})
        self.assertTrue(out.startswith("error: not sent"), out)
        self.assertEqual(caps.calls, [])
        self.assertEqual(app.cards, ["This may already have gone out"])

    def test_timeout_is_unknown(self):
        a = {"to": "dana@example.com", "subject": "hi"}
        caps = self.caps(App())
        caps.call = lambda s, t, x: f"error: {s}.{t} timed out after 60 s (no answer from the {s} server)."
        caps.use({"server": "gmail", "tool": "send_email", "args": a})
        self.assertEqual(self.led().status("gmail.send_email", a), "unknown")

    def test_reads_are_not_recorded(self):
        caps = self.caps(App())
        caps.use({"server": "telegram", "tool": "get_chats", "args": {}})
        self.assertEqual(self.led().rows(), [])


if __name__ == "__main__":
    unittest.main()
