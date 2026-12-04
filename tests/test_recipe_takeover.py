"""Take over and teach inside app recipes (merope/macros run() + takeover.Lead), and "never end on unclear":
WhatsApp asks (always with "I'll show you") instead of failing. Fakes only: no hooks, no real input, nothing sent.

    .venv\\Scripts\\python -m unittest tests.test_recipe_takeover -v
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from merope import macros as M  # noqa: E402
from merope import takeover as T  # noqa: E402
from merope.inputblock import InputBlocker  # noqa: E402
from merope.macros import whatsapp as W  # noqa: E402
from tests.test_macros_whatsapp import Base, FakeApp, FakeWhatsApp  # noqa: E402


class Clock:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t


class FakeBlocker:
    def __init__(self):
        self.on_user, self.leading, self.stopped = None, False, False

    def stop(self):
        self.stopped = True


class RecFx:
    def __init__(self):
        self.cmds = []

    def send(self, **cmd):
        self.cmds.append(cmd)

    def labels(self):
        return [c.get("label") for c in self.cmds if c.get("op") == "halo"]


def user_clicks(blocker, x=900, y=60):
    """The user's real click (the hook hands it to on_user; True = they lead now)."""
    for kind in ("mouse_down", "mouse_up"):
        if blocker.on_user(kind=kind, x=x, y=y):
            blocker.leading = True


def make_lead(on_tick=None):
    """A Lead on a fake clock: every sleep moves the clock 0.5 s (and may play the user via on_tick)."""
    clk, blocker = Clock(), FakeBlocker()
    watch = T.TakeoverWatch(clock=clk, locate=lambda x, y: {"name": "Sam Jones", "role": "DataItem"})
    state = {"ticks": 0}

    def tick(s):
        state["ticks"] += 1
        if on_tick:
            on_tick(state["ticks"])
        clk.t += 0.5
    lead = T.Lead(watch, blocker, demo_dir=tempfile.mkdtemp(), sleep=tick)
    return lead, blocker


class Asks:
    """app.asks for askuser.ask: scripted answers, questions kept."""

    def __init__(self, answers):
        self.answers = list(answers)
        self.asked = []

    def ask(self, question, options=(), cancelled=None, speak=True):
        self.asked.append((question, list(options)))
        return self.answers.pop(0) if self.answers else None


class AskingApp(FakeApp):
    def __init__(self, answers, verdicts=("allow",)):
        super().__init__(list(verdicts))
        self.asks = Asks(answers)
        self.fx = RecFx()


class Patched(Base):
    def setUp(self):
        super().setUp()
        self.alias_file = Path(tempfile.mkdtemp()) / "whatsapp_aliases.json"
        self._p = mock.patch.object(W, "_aliases_path", lambda: self.alias_file)
        self._p.start()

    def tearDown(self):
        self._p.stop()
        super().tearDown()

    def run_wa(self, p, app, action, args, lead=None, text=""):
        return M.run(app, {"app": "whatsapp", "action": action, "args": args}, {"text": text, "lead": lead}, p=p,
                     sleep=lambda s: None)


