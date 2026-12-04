"""Receipt now, result later (merope/results.py + jobs.py): the durable result queue, the bridge line, receipts,
delivery at a quiet moment, and results surviving a barge-in and a restart. Fakes only: no Claude CLI, no audio,
nothing written outside a temp folder.
    .venv\\Scripts\\python -m unittest tests.test_result_queue -v
"""
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from merope import jobs, jobs_core  # noqa: E402
from merope import results as R  # noqa: E402


class Clock:
    def __init__(self, t=1000.0):
        self.t = t

    def __call__(self):
        return self.t


class FakeFx:
    def __init__(self):
        self.sent = []

    def send(self, **cmd):
        self.sent.append(cmd)

    def say(self, text):
        pass


class FakeSpeaker:
    """after_all runs the callback only if nothing cut the line off (like the real Speaker's gen check)."""

    def __init__(self):
        self.said, self.waiting = [], []
        self.playing, self.last_end = False, 0.0
        self.hold = False

    def say(self, text, on_start=None, voice=None, speed=None):
        self.said.append(text)
        if on_start:
            on_start()

    def after_all(self, cb):
        if self.hold:
            self.waiting.append(cb)
        else:
            cb()

    def cut(self):
        self.waiting.clear()


class FakeApp:
    def __init__(self):
        self.cfg = {"jobs": {}}
        self.fx = FakeFx()
        self.speaker = FakeSpeaker()
        self.logs, self.spoken, self.earcons = [], [], []
        self.tools = None
        self.provider = None
        self.plugins = {}
        self.recorder = None

    def save_config(self):
        pass

    def log(self, who, text):
        self.logs.append((who, text))

    def earcon(self, name):
        self.earcons.append(name)

    def speak(self, text, marks=(), who=None):
        self.spoken.append(text)
        self.speaker.say(text)

    def set_state(self, *a, **k):
        pass

    def consent(self, *a, **k):
        return "allow"


class Pure(unittest.TestCase):
    def test_verdict_first_and_at_most_30_words(self):
        self.assertEqual(R.verdict("Cheapest is 212 rials on Oman Air. Details follow here."),
                         "Cheapest is 212 rials on Oman Air. Details follow here.")
        long = "First sentence is short. " + " ".join(["word"] * 40) + "."
        self.assertEqual(R.verdict(long), "First sentence is short.")
        v = R.verdict(" ".join(f"w{i}" for i in range(50)))
        self.assertEqual(len(v.split()), 30)
        self.assertTrue(v.endswith("..."))
        self.assertEqual(R.verdict(""), "")

    def test_receipt_names_who_and_the_job_never_done(self):
        self.assertEqual(R.receipt("Electra", "Flight prices to London"), "Electra's on flight prices to London.")
        self.assertEqual(R.receipt("", "Fix the printer", self_task=True), "I'm on fix the printer.")
        self.assertEqual(R.receipt("Atlas", "USB drivers"), "Atlas's on USB drivers.")   # an acronym keeps its case
        self.assertNotIn("done", R.receipt("Electra", "Flight prices").lower())

    def test_spoken_line_has_bridge_verdict_and_offer(self):
        line = R.spoken_line({"kind": "result", "title": "Flight prices", "text": "Oman Air is cheapest at 212."})
        self.assertEqual(line, "About flight prices: Oman Air is cheapest at 212. Want the details?")
        q = R.spoken_line({"kind": "question", "title": "Flight prices", "text": "Economy or business?"})
        self.assertEqual(q, "About flight prices: I need you. Economy or business?")
        self.assertTrue(R.spoken_line({"kind": "result", "title": "", "text": "x"}).startswith("About that earlier"))


