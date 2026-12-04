"""Merope and Atlas (builder V): switching, shared history, asides, mood, quiet mode and chatter. Offscreen, fakes only
(no model, speaker, overlay or network); nothing is written to config.json or data/.

    .venv\\Scripts\\python -m unittest tests.test_companions -v
"""
import datetime as dt
import os
import random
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

from merope import companions as C  # noqa: E402
from merope import main as M  # noqa: E402
from merope import proactive, protocol  # noqa: E402
from merope.ui import make_qt_app  # noqa: E402
from merope.ui.chat import history_from  # noqa: E402

from tests.test_ui_chat import FakeProvider, fake_grab, make_turn_app, pump  # noqa: E402


class VoiceSpeaker:
    """Records (text, voice, speed); on_start at once."""

    def __init__(self):
        self.said = []
        self.kokoro, self.desc = object(), "kokoro (test)"

    def say(self, text, on_start=None, voice=None, speed=None):
        self.said.append((text, voice, speed))
        if on_start:
            on_start()

    def after_all(self, cb):
        cb()

    def interrupt(self):
        pass


class Clock:
    def __init__(self, t=None):
        self.t = t if t is not None else dt.datetime(2026, 11, 28, 15, 0).timestamp()

    def __call__(self):
        return self.t


class FakeApp:
    def __init__(self, clock=None):
        self.cfg = {"tts": {"kokoro_voice": "af_heart"}}
        self.history = []
        self.last_activity = 0.0
        self.idle = True
        self.spoken = []
        self.replies = []
        self.prompts = []
        self.saved = 0

    def is_idle(self):
        return self.idle

    def save_config(self):
        self.saved += 1

    def complete(self, system, text, max_chars=0):
        self.prompts.append((system, text))
        return self.replies.pop(0) if self.replies else "PASS"

    def speak(self, text, marks=(), who=None):
        self.spoken.append((who, text))


def comp_for(clock=None, **cfg):
    app = FakeApp()
    app.cfg["companions"] = dict(cfg)
    c = C.Companions(app, clock=clock or Clock(), rng=random.Random(4))
    app.companions = c
    return app, c


# ================================================================================================ parsing
class Parsing(unittest.TestCase):
    def test_address_phrases(self):
        cases = {"Atlas, what do you think?": "atlas", "hey atlas can you check this": None,
                 "Hey Atlas, look at this": "atlas", "talk to Atlas": "atlas", "let me talk to Merope": "merope",
                 "can I speak with your brother": "atlas", "switch back to merope please": "merope",
                 "what do both of you think?": "both", "you two, settle this": "both",
                 "Merope: open my mail": "merope", "what's the weather": None, "the atlas of the world": None,
                 "atlus, are you there": "atlas"}
        for text, want in cases.items():
            self.assertEqual(C.parse_address(text), want, text)

    def test_quiet_phrases(self):
        now = dt.datetime(2026, 11, 28, 15, 0)
        q = C.parse_quiet("shut up for an hour", now)
        self.assertEqual(q[0], "quiet")
        self.assertAlmostEqual(q[1], (now + dt.timedelta(hours=1)).timestamp())
        self.assertAlmostEqual(C.parse_quiet("be quiet for 20 minutes", now)[1],
                               (now + dt.timedelta(minutes=20)).timestamp())
        self.assertAlmostEqual(C.parse_quiet("quiet until tomorrow", now)[1],
                               dt.datetime(2026, 11, 29, 7, 0).timestamp())
        self.assertAlmostEqual(C.parse_quiet("don't talk until 5 pm", now)[1],
                               dt.datetime(2026, 11, 28, 17, 0).timestamp())
        self.assertAlmostEqual(C.parse_quiet("stay quiet until 4", now)[1],
                               dt.datetime(2026, 11, 28, 16, 0).timestamp())
        self.assertAlmostEqual(C.parse_quiet("give me some quiet for half an hour", now)[1],
                               (now + dt.timedelta(minutes=30)).timestamp())
        self.assertEqual(C.parse_quiet("shut up", now)[0], "quiet")
        self.assertIsNone(C.parse_quiet("shut up, that is the funniest thing I have heard all week", now))
        self.assertEqual(C.parse_quiet("you can talk again", now), ("talk", None))
        self.assertEqual(C.parse_quiet("ok, unmute yourselves", now), ("talk", None))
        self.assertIsNone(C.parse_quiet("what's on my screen", now))

    def test_protocol_aside_and_mood(self):
        p = protocol.LineParser()
        ev = p.feed("SAY: Here it is.\nASIDE Atlas: Check the logs first.\nASIDE (Merope): fine\nMOOD: Playful\n")
        self.assertEqual(ev, [("say", "Here it is."), ("aside", {"who": "Atlas", "text": "Check the logs first."}),
                              ("aside", {"who": "Merope", "text": "fine"}), ("mood", "playful")])
        sysp = protocol.system_for("pixels", first_line="You are Atlas, Merope's big brother.")
        self.assertTrue(sysp.startswith("You are Atlas"))
        self.assertNotIn("You are Merope", sysp)
        self.assertTrue(protocol.system_for("pixels").startswith("You are Merope"))

    def test_calm(self):
        self.assertEqual(C.calm("Morning!! Coffee time \U0001F600"), "Morning. Coffee time")


