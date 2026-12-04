"""The family's inner life (merope/soul): feelings, memory, inner line, heartbeat, family room, dreams, voice cues,
and plan-usage awareness (merope/usage.py)."""
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from merope import protocol, usage
from merope.soul import Soul, characters as C, emotion as E, episodes as EP
from merope.soul.expressive import parse_tags


class Speaker:
    speed = 1.0

    def __init__(self):
        self.said = []

    def say(self, text, on_start=None, voice=None, speed=None):
        self.said.append((text, voice, speed))
        if on_start:
            on_start()

    def after_all(self, fn):
        fn()


class App:
    def __init__(self):
        self.cfg = {"soul": {"silent_family": False}, "jobs": {}}
        self.speaker = Speaker()
        self.logs = []

    def _fx_say(self, p, t):
        pass

    def set_state(self, *a):
        pass

    def log(self, who, text):
        self.logs.append(text)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.replies = []
        self.app = App()
        self.soul = Soul(self.app, self.base, mind=lambda s, t: self.replies.pop(0) if self.replies else "SILENT")
        p = mock.patch.dict("os.environ", {"MEROPE_IGNORE_QUIET_CONTEXT": "1"})
        p.start()
        self.addCleanup(p.stop)

    def tearDown(self):
        EP.close_all()
        self.tmp.cleanup()


class Feelings(Base):
    def test_decay_to_baseline_and_saturation(self):
        st = E.State(C.load("taygete", self.base, write_default=False), now=0)
        st.apply({"anger": 0.35}, now=0)
        a1 = st.v["anger"]
        st.apply({"anger": 0.35}, now=0)
        self.assertLess(st.v["anger"] - a1, a1)              # repeated hits matter less
        st2 = E.State(C.load("taygete", self.base, write_default=False), {"v": {"anger": 0.8}, "t": 0})
        st2.settle(90 * 60)                                   # one half-life of anger (90 min), baseline 0
        self.assertAlmostEqual(st2.v["anger"], 0.4, 2)
        self.assertEqual(E.parse_deltas("anger+0.1 affection +0.05 | he's rushing"), {"anger": 0.1, "affection": 0.05})

    def test_appraisal_and_tone_never_about_refusing(self):
        d, hits = E.appraise_text("electra", "you're useless, wrong again",
                                  now=time.mktime((2026, 11, 29, 14, 0, 0, 0, 0, -1)))
        self.assertIn("insult", hits)
        st = self.soul.states["electra"]
        for _ in range(3):
            st.apply(d)
        lines = " ".join(E.tone_lines(st))
        self.assertIn("annoyed", lines)
        self.assertIn("do the work well", lines)               # the loyalty law in the tone itself
        self.assertIn("Loyalty law", C.LAW)

    def test_context_has_feelings_memories_and_beliefs(self):
        EP.add("merope", "the user said: neglect is from the right parietal lobe | I said: yes", base=self.base)
        self.soul.add_beliefs("merope", ["He rushes lateralisation questions"])
        self.soul.add_beliefs("merope", ["he rushes lateralisation questions!"])     # seen twice: a pattern
        ctx = self.soul.context("what about neglect and the parietal lobe again")
        self.assertIn("[How you feel, Merope]", ctx)
        self.assertIn("parietal", ctx)
        self.assertIn("I think: He rushes lateralisation", ctx)

    def test_inner_line_parsed_applied_and_remembered(self):
        p = protocol.LineParser()
        ev = p.feed("INNER: exasperation+0.2 | third time he asks this\nSAY: [sighs] Fine, again.\n")
        self.assertEqual(ev[0], ("inner", "exasperation+0.2 | third time he asks this"))
        self.assertEqual(ev[1][0], "say")
        before = self.soul.states["merope"].v["exasperation"]
        self.soul.on_chat("user", turn=1, text="what is MRC 3 again", who="merope")
        self.soul.on_inner("merope", ev[0][1], turn=1)
        self.soul.on_chat("say", turn=1, text="Fine, again.")
        self.soul.on_chat("end", turn=1)
        self.assertGreater(self.soul.states["merope"].v["exasperation"], before)
        got = EP.retrieve("merope", "MRC", base=self.base)
        self.assertIn("I thought: third time he asks this", got[0]["content"])

    def test_voice_cues(self):
        self.assertEqual(parse_tags("[sighs] Fine, it's done."), ("... Fine, it's done.", 0.94))
        self.assertEqual(parse_tags("Done [laughs softly] easy."), ("Done easy.", 1.02))
        self.assertEqual(parse_tags("plain"), ("plain", 1.0))


