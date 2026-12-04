"""Routine schedules (merope/routine_schedule.py + jobs_core): weekdays, cron, time zones, catch-up after sleep (one
run, never a flood), plain-English summaries, keep-awake while a routine job runs. Fake clocks only."""
import os
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("MEROPE_IGNORE_QUIET_CONTEXT", "1")

from merope import jobs, jobs_core, keepawake  # noqa: E402
from merope import routine_schedule as S  # noqa: E402

UTC = timezone.utc


class Words(unittest.TestCase):
    def test_parse_when(self):
        self.assertEqual(S.parse_when("weekdays at 8"), {"days": [1, 2, 3, 4, 5], "at": "08:00"})
        self.assertEqual(S.parse_when("every weekday at 8am"), {"days": [1, 2, 3, 4, 5], "at": "08:00"})
        self.assertEqual(S.parse_when("Mon/Wed 18:00"), {"days": [1, 3], "at": "18:00"})
        self.assertEqual(S.parse_when("mondays and wednesdays at 6pm"), {"days": [1, 3], "at": "18:00"})
        self.assertEqual(S.parse_when("weekends at 10:30"), {"days": [0, 6], "at": "10:30"})
        self.assertEqual(S.parse_when("Mon-Fri at 9:15"), {"days": [1, 2, 3, 4, 5], "at": "09:15"})
        self.assertEqual(S.parse_when("daily at 7:30"), {"at": "07:30"})
        self.assertEqual(S.parse_when("every 2 hours"), {"every_minutes": 120})
        self.assertEqual(S.parse_when("every 45 minutes"), {"every_minutes": 45})
        self.assertEqual(S.parse_when("cron 0 8 * * 1-5"), {"cron": "0 8 * * 1-5"})
        self.assertEqual(S.parse_when("0 9 1 * *"), {"cron": "0 9 1 * *"})
        self.assertEqual(S.parse_when("saturday at noon"), {"days": [6], "at": "12:00"})
        with self.assertRaises(S.InvalidSchedule):
            S.parse_when("weekdays")             # no time
        with self.assertRaises(ValueError):
            S.parse_when("")

    def test_parse_days(self):
        self.assertEqual(S.parse_days(["mon", "wed"]), [1, 3])
        self.assertEqual(S.parse_days("weekdays"), [1, 2, 3, 4, 5])
        self.assertEqual(S.parse_days([7, 1]), [0, 1])        # 7 is Sunday too
        with self.assertRaises(S.InvalidSchedule):
            S.parse_days("someday")

    def test_summary(self):
        self.assertEqual(S.summary({"days": [1, 2, 3, 4, 5], "at": "08:00"}), "Weekdays at 08:00")
        self.assertEqual(S.summary({"days": [1, 3], "at": "18:00", "tz": "Asia/Muscat"}),
                         "Mondays and Wednesdays at 18:00 (Asia/Muscat time)")
        self.assertEqual(S.summary({"cron": "0 8 * * 1-5"}), "Weekdays at 08:00")
        self.assertEqual(S.summary({"cron": "*/15 * * * *"}), "Every 15 minutes")
        self.assertEqual(S.summary({"cron": "0 9 1 * *"}), "Monthly on the 1st at 09:00")
        self.assertEqual(S.summary({"cron": "5 4 1 1 *"}), "On the schedule 5 4 1 1 *")


class Cron(unittest.TestCase):
    def test_fields(self):
        c = S.parse_cron("*/20 9-17 * jan-mar mon,fri")
        self.assertEqual(c["minute"], [0, 20, 40])
        self.assertEqual(c["hour"], list(range(9, 18)))
        self.assertEqual(c["month"], {1, 2, 3})
        self.assertEqual(c["dow"], {1, 5})
        for bad in ("0 8 * *", "61 8 * * *", "0 8 * * 9", "x 8 * * *", "0 8 5-1 * *"):
            with self.assertRaises(S.InvalidSchedule, msg=bad):
                S.parse_cron(bad)

    def test_dom_or_dow(self):
        r = {"cron": "0 9 1 * 1", "tz": "UTC"}   # the 1st OR any Monday (classic cron)
        got = S.next_dates(r, datetime(2026, 12, 1, 10, 0, tzinfo=UTC), 3)
        self.assertEqual([d.day for d in got], [7, 14, 21])
        got = S.next_after(r, datetime(2026, 12, 28, 10, 0, tzinfo=UTC))
        self.assertEqual((got.month, got.day), (1, 1))


