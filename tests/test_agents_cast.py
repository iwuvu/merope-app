"""Agent cast, per-utterance voices, the job watchdog (idle stop / Retry / Keep going), morning task ideas and the
welcome-tour ideas. Fake processes, clocks, Kokoro and models: never starts the Claude CLI, never speaks, never
writes config.json or data/.

    .venv\\Scripts\\python -m unittest tests.test_agents_cast -v
"""
import copy
import datetime as dt
import json
import os
import queue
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

from merope import agents_cast as ac  # noqa: E402
from merope import extras, jobs, jobs_core, jobs_ui, proactive  # noqa: E402
from merope import tts  # noqa: E402


# ================================================================================================== fakes
class FakeFx:
    def __init__(self):
        self.sent, self.cards, self.marks, self.lines = [], [], [], []

    def send(self, **cmd):
        self.sent.append(cmd)

    def card(self, q, a):
        self.cards.append((q, a))

    def draw(self, mark):
        self.marks.append(mark)

    def say(self, text):
        self.lines.append(text)


class FakeSpeaker:
    def __init__(self):
        self.said = []

    def say(self, text, on_start=None, voice=None, speed=None):
        self.said.append((text, voice, speed))
        if on_start:
            on_start()

    def after_all(self, cb):
        cb()


class FakeApp:
    def __init__(self, cfg=None):
        self.cfg = cfg if cfg is not None else {"jobs": {}}
        self.fx = FakeFx()
        self.speaker = FakeSpeaker()
        self.logs, self.spoken, self.asked, self.earcons, self.states = [], [], [], [], []
        self.saves = 0
        self.tools = None
        self.provider = None
        self.plugins = {}

    def save_config(self):
        self.saves += 1

    def log(self, who, text):
        self.logs.append((who, text))

    def earcon(self, name):
        self.earcons.append(name)

    def speak(self, text, marks=()):
        self.spoken.append((text, list(marks)))

    def set_state(self, state, label=""):
        self.states.append(state)

    def ask(self, text, typed=False):
        self.asked.append(text)

    def consent(self, *a, **k):
        return "allow"

    def is_idle(self):
        return True


class FakeProc:
    """A claude process: yields the given stream-json lines, then hangs (hang=True) until killed, or ends."""
    _pid = 1000

    def __init__(self, lines, hang=True):
        self.q = queue.Queue()
        for ln in lines:
            self.q.put(ln if ln.endswith("\n") else ln + "\n")
        if not hang:
            self.q.put(None)
        self.returncode = None
        FakeProc._pid += 1
        self.pid = FakeProc._pid
        self.consumed = 0

    @property
    def stdout(self):
        return self

    def __iter__(self):
        return self

    def __next__(self):
        ln = self.q.get(timeout=10)
        if ln is None:
            if self.returncode is None:
                self.returncode = 0
            raise StopIteration
        self.consumed += 1
        return ln

    def kill(self):
        if self.returncode is None:
            self.returncode = -9
            self.q.put(None)

    def poll(self):
        return self.returncode

    def wait(self, timeout=None):
        return self.returncode


def init_line(session="sess-1"):
    return json.dumps({"type": "system", "subtype": "init", "session_id": session, "mcp_servers": []})


def result_line(text, session="sess-1"):
    return json.dumps({"type": "result", "subtype": "success", "result": text, "session_id": session})


class Clock:
    def __init__(self, t=1000.0):
        self.t = t

    def __call__(self):
        return self.t