# ================================================================================================ the pair
class Pair(unittest.TestCase):
    def test_atlas_is_his_own_persona(self):
        app, c = comp_for()
        a = c.persona("atlas")
        self.assertEqual((a["name"], a["voice"], a["color"]), ("Atlas", "am_michael", C.ATLAS_COLOR))
        self.assertGreater(a["speed"], 1.0)      # the user wants Atlas fast
        self.assertIsNone(c.persona("merope")["voice"])  # Merope: the Speaker's default voice
        app.cfg["jobs"] = {"cast": {"code": {"name": "Nope"}}}          # the code agent no longer renames him
        self.assertEqual(c.persona("atlas")["name"], "Atlas")
        app.cfg["companions"] = {"atlas": {"name": "Orion", "voice": "am_onyx"}}
        a = c.persona("atlas")
        self.assertEqual((a["name"], a["voice"]), ("Orion", "am_onyx"))
        self.assertEqual(c.key_for("orion"), "atlas")
        self.assertEqual(C.parse_address("talk to Orion", c.aliases()), "atlas")
        self.assertEqual(c.names(), [("merope", "Merope"), ("atlas", "Orion")])

    def test_switch_api_and_events(self):
        app, c = comp_for()
        seen = []
        c.listeners.append(lambda: seen.append(c.active))
        self.assertTrue(c.switch("Atlas"))
        self.assertEqual(c.active, "atlas")
        self.assertFalse(c.switch("atlas"))
        self.assertTrue(c.switch("both"))
        self.assertEqual(c.lead(), "merope")
        self.assertFalse(c.switch("nobody"))
        self.assertEqual(seen, ["atlas", "both"])
        self.assertEqual(app.saved, 0, "in memory until setup(): never writes config.json")

    def test_mood_adapts_prompt(self):
        clock = Clock()
        app, c = comp_for(clock, banter="normal")
        c.begin_turn("hello")
        self.assertIn("ASIDE Atlas", c.prompt_block())
        c.begin_turn("ugh the deadline is in an hour and nothing works")
        self.assertEqual(c.mood.current(), "stressed")
        block = c.prompt_block()
        self.assertIn(C.MOOD_LINES["stressed"], block)
        self.assertNotIn("ASIDE Atlas", block)
        self.assertIsNone(c.accept_aside("Atlas"))
        # the model's report and an audio layer use the same hook
        clock.t += 30 * 60   # the text estimate faded
        self.assertEqual(c.mood.current(), "neutral")
        c.mood.update("audio", "playful", 0.9)
        self.assertIn(C.MOOD_LINES["playful"], c.prompt_block())
        self.assertFalse(c.mood.update("audio", "angry", 0.9))
        c.set("mood_adapt", False)
        c.mood.update("model", "stressed", 1.0)
        self.assertNotIn(C.MOOD_LINES["stressed"], c.prompt_block())

    def test_aside_rate_limit(self):
        app, c = comp_for(banter="normal")
        accepted = []
        for i in range(12):
            c.begin_turn(f"question {i}")
            accepted.append(c.accept_aside("Atlas") is not None)
            self.assertIsNone(c.accept_aside("Atlas"), "at most one per turn")
        self.assertEqual(sum(accepted), 3)   # turns 1, 5, 9: <= 1 in 4
        self.assertIsNone(c.accept_aside("Merope"), "the lead never asides itself")
        app2, c2 = comp_for(banter="off")
        c2.begin_turn("hi")
        self.assertIsNone(c2.accept_aside("Atlas"))
        app3, c3 = comp_for(banter="off", active="both")
        c3.begin_turn("hi")
        self.assertEqual([c3.accept_aside("Atlas") for _ in range(3)], ["atlas", "atlas", None])

    def test_quiet_blocks_asides_and_expires(self):
        clock = Clock()
        app, c = comp_for(clock, banter="normal")
        plan = c.begin_turn("shut up for an hour")
        self.assertTrue(c.quiet())
        self.assertIn("quiet until", plan["notes"][0].lower())
        self.assertIsNone(c.accept_aside("Atlas"))
        self.assertEqual(proactive.quiet_reason(app), "user_quiet")
        self.assertNotEqual(proactive.quiet_reason(app, meeting=True), "user_quiet")
        clock.t += 61 * 60
        self.assertFalse(c.quiet())
        c.begin_turn("be quiet until tomorrow")
        self.assertTrue(c.quiet())
        plan = c.begin_turn("you can talk again")
        self.assertFalse(c.quiet())
        self.assertIn("talk again", plan["notes"][0])

    def test_quiet_state_persists(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "companions.json"
            app = FakeApp()
            clock = Clock()
            c = C.Companions(app, path, clock=clock)
            c.be_quiet(30)
            c2 = C.Companions(app, path, clock=clock)
            self.assertTrue(c2.quiet())
            clock.t += 31 * 60
            self.assertFalse(c2.quiet())


# ================================================================================================ chatter
class Chat(unittest.TestCase):
    def go(self, ch, now, **kw):
        base = dict(enabled=True, every="normal", idle_s=60, since_turn_s=3600, quiet=None,
                    local=dt.datetime(2026, 11, 28, 15, 0), mood="neutral")
        base.update(kw)
        return ch.check(now, **base)

    def test_schedule_and_rules(self):
        ch = C.Chatter(random.Random(1))
        t0 = 1_000_000.0
        self.assertEqual(self.go(ch, t0), "not_yet")
        gap = ch.next_at - t0
        self.assertTrue(45 * 60 <= gap <= 90 * 60, gap)
        self.assertEqual(self.go(ch, t0 + 40 * 60), "not_yet")
        t = ch.next_at + 1
        self.assertEqual(self.go(ch, t, enabled=False), "off")
        self.assertEqual(self.go(ch, t, idle_s=900), "away")
        self.assertEqual(self.go(ch, t, idle_s=3), "typing")
        self.assertEqual(self.go(ch, t, since_turn_s=60), "talking")
        self.assertEqual(self.go(ch, t, quiet="on_call"), "quiet")
        self.assertEqual(self.go(ch, t, busy=True), "busy")
        self.assertEqual(self.go(ch, t, local=dt.datetime(2026, 11, 28, 23, 30)), "hours")
        self.assertEqual(self.go(ch, t), "go")
        self.assertEqual(self.go(ch, t, mood="stressed"), "mood")
        self.assertGreaterEqual(ch.next_at, t + 20 * 60 - 1)
        ch.schedule(t, "rare")
        self.assertGreaterEqual(ch.next_at - t, 90 * 60)

    def test_tick_speaks_in_voice_and_respects_quiet(self):
        clock = Clock()
        app, c = comp_for(clock)
        app.replies = ["SAY: Atlas: You've been at this a while. Water.", "PASS"]
        c.chatter.next_at = clock.t - 1
        local = dt.datetime.fromtimestamp(clock.t)
        with mock.patch("merope.winutil.idle_seconds", return_value=90), \
                mock.patch("merope.proactive.quiet_reason", return_value=None):
            c.rng = mock.Mock(random=lambda: 0.9, uniform=lambda a, b: a, choice=lambda s: s[0])  # the other one
            self.assertTrue(c.chatter_tick(local=local))
            self.assertEqual(app.spoken, [("atlas", "You've been at this a while. Water.")])
            self.assertIn("Atlas", app.prompts[0][0])
            self.assertGreater(c.chatter.next_at, clock.t)
            # quiet mode: nothing, even when due
            c.chatter.next_at = clock.t - 1
            c.be_quiet(60)
            self.assertFalse(c.chatter_tick(local=local))
            self.assertEqual(len(app.prompts), 1)
            # after it expires: due again; a PASS reply stays silent
            clock.t += 61 * 60
            c.chatter.next_at = clock.t - 1
            self.assertFalse(c.chatter_tick(local=dt.datetime.fromtimestamp(clock.t)))
            self.assertEqual(len(app.prompts), 2)
            self.assertEqual(len(app.spoken), 1)


# ================================================================================================ turns
class Turns(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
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

    def app(self, rounds, **cfg):
        sp = VoiceSpeaker()
        prov = FakeProvider(rounds)
        systems = []
        orig = prov.stream

        def stream(system, history, text, images, cancelled):
            systems.append(system)
            self.texts.append(text)
            return orig(system, history, text, images, cancelled)
        self.texts = []
        prov.stream = stream
        app = make_turn_app(self.tmp.name, prov, sp)
        app.cfg["companions"] = dict(cfg)
        return app, sp, prov, systems

    def test_switch_by_phrase_voice_and_history_tags(self):
        app, sp, prov, systems = self.app(["SAY: I'm here.\nSAY: What's up?\n",
                                           "SAY: Sure.\nASIDE Atlas: Save first.\n"], banter="normal")
        got = []
        app.on("chat", lambda **kw: got.append(kw))
        app.turn("talk to Atlas")
        self.assertEqual(app.companions.active, "atlas")
        self.assertTrue(systems[0].startswith("You are Atlas"))
        self.assertEqual([v for _, v, _ in sp.said], ["am_michael", "am_michael"])
        self.assertEqual(app.history[-1]["content"], "Atlas: I'm here. What's up?")
        self.assertEqual(got[0]["who"], "atlas")
        sends = [k for n, a, k in app.fx.sent if n == "send" and k.get("op") == "say"]
        self.assertEqual(sends[0]["who"], "Atlas")
        # back to Merope; Atlas may aside, in his own voice; history carries both tags
        app.turn("Merope, open the settings")
        self.assertEqual(app.companions.active, "merope")
        self.assertTrue(systems[1].startswith("You are Merope"))
        self.assertIn("Atlas: I'm here. What's up?", str(prov.calls[1]["history"]))
        self.assertEqual(sp.said[-2:], [("Sure.", None, None), ("Save first.", "am_michael", C.ATLAS_SPEED)])
        self.assertEqual(app.history[-1]["content"], "Merope: Sure. Atlas (aside): Save first.")
        asides = [e for e in got if e["kind"] == "aside"]
        self.assertEqual((asides[0]["who"], asides[0]["text"]), ("atlas", "Save first."))
        msgs = app.chats.messages()
        self.assertEqual([(m["role"], m.get("who"), bool(m.get("aside"))) for m in msgs],
                         [("user", None, False), ("assistant", "atlas", False), ("user", None, False),
                          ("assistant", "merope", False), ("assistant", "atlas", True)])
        # reopening the chat restores the same tagged history
        self.assertEqual(history_from(msgs)[1]["content"], "Atlas: I'm here. What's up?")
        self.assertEqual(history_from(msgs)[3]["content"], "Merope: Sure. Atlas (aside): Save first.")

    def test_aside_dropped_when_not_allowed(self):
        app, sp, prov, systems = self.app(["SAY: Done.\nASIDE Atlas: Nice.\n"], banter="off")
        app.turn("rename this file")
        self.assertEqual([t for t, _, _ in sp.said], ["Done."])
        self.assertEqual(app.history[-1]["content"], "Done.")
        self.assertNotIn("ASIDE Atlas", systems[0])

    def test_quiet_phrase_and_mood_line(self):
        app, sp, prov, systems = self.app(["SAY: Okay.\nMOOD: tired\n"], banter="normal")
        app.turn("shut up for an hour")
        self.assertTrue(app.companions.quiet())
        self.assertIn("quiet until", self.texts[0].lower())        # what changes rides with the message
        self.assertNotIn("quiet until", systems[0].lower())    # the system prompt stays the same (warm process)
        self.assertEqual(app.companions.mood.current(), "tired")
        self.assertEqual([t for t, _, _ in sp.said], ["Okay."], "MOOD lines are never spoken")

    def test_speak_as_companion(self):
        app, sp, prov, systems = self.app([])
        got = []
        app.on("chat", lambda **kw: got.append(kw))
        app.speak("Still at it? Take a break soon.", who="atlas")
        self.assertEqual(sp.said, [("Still at it? Take a break soon.", "am_michael", C.ATLAS_SPEED)])
        self.assertEqual(got[0]["who"], "atlas")
        self.assertEqual(app.chats.messages()[-1]["who"], "atlas")
        app.speak("Good morning.")
        self.assertEqual(sp.said[-1], ("Good morning.", None, None))
        self.assertEqual(len(app.chats.messages()), 2, "different speakers get their own bubbles")
        self.assertIn("Atlas: Still at it", app.companions.prompt_block())


if __name__ == "__main__":
    unittest.main()
