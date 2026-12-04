"""Live approval for sister jobs (merope/live_approval.py): stream-json control requests answered from Merope's card
or the phone, with fake claude processes, a fake consent queue and a fake Telegram. Nothing real is started or sent."""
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

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from merope import jobs, jobs_core  # noqa: E402
from merope import live_approval as la  # noqa: E402
from merope import telegram as tg  # noqa: E402


def creq(rid, tool, inp, subtype="can_use_tool"):
    return json.dumps({"type": "control_request", "request_id": rid,
                       "request": {"subtype": subtype, "tool_name": tool, "input": inp}})


def init_line(session="sess-1"):
    return json.dumps({"type": "system", "subtype": "init", "session_id": session, "mcp_servers": []})


def result_line(text, session="sess-1"):
    return json.dumps({"type": "result", "subtype": "success", "result": text, "session_id": session})


class FakeConsents:
    """ConsentQueue stand-in: request_async records the card; tests answer it with click()."""

    def __init__(self, auto=None):
        self.cards, self.closed, self.auto = [], [], auto

    def request_async(self, title, detail, allow_label="Allow", can_always=True, live=None):
        done, box = threading.Event(), {}
        card = {"id": f"c{len(self.cards)}", "title": title, "detail": detail, "canAlways": can_always,
                "done": done, "box": box, "live": live}
        self.cards.append(card)
        if self.auto:
            self.click(card["id"], self.auto)
        return card["id"], done, box

    def click(self, cid, verdict):
        card = next(c for c in self.cards if c["id"] == cid)
        if not card["done"].is_set():
            card["box"]["r"] = verdict
            card["done"].set()

    def close_card(self, cid, result="deny"):
        self.closed.append(cid)
        self.click(cid, result)


class FakeApp:
    def __init__(self, auto=None):
        self.cfg = {"jobs": {"timeout_minutes": 30, "idle_minutes": 20}}
        self.consents = FakeConsents(auto)
        self.logs, self.earcons = [], []
        self.tools = None
        self.provider = None
        self.fx = mock.Mock()
        self.speaker = None

    def save_config(self):
        pass

    def log(self, who, text):
        self.logs.append((who, text))

    def earcon(self, name):
        self.earcons.append(name)

    def speak(self, *a, **k):
        pass

    def set_state(self, *a, **k):
        pass

    def consent(self, *a, **k):
        return "allow"

    def ask(self, text, **k):
        self.logs.append(("ask", text))


class Clock:
    def __init__(self, t=0.0):
        self.t = t

    def __call__(self):
        return self.t


def wait(cond, timeout=5):
    end = time.time() + timeout
    while not cond():
        if time.time() > end:
            raise AssertionError("timed out waiting")
        time.sleep(0.01)