# ================================================================================================== cast
class Classification(unittest.TestCase):
    def test_rules_pick_the_right_character(self):
        cases = {
            "Research the history of the Pleiades and find good sources": "research",
            "Draft a cover letter for the design job and proofread it": "writing",
            "Fix the bug in my python script and rename the files": "code",
            "Plan a weekend trip itinerary for May": "plan",
            "Compare prices of three standing desks and find the cheapest deal": "shopping",
            "Analyze my expenses spreadsheet and make a chart of the trend": "data",
            "Open the website and fill out the booking form": "web",
            "Write a poem for my mum's birthday": "personal",
        }
        for task, want in cases.items():
            with self.subTest(task=task):
                self.assertEqual(ac.classify_rules(task)[0], want)

    def test_ambiguous_asks_the_model_once_and_caches(self):
        task = "Handle the thing for Sam"
        key, sure = ac.classify_rules(task)
        self.assertFalse(sure)
        calls = []

        def complete(system, text):
            calls.append(text)
            return "Category: plan."
        with tempfile.TemporaryDirectory() as d:
            cache = ac.Cache(Path(d) / "agents.json")
            self.assertEqual(ac.classify(task, complete, cache), ("plan", "model"))
            self.assertEqual(ac.classify(task, complete, ac.Cache(Path(d) / "agents.json")), ("plan", "model"))
        self.assertEqual(len(calls), 1)  # the second answer came from the cache file

    def test_confident_rules_skip_the_model_and_failures_fall_back(self):
        boom = mock.Mock(side_effect=RuntimeError("offline"))
        self.assertEqual(ac.classify("Compare prices of laptops under $800", boom), ("shopping", "rules"))
        boom.assert_not_called()
        self.assertEqual(ac.classify("Handle the thing for Sam", boom)[1], "rules")
        self.assertEqual(ac.classify("Handle the thing", lambda s, t: "no idea")[1], "rules")

    def test_parse_key_aliases(self):
        self.assertEqual(ac.parse_key("research"), "research")
        self.assertEqual(ac.parse_key("I'd say Coding."), "code")
        self.assertIsNone(ac.parse_key("banana"))

    def test_cast_is_the_six_sisters(self):
        cast = ac.cast({})
        self.assertEqual([p["name"] for p in cast],
                         ["Maia", "Electra", "Alcyone", "Taygete", "Celaeno", "Asterope"])
        self.assertEqual(len({p["voice"] for p in cast}), 6)
        self.assertEqual(len({p["color"] for p in cast}), 6)
        self.assertTrue(all(p["myth"] for p in cast))
        # every task character has a sister; the old keys still resolve
        self.assertEqual({ac.persona({}, k)["name"] for k in ac.TASK_KEYS}, {p["name"] for p in cast})
        self.assertEqual(ac.persona({}, "code")["name"], "Celaeno")
        self.assertEqual(ac.persona({}, "personal")["name"], "Maia")
        self.assertEqual(ac.find_key({}, "Atlas"), "data")      # Atlas is the father now; his old jobs go to Celaeno
        self.assertNotIn("af_heart", {p["voice"] for p in cast})  # Merope's own voice stays hers
        self.assertTrue(all(p["voice"][:1] in "ab" for p in cast))
        from merope.ui.voices import KNOWN
        self.assertTrue(all(p["voice"] in KNOWN for p in cast))

    def test_edits_rename_and_revoice_then_reset(self):
        cfg = {"jobs": {}}
        p = ac.edit(cfg["jobs"], "research", name="  Ellie ", voice="bf_alice")
        self.assertEqual((p["name"], p["voice"]), ("Ellie", "bf_alice"))
        self.assertEqual(ac.persona(cfg, "research")["name"], "Ellie")
        self.assertEqual(ac.find_key(cfg, "ellie"), "research")
        self.assertEqual(ac.find_key(cfg, "Electra"), "research")  # the original name still works
        ac.edit(cfg["jobs"], "research", name="")
        self.assertEqual(ac.persona(cfg, "research")["name"], "Electra")
        ac.reset(cfg["jobs"])
        self.assertEqual(ac.persona(cfg, "research")["voice"], "bf_isabella")
        self.assertEqual(ac.persona(cfg, "nonsense")["key"], ac.sister_key(ac.DEFAULT_KEY))

    def test_spoken_and_system_line(self):
        p = ac.persona({}, "research")
        self.assertEqual(ac.spoken(p, "I found three."), "Electra here. I found three.")
        self.assertIn("You are Electra", ac.system_line(p))
        self.assertIn("SUMMARY", ac.system_line(p))


# ================================================================================================== voices
class PerUtteranceVoice(unittest.TestCase):
    def speaker(self):
        sp = tts.Speaker.__new__(tts.Speaker)  # no threads, no audio device
        sp.voice, sp.speed, sp.gen = "af_heart", 1.0, 0
        sp._synth_q, sp._play_q = queue.Queue(), queue.Queue()

        class Kokoro:
            calls = []

            def create(self, text, voice, speed, lang):
                if voice == "zz_missing":
                    raise ValueError("no such voice")
                self.calls.append((text, voice, speed, lang))
                return ([0.0] * 2400, 24000)
        sp.kokoro = Kokoro()
        return sp

    def test_line_voice_without_changing_default(self):
        sp = self.speaker()
        sp.say("Merope speaking")
        sp.say("Electra here.", voice="bf_isabella", speed=1.05)
        sp.after_all(lambda: None)
        for _ in range(3):
            sp._synth_one(sp._synth_q.get_nowait())
        self.assertEqual(sp.kokoro.calls, [("Merope speaking", "af_heart", 1.0, "en-us"),
                                           ("Electra here.", "bf_isabella", 1.05, "en-gb")])
        self.assertEqual(sp.voice, "af_heart")
        played = [sp._play_q.get_nowait() for _ in range(3)]
        self.assertEqual(played[1][4], 1.05)            # the player knows the line's speed (captions)

    def test_missing_voice_falls_back_to_default(self):
        sp = self.speaker()
        sp.say("hello", voice="zz_missing")
        sp._synth_one(sp._synth_q.get_nowait())
        self.assertEqual(sp.kokoro.calls[-1][1], "af_heart")
        self.assertIsNotNone(sp._play_q.get_nowait()[2])

    def test_speed_is_clamped(self):
        sp = self.speaker()
        sp.say("x", speed=9)
        self.assertEqual(sp._synth_q.get_nowait()[4], tts.SPEED_MAX)


