"""The morning brief ("what needs you", merope/morning_brief.py + proactive.py) and suggestion cards that learn
(acted / hidden per kind). Fake clock, fake app, fake calendar; nothing real is spoken or fetched."""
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

from merope import morning_brief as MB  # noqa: E402
from merope import proactive as P  # noqa: E402
from merope import routine_log as RL  # noqa: E402

TZ = dt.timezone(dt.timedelta(hours=4))


def at(h, m=0, day=7):
    return dt.datetime(2026, 12, day, h, m, tzinfo=TZ)


class FakePending:
    def __init__(self, pid, name, tool):
        self.id, self.name, self.tool = pid, name, tool


class FakeBroker:
    def __init__(self):
        self.open = {}


class FakeStore:
    def __init__(self, jobs):
        self.jobs = jobs

    def list(self):
        return list(self.jobs)


class FakeMgr:
    def __init__(self, folder):
        self.store = FakeStore([])
        self.rlog = RL.RoutineLog(Path(folder) / "routine_state.json")

    def persona_for(self, job):
        return {"name": job.get("who", "Electra")}


class FakeApp:
    def __init__(self, folder):
        self.cfg = {"routines": [], "proactive": {}}
        self.jobs = FakeMgr(folder)
        self.live_approvals = FakeBroker()
        self.spoken, self.cards = [], []
        self.fx = mock.Mock()
        self.fx.card.side_effect = lambda q, a: self.cards.append((q, a))
        self.idle = True
        self.plugins = {}

    def speak(self, text, marks=(), **k):
        self.spoken.append(text)

    def earcon(self, name):
        pass

    def is_idle(self):
        return self.idle