# ============================================================================================== pure parts
class Protocol(unittest.TestCase):
    def test_control_request_and_payloads(self):
        r = la.control_request(creq("r1", "Bash", {"command": "ls"}))
        self.assertEqual((r["request_id"], r["tool"], r["input"]), ("r1", "Bash", {"command": "ls"}))
        self.assertEqual(la.control_request(creq("r2", "x", {}, subtype="hook_callback")),
                         {"request_id": "r2", "unsupported": "hook_callback"})
        self.assertIsNone(la.control_request(init_line()))
        self.assertIsNone(la.control_request("not json"))
        a = la.allow_payload("r1", {"command": "ls"})
        self.assertEqual(a["response"]["response"], {"behavior": "allow", "updatedInput": {"command": "ls"}})
        self.assertEqual(la.deny_payload("r1", "no")["response"]["response"]["behavior"], "deny")
        self.assertEqual(la.error_payload("r9")["response"]["subtype"], "error")
        self.assertEqual(json.loads(la.user_message_line("hi"))["message"], {"role": "user", "content": "hi"})

    def test_live_command_line(self):
        tools = jobs_core.allowed_tools(True, ["browser"])
        cmd = jobs_core.build_command("claude", "the prompt", model="sonnet", folder="C:\\j\\1", tools=tools,
                                      system="s", live=True)
        self.assertNotIn("the prompt", cmd)                                 # the prompt goes in on stdin
        self.assertEqual(cmd[cmd.index("--input-format") + 1], "stream-json")
        self.assertEqual(cmd[cmd.index("--permission-prompt-tool") + 1], "stdio")
        self.assertEqual(cmd[cmd.index("--permission-mode") + 1], "acceptEdits")
        self.assertEqual(set(cmd[cmd.index("--allowedTools") + 1].split(",")), {"Read", "Glob", "Grep", "WebSearch"})
        old = jobs_core.build_command("claude", "the prompt", model="sonnet", folder="f", tools=tools, system="s")
        self.assertIn("the prompt", old)
        self.assertNotIn("--permission-prompt-tool", old)

    def test_stricter_mode_and_routine_mode(self):
        self.assertEqual(jobs_core.stricter_mode("full", "ask"), "ask")
        self.assertEqual(jobs_core.stricter_mode("full", "auto"), "auto")
        self.assertEqual(jobs_core.stricter_mode("full", "bogus"), "full")
        r = jobs_core.normalize_routine({"task": "t", "every_minutes": 60, "mode": "ASK"})
        self.assertEqual(r["mode"], "ask")
        self.assertNotIn("mode", jobs_core.normalize_routine({"task": "t", "every_minutes": 60, "mode": "yolo"}))

    def test_shown_input_is_exact(self):
        self.assertEqual(la.shown_input("Bash", {"command": "ls -la", "description": "List"}), "ls -la")
        shown = la.shown_input("Write", {"file_path": "a.txt", "content": "x"})
        self.assertEqual(json.loads(shown), {"file_path": "a.txt", "content": "x"})


class Rules(unittest.TestCase):
    def test_ask_beats_always(self):
        with tempfile.TemporaryDirectory() as t:
            r = la.Rules(Path(t) / "rules.json")
            self.assertIsNone(r.get("data", "Bash"))
            r.add("data", "Bash", "always")
            self.assertEqual(r.get("data", "Bash"), "always")
            self.assertIsNone(r.get("research", "Bash"))
            r.add("data", "Bash", "ask")
            self.assertEqual(r.get("data", "Bash"), "ask")
            self.assertNotIn(b"\r\n", (Path(t) / "rules.json").read_bytes())