# ================================================================================================== jobs
class JobsBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.app = FakeApp({"jobs": {"timeout_minutes": 30, "idle_minutes": 20}})
        self.mgr = jobs.JobManager(self.app, "claude", Path(self.tmp.name))
        self.mgr.pump = lambda: None                    # tests run jobs by hand
        self.clock = Clock()
        self.mgr.clock = self.clock
        self.procs, self.cmds = [], []
        p1 = mock.patch.object(jobs.subprocess, "Popen", side_effect=self._popen)
        p2 = mock.patch.object(jobs, "_kill", side_effect=lambda p: p.kill())
        p3 = mock.patch.object(jobs, "WATCH_PERIOD", 0.01)
        p4 = mock.patch.dict(os.environ, {"MEROPE_IGNORE_QUIET_CONTEXT": "1"})
        for p in (p1, p2, p3, p4):
            p.start()
            self.addCleanup(p.stop)

    def tearDown(self):
        self.tmp.cleanup()

    def _popen(self, cmd, **kw):
        self.cmds.append(cmd)
        return self.procs.pop(0)

    def run_async(self, jid, prompt, **kw):
        out = {}
        t = threading.Thread(target=lambda: out.setdefault("job", self.mgr.run(jid, prompt, **kw)), daemon=True)
        t.start()
        return t, out

    def wait(self, cond, timeout=5):
        end = time.time() + timeout
        while not cond():
            if time.time() > end:
                self.fail("timed out waiting")
            time.sleep(0.01)


class AgentAssignment(JobsBase):
    def test_start_assigns_and_persists_and_user_override_sticks(self):
        job = self.mgr.start("Research the best sources on sleep and summarize them", consent=False)
        self.assertEqual((job["agent"], job["agent_source"]), ("research", "rules"))
        self.assertIn("ok", self.mgr.set_agent(job["id"], "Celaeno"))
        again = jobs_core.JobStore(Path(self.tmp.name) / "jobs.json")   # reloaded from disk
        self.assertEqual((again.get(job["id"])["agent"], again.get(job["id"])["agent_source"]), ("data", "user"))
        self.assertTrue(self.mgr.set_agent(job["id"], "nobody").startswith("error"))
        row = jobs_ui.job_row(self.mgr.store.get(job["id"]), cfg=self.app.cfg)
        self.assertEqual((row["agentName"], row["agentChosen"]), ("Celaeno", True))
        ac.edit(self.app.cfg["jobs"], "code", name="Hercules")
        self.assertEqual(jobs_ui.job_row(self.mgr.store.get(job["id"]), cfg=self.app.cfg)["agentName"], "Hercules")

    def test_explicit_agent_and_model_refinement(self):
        job = self.mgr.start("Write something", consent=False, agent="Taygeta")
        self.assertEqual((job["agent"], job["agent_source"]), ("shopping", "user"))
        self.app.provider = object()
        self.app.complete = lambda system, text, max_chars=0: "data"
        job = self.mgr.start("Handle the thing for Sam", consent=False)
        self.wait(lambda: self.mgr.store.get(job["id"]).get("agent_source") == "model")
        self.assertEqual(self.mgr.store.get(job["id"])["agent"], "data")

    def test_dock_card_title_and_agent_field(self):
        job = self.mgr.start("Compare prices of three standing desks", "Standing desks", consent=False)
        cmd = [c for c in self.app.fx.sent if c.get("op") == "job" and c["id"] == job["id"]][-1]
        self.assertEqual(cmd["title"], "Taygete · Standing desks")
        self.assertEqual(cmd["agent"]["name"], "Taygete")
        self.assertTrue(cmd["agent"]["color"].startswith("#"))

    def test_system_prompt_is_in_character(self):
        job = self.mgr.start("Research the Pleiades", consent=False)
        sp = self.mgr.system_prompt(self.mgr.store.get(job["id"]))
        self.assertIn(jobs_core.SYSTEM_CONTRACT, sp)
        self.assertIn("You are Electra", sp)
        self.assertNotIn("You are Electra", self.mgr.system_prompt())

    def test_announce_speaks_in_the_agents_voice_with_its_name(self):
        job = self.mgr.start("Research the Pleiades", consent=False)
        self.assertTrue(self.mgr.announce("I found three sources.", self.mgr.store.get(job["id"])))
        self.assertEqual(self.app.speaker.said[-1], ("Electra here. I found three sources.", "bf_isabella", 1.05))
        self.assertIn(("merope", "Electra here. I found three sources."), self.app.logs)
        self.assertTrue(self.mgr.announce("Routine paused."))      # no job: Merope's own voice
        self.assertEqual(self.app.spoken[-1][0], "Routine paused.")
        self.app.cfg["jobs"]["speak_updates"] = False
        self.assertFalse(self.mgr.announce("x", job))

    def test_full_run_done_summary_in_character(self):
        job = self.mgr.start("Research dentists open on Saturdays", consent=False)
        self.procs.append(FakeProc([init_line(), result_line("SUMMARY: I found three practices near you.")],
                                   hang=False))
        done = self.mgr.run(job["id"], job["task"])
        self.assertEqual(done["state"], "Done")
        cmd = self.cmds[-1]
        self.assertIn("You are Electra", cmd[cmd.index("--append-system-prompt") + 1])
        texts = [s[0] for s in self.app.speaker.said]
        self.assertIn("Electra here. I'm on '" + job["title"] + "'.", texts)
        # real news is an aside: bridge, verdict first, an offer to go deeper (merope/results.py)
        self.assertIn("Electra here. About research dentists open on Saturdays: I found three practices near you. "
                      "Want the details?", texts)