class Heartbeat(Base):
    def test_room_speak_budget_and_ignored(self):
        now = time.mktime((2026, 11, 29, 21, 0, 0, 0, 0, -1))
        with mock.patch("merope.winutil.idle_seconds", return_value=5):
            d = self.soul.drives("atlas", now)
            self.assertEqual(d["why"], "duty")                       # 21:00 is Atlas's evening check
            self.replies = ["SAY: [softly] Thirty-four of forty. Six more, then sleep."]
            self.soul._do_speak("atlas", d, now)
        self.assertEqual(self.app.speaker.said[0][0], "Thirty-four of forty. Six more, then sleep.")
        self.assertEqual(self.soul.can_speak("atlas", now + 60), "gap")
        self.soul.tick(now + 2000)                                    # nobody answered for 30 min
        self.assertTrue(self.soul.hb["spoken"][0]["ignored"])
        self.replies = ["Taygete: He got neglect wrong twice.\nElectra: Then I'll check his reasoning tonight."]
        out = self.soul.room_exchange("taygete", "electra", "a weak spot")
        self.assertEqual([w for w, _ in out], ["taygete", "electra"])
        self.assertEqual(self.soul.room(5)[-1]["who"], "Electra")

    def test_budget_caps_speaking(self):
        now = time.time()
        hb = self.soul._hb_day()
        hb["spoken"] = [{"key": "maia", "t": now - 86000 + i, "answered": True} for i in range(10)]
        self.assertEqual(self.soul.can_speak("merope", now), "budget")

    def test_dream_writes_diary_beliefs_and_small_drift(self):
        EP.add("maia", "the user said: I finished peds today | I said: proud of you", base=self.base)
        self.replies = [json.dumps({"diary": "He finished peds today. " * 8, "beliefs": ["He keeps his word"],
                                    "drift": {"affection": 0.5, "pride": 0.02}})]
        before = self.soul.states["maia"].base["affection"]
        self.soul.dream(keys=["maia"])
        self.assertIn("He finished peds", (self.base / "maia" / "diary.md").read_text(encoding="utf-8"))
        self.assertEqual(self.soul.beliefs("maia")[0]["claim"], "He keeps his word")
        self.assertAlmostEqual(self.soul.states["maia"].base["affection"] - before, 0.03, 3)   # clamped


class Voices(Base):
    def test_voice_specs_pitch_and_fx(self):
        import numpy as np
        from merope.soul import voicefx
        self.assertEqual(C.voice("atlas")["fx"], "hall")
        self.assertEqual(C.voice("merope", {"tts": {"kokoro_voice": "bf_lily"}})["blend"], {"bf_lily": 1.0})
        self.assertEqual(C.voice("merope", {"tts": {"kokoro_voice": "af_heart"}})["blend"], {"af_heart": 0.7, "af_sky": 0.3})
        sr = 24000
        tone = np.sin(np.linspace(0, 2 * np.pi * 220, sr)).astype(np.float32)   # 1 s
        low = voicefx.pitch(tone, -1.5)
        # synthesize faster, resample slower: the tempo comes back to the requested speed
        self.assertAlmostEqual(len(low) / sr / (1 / voicefx.synth_speed(1.0, -1.5)), 1.0, delta=0.03)
        echo = voicefx.fx(tone, sr, "echo")
        self.assertGreater(len(echo), len(tone))
        self.assertLessEqual(float(np.max(np.abs(echo))), 1.0)

        class K:
            def get_voice_style(self, name):
                return np.full((4, 2), {"a": 1.0, "b": 3.0}[name], dtype=np.float32)
        v = voicefx.style(K(), {"a": 0.5, "b": 0.5})
        self.assertTrue(np.allclose(v, 2.0))
        sheet = C.sheet({**C.load("atlas", self.base, write_default=False), "key": "atlas"})
        self.assertIn("stone hall", sheet)       # he knows how he sounds
        self.assertIn("cathedral", sheet)        # and has a joke about it

    def test_mixer_back_to_back_overlap_and_clear(self):
        import numpy as np
        from merope.tts import Mixer
        clock = [100.0]
        m = Mixer(stream_factory=lambda cb: object(), clock=lambda: clock[0])
        a = np.ones(2400, dtype=np.float32) * 0.1     # 0.1 s each
        b = np.ones(2400, dtype=np.float32) * 0.2
        s1 = m.schedule(a, 24000)
        s2 = m.schedule(b, 24000)
        self.assertAlmostEqual(s2 - s1, 0.1, 3)          # right after the first, no gap
        s3 = m.schedule(a, 24000, overlap_ms=-50)
        self.assertAlmostEqual(s3 - s2, 0.05, 3)         # starts 50 ms before b ends
        out = np.zeros((4800, 1), dtype=np.float32)
        m._callback(out, 4800)
        self.assertAlmostEqual(float(out[100, 0]), 0.1, 5)
        self.assertAlmostEqual(float(out[2500, 0]), 0.2, 5)
        out2 = np.zeros((2400, 1), dtype=np.float32)
        m._callback(out2, 2400)
        self.assertAlmostEqual(float(out2[100, 0]), 0.1, 5)      # b's tail is already done: only the third clip
        m.clear()
        self.assertTrue(m.idle())

    def test_crosstalk_parsing(self):
        p = protocol.LineParser()
        ev = p.feed("SAY: Done, it's saved.\nSAY Taygete [-250ms]: Finally.\nSAY Atlas: [interrupts] Sleep, now.\n")
        self.assertEqual(ev[0], ("say", "Done, it's saved."))
        self.assertEqual(ev[1], ("say_as", {"who": "Taygete", "text": "Finally.", "overlap_ms": -250}))
        self.assertEqual(ev[2][1]["overlap_ms"], -250)
        self.assertEqual(ev[2][1]["who"], "Atlas")

    def test_peer_feelings(self):
        st = self.soul.states["electra"]
        base = E.peer(st, "taygete", now=0)
        self.assertEqual(round(base["annoyance"], 2), 0.3)
        E.apply_peer(st, "taygete", {"annoyance": 0.3}, now=0)
        up = E.peer(st, "taygete", now=0)["annoyance"]
        self.assertGreater(up, 0.4)
        later = E.peer(st, "taygete", now=6 * 3600)["annoyance"]             # one half-life
        self.assertAlmostEqual(later - 0.3, (up - 0.3) / 2, 2)
        self.assertIn("Taygete is getting on your nerves", E.peer_lines(st, ["taygete"], now=0)[0])
        self.soul.on_inner("electra", "exasperation+0.1 peer:Taygete annoyance+0.2 affection-0.1 | sloppy")
        self.assertGreater(E.peer(st, "taygete")["annoyance"], 0.3)
        self.assertEqual(self.soul.key_for("Taygete"), "taygete")