# ============================================================================================== broker
class BrokerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.app = FakeApp()
        self.clock = Clock()
        self.b = la.Broker(self.app, la.Rules(Path(self.tmp.name) / "rules.json"), clock=self.clock)
        self.job = {"id": "j1", "agent": "data"}
        self.who = {"key": "data", "name": "Celaeno"}

    def decide_async(self, tool, inp, cancelled=None):
        out = {}
        t = threading.Thread(target=lambda: out.setdefault(
            "r", self.b.decide(self.job, self.who, {"request_id": "r1", "tool": tool, "input": inp}, cancelled)),
            daemon=True)
        t.start()
        return t, out

    def behaviour(self, out):
        return out["r"][0]["response"]["response"]["behavior"]

    def test_too_large_is_denied_unseen(self):
        payload, outcome = self.b.decide(self.job, self.who, {"request_id": "r1", "tool": "Write",
                                                             "input": {"content": "x" * 60_000}})
        self.assertEqual(payload["response"]["response"]["message"], la.DENY_TOO_LARGE)
        self.assertEqual(self.app.consents.cards, [])

    def test_never_rule_is_denied(self):
        for tool, cmd in (("PowerShell", "Remove-Item -Recurse -Force C:\\"), ("Bash", "rm -rf /c/"),
                          ("PowerShell", "diskpart"), ("Bash", "reg delete HKLM\\\\Software\\\\X /f")):
            payload, outcome = self.b.decide(self.job, self.who, {"request_id": "r", "tool": tool,
                                                                 "input": {"command": cmd}})
            self.assertEqual(payload["response"]["response"]["behavior"], "deny", cmd)
            self.assertEqual(outcome, "never")
        self.assertEqual(self.app.consents.cards, [])

    def test_read_only_tools_are_allowed(self):
        payload, outcome = self.b.decide(self.job, self.who, {"request_id": "r", "tool": "Grep",
                                                             "input": {"pattern": "x"}})
        self.assertEqual((payload["response"]["response"]["behavior"], outcome), ("allow", "read-only"))

    def test_card_shows_exact_input_and_allow_echoes_it(self):
        inp = {"command": "git status && echo done", "description": "Check"}
        t, out = self.decide_async("Bash", inp)
        wait(lambda: self.app.consents.cards)
        card = self.app.consents.cards[0]
        self.assertIn("Celaeno wants to run a command", card["title"])
        self.assertIn("git status && echo done", card["detail"])
        self.assertTrue(card["canAlways"])
        self.app.consents.click(card["id"], "allow")
        t.join(5)
        self.assertEqual(out["r"][0]["response"]["response"]["updatedInput"], inp)
        self.assertIsNone(self.b.rules.get("data", "Bash"))

    def test_always_stores_a_rule_for_this_sister_and_tool(self):
        t, out = self.decide_async("Bash", {"command": "npm test"})
        wait(lambda: self.app.consents.cards)
        self.app.consents.click("c0", "always")
        t.join(5)
        self.assertEqual(self.b.rules.get("data", "Bash"), "always")
        payload, outcome = self.b.decide(self.job, self.who, {"request_id": "r2", "tool": "Bash",
                                                             "input": {"command": "npm run build"}})
        self.assertEqual(outcome, "always rule")
        self.assertEqual(len(self.app.consents.cards), 1)                  # no second card
        # an unreadable command needs a person even with the rule, and can't be made "always"
        t, out = self.decide_async("Bash", {"command": "echo $(cat secret)"})
        wait(lambda: len(self.app.consents.cards) == 2)
        self.assertFalse(self.app.consents.cards[1]["canAlways"])
        self.assertIn("only you can allow it", self.app.consents.cards[1]["detail"])
        self.app.consents.click("c1", "deny")
        t.join(5)
        self.assertEqual(self.behaviour(out), "deny")

    def test_ask_rule_beats_always(self):
        self.b.rules.add("data", "Bash", "always")
        self.b.rules.add("data", "Bash", "ask")
        t, out = self.decide_async("Bash", {"command": "ls"})
        wait(lambda: self.app.consents.cards)
        self.assertFalse(self.app.consents.cards[0]["canAlways"])
        self.app.consents.click("c0", "allow")
        t.join(5)
        self.assertEqual(self.behaviour(out), "allow")

    def test_timeout_denies_and_closes_the_card(self):
        t, out = self.decide_async("WebFetch", {"url": "https://example.com"})
        wait(lambda: self.app.consents.cards)
        self.clock.t += la.TIMEOUT_S + 1
        t.join(5)
        self.assertEqual(out["r"][0]["response"]["response"]["message"], la.DENY_EXPIRED)
        self.assertEqual(self.app.consents.closed, ["c0"])

    def test_stopped_job_denies(self):
        stop = threading.Event()
        t, out = self.decide_async("WebFetch", {"url": "https://example.com"}, stop.is_set)
        wait(lambda: self.app.consents.cards)
        stop.set()
        t.join(5)
        self.assertEqual(out["r"][0]["response"]["response"]["message"], la.DENY_CANCELLED)

    def test_phone_answers_first_and_the_desktop_card_closes(self):
        seen = []

        class Phone:
            def offer(self, p):
                seen.append(("offer", p.text))

            def closed(self, p):
                seen.append(("closed", p.verdict, p.via))
        self.b.phones.append(Phone())
        t, out = self.decide_async("Bash", {"command": "npm publish"})
        wait(lambda: self.b.open)
        pid = next(iter(self.b.open))
        self.assertTrue(self.b.answer(pid, "allow", "phone"))
        t.join(5)
        self.assertFalse(self.b.answer(pid, "deny", "phone"))               # too late: the first answer stands
        self.assertEqual(self.behaviour(out), "allow")
        self.assertEqual(self.app.consents.closed, ["c0"])
        self.assertEqual(seen, [("offer", "npm publish"), ("closed", "allow", "phone")])