class Watchdog(JobsBase):
    def test_watchdog_pure(self):
        c = Clock(0)
        wd = jobs_core.Watchdog(1200, 1800, clock=c)
        c.t = 1199
        self.assertIsNone(wd.check())
        wd.beat()
        c.t = 1799
        self.assertIsNone(wd.check())
        c.t = 1800
        self.assertEqual(wd.check(), "limit")
        c.t = 1199 + 1200
        self.assertEqual(wd.check(), "idle")
        self.assertIsNone(jobs_core.Watchdog(0, 0, clock=c).check())  # 0 = off

    def test_idle_stop_then_retry_resumes(self):
        job = self.mgr.start("Research the Pleiades", consent=False)
        jid = job["id"]
        proc = FakeProc([init_line("s-42")])
        self.procs.append(proc)
        t, out = self.run_async(jid, job["task"])
        self.wait(lambda: self.mgr.store.get(jid).get("session_id") == "s-42")
        self.clock.t += 20 * 60 + 1                       # 20 minutes without a single output event
        t.join(5)
        j = self.mgr.store.get(jid)
        self.assertEqual(j["state"], "Failed")
        self.assertEqual(j["error"], "Stopped after 20 minutes without progress")
        self.assertTrue(j["retryable"])
        self.assertEqual(j["stop_reason"], "idle")
        self.assertIn("Electra here.", self.app.speaker.said[-1][0])
        row = jobs_ui.job_row(j, cfg=self.app.cfg)
        self.assertTrue(row["canRetry"])
        # Retry: resumes the session with a "continue" prompt
        self.assertTrue(self.mgr.retry(jid).startswith("ok"))
        self.assertEqual(self.mgr.store.get(jid)["state"], "Queued")
        prompt = self.mgr.pending.pop(jid)
        self.assertEqual(prompt, jobs_core.RETRY_PROMPT)
        self.procs.append(FakeProc([init_line("s-42"), result_line("SUMMARY: The Pleiades are an open star cluster about 444 light-years away.", "s-42")], hang=False))
        self.assertEqual(self.mgr.run(jid, prompt)["state"], "Done")
        self.assertIn("--resume", self.cmds[-1])
        self.assertEqual(self.cmds[-1][self.cmds[-1].index("--resume") + 1], "s-42")

    def test_progress_keeps_it_alive(self):
        job = self.mgr.start("Research the Pleiades", consent=False)
        proc = FakeProc([init_line()])
        self.procs.append(proc)
        t, _ = self.run_async(job["id"], job["task"], timeout=10 * 3600)
        self.wait(lambda: proc.consumed == 1)
        for i in range(3):                                # 15 minutes between events, three times
            self.clock.t += 15 * 60
            proc.q.put(json.dumps({"type": "assistant", "message": {"content": [{"type": "text", "text": f"step {i}"}]}}) + "\n")
            self.wait(lambda i=i: proc.consumed == i + 2)
        time.sleep(0.05)
        self.assertIsNone(proc.returncode)
        proc.q.put(result_line("SUMMARY: The Pleiades are seven bright stars in Taurus.") + "\n")
        proc.q.put(None)
        t.join(5)
        self.assertEqual(self.mgr.store.get(job["id"])["state"], "Done")

    def test_retry_without_session_restarts_the_task(self):
        job = self.mgr.start("Research the Pleiades", consent=False)
        self.mgr.store.update(job["id"], state="Failed", error="boom", retryable=True)
        self.assertTrue(self.mgr.retry(job["id"]).startswith("ok"))
        self.assertEqual(self.mgr.pending[job["id"]], job["task"])
        self.assertTrue(self.mgr.retry(job["id"]).startswith("error"))   # it's queued now

    def test_time_limit_asks_keep_going_then_resumes(self):
        job = self.mgr.start("Research the Pleiades", consent=False)
        jid = job["id"]
        self.procs.append(FakeProc([init_line("s-7")]))
        t, _ = self.run_async(jid, job["task"], timeout=60)
        self.wait(lambda: self.mgr.store.get(jid).get("session_id") == "s-7")
        self.clock.t += 61
        t.join(5)
        j = self.mgr.store.get(jid)
        self.assertEqual(j["state"], "NeedsYou")
        self.assertTrue(j["keep_going"])
        self.assertIn("Keep going?", j["ask"])
        row = jobs_ui.job_row(j, cfg=self.app.cfg)
        self.assertTrue(row["keepGoing"])
        self.assertFalse(row["canReply"])
        self.assertIn("needs-decision", self.app.earcons)
        # the tool: retry_job with no id picks the job that asks to keep going
        tools = {}
        self.app.tools = mock.Mock(register=lambda tool: tools.setdefault(tool.name, tool))
        jobs._register_tools(self.app, self.mgr)
        self.assertIn("retry_job", tools)
        self.assertTrue(tools["retry_job"].fn({}, {}).startswith("ok: keeping going"))
        self.assertEqual(self.mgr.pending[jid], jobs_core.KEEP_GOING_PROMPT)
        self.assertFalse(self.mgr.store.get(jid)["keep_going"])

    def test_time_limit_without_session_fails_with_retry(self):
        job = self.mgr.start("Research the Pleiades", consent=False)
        self.procs.append(FakeProc([json.dumps({"type": "assistant", "message": {"content": []}})]))
        t, _ = self.run_async(job["id"], job["task"], timeout=60)
        self.wait(lambda: self.procs == [] and self.mgr.store.get(job["id"])["state"] == "Working")
        time.sleep(0.03)
        self.clock.t += 61
        t.join(5)
        j = self.mgr.store.get(job["id"])
        self.assertEqual(j["state"], "Failed")
        self.assertIn("time limit", j["error"])
        self.assertTrue(j["retryable"])

    def test_user_stop_wins_over_the_watchdog(self):
        job = self.mgr.start("Research the Pleiades", consent=False)
        proc = FakeProc([init_line()])
        self.procs.append(proc)
        t, _ = self.run_async(job["id"], job["task"])
        self.wait(lambda: proc.consumed == 1)
        self.mgr.running.add(job["id"])
        self.mgr.stop(job["id"])
        t.join(5)
        self.assertEqual(self.mgr.store.get(job["id"])["state"], "Stopped")