class CrosstalkTurn(unittest.TestCase):
    def test_sister_line_in_her_voice_and_history(self):
        import tempfile as _t
        from tests.test_ui_chat import FakeProvider, fake_grab, make_turn_app
        from merope import main as M
        tmp = _t.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)

        class Sp:
            speed = 1.0

            def __init__(self):
                self.said = []

            def say(self, text, on_start=None, voice=None, speed=None, overlap_ms=0):
                self.said.append((text, voice, overlap_ms))
                if on_start:
                    on_start()

            def after_all(self, cb):
                cb()

            def interrupt(self):
                pass
        sp = Sp()
        prov = FakeProvider(["INNER: playfulness+0.1 | he'll like this\nSAY: Saved it.\n"
                             "SAY Taygete [-250ms]: [laughs softly] About time.\n"])
        app = make_turn_app(tmp.name, prov, sp)
        soul = Soul(app, Path(tmp.name) / "soul", mind=lambda s, t: "")
        app.cfg.setdefault("soul", {})["silent_family"] = False      # the chime-in test needs crosstalk on
        app.soul = soul
        app.on("inner", soul.on_inner)
        with mock.patch.object(M.capture, "grab", fake_grab):
            app.turn("save the flashcards", stt_s=0.5)
        texts = [(t, (v or {}).get("fx") if isinstance(v, dict) else v, o) for t, v, o in sp.said]
        self.assertEqual(texts[0][0], "Saved it.")
        self.assertEqual(texts[1], ("About time.", None, -250))            # Taygete: her voice spec has no fx
        self.assertIsInstance(sp.said[1][1], dict)
        self.assertIn("Taygete: About time.", app.history[-1]["content"])
        self.assertNotIn("INNER", app.history[-1]["content"])
        EP.close_all()


class CallingSisters(Base):
    def test_wake_knows_all_eight_and_directs_a_sister(self):
        from merope import addressee, wake
        self.app.soul = self.soul
        lst = wake.Listener(self.app, addressee.WakeStore(None), threaded=False)
        names = lst.display_names()
        self.assertEqual(set(names), {"merope", "atlas", "maia", "electra", "alcyone", "taygete", "celaeno", "asterope"})
        self.assertIn("Taygete", lst.prompt())                       # Whisper gets the spellings
        hits = lst.matcher().find("Taygeta, quiz me on renal")
        self.assertEqual(hits[0].key, "taygete")
        self.assertEqual(lst.persona("taygete")["name"], "Taygete")
        lst._switch("taygete")                                       # no companion switch for a sister
        lst._direct("taygete")
        ctx = self.soul.context("quiz me on renal")
        self.assertIn("[the user is talking to Taygete] Reply only as Taygete", ctx)
        self.assertIn("[How you feel, Taygete]", ctx)
        self.assertEqual(self.soul.cross_cap(), 6)
        self.assertIsNone(self.soul.directed)                        # used once

    def test_name_at_the_start_of_a_held_key_request(self):
        self.assertEqual(self.soul.addressed("Electra, is MRC 3 against gravity?"), "electra")
        self.assertEqual(self.soul.addressed("hey Celaeno how many today"), "celaeno")
        self.assertIsNone(self.soul.addressed("Atlas, sleep?"))      # the companions keep their own handling
        self.assertIsNone(self.soul.addressed("what is the electric field"))
        self.soul.direct("maia")
        self.soul.directed = ("maia", time.time() - 60)              # too old: not for this turn
        self.assertIsNone(self.soul.addressed("write something"))


