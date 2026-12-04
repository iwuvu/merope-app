"""Her journal (merope/journal.py): 3-6 lines a day with activity, in her voice, private (no model, no network),
switchable off, readable from the Memory page and by voice, and one line of it may open the morning brief.
Made-up example data and a fake clock; nothing is spoken or sent."""
import datetime as dt
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("MEROPE_IGNORE_QUIET_CONTEXT", "1")

from merope import journal as J  # noqa: E402
from merope import morning_brief as MB  # noqa: E402


def ts(day=7, hour=14, minute=0):
    return time.mktime(dt.datetime(2026, 12, day, hour, minute).timetuple())


class Clock:
    def __init__(self):
        self.t = ts()

    def __call__(self):
        return self.t


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name) / "journal"
        self.clock = Clock()
        self.on = True
        self.j = J.Journal(self.base, enabled=lambda: self.on, clock=self.clock,
                           learned=lambda day: ["Sam prefers short answers"] if day == "2026-12-07" else [])


class Compose(unittest.TestCase):
    def test_three_to_six_lines_in_her_voice(self):
        notes = {"day": "2026-12-07", "asks": ["make flashcards for the renal block", "mute the mic"],
                 "fails": ["The model ran into a problem"], "fixes": ["no, the blue folder"],
                 "jobs": [{"title": "flight prices to Muscat", "outcome": "Done"}],
                 "learned": ["Sam studies in the evening"]}
        lines = J.compose(notes)
        self.assertTrue(3 <= len(lines) <= 6, lines)
        text = "\n".join(lines)
        self.assertIn("Today we did two things together", text)
        self.assertIn("flight prices to Muscat", text)
        self.assertIn("I learned something about you", text)
        self.assertIn("You corrected me once", text)
        self.assertIn("What went wrong", text)
        self.assertEqual(lines[-1], J.NEXT_FIX)
        self.assertNotIn("!", text)                         # quiet voice (BRAND.md)

    def test_a_quiet_day_still_has_three_lines(self):
        lines = J.compose({"day": "2026-12-07", "asks": ["what time is it"]})
        self.assertEqual(len(lines), 3)
        self.assertIn("Nothing went wrong", "\n".join(lines))

    def test_no_activity_no_page(self):
        self.assertEqual(J.compose({"day": "2026-12-07"}), [])

    def test_secrets_never_reach_the_page(self):
        token = "sk-ant-" + "x" * 8 + "ab12" * 6          # a fake key, built at runtime
        lines = J.compose({"day": "2026-12-07", "asks": [f"use the key {token} for the bot"]})
        self.assertNotIn(token, "\n".join(lines))


class Pages(Base):
    def test_end_of_day_writes_the_page(self):
        self.j.note_ask("make flashcards for the renal block")
        self.j.note_correction("no, the cardiology deck")
        self.assertIsNone(self.j.tick(dt.datetime(2026, 12, 7, 22, 0)))
        p = self.j.tick(dt.datetime(2026, 12, 7, 23, 31))
        self.assertEqual(p.name, "2026-12-07.md")
        lines = self.j.read("2026-12-07")
        self.assertTrue(3 <= len(lines) <= 6, lines)
        self.assertIn("Sam prefers short answers", " ".join(lines))
        self.assertIsNone(self.j.tick(dt.datetime(2026, 12, 7, 23, 41)))     # nothing new: not rewritten

    def test_a_missed_evening_is_written_on_the_next_day(self):
        self.j.note_ask("open the notes")
        self.clock.t = ts(day=8, hour=9)
        p = self.j.tick(dt.datetime(2026, 12, 8, 9, 0))
        self.assertEqual(p.name, "2026-12-07.md")
        self.assertEqual(self.j.notes["day"], "2026-12-08")
        self.assertEqual(self.j.notes["asks"], [])

    def test_notes_survive_a_restart(self):
        self.j.note_ask("open the notes")
        j2 = J.Journal(self.base, clock=self.clock)
        self.assertEqual(j2.notes["asks"], ["open the notes"])

    def test_off_notes_and_writes_nothing(self):
        self.on = False
        self.j.note_ask("open the notes")
        self.assertIsNone(self.j.tick(dt.datetime(2026, 12, 7, 23, 50)))
        self.assertFalse(list(self.base.glob("*.md")))
        self.assertEqual(self.j.morning_line(dt.date(2026, 12, 8)), "")

    def test_entries_newest_first_for_the_memory_page(self):
        for d in (5, 6):
            self.clock.t = ts(day=d)
            self.j.note_ask(f"task on day {d}")
        self.clock.t = ts(day=7)
        self.j.roll()
        self.j.note_ask("today's task")
        self.j.write()
        days = [e["day"] for e in self.j.entries()]
        self.assertEqual(days, ["2026-12-07", "2026-12-06", "2026-12-05"])