class Next(unittest.TestCase):
    def test_weekdays_in_a_zone(self):
        r = {"days": [1, 2, 3, 4, 5], "at": "08:00", "tz": "Asia/Muscat"}        # UTC+4
        fri = datetime(2026, 12, 4, 5, 0, tzinfo=UTC)                           # Fri 09:00 Muscat
        nxt = S.next_after(r, fri)
        self.assertEqual(nxt, datetime(2026, 12, 7, 4, 0, tzinfo=UTC))          # Mon 08:00 Muscat
        self.assertEqual(S.next_after(r, datetime(2026, 12, 4, 3, 0, tzinfo=UTC)),
                         datetime(2026, 12, 4, 4, 0, tzinfo=UTC))               # later the same Friday

    def test_dst_gap_and_repeat(self):
        r = {"cron": "30 2 * * *", "tz": "Europe/London"}
        # 29 Mar 2026: 01:00 -> 02:00 BST, so 02:30 doesn't exist: it fires after the gap, once
        got = S.next_after(r, datetime(2026, 3, 28, 12, 0, tzinfo=UTC))
        self.assertEqual(got, datetime(2026, 3, 29, 1, 30, tzinfo=UTC))
        r = {"cron": "30 1 * * *", "tz": "Europe/London"}
        # 25 Oct 2026: 01:30 happens twice; only the first one runs
        a = S.next_after(r, datetime(2026, 10, 24, 12, 0, tzinfo=UTC))
        b = S.next_after(r, a)
        self.assertEqual(a, datetime(2026, 10, 25, 0, 30, tzinfo=UTC))
        self.assertEqual(b, datetime(2026, 10, 26, 1, 30, tzinfo=UTC))

    def test_latest_due_counts_missed(self):
        r = {"cron": "0 8 * * 1-5", "tz": "UTC"}
        first = datetime(2026, 11, 30, 8, 0, tzinfo=UTC)                        # Mon
        latest, passed = S.latest_due(r, first, datetime(2026, 12, 4, 12, 0, tzinfo=UTC))
        self.assertEqual((latest.day, passed), (4, 4))


class Routines(unittest.TestCase):
    def test_normalize_new_kinds(self):
        r = jobs_core.normalize_routine({"task": "news", "when": "weekdays at 8"})
        self.assertEqual((r["days"], r["at"]), ([1, 2, 3, 4, 5], "08:00"))
        r = jobs_core.normalize_routine({"task": "news", "days": ["mon", "wed"], "at": "6pm", "tz": "Asia/Muscat"})
        self.assertEqual((r["days"], r["at"], r["tz"]), ([1, 3], "18:00", "Asia/Muscat"))
        r = jobs_core.normalize_routine({"task": "x", "cron": "0  8 * * 1-5"})
        self.assertEqual(r["cron"], "0 8 * * 1-5")
        self.assertNotIn("days", jobs_core.normalize_routine({"task": "x", "days": "every day", "at": "07:00"}))
        for bad in ({"task": "x", "days": ["mon"]}, {"task": "x", "cron": "0 8 * *"}, {"task": "x", "at": "8",
                    "tz": "Mars/Base"}, {"task": "x"}):
            with self.assertRaises(ValueError, msg=bad):
                jobs_core.normalize_routine(bad)
        self.assertEqual(jobs_core.describe_routine(jobs_core.normalize_routine({"task": "x", "when": "Mon/Wed 18:00"})),
                         "Mondays and Wednesdays at 18:00")
        self.assertEqual(jobs_core.describe_routine({"at": "07:30"}), "daily at 07:30")   # old routines unchanged

    def test_next_due_weekdays(self):
        r = jobs_core.normalize_routine({"task": "x", "when": "weekdays at 8"})
        r["approved"], r["created"] = True, datetime(2026, 12, 4, 9, 0).timestamp()      # a Friday, 09:00 local
        self.assertEqual(jobs_core.next_due(r), datetime(2026, 12, 7, 8, 0))            # Monday 08:00
        self.assertFalse(jobs_core.is_due(r, datetime(2026, 12, 6, 12, 0)))              # the weekend
        self.assertTrue(jobs_core.is_due(r, datetime(2026, 12, 7, 8, 0)))