class Lively(Base):
    def test_chime_hint_picks_members_with_a_reason(self):
        h = self.soul.chime_hint("quiz me again, I got the renal question wrong", "merope")
        self.assertIn("Taygete (a weak spot to hunt)", h)
        self.assertNotIn("Merope", h)

    def test_presence_drive_brings_room_talk(self):
        now = time.mktime((2026, 11, 29, 15, 0, 0, 0, 0, -1))
        self.soul.states["merope"].meta["last_user_contact"] = now - 120          # he's around
        # whoever pairs up, the fake mind has a line for them
        self.replies = ["\n".join(f"{c['name']}: He's back, say something." for c in C.CHARACTERS.values())]
        with mock.patch("merope.winutil.idle_seconds", return_value=900):         # but not at the keyboard
            act = self.soul.tick(now)
        self.assertIsNotNone(act)
        self.assertIn(act[0], ("room", "journal", "speak"))
        if act[0] == "room":
            self.assertTrue(self.soul.room(5))

    def test_silent_family_default(self):
        from merope.soul import stable_prompt, DEFAULTS, SILENT_FAMILY_LINE
        self.assertTrue(DEFAULTS["silent_family"])
        on = stable_prompt({"silent_family": True, "crosstalk": "often"})
        self.assertIn(SILENT_FAMILY_LINE, on)
        self.assertNotIn("chime in", on)
        self.assertIn("chime in", stable_prompt({"silent_family": False, "crosstalk": "often"}))
        self.soul.app.cfg["soul"]["silent_family"] = True
        self.assertEqual(self.soul.chime_hint("quiz me", "merope") and self.soul.context("quiz me").count("Who might chime"), 0)
        self.assertIsNone(self.soul._do_room("taygete", {"why": "social", "urge": 1}, 0))   # no family-room chatter

    def test_companions_defer_to_family_rules(self):
        from tests.test_companions import comp_for
        app, c = comp_for()
        app.soul = self.soul
        _, now = c.prompt_parts([])
        self.assertIn("chime in often", now)
        self.assertNotIn("Usually none", now)


class Hearing(unittest.TestCase):
    def test_clear_voice_takes_the_mic_back(self):
        from merope import audio as A
        hub = A.InputHub("x", open_stream=False)
        hub._stream, hub.held = None, True
        started = []
        hub.start = lambda: (started.append(1), setattr(hub, "_stream", object()))
        A.set_shared(hub)
        self.addCleanup(lambda: A.set_shared(None))
        sp = type("Sp", (), {"playing": False, "last_end": time.time()})()
        cv = A.ClearVoice(lambda: {}, sp)
        self.assertFalse(cv.tick())                 # just stopped talking: wait
        sp.last_end = time.time() - 5
        self.assertTrue(cv.tick())                  # quiet for 5 s: the mic comes back
        self.assertEqual(started, [1])
        self.assertFalse(hub.held)


class Usage(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        p = mock.patch.object(usage, "PATH", Path(self.tmp.name) / "usage.json")
        p.start()
        self.addCleanup(p.stop)
        usage._state = None
        self.addCleanup(lambda: setattr(usage, "_state", None))

    def tearDown(self):
        self.tmp.cleanup()

    def test_thresholds_told_once_per_window(self):
        reset = time.time() + 3600
        info = lambda u: {"unifiedWindows": {"five_hour": {"utilization": u, "resetsAt": reset},
                                             "seven_day": {"utilization": 0.5, "resetsAt": reset + 86400}}}
        heard = []
        usage.listeners.append(lambda n, th, w: heard.append((n, th)))
        self.addCleanup(usage.listeners.clear)
        usage.record(info(0.4))
        usage.record(info(0.76))
        usage.record(info(0.78))
        self.assertEqual(heard, [("five_hour", 0.5), ("five_hour", 0.75)])
        self.assertIn("5-hour window 78% used", usage.summary())
        self.assertFalse(usage.high())
        usage.record(info(0.91))
        self.assertTrue(usage.high())
        self.assertIn("91 percent", usage.spoken_line("five_hour", 0.9, usage.windows()["five_hour"]))


if __name__ == "__main__":
    unittest.main()