class ByVoice(Base):
    def test_today_before_the_page_is_written_is_a_draft(self):
        self.assertEqual(self.j.spoken("today"), "Nothing in my journal yet today.")
        self.j.note_ask("make flashcards for the renal block")
        self.assertTrue(self.j.spoken().startswith("I haven't written today's page yet; so far: Today we did"))
        self.j.write()
        self.assertTrue(self.j.spoken().startswith("Today we did one thing together"))

    def test_the_tool_speaks_it_and_keeps_the_text_from_the_model(self):
        from merope.tools import ToolRegistry

        class App:
            cfg = {"inner": {"journal": True}}

            def __init__(self):
                self.spoken, self.subs = [], []

            def speak(self, text, **k):
                self.spoken.append(text)

            def on(self, event, fn, ui=False):
                self.subs.append((event, fn))

        app = App()
        app.tools = ToolRegistry(app)
        with mock.patch.object(J, "Journal", lambda *a, **k: self.j), \
                mock.patch.object(J.threading, "Thread", mock.MagicMock()):
            J.setup(app)
        facts = dict(app.subs)["chat"]
        facts("user", turn=1, text="make flashcards for the renal block")
        facts("user", turn=2, text="no, the cardiology deck")
        facts("error", turn=2, text="The model ran into a problem")
        self.assertEqual(self.j.notes["asks"], ["make flashcards for the renal block"])
        self.assertEqual(self.j.notes["fixes"], ["no, the cardiology deck"])
        self.assertEqual(len(self.j.notes["fails"]), 1)
        res = app.tools.run({"name": "read_journal", "args": {}}, {"app": app})
        self.assertTrue(str(res).startswith("ok"), res)
        self.assertNotIn("renal", str(res))                 # private: the model never gets the text
        self.assertIn("renal", app.spoken[-1])
        app.cfg["inner"]["journal"] = False
        self.on = False
        res = app.tools.run({"name": "read_journal", "args": {}}, {"app": app})
        self.assertIn("switched off", str(res))


class MorningLine(Base):
    def test_yesterdays_lesson_opens_the_brief(self):
        self.j.note_ask("open the notes")
        self.j.note_correction("no, the other notes")
        self.j.write()
        line = self.j.morning_line(dt.date(2026, 12, 8))
        self.assertEqual(line, "From my journal last night: next time I'll ask one short question before I start, "
                               "instead of guessing.")
        self.assertEqual(self.j.morning_line(dt.date(2026, 12, 10)), "")     # not yesterday: nothing

    def test_no_lesson_no_line(self):
        self.j.note_ask("what time is it")
        self.j.write()
        self.assertEqual(self.j.morning_line(dt.date(2026, 12, 8)), "")

    def test_brief_fire_greets_then_the_journal_line(self):
        self.j.note_ask("open the notes")
        self.j.note_correction("no, the other notes")
        self.j.write()

        class App:
            cfg = {"proactive": {}}

            def __init__(self, j):
                self.journal = j
                self.said = []

            def speak(self, text, marks=()):
                self.said.append(text)

        app = App(self.j)
        b = MB.Brief(app, {}, lambda: None, calendar=lambda now: [])
        with mock.patch("merope.proactive.morning_marks", lambda: ()):
            line = b.fire(dt.datetime(2026, 12, 8, 8, 0).astimezone(), greet=True)
        self.assertTrue(line.startswith("Good morning. From my journal last night: next time I'll"), line)
        self.assertIn(MB.EMPTY, line)


if __name__ == "__main__":
    unittest.main()
