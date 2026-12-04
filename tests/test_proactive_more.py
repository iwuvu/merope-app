"""Hermes-style proactivity: quiet hours, reminders, one-shot routines, habit routines, held updates."""
import datetime as dt
import time
import unittest

from merope import jobs, jobs_core, proactive as P


class Bits(unittest.TestCase):
    def test_window_wraps_midnight(self):
        at = lambda h, m=0: dt.datetime(2026, 11, 29, h, m)
        self.assertTrue(P.in_window(at(23, 30), "23:00", "07:00"))
        self.assertTrue(P.in_window(at(3), "23:00", "07:00"))
        self.assertFalse(P.in_window(at(12), "23:00", "07:00"))
        self.assertTrue(P.in_window(at(6), "05:00", "11:30"))

    def test_reminders(self):
        st = {}
        P.add_reminder(st, "stretch", time.time() - 1)
        P.add_reminder(st, "later", time.time() + 999)
        self.assertEqual([r["text"] for r in P.due_reminders(st, time.time())], ["stretch"])

    def test_one_shot_routines(self):
        r = jobs_core.normalize_routine({"title": "x", "task": "check the price", "in_minutes": 30})
        self.assertIn("once_at", r)
        r["approved"] = True
        self.assertFalse(jobs_core.is_due(r))
        self.assertTrue(jobs_core.is_due(r, dt.datetime.now() + dt.timedelta(minutes=31)))
        r["last_run"] = time.time()
        self.assertIsNone(jobs_core.next_due(r))
        self.assertIn("once", jobs_core.describe_routine(r))
        with self.assertRaises(ValueError):
            jobs_core.normalize_routine({"task": "x", "on": "2001-01-01 10:00"})
        self.assertIsNotNone(jobs_core.once_time({"on": "09:15"}))

    def test_routine_task_notepad_and_silent(self):
        t = jobs.routine_task({"task": "Check the changelog", "last_summary": "Nothing since 1.1.7"})
        self.assertIn("[SILENT]", t)
        self.assertIn("Last run said: Nothing since 1.1.7", t)

    def test_habit_routines(self):
        now = time.time()
        mk = lambda i, task: {"id": f"j{i}", "title": "Morning news", "task": task, "state": "Done",
                              "created": dt.datetime.fromtimestamp(now - i * 86400).replace(hour=8).isoformat()}
        js = [mk(1, "summarize the morning news for me"), mk(2, "summarize the morning news for me please"),
              mk(3, "summarize the morning news for me"), mk(4, "compare two laptops")]
        h = P.habit_routines(js, {}, now)
        self.assertEqual(len(h), 1)
        self.assertEqual((h[0]["times"], h[0]["at"]), (3, "08:00"))
        self.assertEqual(P.habit_routines(js, {h[0]["key"]: now}, now), [])   # offered: not again for 30 days


if __name__ == "__main__":
    unittest.main()


class StablePrompt(unittest.TestCase):
    """The system prompt must be identical turn to turn (warm CLI process + prompt cache); what changes goes in
    the turn's message (main.add_prompt_extra(dynamic=True), Companions.prompt_parts, spawn_policy split)."""

    def test_persona_stable_part_ignores_mood_and_quiet(self):
        from tests.test_companions import comp_for
        app, c = comp_for()
        s1, now1 = c.prompt_parts(["Note for this turn"])
        c.mood.update("text", "stressed", 0.9) if hasattr(c, "mood") and hasattr(c.mood, "update") else None
        c.be_quiet(30)
        s2, now2 = c.prompt_parts([])
        self.assertEqual(s1, s2)
        self.assertIn("Note for this turn", now1)
        self.assertIn("Quiet mode", now2)
        self.assertNotIn("Quiet mode", s2)

    def test_spawn_policy_split(self):
        import tempfile
        from pathlib import Path
        from tests.test_agents_cast import FakeApp
        with tempfile.TemporaryDirectory() as d:
            mgr = jobs.JobManager(FakeApp({"jobs": {}}), "claude", Path(d))
            mgr.pump = lambda: None
            before = jobs.spawn_policy(mgr, running=False)
            mgr.start("Compare three standing desks under 300", consent=False)
            self.assertEqual(jobs.spawn_policy(mgr, running=False), before)
            self.assertIn("Working now", jobs.spawn_policy(mgr, policy=False))
            self.assertNotIn("Working now", before)


class FastStart(unittest.TestCase):
    def test_split_speech(self):
        from merope.tts import split_speech
        self.assertEqual(split_speech("Yes, the user, you are right."), ["Yes, the user, you are right."])
        long = ("Pick something with two or three syllables that you don't say in normal talk, so I don't wake up "
                "by accident while you revise. Right Control keeps working too.")
        parts = split_speech(long)
        self.assertEqual(parts[0], "Pick something with two or three syllables that you don't say in normal talk,")
        self.assertEqual(" ".join(parts), long)
        self.assertEqual(len(parts), 3)

    def test_speaker_captions_whole_line_once(self):
        import queue
        from merope import tts
        sp = tts.Speaker.__new__(tts.Speaker)
        sp.gen, sp.speed, sp._whole, sp._tails = 0, 1.0, {}, set()
        sp._synth_q = queue.Queue()
        long = ("Pick something with two or three syllables that you don't say in normal talk, so I don't wake up "
                "by accident while you revise.")
        sp.say(long, on_start=lambda: None)
        items = [sp._synth_q.get_nowait() for _ in range(sp._synth_q.qsize())]
        self.assertEqual(len(items), 2)
        self.assertIsNotNone(items[0][2])
        self.assertIsNone(items[1][2])
        self.assertEqual(sp._whole[items[0][1]][0], long)
        self.assertTrue(sp._is_tail(items[1][1]))
        self.assertFalse(sp._is_tail(items[0][1]))


class Prewarm(unittest.TestCase):
    def test_cli_prewarm_spawns_once_and_take_is_warm(self):
        from merope import providers as PR

        class P:
            def __init__(self):
                self.alive = True

            def poll(self):
                return None if self.alive else 0

            def kill(self):
                self.alive = False
        cli = PR.ClaudeCodeCLI.__new__(PR.ClaudeCodeCLI)
        cli._lock, cli._standby, cli.system, cli._sync = __import__("threading").Lock(), {}, "SYS", True
        spawned = []
        cli._spawn = lambda system=None: spawned.append(system) or P()
        cli.prewarm()
        cli.prewarm()                       # already warm: no second process
        self.assertEqual(spawned, ["SYS"])
        cli._take("SYS")
        self.assertTrue(cli.last_warm)

    def test_app_prewarm_throttled(self):
        from merope import main as M
        app = M.App.__new__(M.App)
        calls = []
        app.provider = type("Prov", (), {"prewarm": lambda self: calls.append(1)})()
        app.prewarm()
        app.prewarm()
        time.sleep(0.2)
        self.assertEqual(calls, [1])
