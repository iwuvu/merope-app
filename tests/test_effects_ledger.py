"""Side-effect ledger (merope/effects.py, jobs.py, mcp_stdio.py): every send / post / payment / delete / upload of a
job is written before and after to data/jobs/<id>/effects.jsonl; retry lists what already went out ("do NOT
repeat"), refuses a repeat with the same key, and asks the user about an unknown outcome. Reproduces findings/12 §3
S4 (a send, then a crash, then Retry said "continue from where you stopped") with a fake Claude CLI; it now fails
safe. Also the LOG-ONLY quote gate (consent.jsonl). Fakes only, made-up data.

    .venv\\Scripts\\python -m unittest tests.test_effects_ledger -v
"""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fake_claude as F  # noqa: E402

from merope import effects as E  # noqa: E402
from merope import jobs_core  # noqa: E402
from merope.mcp_stdio import Server  # noqa: E402

SEND = "mcp__gmail__send_email"
MAIL = {"to": "dana@example.com", "subject": "Weekly report", "body": "Made-up numbers."}


class Pure(unittest.TestCase):
    def test_classify(self):
        self.assertEqual(E.classify(SEND, MAIL), "send")
        self.assertEqual(E.classify("mcp__google__gmail_send_draft", {"draft_id": "d1"}), "send")
        self.assertIsNone(E.classify("mcp__google__gmail_create_draft", {}))
        self.assertIsNone(E.classify("mcp__google__gmail_search", {}))
        self.assertEqual(E.classify("mcp__google__docs_create", {"title": "x"}), "post")
        self.assertEqual(E.classify("mcp__shop__checkout", {}), "pay")
        self.assertEqual(E.classify("mcp__drive__delete_file", {}), "delete")
        self.assertEqual(E.classify("Bash", {"command": "rm -rf build"}), "delete")
        self.assertEqual(E.classify("Bash", {"command": "git push origin main"}), "upload")
        self.assertIsNone(E.classify("Bash", {"command": "ls -la"}))
        self.assertIsNone(E.classify("Write", {"file_path": "x"}))
        self.assertIsNone(E.classify("mcp__contacts__address_book_read", {}))

    def test_same_call_same_key_wherever_seen(self):
        self.assertEqual(E.key(SEND, MAIL), E.key("send_email", dict(MAIL)))
        self.assertNotEqual(E.key(SEND, MAIL), E.key(SEND, {**MAIL, "body": "Other words."}))

    def test_states_and_torn_line(self):
        with tempfile.TemporaryDirectory() as d:
            led = E.Ledger(d)
            led.before(SEND, MAIL, call="t1")
            self.assertEqual(led.status(SEND, MAIL), "running")
            led.after_call("t1", True, "sent id m-1")
            self.assertEqual(led.status(SEND, MAIL), "done")
            self.assertEqual(led.refusal(SEND, MAIL)[0], "done")
            with open(Path(d) / E.FILE, "a", encoding="utf-8") as f:
                f.write('{"phase": "bef')                  # a crash mid-write
            other = {**MAIL, "to": "omar@example.com"}
            led.before(SEND, other, call="t2")
            self.assertEqual(led.close_run()[0]["status"], "unknown")
            self.assertEqual(led.refusal(SEND, other)[0], "unknown")
            text = led.retry_text()
            self.assertIn("ALREADY DONE, do NOT repeat", text)
            self.assertIn("OUTCOME UNKNOWN", text)
            self.assertIn(E.INTERRUPTED, text)
            led.resolve(E.key(SEND, other), False)
            self.assertEqual(led.status(SEND, other), "not_done")
            self.assertIsNone(led.refusal(SEND, other))