# ============================================================================================== a whole job
class LiveProc:
    """A claude process in live mode: reads the prompt and the answers on stdin, writes stream-json lines."""
    _pid = 5000

    def __init__(self, script, end=False):
        self.script, self.end = script, end          # list of lines; a dict {"wait": n} waits for the n-th stdin line
        self.out = queue.Queue()
        self.inputs = []
        self.returncode = None
        LiveProc._pid += 1
        self.pid = LiveProc._pid
        self.stdin = self
        self.closed = False
        self._got = threading.Condition()
        threading.Thread(target=self._play, daemon=True).start()

    # stdin side
    def write(self, s):
        with self._got:
            self.inputs.append(s)
            self._got.notify_all()

    def flush(self):
        pass

    def close(self):
        self.closed = True
        self.out.put(None)

    # stdout side
    @property
    def stdout(self):
        return self

    def __iter__(self):
        return self

    def __next__(self):
        ln = self.out.get(timeout=10)
        if ln is None:
            self.returncode = 0
            raise StopIteration
        return ln + "\n"

    def _play(self):
        for item in self.script:
            if isinstance(item, dict):
                with self._got:
                    self._got.wait_for(lambda n=item["wait"]: len(self.inputs) >= n, timeout=10)
                continue
            self.out.put(item)
        if self.end:            # an old-style run: the process ends by itself
            self.out.put(None)

    def poll(self):
        return self.returncode

    def wait(self, timeout=None):
        return self.returncode

    def kill(self):
        self.returncode = -9
        self.out.put(None)