class FakeApp:
    def __init__(self):
        self.cfg = {"jobs": {}}
        self.logs, self.spoken = [], []
        self.fx = mock.Mock()
        self.speaker = None
        self.recorder = None

    def save_config(self):
        pass

    def log(self, who, text):
        self.logs.append((who, text))

    def earcon(self, name):
        pass

    def speak(self, text, **k):
        self.spoken.append(text)

    def is_idle(self):
        return True

    def consent(self, *a, **k):
        return "allow"


class CatchUp(unittest.TestCase):
    """The computer slept through a week of weekday runs: the routine runs once, with a catch-up note."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.app = FakeApp()
        self.mgr = jobs.JobManager(self.app, "claude", Path(self.tmp.name))
        self.started = []
        self.mgr.start = lambda task, title, **kw: self.started.append((task, kw)) or {"id": f"j{len(self.started)}"}

    def tearDown(self):
        self.tmp.cleanup()

    def test_one_run_after_sleep(self):
        r = self.mgr.add_routine({"title": "News", "task": "summarise the news", "when": "weekdays at 8"}, True)
        r["created"] = datetime(2026, 11, 27, 9, 0).timestamp()          # Fri; asleep until next Thursday noon
        with mock.patch.object(jobs.JobManager, "nudge_waiting", return_value=[]):
            self.mgr._last_tick = datetime(2026, 11, 27, 9, 0).timestamp()
            ids = self.mgr.tick(datetime(2026, 12, 3, 12, 0))
            self.assertEqual(len(ids), 1)
            self.assertIn("3 earlier run(s)", self.started[0][0])          # Mon, Tue, Wed passed over
            self.assertEqual(self.started[0][1]["routine_id"], r["id"])
            self.assertEqual(self.mgr.tick(datetime(2026, 12, 3, 12, 0, 30)), [])   # no flood
            self.assertEqual(self.mgr.tick(datetime(2026, 12, 4, 8, 0, 10)), ["j2"])  # Friday's run, as usual
            self.assertNotIn("earlier run", self.started[1][0])

    def test_routine_job_holds_sleep_off(self):
        r = self.mgr.add_routine({"title": "News", "task": "x", "every_minutes": 60}, True)
        job = self.mgr.store.create("x", "News", self.mgr.data, r["id"])
        seen = []

        class FakeHold:
            def __init__(self, reason):
                seen.append(("enter", reason))

            def __enter__(self):
                return self

            def __exit__(self, *a):
                seen.append(("exit",))
        with mock.patch.object(keepawake, "hold", FakeHold), \
                mock.patch.object(self.mgr, "run", side_effect=lambda jid, p: seen.append(("run", jid))), \
                mock.patch.object(self.mgr, "pump"):
            self.mgr._run_safe(job["id"], "x")
            plain = self.mgr.store.create("y", "Plain", self.mgr.data)
            self.mgr._run_safe(plain["id"], "y")
        self.assertEqual(seen, [("enter", "routine: News"), ("run", job["id"]), ("exit",), ("run", plain["id"])])


class KeepAwake(unittest.TestCase):
    def test_windows(self):
        k = mock.Mock()
        k.SetThreadExecutionState.return_value = 0x80000000
        with keepawake.Hold("r", platform="win32", kernel32=k) as h:
            self.assertTrue(h.active)
        calls = [c.args[0] for c in k.SetThreadExecutionState.call_args_list]
        self.assertEqual(calls, [keepawake.ES_CONTINUOUS | keepawake.ES_SYSTEM_REQUIRED, keepawake.ES_CONTINUOUS])

    def test_mac(self):
        proc = mock.Mock()
        popen = mock.Mock(return_value=proc)
        with keepawake.Hold("r", platform="darwin", popen=popen):
            pass
        args = popen.call_args.args[0]
        self.assertEqual(args[:4], ["caffeinate", "-i", "-w", str(os.getpid())])
        proc.terminate.assert_called_once()

    def test_failure_never_raises(self):
        with keepawake.Hold("r", platform="darwin", popen=mock.Mock(side_effect=OSError("no caffeinate"))) as h:
            self.assertFalse(h.active)
        with keepawake.Hold("r", platform="linux") as h:
            self.assertFalse(h.active)


if __name__ == "__main__":
    unittest.main()