# ================================================================================================== suggestions
class Suggestions(unittest.TestCase):
    REPLY = ("Sure:\n"
             "1. IDEA: Build a Portuguese phrase sheet | PLAN: A one-page cheat sheet of 40 phrases.\n"
             "- **IDEA:** Compare flights to Lisbon in May | **PLAN:** Three airlines, a table.\n"
             "IDEA: Compare flights to Lisbon in May | PLAN: duplicate\n"
             "IDEA: Tidy the notes folder\n"
             "IDEA: Back up the photos | PLAN: copy\nIDEA: A fifth idea | PLAN: too many\n")

    def test_parse(self):
        items = proactive.parse_suggestions(self.REPLY)
        self.assertEqual([i["title"] for i in items], ["Build a Portuguese phrase sheet", "Compare flights to Lisbon in May",
                                                       "Tidy the notes folder", "Back up the photos"])
        self.assertEqual(items[0]["plan"], "A one-page cheat sheet of 40 phrases.")
        self.assertEqual(items[1]["agent"], "shopping")
        self.assertEqual(proactive.parse_suggestions("nothing useful here"), [])

    def test_generate_uses_memories_and_chats_and_caches_per_day(self):
        app = FakeApp()
        app.memory_store = mock.Mock(items=[{"text": "Is learning Portuguese", "last_used": 5},
                                            {"text": "Lives in Berlin", "last_used": 9}])
        calls = []

        def complete(system, text, max_chars=0):
            calls.append((system, text))
            return self.REPLY
        app.complete = complete
        day = [dt.date(2026, 11, 28)]
        saved = []
        box = proactive.SuggestionBox({}, save=lambda: saved.append(1), clock=lambda: day[0])
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "a.json").write_text(json.dumps({"title": "Trip to Lisbon"}), encoding="utf-8")
            items = proactive.generate_suggestions(app, box, chats_dir=Path(d))
        self.assertEqual(len(items), 4)
        system, text = calls[0]
        self.assertIn("IDEA:", system)
        self.assertIn("Lives in Berlin", text)
        self.assertIn("Trip to Lisbon", text)
        self.assertLess(text.index("Lives in Berlin"), text.index("Is learning Portuguese"))  # recent first
        self.assertTrue(box.has_today())
        self.assertTrue(saved)
        box.mark("s1", "dismissed")
        self.assertTrue(box.mark_value(proactive.SUGGEST_PREFIX + "Compare flights to Lisbon in May"))
        self.assertEqual([i["id"] for i in box.items()], ["s3", "s4"])
        day[0] = dt.date(2026, 11, 29)                     # a new day: nothing cached for it
        self.assertFalse(box.has_today())
        self.assertEqual(box.items(), [])

    def test_model_failure_caches_an_empty_day(self):
        app = FakeApp()
        app.complete = mock.Mock(side_effect=RuntimeError("no model configured"))
        box = proactive.SuggestionBox()
        self.assertEqual(proactive.generate_suggestions(app, box, chats_dir=Path(tempfile.gettempdir()) / "nope"), [])
        self.assertTrue(box.has_today())
        self.assertIn("no model", box.data["error"])

    def runner(self, cfg):
        app = FakeApp(cfg)
        app.jobs = object()
        with tempfile.TemporaryDirectory() as d, mock.patch.object(proactive, "STATE_PATH", Path(d) / "p.json"):
            r = proactive.Proactive(app)
        r.box._save = lambda: None
        r._save = lambda: None
        return app, r

    def test_gate_and_show(self):
        app, r = self.runner({"jobs": {"suggest_tasks": True}, "proactive": {"morning": True}})
        now = dt.datetime(2026, 11, 28, 9, 0)
        self.assertFalse(r.suggest_due(now, 5))                  # the greeting hasn't happened yet
        r.state["morning_last_day"] = "2026-11-28"
        r.greeted_at = time.time()
        self.assertFalse(r.suggest_due(now, 5))                  # too soon after it
        r.greeted_at = time.time() - proactive.SUGGEST_DELAY_S - 1
        self.assertTrue(r.suggest_due(now, 5))
        self.assertFalse(r.suggest_due(now, 600))                # the user is away
        self.assertFalse(r.suggest_due(dt.datetime(2026, 11, 28, 15, 0), 5))  # afternoon
        app.cfg["jobs"]["suggest_tasks"] = False
        self.assertFalse(r.suggest_due(now, 5))
        app.cfg["jobs"]["suggest_tasks"] = True
        r.box.clock = lambda: dt.date(2026, 11, 28)
        r.box.set_today(proactive.parse_suggestions(self.REPLY))
        app.cfg["ui"] = {"notch_cards": True}   # the notch dock is off by default; this checks the card's words
        r.show_suggestions()
        q, a = app.fx.cards[-1]
        self.assertEqual(q, "Ideas for today")
        self.assertIn("Build a Portuguese phrase sheet", a)
        buttons = [m for m in app.fx.marks if m["type"] == "button"]
        self.assertEqual(buttons, [])                            # no "Do it" buttons over the screen any more
        self.assertTrue(r.box.shown_today())
        self.assertFalse(r.suggest_due(now, 5))                  # once a day
        # an old "Start a background job" ask still marks the idea
        app.suggestion_box = r.box
        value = proactive.SUGGEST_PREFIX + r.box.items()[0]["title"]
        proactive.handle_button(app, {"event": "button", "action": "ask", "value": value})
        self.assertEqual(app.asked, [value])
        self.assertEqual(len(r.box.items()), 3)

    def test_greeting_off_still_suggests(self):
        app, r = self.runner({"jobs": {"suggest_tasks": True}, "proactive": {"morning": False}})
        self.assertTrue(r.suggest_due(dt.datetime(2026, 11, 28, 9, 0), 5))

    def test_do_suggestion_starts_a_job(self):
        app = FakeApp()
        app.jobs = mock.Mock()
        app.jobs.start.return_value = {"id": "j1"}
        app.suggestion_box = proactive.SuggestionBox()
        app.suggestion_box.set_today(proactive.parse_suggestions(self.REPLY))
        self.assertTrue(proactive.do_suggestion(app, "s2"))
        app.jobs.start.assert_called_once_with("Compare flights to Lisbon in May. Three airlines, a table.",
                                               "Compare flights to Lisbon in May")
        self.assertEqual(app.suggestion_box.get("s2")["status"], "started")