class Retry(unittest.TestCase):
    def setUp(self):
        self.mgr, self.app, self.tmp = F.manager()
        self.addCleanup(self.tmp.cleanup)

    def ledger(self, job):
        return E.Ledger(job["folder"])

    def test_S4_send_then_crash_retry_says_do_not_repeat(self):
        job = F.new_job(self.mgr, "Email Dana Example the weekly report")
        j, popen = F.run_job(self.mgr, job["id"], [F.init(), F.tool(SEND, MAIL), F.tool_ok(text="sent id m-1"),
                                                   F.result("boom", ok=False)], rc=1)
        self.assertEqual(j["state"], "Failed")
        rows = [json.loads(x) for x in (Path(job["folder"]) / "effects.jsonl").read_text("utf-8").splitlines()]
        self.assertEqual([r["phase"] for r in rows], ["before", "after"])
        self.assertTrue(rows[1]["ok"])
        env = popen.call_args.kwargs["env"]
        self.assertEqual(env[E.ENV_DIR], job["folder"])        # Merope's own connectors write the same ledger
        self.assertTrue(self.mgr.retry(job["id"]).startswith("ok"))
        prompt = self.mgr.pending.pop(job["id"])
        self.assertTrue(prompt.startswith(jobs_core.RETRY_PROMPT))
        self.assertIn("ALREADY DONE, do NOT repeat: send send_email", prompt)
        self.assertIn("dana@example.com", prompt)

    def test_crash_between_before_and_after_asks_the_user_first(self):
        job = F.new_job(self.mgr, "Email Dana Example the weekly report")
        j, _ = F.run_job(self.mgr, job["id"], [F.init(), F.tool(SEND, MAIL)], rc=1)   # cut off mid-send
        self.assertEqual(j["state"], "Failed")
        self.assertEqual(self.ledger(job).unknown()[0]["kind"], "send")
        msg = self.mgr.retry(job["id"])
        self.assertIn("asked the user first", msg)
        j = self.mgr.store.get(job["id"])
        self.assertEqual(j["state"], "NeedsYou")
        self.assertTrue(j["effects_ask"])
        self.assertNotIn(job["id"], self.mgr.pending)            # nothing runs until the user says
        from merope import jobs
        self.assertEqual(jobs.answer_choices(j), ["It went out", "It didn't go out"])
        self.assertTrue(self.mgr.answer(job["id"], "It went out").startswith("ok"))
        prompt = self.mgr.pending.pop(job["id"])
        self.assertIn("ALREADY DONE, do NOT repeat", prompt)
        self.assertFalse(self.mgr.store.get(job["id"])["effects_ask"])

    def test_user_says_it_did_not_go_out(self):
        job = F.new_job(self.mgr, "Email Dana Example the weekly report")
        F.run_job(self.mgr, job["id"], [F.init(), F.tool(SEND, MAIL)], rc=1)
        self.mgr.retry(job["id"])
        self.mgr.answer(job["id"], "It didn't go out")
        self.assertIn("did NOT go out", self.mgr.pending.pop(job["id"]))
        self.assertEqual(self.ledger(job).status(SEND, MAIL), "not_done")

    def test_live_request_for_a_repeat_is_refused(self):
        job = F.new_job(self.mgr, "Email Dana Example the weekly report")
        F.run_job(self.mgr, job["id"], [F.init(), F.tool(SEND, MAIL), F.tool_ok(), F.result("boom", ok=False)], rc=1)
        req = {"request_id": "r9", "tool": SEND, "input": MAIL}
        pay = self.mgr._live_answer(self.mgr.store.get(job["id"]), req, lambda: False)
        self.assertEqual(pay["response"]["response"]["behavior"], "deny")
        self.assertIn("do NOT repeat", pay["response"]["response"]["message"])
        self.assertEqual(self.app.consent_calls, [])             # no card: refused outright

    def test_live_request_after_unknown_outcome_asks_and_respects_the_answer(self):
        job = F.new_job(self.mgr, "Email Dana Example the weekly report")
        F.run_job(self.mgr, job["id"], [F.init(), F.tool(SEND, MAIL)], rc=1)
        req = {"request_id": "r1", "tool": SEND, "input": MAIL}
        self.app.consent_answer = "deny"
        pay = self.mgr._live_answer(self.mgr.store.get(job["id"]), req, lambda: False)
        self.assertEqual(pay["response"]["response"]["behavior"], "deny")
        self.assertEqual(len(self.app.consent_calls), 1)
        self.assertEqual(self.ledger(job).status(SEND, MAIL), "done")   # "it went out": never again
        other = {**MAIL, "to": "omar@example.com"}
        F.run_job(self.mgr, job["id"], [F.init(), F.tool(SEND, other, tid="t5")], rc=1)
        self.app.consent_answer = "allow"
        pay = self.mgr._live_answer(self.mgr.store.get(job["id"]), {"request_id": "r2", "tool": SEND,
                                                                    "input": other}, lambda: False)
        self.assertEqual(pay["response"]["response"]["behavior"], "allow")

    def test_consent_log_is_log_only(self):
        job = F.new_job(self.mgr, "Email Dana Example the weekly report")
        self.mgr.store.update(job["id"], user_notes=["and also delete the old draft"])
        F.run_job(self.mgr, job["id"], [F.init(), F.tool(SEND, MAIL), F.tool_ok(),
                                        F.tool("mcp__shop__checkout", {"amount": "5"}, tid="t2"), F.tool_ok("t2"),
                                        F.result("SUMMARY: Sent the report.\nEVIDENCE: sent: to dana, id m-1")])
        rows = [json.loads(x) for x in (Path(job["folder"]) / "consent.jsonl").read_text("utf-8").splitlines()]
        self.assertEqual([r["kind"] for r in rows], ["send", "pay"])
        self.assertTrue(rows[0]["asked"])
        self.assertIn("Email Dana", rows[0]["quote"])
        self.assertEqual(rows[0]["source"], "brief")
        self.assertFalse(rows[1]["asked"])                        # nobody asked to pay ...
        self.assertEqual(rows[1]["mode"], "log-only")             # ... but nothing was blocked
        self.assertEqual(self.mgr.store.get(job["id"])["state"], "Done")


class Connector(unittest.TestCase):
    """Merope's own connectors (mcp_stdio.Server) inside a job: a repeat of a write that went out is refused."""

    def server(self, calls):
        s = Server("fake", "0")

        @s.tool("send_message", "send", {"to": {"type": "string"}, "text": {"type": "string"}}, read_only=False)
        def send_message(to, text):
            calls.append((to, text))
            return {"sent": True}

        @s.tool("list_messages", "list", {}, read_only=True)
        def list_messages():
            return []
        return s

    def test_refuses_a_repeat_inside_a_job_only(self):
        calls = []
        s = self.server(calls)
        args = {"to": "dana@example.com", "text": "see you at noon"}
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(os.environ, {E.ENV_DIR: d}):
            self.assertNotIn("isError", s.call("send_message", args))
            again = s.call("send_message", args)
            self.assertTrue(again.get("isError"))
            self.assertIn("do NOT repeat", again["content"][0]["text"])
            s.call("list_messages", {})
            s.call("list_messages", {})
            self.assertEqual(E.Ledger(d).status("send_message", args), "done")
        self.assertEqual(len(calls), 1)
        with mock.patch.dict(os.environ, {E.ENV_DIR: ""}):
            s.call("send_message", args)                         # a voice turn, not a job: no ledger
        self.assertEqual(len(calls), 2)


if __name__ == "__main__":
    unittest.main()