class Collect(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.app = FakeApp(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def fill(self):
        a = self.app
        a.live_approvals.open["p1"] = FakePending("p1", "Celaeno", "Bash")
        a.jobs.store.jobs.append({"id": "j1", "state": "NeedsYou", "ask": "Which flight, the 9:00 or 14:00?",
                                  "who": "Taygete"})
        a.jobs.store.jobs.append({"id": "j2", "state": "Done"})
        a.cfg["routines"] = [
            {"id": "r1", "title": "News", "enabled": True, "failures": 1},
            {"id": "r2", "title": "Prices", "enabled": False, "paused_reason": RL.UNREAD_REASON},
            {"id": "r3", "title": "Inbox watch", "enabled": True, "failures": 0},
            {"id": "r4", "title": "Fine", "enabled": True, "failures": 0}]
        a.jobs.rlog.add_result("r3", "jr3a")
        a.jobs.rlog.add_result("r3", "jr3b")
        a.jobs.rlog.add_result("r4", "jr4")
        a.jobs.rlog.mark_seen("jr4")

    def test_items_in_order(self):
        self.fill()
        events = [{"title": "Standup", "start": at(9, 30), "key": "cal:1"}]
        items = MB.collect(self.app, events)
        self.assertEqual([i["kind"] for i in items],
                         ["approval", "question", "routine_failed", "routine_paused", "unread", "calendar"])
        self.assertEqual(items[0]["title"], "Celaeno wants to run a command")
        self.assertIn("Taygete asks: Which flight", items[1]["title"])
        self.assertEqual(items[4]["title"], "Inbox watch: 2 results you haven't seen")
        self.assertEqual(items[5]["title"], "09:30 Standup")

    def test_speech_three_sentences_at_most(self):
        self.fill()
        items = MB.collect(self.app, [{"title": "Standup", "start": at(9, 30), "key": "cal:1"},
                                      {"title": "Lunch", "start": at(13), "key": "cal:2"}])
        line = MB.speech(items, greet=True, hour=7)
        self.assertEqual(line.count("."), 3, line)
        self.assertTrue(line.startswith("Good morning. 5 things need you: one approval, a question from Taygete"))
        self.assertIn("Today you have 2 events, the first at 09:30: Standup.", line)
        self.assertEqual(MB.speech([], greet=True, hour=7), "Good morning. Nothing needs you right now.")
        self.assertEqual(MB.speech([], greet=False), MB.EMPTY)

    def test_items_leave_only_when_resolved(self):
        self.fill()
        before = MB.digest(MB.collect(self.app))
        self.assertEqual(MB.digest(MB.collect(self.app)), before)        # time passing changes nothing
        self.app.live_approvals.open.clear()                             # the approval was answered
        self.app.jobs.store.jobs[0]["state"] = "Working"                 # the question was answered
        self.app.cfg["routines"][0]["failures"] = 0                      # News ran fine again
        self.app.jobs.rlog.mark_seen("jr3a")
        self.app.jobs.rlog.mark_seen("jr3b")                             # results heard
        left = MB.collect(self.app)
        self.assertEqual([i["key"] for i in left], ["paused:r2"])

    def test_card(self):
        self.fill()
        q, a = MB.card(MB.collect(self.app))
        self.assertEqual(q, "What needs you")
        self.assertEqual(a.count("•"), 5)
        self.assertEqual(MB.card([]), ("What needs you", MB.EMPTY))

    def test_calendar_today(self):
        calls = []

        def call(method, url, params):
            calls.append((url, params))
            return {"items": [{"id": "e1", "summary": "Standup", "start": {"dateTime": "2026-12-07T09:30:00+04:00"}},
                              {"id": "e2", "summary": "Gone", "status": "cancelled", "start": {"date": "2026-12-07"}},
                              {"id": "e3", "summary": "Holiday", "start": {"date": "2026-12-07"}}]}
        ev = MB.calendar_today(at(7), call=call)
        self.assertEqual([e["title"] for e in ev], ["Standup", "Holiday"])
        self.assertEqual(ev[0]["start"].astimezone(TZ).hour, 9)
        self.assertIsNone(ev[1]["start"])
        self.assertTrue(calls[0][0].endswith("/calendars/primary/events"))
        self.assertTrue(calls[0][1]["timeMax"].startswith("2026-12-07T23:59:59"))
        self.assertEqual(MB.calendar_today(at(7), call=mock.Mock(side_effect=OSError("offline"))), [])
        with mock.patch.object(MB, "google_connected", return_value=False):
            self.assertEqual(MB.calendar_today(at(7)), [])               # no Google: no calendar line


class Daily(unittest.TestCase):
    """The brief comes once a day at the first activity after 06:00, respects quiet hours, and its card is
    rewritten only when what needs the user changed, never mid-turn."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.patches = [mock.patch.object(P, "STATE_PATH", Path(self.tmp.name) / "proactive.json")]
        for p in self.patches:
            p.start()
        self.app = FakeApp(self.tmp.name)
        self.app.cfg["proactive"] = {"quiet_hours": ["23:00", "07:00"]}
        self.app.jobs.store.jobs.append({"id": "j1", "state": "NeedsYou", "ask": "Which one?", "who": "Maia"})
        self.pro = P.Proactive(self.app)
        self.clock = [1000.0]
        self.pro.brief.clock = lambda: self.clock[0]
        self.pro.brief.calendar = lambda now: [{"title": "Dentist", "start": at(16), "key": "cal:d"}]
        self.idle = [0.0]

    def tearDown(self):
        for p in self.patches:
            p.stop()
        self.tmp.cleanup()

    def step(self, now, quiet=None):
        with mock.patch.object(P.winutil, "idle_seconds", side_effect=lambda: self.idle[0]), \
                mock.patch.object(P, "quiet_reason", return_value=quiet):
            self.pro._brief(now)
        end = time.time() + 3
        while self.pro.brief.firing and time.time() < end:
            time.sleep(0.01)

    def test_once_a_day_after_six(self):
        self.step(at(5, 30))
        self.step(at(5, 30, ) + dt.timedelta(seconds=20))
        self.assertEqual(self.app.spoken, [])                           # before 06:00
        self.step(at(6, 40))                                            # first activity: armed
        self.step(at(6, 40, ) + dt.timedelta(seconds=5))
        self.assertEqual(self.app.spoken, [])                           # waits the arm delay
        self.step(at(6, 40) + dt.timedelta(seconds=12))
        self.assertEqual(len(self.app.spoken), 1)
        line = self.app.spoken[0]
        self.assertTrue(line.startswith("Good morning. One thing needs you: a question from Maia."), line)
        self.assertIn("Dentist", line)
        self.assertEqual(self.app.cards[-1][0], "What needs you")
        self.assertEqual(self.pro.state["morning_last_day"], "2026-12-07")    # the greeting went with it
        for s in (30, 60, 90):
            self.step(at(6, 41) + dt.timedelta(seconds=s))
        self.assertEqual(len(self.app.spoken), 1)                       # once a day

    def test_quiet_hours_wait(self):
        self.app.cfg["proactive"]["brief_after"] = "06:00"
        self.step(at(6, 10))
        self.step(at(6, 10) + dt.timedelta(seconds=12), quiet="quiet_hours")
        self.step(at(6, 10) + dt.timedelta(seconds=20), quiet="quiet_hours")
        self.assertEqual(self.app.spoken, [])
        self.step(at(7, 1))
        self.step(at(7, 1) + dt.timedelta(seconds=12))
        self.assertEqual(len(self.app.spoken), 1)

    def test_off_and_greeting_alone(self):
        self.app.cfg["proactive"]["brief"] = False
        self.step(at(8))
        self.step(at(8) + dt.timedelta(seconds=12))
        self.assertEqual(self.app.spoken, [])
        self.app.cfg["proactive"]["brief"] = True
        self.app.cfg["proactive"]["morning"] = False
        self.app.jobs.store.jobs.clear()
        self.pro.brief.calendar = lambda now: []
        self.step(at(8, 5))
        self.step(at(8, 5) + dt.timedelta(seconds=12))
        self.assertEqual(self.app.spoken, [])                           # nothing to say, no greeting wanted
        self.assertEqual(self.pro.state["brief_day"], "2026-12-07")

    def test_card_rewritten_only_on_change_never_mid_turn(self):
        self.step(at(7, 30))
        self.step(at(7, 30) + dt.timedelta(seconds=12))
        n = len(self.app.cards)
        b = self.pro.brief
        self.clock[0] += 60
        self.assertFalse(b.refresh(at(7, 32)))                          # nothing changed
        self.app.jobs.store.jobs[0]["state"] = "Working"                # Maia's question answered
        self.app.idle = False
        self.clock[0] += 60
        self.assertFalse(b.refresh(at(7, 33)))                          # mid-turn: not now
        self.app.idle = True
        self.clock[0] += 60
        self.assertTrue(b.refresh(at(7, 34)))
        self.assertEqual(len(self.app.cards), n + 1)
        self.assertNotIn("Maia", self.app.cards[-1][1])
        self.clock[0] += 5
        self.assertFalse(b.refresh(at(7, 34, ) + dt.timedelta(seconds=5)))   # throttled

    def test_what_needs_me_tool(self):
        with mock.patch.object(P, "_runner", self.pro):
            out = P.what_needs_me_tool({}, {})
        self.assertIn("Maia asks: Which one?", out)


class Suggestions(unittest.TestCase):
    def test_acted_and_hidden_recorded_and_hidden_twice_stops(self):
        state = {}
        day = [dt.date(2026, 12, 7)]
        box = P.SuggestionBox(state, clock=lambda: day[0])
        box.set_today([{"id": "s1", "title": "Compare laptops", "status": "new", "agent": "shopping"},
                       {"id": "s2", "title": "Read papers", "status": "new", "agent": "research"},
                       {"id": "s3", "title": "Make news a routine", "status": "new", "agent": "plan",
                        "routine": {"title": "n", "task": "n", "at": "08:00"}}])
        box.mark("s1", "dismissed")
        box.mark("s1", "dismissed")                                    # the same card twice counts once
        box.mark("s2", "started")
        box.mark("s3", "dismissed")
        self.assertEqual(state["suggestion_stats"]["shopping"]["hidden"], 1)
        self.assertEqual(state["suggestion_stats"]["research"]["acted"], 1)
        self.assertEqual(state["suggestion_stats"]["routine"]["hidden"], 1)
        self.assertEqual(box.blocked_kinds(), set())
        day[0] = dt.date(2026, 12, 8)
        box.set_today([{"id": "s1", "title": "Find a phone", "status": "new", "agent": "shopping"},
                       {"id": "s2", "title": "Make x a routine", "status": "new", "agent": "plan",
                        "routine": {"title": "x", "task": "x", "at": "09:00"}}])
        box.mark("s1", "dismissed")
        box.mark("s2", "dismissed")
        self.assertEqual(box.blocked_kinds(), {"shopping", "routine"})

    def test_generate_skips_blocked_kinds(self):
        state = {"suggestion_stats": {"shopping": {"hidden": 2, "acted": 0}, "routine": {"hidden": 2}}}
        box = P.SuggestionBox(state, clock=lambda: dt.date(2026, 12, 9))
        app = mock.Mock()
        app.memory_store = None
        seen = {}

        def complete(system, prompt, max_chars=0):
            seen["prompt"] = prompt
            return ("IDEA: Compare noise-cancelling headphones | PLAN: list 3 under 100 OMR\n"
                    "IDEA: Research spaced repetition for exams | PLAN: one-page summary")
        app.complete = complete
        jobs_list = [{"title": "News", "task": "summarise the oman news today", "created":
                      dt.datetime(2026, 12, d, 8).isoformat()} for d in (5, 6, 7, 8)]
        app.jobs.store.list.return_value = jobs_list
        with mock.patch("merope.agents_cast.classify_rules",
                        side_effect=lambda t: ("shopping",) if "headphones" in t else ("research",)):
            items = P.generate_suggestions(app, box, chats_dir=Path(tempfile.gettempdir()) / "no-chats-here")
        self.assertIn("don't suggest them: shopping", seen["prompt"])
        self.assertEqual([i["title"] for i in items], ["Research spaced repetition for exams"])
        self.assertEqual(items[0]["id"], "s1")


if __name__ == "__main__":
    unittest.main()