# ================================================================================================== UI backends
class Backends(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from merope.ui import make_qt_app
        cls.qt = make_qt_app()

    def setUp(self):
        from merope.ui.jobs_fakes import FakeJobManager, FakeMemoryStore
        from merope.ui.preview import DEFAULT_CFG, StubApp
        self.app = StubApp(copy.deepcopy(DEFAULT_CFG))
        self.app.jobs = FakeJobManager(self.app, True)
        self.app.memory_store = FakeMemoryStore(True)
        self.app.suggestion_box = proactive.SuggestionBox()
        self.app.suggestion_box.set_today(proactive.parse_suggestions(Suggestions.REPLY))

    def test_jobs_rows_ideas_agent_and_retry(self):
        from merope.ui.jobs_backend import JobsBackend
        b = JobsBackend(self.app)
        self.assertEqual(b.ideas.count, 4)
        row = b.jobs.get(b.jobs.indexOf("job-3"))
        self.assertEqual(row["agentName"], "Electra")                # "Find a dentist..." -> research
        b.dismissIdea("s1")
        self.assertEqual(b.ideas.count, 3)
        b.setAgent("job-3", "writing")
        self.assertEqual(self.app.jobs.store.get("job-3")["agent"], "writing")
        b.select("job-3")
        self.assertEqual(b.selected["agentName"], "Maia")
        self.assertEqual(len(b.cast), 6)
        b.retry("job-2")                                              # the failed sample job
        self.assertEqual(self.app.jobs.store.get("job-2")["state"], "Queued")

    def test_agents_cast_rename_voice_reset(self):
        from merope.ui.jobs_backend import AgentsBackend
        b = AgentsBackend(self.app)
        self.assertEqual(b.cast.count, 6)
        self.assertTrue(any(v["value"] == "bf_isabella" for v in b.voices))
        b.rename("research", "Ellie")
        self.assertEqual(self.app.cfg["jobs"]["cast"]["research"]["name"], "Ellie")
        self.assertEqual(b.cast.get(1)["name"], "Ellie")
        b.setVoice("research", "bf_alice")
        self.assertTrue(b.cast.get(1)["edited"])
        b.resetAgent("research")
        self.assertEqual(b.cast.get(1)["name"], "Electra")
        self.assertNotIn("research", self.app.cfg["jobs"].get("cast", {}))
        line = jobs_ui.preview_agent(self.app, "data")                # no speaker in the stub: app.speak
        self.assertIn("Celaeno", line)
        self.assertIn(("merope", line), self.app.logs)


# ================================================================================================== tour ideas
class TourIdeas(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from merope.ui import make_qt_app
        cls.qt = make_qt_app()

    def setUp(self):
        from merope.ui.onboarding import OnboardingBackend
        from merope.ui.preview import DEFAULT_CFG, StubApp
        self.app = StubApp(copy.deepcopy(DEFAULT_CFG))
        self.app.cfg.pop("tour_reminder", None)
        self.tour = OnboardingBackend(self.app, probe_factory=lambda on_level: mock.Mock(rec=None))
        p = mock.patch.object(extras, "remind_when_due", lambda app: False)   # no waiting thread
        p.start()
        self.addCleanup(p.stop)

    def test_four_at_the_finale_seven_when_skipped(self):
        from merope.ui import onboarding
        self.assertEqual(len(self.tour.finaleIdeas), 4)
        self.assertEqual(len(self.tour.skipIdeas), 7)
        self.assertEqual(len(set(onboarding.SKIP_IDEAS)), 7)

    def test_finale_idea_finishes_and_asks(self):
        self.tour.open("finale")
        self.tour.tryIdea(onboarding_idea := self.tour.finaleIdeas[0])
        self.assertFalse(self.tour.active)
        self.assertEqual(self.app.asked, [onboarding_idea])
        self.assertTrue(self.app.cfg["onboarding_done"])
        self.assertNotIn("tour_reminder", self.app.cfg)               # finished: no reminder

    def test_skip_idea_skips_asks_and_schedules_a_reminder(self):
        self.tour.open("color")
        with mock.patch.object(extras, "plan_reminder", lambda now: now + dt.timedelta(hours=2)):
            self.tour.tryIdea(self.tour.skipIdeas[6])
        self.assertFalse(self.tour.active)
        self.assertEqual(self.app.asked, [self.tour.skipIdeas[6]])
        r = self.app.cfg["tour_reminder"]
        self.assertFalse(r["sent"])
        self.assertEqual(r["day"], dt.date.today().isoformat())

    def test_plain_skip_schedules_too(self):
        self.tour.open("color")
        with mock.patch.object(extras, "plan_reminder", lambda now: now + dt.timedelta(hours=2)):
            self.tour.skip()
        self.assertIn("tour_reminder", self.app.cfg)
        self.tour.open("finale")
        self.tour.finish()                                             # finishing a replay cancels it
        self.assertNotIn("tour_reminder", self.app.cfg)


class TourReminder(unittest.TestCase):
    def test_plan(self):
        d = dt.datetime(2026, 11, 28)
        self.assertEqual(extras.plan_reminder(d.replace(hour=10)), d.replace(hour=12))
        self.assertEqual(extras.plan_reminder(d.replace(hour=19)), d.replace(hour=20, minute=30))
        self.assertIsNone(extras.plan_reminder(d.replace(hour=20, minute=20)))

    def test_waits_for_due_and_quiet_then_says_it_once(self):
        app = FakeApp({})
        now = [dt.datetime(2026, 11, 28, 10, 0)]
        extras.schedule_tour_reminder(app, now=now[0], start=False)
        sleeps = []

        def sleep(s):
            sleeps.append(s)
            now[0] += dt.timedelta(seconds=s)
        quiet = iter(["fullscreen", None])
        with mock.patch.object(proactive, "quiet_reason", lambda app, **k: next(quiet)):
            ok = extras.remind_when_due(app, sleep=sleep, clock=lambda: now[0])
        self.assertTrue(ok)
        self.assertGreaterEqual(now[0], dt.datetime(2026, 11, 28, 12, 0))
        self.assertIn(30.0, sleeps)                                    # waited out the fullscreen app
        text, marks = app.spoken[-1]
        self.assertEqual(text, extras.REMINDER_LINE)
        self.assertEqual(marks[0]["action"], "tour")
        self.assertTrue(app.cfg["tour_reminder"]["sent"])
        self.assertFalse(extras.remind_when_due(app, sleep=sleep, clock=lambda: now[0]))   # only once

    def test_gives_up_on_another_day(self):
        app = FakeApp({})
        extras.schedule_tour_reminder(app, now=dt.datetime(2026, 11, 28, 10, 0), start=False)
        self.assertFalse(extras.remind_when_due(app, sleep=lambda s: None,
                                                clock=lambda: dt.datetime(2026, 11, 29, 9, 0)))

    def test_tour_button_opens_the_welcome(self):
        app = FakeApp({"tour_reminder": {"day": "x", "due": 0, "sent": True}})
        with mock.patch.object(extras, "open_welcome") as ow:
            extras.handle_button(app, {"event": "button", "action": "tour", "value": "welcome"})
        ow.assert_called_once_with(app)
        self.assertNotIn("tour_reminder", app.cfg)


if __name__ == "__main__":
    unittest.main()


# ======================================================================================= sisters as agents (smart spawning)
class SistersSpawning(JobsBase):
    def test_same_work_is_not_started_twice(self):
        a = self.mgr.start("Research the best sources on sleep and summarize them", consent=False)
        b = self.mgr.start("research the best sources on sleep and summarize them!", consent=False)
        self.assertTrue(b.get("_duplicate"))
        self.assertEqual(b["id"], a["id"])
        c = self.mgr.start("Compare three standing desks under 300", consent=False)
        self.assertFalse(c.get("_duplicate"))

    def test_note_to_a_working_sister_is_read_before_she_reports(self):
        job = self.mgr.start("Research the best sources on sleep and summarize them", consent=False)
        self.mgr.running.add(job["id"])                       # she is working
        self.assertIn("Electra gets your note", self.mgr.tell(job["id"], "also look at naps"))
        self.assertEqual(jobs._job_for_sister(self.mgr, "electra"), job["id"])
        self.procs.append(FakeProc([init_line("s-1"), result_line("SUMMARY: Three reviews.\nIMPRESSION: Likes evidence.", "s-1")],
                                   hang=False))
        done = self.mgr.run(job["id"], job["task"])
        self.assertEqual(done["state"], "Queued")              # not Done: her follow-up run reads the note first
        self.assertIn("also look at naps", self.mgr.pending[job["id"]])
        self.assertEqual(self.mgr.notes, {})
        from merope import sisters
        nb = sisters.notebook("research", base=Path(self.tmp.name) / "sisters")
        self.assertEqual(nb["work"], [])                       # recorded only when she really finishes

    def test_policy_names_sisters_and_who_is_working(self):
        job = self.mgr.start("Compare three standing desks under 300", consent=False)
        line = jobs.spawn_policy(self.mgr)
        self.assertIn("Taygete: shopping", line)
        self.assertIn(job["id"], line)
        self.assertIn("tell_sister", line)