class LiveJob(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.app = FakeApp(auto="allow")
        self.mgr = jobs.JobManager(self.app, "claude", Path(self.tmp.name))
        self.mgr.pump = lambda: None
        self.cmds = []
        self.procs = []
        for p in (mock.patch.object(jobs.subprocess, "Popen", side_effect=self._popen),
                  mock.patch.object(jobs, "_kill", side_effect=lambda p: p.kill()),
                  mock.patch.dict(os.environ, {"MEROPE_IGNORE_QUIET_CONTEXT": "1"})):
            p.start()
            self.addCleanup(p.stop)

    def _popen(self, cmd, **kw):
        self.cmds.append((cmd, kw))
        return self.procs.pop(0)

    def test_job_asks_mid_run_and_gets_the_exact_input(self):
        job = self.mgr.start("Analyze my expenses spreadsheet and chart it", consent=False)
        inp = {"command": "python chart.py --out output/chart.png", "description": "Make the chart"}
        proc = LiveProc([init_line(), {"wait": 1}, creq("q1", "Bash", inp), {"wait": 2},
                         creq("q2", "Read", {"file_path": "x.csv"}), {"wait": 3},
                         result_line("SUMMARY: Made the chart.")])
        self.procs.append(proc)
        done = self.mgr.run(job["id"], job["task"])
        self.assertEqual(done["state"], "Done")
        cmd, kw = self.cmds[-1]
        self.assertEqual(kw["stdin"], jobs.subprocess.PIPE)
        self.assertNotIn(job["task"], cmd)
        first = json.loads(proc.inputs[0])
        self.assertIn(job["task"], first["message"]["content"])
        ans = json.loads(proc.inputs[1])["response"]
        self.assertEqual((ans["request_id"], ans["response"]["behavior"]), ("q1", "allow"))
        self.assertEqual(ans["response"]["updatedInput"], inp)
        self.assertEqual(json.loads(proc.inputs[2])["response"]["response"]["behavior"], "allow")   # Read: auto
        self.assertEqual(len(self.app.consents.cards), 1)
        self.assertIn("Celaeno", self.app.consents.cards[0]["title"])
        self.assertTrue(proc.closed)                                     # stdin closed after the result
        log = (Path(done["folder"]) / ".merope" / "approvals.jsonl").read_text(encoding="utf-8").splitlines()
        self.assertEqual([json.loads(x)["outcome"] for x in log], ["allowed (desktop)", "read-only"])

    def test_unknown_control_request_gets_an_error(self):
        job = self.mgr.start("Research the Pleiades", consent=False)
        proc = LiveProc([init_line(), {"wait": 1}, creq("h1", "x", {}, subtype="mcp_message"), {"wait": 2},
                         result_line("SUMMARY: ok")])
        self.procs.append(proc)
        self.mgr.run(job["id"], job["task"])
        self.assertEqual(json.loads(proc.inputs[1])["response"]["subtype"], "error")

    def test_live_off_keeps_the_old_closed_stdin(self):
        self.app.cfg["jobs"]["live_approval"] = False
        job = self.mgr.start("Research the Pleiades", consent=False)
        proc = LiveProc([init_line(), result_line("SUMMARY: ok")], end=True)
        self.procs.append(proc)
        self.mgr.run(job["id"], job["task"])
        cmd, kw = self.cmds[-1]
        self.assertEqual(kw["stdin"], jobs.subprocess.DEVNULL)
        self.assertIn(job["task"] + "\n\n(Job folder", " ".join(cmd))

    def test_routine_takes_the_stricter_mode(self):
        self.app.cfg["permissions"] = {"mode": "full", "jobs_bypass": True}
        r = self.mgr.add_routine({"title": "t", "task": "check prices", "every_minutes": 60, "mode": "ask"}, True)
        job = {"id": "x", "routine_id": r["id"], "agent": "shopping"}
        self.assertEqual(self.mgr.effective_mode(job), "ask")
        self.assertEqual(self.mgr.permission_mode(job), "acceptEdits")
        self.assertEqual(self.mgr.permission_mode({"id": "y", "agent": "shopping"}), "bypassPermissions")
        self.app.cfg["jobs"]["sister_modes"] = {"shopping": "auto"}
        self.assertEqual(self.mgr.permission_mode({"id": "y", "agent": "shopping"}), "auto")
        r["mode"] = "full"
        self.assertEqual(self.mgr.effective_mode(job), "auto")          # the sister's stricter mode wins


# ============================================================================================== Telegram
class FakeTelegram:
    def __init__(self):
        self.calls = []

    def __call__(self, url, data, headers, timeout):
        method = url.rsplit("/", 1)[1]
        params = json.loads(data) if data else {}
        self.calls.append((method, params))
        if method == "getMe":
            return json.dumps({"ok": True, "result": {"id": 111, "username": "merope_bot"}}).encode()
        if method == "sendMessage":
            return json.dumps({"ok": True, "result": {"message_id": 100 + len(self.calls)}}).encode()
        return json.dumps({"ok": True, "result": True}).encode()

    def sent(self):
        return [p for m, p in self.calls if m == "sendMessage"]


class PhoneApprovals(unittest.TestCase):
    OWNER = 42

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.app = FakeApp()
        self.app.cfg["telegram"] = {"owner": self.OWNER, "approvals": True}
        self.broker = la.get(self.app, Path(self.tmp.name))
        self.http = FakeTelegram()
        self.link = tg.Link(self.app, http=self.http)
        self.link.bot = tg.Bot("111:" + "a" * 35, self.http)
        self.link.me = {"id": 111, "username": "merope_bot"}
        self.link.idle = lambda: 600            # away from the PC
        self.broker.phones.append(self.link)
        self.ask_out = {}

    def ask(self, cmd):
        out = {}
        t = threading.Thread(target=lambda: out.setdefault("r", self.broker.decide(
            {"id": "j1", "agent": "data"}, {"key": "data", "name": "Celaeno"},
            {"request_id": "r1", "tool": "Bash", "input": {"command": cmd}})), daemon=True)
        t.start()
        return t, out

    def msg(self, text, chat=OWNER, frm=OWNER, reply_to=None):
        m = {"message_id": 7, "chat": {"id": chat, "type": "private" if chat == frm else "group"},
             "from": {"id": frm}, "text": text}
        if reply_to:
            m["reply_to_message"] = {"message_id": reply_to}
        self.link.handle({"update_id": 1, "message": m})

    def test_away_sends_exact_text_and_reply_1_allows(self):
        t, out = self.ask("npm publish --tag beta")
        wait(lambda: self.http.sent())
        text = self.http.sent()[0]["text"]
        self.assertEqual(text, "Celaeno wants to run: npm publish --tag beta\n\nReply 1 to allow, 2 to deny. "
                               "Expires in 10 minutes.")
        self.assertEqual(self.http.sent()[0]["chat_id"], self.OWNER)
        self.msg("1")
        t.join(5)
        self.assertEqual(out["r"][0]["response"]["response"]["behavior"], "allow")
        self.assertEqual(self.app.consents.closed, ["c0"])               # the PC card went away
        self.assertEqual(self.http.sent()[-1]["text"], "Allowed ✅")

    def test_reply_2_denies(self):
        t, out = self.ask("npm publish")
        wait(lambda: self.http.sent())
        self.msg("2")
        t.join(5)
        self.assertEqual(out["r"][0]["response"]["response"]["behavior"], "deny")

    def test_only_the_owner_chat_counts(self):
        t, out = self.ask("npm publish")
        wait(lambda: self.http.sent())
        self.msg("1", chat=99, frm=99)                     # a stranger
        self.msg("1", chat=-500, frm=self.OWNER)           # the owner, but in a group
        time.sleep(0.2)
        self.assertNotIn("r", out)
        self.app.consents.click("c0", "deny")              # the PC answers first
        t.join(5)
        self.assertEqual(out["r"][0]["response"]["response"]["behavior"], "deny")
        edits = [p for m, p in self.http.calls if m == "editMessageText"]
        self.assertIn("Denied on the PC", edits[-1]["text"])
        self.msg("1")                                      # nothing open any more: a normal message
        self.assertNotIn("Allowed ✅", [p["text"] for p in self.http.sent()])

    def test_not_sent_when_off_or_at_the_pc(self):
        self.app.cfg["telegram"]["approvals"] = False
        t, out = self.ask("npm publish")
        wait(lambda: self.app.consents.cards)
        self.assertEqual(self.http.sent(), [])
        self.app.consents.click("c0", "deny")
        t.join(5)
        self.app.cfg["telegram"]["approvals"] = True
        self.link.idle = lambda: 5                         # at the PC, and not using Telegram lately
        t, out = self.ask("npm publish")
        wait(lambda: len(self.app.consents.cards) == 2)
        self.assertEqual(self.http.sent(), [])
        self.app.consents.click("c1", "deny")
        t.join(5)

    def test_two_waiting_need_a_reply_to(self):
        t1, o1 = self.ask("npm publish")
        t2, o2 = self.ask("npm deprecate x")
        wait(lambda: len(self.http.sent()) == 2)
        self.msg("1")
        self.assertIn("Several are waiting", self.http.sent()[-1]["text"])
        mid = next(m for m, p in self.link._live.items() if p.text == "npm deprecate x")
        self.msg("2", reply_to=mid)
        t2.join(5)
        self.assertEqual(o2["r"][0]["response"]["response"]["behavior"], "deny")
        self.msg("1")                                      # now only one is left
        t1.join(5)
        self.assertEqual(o1["r"][0]["response"]["response"]["behavior"], "allow")

    def test_generic_card_hook_skips_live_cards(self):
        self.link.last_seen = time.time()
        self.link.on_consent({"id": "x", "title": "t", "detail": "d", "live": "abc"})
        self.assertEqual(self.http.sent(), [])


if __name__ == "__main__":
    unittest.main()
