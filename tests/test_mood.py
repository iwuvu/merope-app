"""Her mood (merope/mood.py): it comes from real events, yields to the user's tone, offers at most one remark a day,
paces only her own voice and shows on face.state. Fake clock and calendar; nothing is spoken."""
import datetime as dt
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from merope import face_bus as FB  # noqa: E402
from merope import mood as M  # noqa: E402


class Clock:
    def __init__(self, hour=14):
        self.t = 1_000_000.0
        self.day = dt.datetime(2026, 12, 7, hour, 0)

    def __call__(self):
        return self.t

    def now(self):
        return self.day + dt.timedelta(seconds=self.t - 1_000_000.0)

    def tick(self, s):
        self.t += s


def make(hour=14, path=None, on=True, quiet=False):
    c = Clock(hour)
    m = M.Mood(path, enabled=lambda: on, clock=c, now=c.now, quiet=lambda: quiet)
    return m, c


class FromEvents(unittest.TestCase):
    def test_calm_by_default(self):
        m, _ = make()
        self.assertEqual(m.current(), "calm")
        self.assertEqual(m.prompt_line(), "")
        self.assertEqual(m.pace(), 1.0)

    def test_streak_is_pleased_then_focused_after_a_while(self):
        m, c = make()
        for _ in range(3):
            m.note("success")
            c.tick(60)
        self.assertEqual(m.current(), "pleased")
        m.note("failure")
        self.assertEqual(m.current(), "apologetic")
        c.tick(M.APOLOGY_S + 1)
        self.assertEqual(m.current(), "calm")

    def test_two_quick_things_are_focused(self):
        m, c = make()
        m.note("success")
        c.tick(30)
        m.note("failure")
        c.tick(M.APOLOGY_S + 1)
        m.note("success")
        c.tick(10)
        m.note("success")
        self.assertEqual(m.current(), "focused")

    def test_correction_from_the_users_words(self):
        m, _ = make()
        self.assertTrue(M.is_correction("no, the blue folder"))
        self.assertTrue(M.is_correction("That's not what I asked"))
        self.assertFalse(M.is_correction("open the notes"))
        m.note_user("no, I meant the other file")
        self.assertEqual(m.current(), "apologetic")

    def test_late_and_quiet_hours_are_tired(self):
        m, _ = make(hour=23)
        self.assertEqual(m.current(), "tired")
        self.assertLess(m.pace(), 1.0)
        m2, _ = make(hour=15, quiet=True)
        self.assertEqual(m2.current(), "tired")
        m3, _ = make(hour=6)
        self.assertEqual(m3.current(), "calm")

    def test_off_is_silent(self):
        m, _ = make(hour=23, on=False)
        self.assertEqual(m.current(), "")
        self.assertEqual(m.prompt_line(), "")
        self.assertEqual(m.pace(), 1.0)


class YieldsToTheUser(unittest.TestCase):
    def test_tone(self):
        self.assertEqual(M.tone_of("hurry, the meeting starts"), "tense")
        self.assertEqual(M.tone_of("WHY IS THIS BROKEN"), "tense")
        self.assertEqual(M.tone_of("haha nice, thanks"), "light")
        self.assertEqual(M.tone_of("open the calendar"), "plain")

    def test_tense_user_turns_tired_into_focused_and_never_slows(self):
        m, _ = make(hour=23)
        m.note_user("quick, send it now!!")
        self.assertEqual(m.current(), "focused")
        self.assertGreaterEqual(m.pace(), 1.0)

    def test_light_user_drops_the_apology(self):
        m, _ = make()
        m.note("failure")
        m.note_user("haha no worries, thanks")
        self.assertEqual(m.current(), "calm")

    def test_tone_fades(self):
        m, c = make(hour=23)
        m.note_user("hurry")
        c.tick(M.TONE_S + 1)
        self.assertEqual(m.current(), "tired")


class OneRemarkADay(unittest.TestCase):
    def test_offered_once_then_withdrawn_and_remembered(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "mood.json"
            m, c = make(hour=23, path=p)
            first = m.prompt_line()
            self.assertIn("one brief remark", first)
            self.assertIn("match theirs", first)
            self.assertIn("never guilt", first)
            second = m.prompt_line()
            self.assertIn("Don't mention your mood", second)
            self.assertNotIn("one brief remark", second)
            m2, _ = make(hour=23, path=p)                  # a restart keeps it closed for today
            self.assertNotIn("one brief remark", m2.prompt_line())
            c.tick(24 * 3600)                              # tomorrow it opens again
            self.assertIn("one brief remark", m.prompt_line())

    def test_never_states_a_feeling_as_fact(self):
        for mood in M.WORDS:
            self.assertNotIn("I feel", M.WORDS[mood])
            self.assertNotIn("!", M.WORDS[mood])


class Feed(unittest.TestCase):
    def test_chat_events(self):
        m, c = make()
        f = M.Feed(m)
        for turn in (1, 2, 3):
            f("user", turn=turn, text="open the notes")
            f("end", turn=turn)
            c.tick(5 * 60)                       # spaced out: a streak, not a rush
        self.assertEqual(m.current(), "pleased")
        f("user", turn=4, text="read the page")
        f("error", turn=4, text="The model ran into a problem")
        f("end", turn=4)                         # the failed turn's end is not a success
        self.assertEqual(m.current(), "apologetic")
        f("end", turn=5, cancelled=True)
        self.assertEqual(m.current(), "apologetic")


class OnTheFace(unittest.TestCase):
    def test_face_state_carries_the_mood(self):
        m, _ = make(hour=23)
        bus = FB.FaceBus(clock=lambda: 100.0, mood_fn=m.current)
        self.assertEqual(bus.snapshot().get("mood"), "tired")
        bus2 = FB.FaceBus(clock=lambda: 100.0, mood_fn=lambda: "")
        self.assertNotIn("mood", bus2.snapshot())
        bus3 = FB.FaceBus(clock=lambda: 100.0, mood_fn=lambda: "ecstatic")       # never an unknown value
        self.assertNotIn("mood", bus3.snapshot())
        self.assertNotIn("mood", FB.FaceBus(clock=lambda: 100.0).snapshot())

    def test_schema_allows_it(self):
        import json
        schema = json.loads((Path(__file__).resolve().parent.parent / "protocol" / "merope-rpc.schema.json")
                            .read_text(encoding="utf-8"))
        prop = schema["$defs"]["e.face.state"]["properties"]["mood"]
        self.assertEqual(tuple(prop["enum"]), M.MOODS)
        self.assertEqual(FB.MOODS, M.MOODS)


class PacesOnlyHerVoice(unittest.TestCase):
    def test_say_as_applies_the_pace_to_merope_only(self):
        from merope import main

        class Sp:
            speed = 1.0

            def __init__(self):
                self.said = []

            def say(self, text, on_start=None, speed=None, voice=None, overlap_ms=0):
                self.said.append((text, speed))

        class Fake:
            pass
        app = Fake()
        app.speaker = Sp()
        m, _ = make(hour=23)
        app.mood = m
        main.App._say_as(app, None, "It's late.")
        self.assertAlmostEqual(app.speaker.said[-1][1], M.PACE["tired"])
        main.App._say_as(app, {"key": "atlas", "voice": "x", "speed": 1.0}, "Noted.")
        self.assertAlmostEqual(app.speaker.said[-1][1], 1.0)


if __name__ == "__main__":
    unittest.main()