# ------------------------------------------------------------------------------------------- the generic pause
class PauseAndResume(unittest.TestCase):
    def test_user_input_pauses_idle_resumes_demo_saved(self):
        lead, blocker = make_lead()
        seen = []

        class Mod:
            NAME = "demo"

            @staticmethod
            def go(ctx, args):
                ctx.step("first step")
                user_clicks(blocker)                       # the user grabs the mouse mid-recipe
                blocker.on_user(kind="key_down", key="a")
                seen.append(ctx.wait(0.1))                 # pauses here until they're quiet ~4 s
                seen.append((lead.leading, lead.watch.clock()))
                ctx.step("second step")
                return M.finished(["ok"])
            ACTIONS = {"go": go}

        class App:
            fx = RecFx()
        with mock.patch.dict(M.REGISTRY, {"demo": Mod, "whatsapp": Mod}, clear=True):
            r = M.run(App, {"app": "demo", "action": "go"}, {"lead": lead}, p=mock.Mock(), sleep=lambda s: None)
        self.assertTrue(r["ok"], r)
        self.assertTrue(seen[0])                               # the recipe carried on
        self.assertFalse(seen[1][0])                           # the user no longer leads
        self.assertGreaterEqual(seen[1][1] - 100.0, T.IDLE_S)  # it waited the quiet time
        self.assertIn(T.LEAD_LABEL, App.fx.labels())           # halo: "You're leading — I'm watching"
        self.assertEqual(len(lead.demos), 1)
        self.assertTrue(lead.demos[0].name.startswith("demo-go-"), lead.demos[0].name)
        data = json.loads(Path(lead.demos[0]).read_text(encoding="utf-8"))
        self.assertEqual(data["source"], "takeover")
        self.assertIn("click 'Sam Jones'", data["summary"])
        self.assertTrue(r["taught"])
        self.assertIn("the user took over", "\n".join(r["evidence"]))
        self.assertFalse(blocker.leading)

    def test_watch_only_hook_never_blocks(self):
        b = InputBlocker(watch_only=True)
        self.assertEqual(b.decide_key(0x41, 0, True), "pass")
        self.assertEqual(b.decide_key(0x1B, 0, True), "pass")   # Esc isn't swallowed either
        self.assertEqual(b.decide_mouse(0), "pass")
        self.assertEqual(InputBlocker().decide_mouse(0), "block")


# ------------------------------------------------------------------------------------------- WhatsApp
class UserOpensChat(Patched):
    def test_user_opens_the_chat_and_the_send_goes_on_to_consent(self):
        lead, blocker = make_lead()

        class WA(FakeWhatsApp):
            def ax_set_value(s, el, text):
                ok = super().ax_set_value(el, text)
                if text and s.open is None:         # while she searches, the user clicks the chat themselves
                    user_clicks(blocker)
                    s.search, s.open = "", "Sam Jones"
                return ok
        p, app = WA(chats=("Sam Jones",)), FakeApp(["allow"])
        r = self.run_wa(p, app, "send_text", {"chat": "Sammy", "text": "on my way"}, lead=lead)
        self.assertTrue(r["ok"], r)
        self.assertEqual(p.sent, [("Sam Jones", "text:on my way")])
        self.assertEqual(app.asked, ["Send this to Sam Jones?"])          # the usual consent
        self.assertIn("you opened 'Sam Jones' yourself", "\n".join(r["evidence"]))
        self.assertEqual(json.loads(self.alias_file.read_text(encoding="utf-8")), {"sammy": "Sam Jones"})
        self.assertEqual(len(lead.demos), 1)
        self.assertTrue(lead.demos[0].name.startswith("whatsapp-send_text-"), lead.demos[0].name)


class ShowMe(Patched):
    def test_ill_show_you_enters_watch_mode(self):
        p = FakeWhatsApp(chats=("Sam Jones",))
        played = {}

        def user(tick):                 # a few ticks after "I'll show you", the user opens the chat
            if tick == 3 and not played:
                played["x"] = True
                user_clicks(blocker)
                p.search, p.open = "", "Sam Jones"
        lead, blocker = make_lead(user)
        app = AskingApp([T.SHOW_ME])
        r = self.run_wa(p, app, "send_text", {"chat": "Sammy", "text": "on my way"}, lead=lead)
        self.assertTrue(r["ok"], r)
        q, opts = app.asks.asked[0]
        self.assertIn("can't find", q)
        self.assertEqual(opts[-1], T.SHOW_ME)
        self.assertIn(T.LEAD_LABEL, app.fx.labels())                     # watch mode
        self.assertEqual(p.sent, [("Sam Jones", "text:on my way")])
        self.assertEqual(app.asked, ["Send this to Sam Jones?"])
        self.assertEqual(json.loads(self.alias_file.read_text(encoding="utf-8")), {"sammy": "Sam Jones"})

    def test_show_me_without_a_hook_waits_for_done(self):
        p = FakeWhatsApp(chats=("Sam Jones",))

        class Ask(Asks):
            def ask(s, question, options=(), cancelled=None, speak=True):
                if options == ["Done"]:      # "Go ahead, I'm watching. Tell me when you're done."
                    p.open = "Sam Jones"
                return super().ask(question, options, cancelled, speak)
        app = AskingApp([])
        app.asks = Ask([T.SHOW_ME, "Done"])
        r = self.run_wa(p, app, "open_chat", {"chat": "Sammy"})
        self.assertTrue(r["ok"], r)
        self.assertIn("Sam Jones", r["detail"])


