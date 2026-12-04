"""Check after update (merope/update_guard.py) and "never restart at a bad moment" (updater.busy_reason, jitter).

    .venv\\Scripts\\python -m unittest tests.test_update_guard -v
"""
import random
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from merope import update_guard as ug  # noqa: E402
from merope import updater  # noqa: E402


class Clock:
    def __init__(self, t=1000.0):
        self.t = t

    def __call__(self):
        return self.t


class FakeTimer:
    made = []

    def __init__(self, delay, fn):
        self.delay, self.fn, self.daemon = delay, fn, False
        FakeTimer.made.append(self)

    def start(self):
        pass


class GuardSteps(unittest.TestCase):
    def setUp(self):
        self.data = Path(tempfile.mkdtemp())
        self.g = ug.Guard(self.data, Clock())

    def test_nothing_pending(self):
        self.assertEqual(self.g.on_start("abc"), "none")

    def test_good_after_two_minutes(self):
        self.g.mark_applied("new", "old", "v1.6.2", "v1.6.1")
        self.assertEqual(self.g.on_start("new"), "probation")
        self.assertFalse(self.g.applied.exists())
        self.assertEqual(self.g.on_probation()["starts"], 1)
        self.assertTrue(self.g.mark_good())
        self.assertEqual(self.g.on_start("new"), "none")

    def test_one_crash_is_forgiven_two_roll_back(self):
        self.g.mark_applied("new", "old", "v1.6.2", "v1.6.1")
        self.assertEqual(self.g.on_start("new"), "probation")      # first start: crashed before 120 s
        self.assertEqual(self.g.on_start("new"), "probation")      # second start (1 failed): crashed again
        self.assertEqual(self.g.on_start("new"), "rollback")       # third start: 2 failed starts
        note = self.g.rolled_back("old1234")
        self.assertEqual(note["bad_version"], "v1.6.2")
        self.assertEqual(note["to_version"], "v1.6.1")
        self.assertIn("new", self.g.bad())
        self.assertFalse(self.g.probation.exists())
        self.assertEqual(self.g.take_notice()["bad_sha"], "new")
        self.assertIsNone(self.g.take_notice())                    # told once

    def test_second_start_that_stays_up_is_good(self):
        self.g.mark_applied("new", "old")
        self.g.on_start("new")
        self.assertEqual(self.g.on_start("new"), "probation")
        self.g.mark_good()
        self.assertEqual(self.g.on_start("new"), "none")

    def test_verify_after_relaunch(self):
        self.g.mark_applied("new", "old")
        self.assertEqual(self.g.on_start("old"), "not_loaded")
        self.assertFalse(self.g.probation.exists())

    def test_other_build_clears_probation(self):
        self.g.mark_applied("new", "old")
        self.g.on_start("new")
        self.assertEqual(self.g.on_start("manual-rollback"), "none")
        self.assertFalse(self.g.probation.exists())


class Startup(unittest.TestCase):
    """update_guard.startup() over a real archive layout, with a fake timer."""

    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        (self.root / "merope").mkdir()
        (self.root / "merope" / "a.py").write_text("v1")
        (self.root / ".manifest").write_text("merope/a.py\n")
        (self.root / "VERSION").write_text("1.6.1\n")
        updater.write_build("aaaaaaa1", 1, self.root / "BUILD")
        updater.snapshot(self.root, ["merope/a.py"])                 # what apply_blob saves before an update
        (self.root / "merope" / "a.py").write_text("v2 broken")
        updater.write_build("bbbbbbb2", 2, self.root / "BUILD")
        ug.Guard(self.root / "data").mark_applied("bbbbbbb2", "aaaaaaa1", "v1.6.2", "1.6.1")
        FakeTimer.made = []

    def test_two_failed_starts_roll_back(self):
        self.assertEqual(ug.startup(self.root, timer=FakeTimer), "probation")
        self.assertEqual(FakeTimer.made[-1].delay, ug.GOOD_AFTER_S)
        self.assertEqual(ug.startup(self.root, timer=FakeTimer), "probation")
        self.assertEqual(ug.startup(self.root, timer=FakeTimer), "rollback")
        self.assertEqual((self.root / "merope" / "a.py").read_text(), "v1")
        self.assertEqual(updater.read_build(self.root / "BUILD")[0], "aaaaaaa1")
        g = ug.Guard(self.root / "data")
        self.assertIn("bbbbbbb2", g.bad())
        self.assertTrue(g.notice.exists())
        self.assertEqual(ug.startup(self.root, timer=FakeTimer), "none")   # the old build starts normally

    def test_timer_marks_good(self):
        ug.startup(self.root, timer=FakeTimer)
        FakeTimer.made[-1].fn()
        self.assertEqual(ug.startup(self.root, timer=FakeTimer), "none")
        self.assertEqual((self.root / "merope" / "a.py").read_text(), "v2 broken")

    def test_apply_blob_writes_the_marker(self):
        import io
        import tarfile
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w:gz") as tf:
            info = tarfile.TarInfo("r/merope/merope/a.py")
            info.size = 2
            tf.addfile(info, io.BytesIO(b"v3"))
        updater.apply_blob({"latest": "ccccccc3", "latest_t": 3, "version": "v1.6.3"}, buf.getvalue(), self.root)
        a = ug.Guard(self.root / "data")._read(ug.Guard(self.root / "data").applied)
        self.assertEqual((a["to"], a["from"], a["version"]), ("ccccccc3", "bbbbbbb2", "v1.6.3"))