class Queue(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.clock = Clock()
        self.q = R.ResultQueue(Path(self.tmp.name) / "results", clock=self.clock)

    def test_durable_oldest_first_and_survives_restart(self):
        a = self.q.add("result", "A is done.", "j1", "Alpha")
        self.clock.t += 1
        b = self.q.add("question", "Which one?", "j2", "Beta")
        again = R.ResultQueue(Path(self.tmp.name) / "results")     # a restart
        self.assertEqual([i["id"] for i in again.items()], [a["id"], b["id"]])
        files = list((Path(self.tmp.name) / "results").glob("*.json"))
        self.assertEqual(len(files), 2)
        self.assertNotIn(b"\r\n", files[0].read_bytes())

    def test_one_item_per_job(self):
        self.q.add("question", "Which one?", "j1", "Alpha")
        self.clock.t += 1
        self.q.add("result", "Done after all.", "j1", "Alpha")
        self.assertEqual([i["kind"] for i in self.q.items()], ["result"])

    def test_inflight_done_and_due_again(self):
        it = self.q.add("result", "A.", "j1", "Alpha")
        self.q.sent(it["id"])
        self.assertEqual(self.q.ready(), [])
        self.clock.t += R.INFLIGHT_S + 1          # handed to the speaker, never heard: due again
        self.assertEqual(len(self.q.ready()), 1)
        self.q.done(it["id"])
        self.assertEqual(self.q.items(), [])

    def test_settle_after_barge_in(self):
        heard = self.q.add("result", "Heard this one.", "j1", "Alpha")
        cut = self.q.add("result", "Cut this one off.", "j2", "Beta")
        for it in (heard, cut):
            self.q.sent(it["id"])
        self.q.settle(heard=["Electra here. " + R.spoken_line(heard)], unheard=[R.spoken_line(cut)])
        left = self.q.items()
        self.assertEqual([i["id"] for i in left], [cut["id"]])      # never dropped
        self.assertEqual(len(self.q.ready()), 1)                    # and due again at the next quiet moment


class JobsHandOff(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        p = mock.patch.dict(os.environ, {"MEROPE_IGNORE_QUIET_CONTEXT": "1"})
        p.start()
        self.addCleanup(p.stop)
        self.app = FakeApp()
        self.mgr = jobs.JobManager(self.app, "claude", Path(self.tmp.name))
        self.mgr.pump = lambda: None

    def tools(self):
        reg = {}
        self.app.tools = mock.Mock(register=lambda tool: reg.setdefault(tool.name, tool))
        jobs._register_tools(self.app, self.mgr)
        return reg

    def test_queue_lives_in_the_jobs_folder_in_tests(self):
        self.assertEqual(self.mgr.results.folder, Path(self.tmp.name) / "pending-results")
        self.assertEqual(R.DIR.parts[-3:], ("data", "pending", "results"))

    def test_start_job_gives_a_receipt_and_no_im_on_chatter(self):
        reg = self.tools()
        with mock.patch.object(self.mgr, "ask_start", return_value=True):
            out = reg["start_job"].fn({"task": "Research flight prices to London", "title": "Flight prices", "agent": "Electra"}, {})
        self.assertIn('"Electra\'s on flight prices."', out)
        self.assertIn("Never say it's done", out)
        self.assertIn("task-sent", self.app.earcons)
        job = self.mgr.store.list()[0]
        self.assertTrue(job["receipted"])
        p = mock.Mock()
        p.stdout = iter([])
        p.returncode = 1
        p.wait = lambda *a, **k: 1
        p.poll = lambda: 1
        with mock.patch.object(jobs.subprocess, "Popen", return_value=p):
            self.mgr.run(job["id"], job["task"])
        self.assertFalse(any("I'm on" in s for s in self.app.speaker.said))
        self.assertNotIn("agent-launch", self.app.earcons)      # one chime for the hand-off, not two

    def test_do_task_receipt(self):
        reg = self.tools()
        with mock.patch.object(self.mgr, "ask_start", return_value=True):
            out = reg["do_task"].fn({"task": "Remove the old printer", "title": "Old printer"}, {})
        self.assertIn('"I\'m on old printer."', out)

    def test_result_waits_for_a_quiet_moment_then_is_an_aside(self):
        job = self.mgr.start("Research the Pleiades", "Pleiades facts", consent=False)
        sp = self.app.speaker
        sp.playing = True                                        # Merope is mid-sentence
        self.assertFalse(self.mgr.announce("Seven sisters, six visible. More in the file.", job, "result"))
        self.assertEqual(sp.said, [])
        self.assertEqual(len(self.mgr.results.items()), 1)
        sp.playing, sp.last_end = False, time.time()             # just stopped: still too soon
        self.assertEqual(self.mgr.deliver_results(), 0)
        sp.last_end = time.time() - 5
        self.assertEqual(self.mgr.deliver_results(), 1)
        self.assertEqual(sp.said[-1], "Electra here. About pleiades facts: Seven sisters, six visible. More in the "
                                      "file. Want the details?")
        self.assertIn("result-arriving", self.app.earcons)
        self.assertEqual(self.mgr.results.items(), [])          # heard: gone

    def test_barge_in_keeps_results_and_drops_chatter(self):
        job = self.mgr.start("Research the Pleiades", "Pleiades facts", consent=False)
        sp = self.app.speaker
        sp.hold = True                                           # the line is playing when the user talks
        self.mgr.held = [(time.time(), "I'm still on it.", job["id"])]
        self.assertTrue(self.mgr.announce("Seven sisters.", job, "result"))
        line = sp.said[-1]
        sp.cut()
        self.mgr.on_barge_in(heard=[], unheard=[line])
        self.assertEqual(self.mgr.held, [])                      # chatter dropped
        self.assertEqual(len(self.mgr.results.items()), 1)       # the result is not
        self.assertEqual(len(self.mgr.results.ready()), 1)
        # a restart before it was said: still there
        again = jobs.JobManager(self.app, "claude", Path(self.tmp.name))
        self.assertEqual(len(again.results.items()), 1)
        sp.hold = False
        sp.last_end = 0
        self.assertEqual(again.deliver_results(), 1)
        self.assertEqual(again.results.items(), [])

    def test_answering_a_question_drops_it(self):
        job = self.mgr.start("Research the Pleiades", "Pleiades facts", consent=False)
        self.app.speaker.playing = True
        self.mgr.announce("Which catalogue?", job, "question")
        self.mgr.store.update(job["id"], session_id="s1", state="NeedsYou")
        with mock.patch("merope.followup.with_screen", return_value="Messier"):
            self.mgr.answer(job["id"], "Messier")
        self.assertEqual(self.mgr.results.items(), [])

    def test_failed_run_queues_an_error(self):
        job = self.mgr.start("Research the Pleiades", "Pleiades facts", consent=False)
        self.app.speaker.playing = True
        st = jobs_core.StreamState()
        st.done, st.is_error, st.error = True, True, "boom"
        p = mock.Mock(returncode=1)
        self.mgr._finish(job["id"], p, st, Path(self.tmp.name) / "none.txt")
        items = self.mgr.results.items()
        self.assertEqual([i["kind"] for i in items], ["error"])
        self.assertIn("error", self.app.earcons)

    def test_speak_updates_off_queues_nothing(self):
        self.app.cfg["jobs"]["speak_updates"] = False
        job = self.mgr.start("Research the Pleiades", consent=False)
        self.assertFalse(self.mgr.announce("x", job, "result"))
        self.assertEqual(self.mgr.results.items(), [])


if __name__ == "__main__":
    unittest.main()