class AskUserTool(unittest.TestCase):
    def test_model_question_answered_show_me_watches(self):
        from merope import askuser

        def user(tick):
            if tick == 2:
                user_clicks(blocker)
        lead, blocker = make_lead(user)
        app = AskingApp([T.SHOW_ME])
        with mock.patch.object(T.Lead, "watching", lambda *a, **k: lead):
            out = askuser._tool({"question": "Which file?", "options": ["a.pdf", T.SHOW_ME]}, {"app": app})
        self.assertIn("showed you the way", out)
        self.assertIn(T.LEAD_LABEL, app.fx.labels())
        self.assertTrue(blocker.stopped)
        self.assertEqual(len(lead.demos), 1)


class NotFoundAsks(Patched):
    def test_not_found_chat_asks_instead_of_failing(self):
        p, app = FakeWhatsApp(chats=("Sam Jones",)), AskingApp(["Sam Jones"])
        r = self.run_wa(p, app, "send_text", {"chat": "Sammy", "text": "on my way"})
        self.assertTrue(r["ok"], r)
        self.assertIn("can't find a WhatsApp chat called Sammy", app.asks.asked[0][0])
        self.assertIn(T.SHOW_ME, app.asks.asked[0][1])
        self.assertEqual(p.sent, [("Sam Jones", "text:on my way")])
        self.assertEqual(json.loads(self.alias_file.read_text(encoding="utf-8")), {"sammy": "Sam Jones"})

    def test_ambiguous_chat_offers_show_me(self):
        p, app = FakeWhatsApp(chats=("Team Alpha", "Team Beta")), AskingApp(["Team Beta"])
        r = self.run_wa(p, app, "open_chat", {"chat": "Team"})
        self.assertTrue(r["ok"], r)
        self.assertEqual(app.asks.asked[0][1], ["Team Alpha", "Team Beta", T.SHOW_ME])
        self.assertEqual(p.open, "Team Beta")

    def test_no_still_ends(self):
        p, app = FakeWhatsApp(chats=("Sam Jones",)), AskingApp(["no"])
        r = self.run_wa(p, app, "send_text", {"chat": "Sammy", "text": "on my way"})
        self.assertFalse(r["ok"])
        self.assertEqual(r["ending"], "UserTookOver")
        self.assertEqual(p.sent, [])

    def test_unfinished_result_tells_the_model_to_ask(self):
        p, app = FakeWhatsApp(chats=("Sam Jones",)), FakeApp()      # nobody to ask here: it comes back unfinished
        r = self.run_wa(p, app, "open_chat", {"chat": "Sammy"})
        self.assertFalse(r["ok"])
        txt = M.format_result("whatsapp", "open_chat", r)
        self.assertIn("ask_user", txt)
        self.assertIn("I'll show you", txt)
        self.assertNotIn("Tell the user it isn't done", txt)
        r = M.failed("not sent: you didn't allow it", ending="SafetyStop")    # a real no still ends
        self.assertIn("Tell the user it isn't done", M.format_result("whatsapp", "send_text", r))


if __name__ == "__main__":
    unittest.main()