def app(**kw):
    a = SimpleNamespace(is_idle=lambda: True, speaker=SimpleNamespace(playing=False), wake=[],
                        consents=SimpleNamespace(_queue=[]), live_approvals=SimpleNamespace(open={}),
                        asks=SimpleNamespace(pending=lambda: False), jobs=SimpleNamespace(running=set()))
    for k, v in kw.items():
        setattr(a, k, v)
    return a


class Busy(unittest.TestCase):
    def test_free(self):
        self.assertEqual(updater.busy_reason(app()), "")
        self.assertEqual(updater.busy_reason(SimpleNamespace()), "")       # a bare app: nothing to wait for

    def test_each_reason(self):
        self.assertIn("voice", updater.busy_reason(app(in_call=True)))
        self.assertIn("voice", updater.busy_reason(app(wake=[SimpleNamespace(window_open=lambda: True)])))
        self.assertEqual(updater.busy_reason(app(speaker=SimpleNamespace(playing=True))), "speaking")
        self.assertIn("talking", updater.busy_reason(app(is_idle=lambda: False)))
        self.assertIn("answer", updater.busy_reason(app(consents=SimpleNamespace(_queue=[{"id": 1}]))))
        self.assertIn("answer", updater.busy_reason(app(live_approvals=SimpleNamespace(open={"x": 1}))))
        self.assertIn("answer", updater.busy_reason(app(asks=SimpleNamespace(pending=lambda: True))))
        self.assertIn("task", updater.busy_reason(app(jobs=SimpleNamespace(running={"j1"}))))

    def test_restart_waits_for_a_quiet_moment(self):
        busy = {"n": 5}
        a = app()
        a.log = lambda *x: None

        def is_idle():
            busy["n"] -= 1
            return busy["n"] < 0
        a.is_idle = is_idle
        slept = []
        restarted = []
        updater.state["pending_restart"] = True
        with mock.patch("merope.restart.restart_now", lambda: restarted.append(1)):
            updater._restart_when_idle(a, sleep=slept.append)
        self.assertEqual(restarted, [1])
        # 5 busy checks, then IDLE_CHECKS calm ones in a row
        self.assertEqual(len(slept), 5 + updater.IDLE_CHECKS)

    def test_quit_cancels_a_waiting_restart(self):
        a = app(is_idle=lambda: False)
        restarted = []
        updater.state["pending_restart"] = True
        calls = []

        def sleep(s):
            calls.append(s)
            if len(calls) == 3:
                updater.shutdown(a)
        with mock.patch("merope.restart.restart_now", lambda: restarted.append(1)):
            updater._restart_when_idle(a, sleep=sleep)
        self.assertEqual(restarted, [])


class Jitter(unittest.TestCase):
    def test_hourly_plus_up_to_five_minutes(self):
        rng = random.Random(7)
        waits = [updater.next_wait(updater.settings({}), rng) for _ in range(200)]
        self.assertTrue(all(3600 <= w <= 3900 for w in waits))
        self.assertGreater(max(waits) - min(waits), 200)
        self.assertEqual(updater.next_wait({"check_minutes": 1}, SimpleNamespace(uniform=lambda a, b: 0)), 300)
        self.assertEqual(updater.next_wait({"check_minutes": "x"}, SimpleNamespace(uniform=lambda a, b: 0)), 3600)


if __name__ == "__main__":
    unittest.main()
