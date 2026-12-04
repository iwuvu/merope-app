"""Loud failures (merope/loud.py, jobs.py): a routine that fails, a job stopped because Claude Code is signed out or
out of credits, or a watch that keeps erroring gives ONE notice: a card with a Fix, the face's error state and
Telegram; repeats are grouped. Fake Claude CLI, fake phone, fake card; made-up data.

    .venv\\Scripts\\python -m unittest tests.test_loud_failures -v
"""
import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fake_claude as F  # noqa: E402

from merope import loud  # noqa: E402

SIGNED_OUT = "Invalid API key · Please run /login"


def wait_for(cond, s=2.0):
    end = time.time() + s
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.01)
    return cond()


class Classify(unittest.TestCase):
    def test_kinds(self):
        self.assertEqual(loud.classify("Not logged in · Please run /login"), "signed_out")
        self.assertEqual(loud.classify("Credit balance is too low"), "credits")
        self.assertEqual(loud.classify("Claude AI usage limit reached|1765000000"), "credits")
        self.assertIsNone(loud.classify("KeyError: 'x'"))


class Jobs(unittest.TestCase):
    def setUp(self):
        app = F.App()
        app.consents = F.Consents("deny")
        app.telegram = F.Phone()
        self.mgr, self.app, self.tmp = F.manager(app)
        self.addCleanup(self.tmp.cleanup)

    def fail(self, task, err, routine_id=None):
        job = F.new_job(self.mgr, task, routine_id=routine_id)
        j, _ = F.run_job(self.mgr, job["id"], [F.init(), F.result(err, ok=False)], rc=1)
        return j

    def test_signed_out_gives_one_notice_with_sign_in(self):
        j = self.fail("Find made-up flight prices", SIGNED_OUT)
        self.assertEqual(j["state"], "Failed")
        self.assertEqual(j["alarm"], "signed_out")
        self.assertIn(("error", "Claude Code is signed out"), self.app.states)          # the face
        self.assertEqual(len(self.app.telegram.sent), 1)                              # the phone
        self.assertIn("Sign in", self.app.telegram.sent[0])
        self.assertTrue(wait_for(lambda: self.app.consents.cards))                     # the card
        self.assertEqual(self.app.consents.cards[0]["label"], "Sign in")
        self.assertEqual(self.mgr.alarms.fix("signed_out"), "ok: opened the Claude sign-in")
        self.assertEqual(self.app.logins, ["claude_cli"])
        self.assertEqual(self.mgr.alarms.open(), [])

    def test_repeats_are_grouped(self):
        for i in range(3):
            self.fail(f"Find made-up flight prices {i} more words", SIGNED_OUT)
        opened = self.mgr.alarms.open()
        self.assertEqual(len(opened), 1)
        self.assertEqual(opened[0]["count"], 3)
        self.assertEqual(len(self.app.telegram.sent), 1)
        self.assertIn("3 times since", loud.Alarms.text(opened[0]))
        self.assertTrue(wait_for(lambda: len(self.app.consents.cards) == 1))

    def test_telegram_job_message_is_not_doubled(self):
        from merope.telegram import Link
        link = Link.__new__(Link)
        link.bot, link.app, link._job_states, link.sent = object(), self.app, {}, []
        link.notify = lambda text, **k: link.sent.append(text)
        link._jobs = lambda: self.mgr.store.list()
        type(link).cfg = property(lambda s: {"owner": 1, "notify": True})
        try:
            job = F.new_job(self.mgr, "Find made-up flight prices")
            link.on_jobs_changed()
            F.run_job(self.mgr, job["id"], [F.init(), F.result(SIGNED_OUT, ok=False)], rc=1)
            link.on_jobs_changed()
            self.assertEqual(link.sent, [])     # the loud notice went to the phone, with its fix
        finally:
            del type(link).cfg

    def test_credits(self):
        j = self.fail("Find made-up flight prices", "Credit balance is too low")
        self.assertEqual(j["alarm"], "credits")
        self.assertIn("Retry", self.app.telegram.sent[0])

    def test_failed_routine_offers_retry_then_resume_when_paused(self):
        r = self.mgr.add_routine({"title": "Morning brief", "task": "Summarise made-up news", "at": "08:00"}, True)
        j = self.fail("Summarise made-up news", "KeyError: 'x'", routine_id=r["id"])
        a = self.mgr.alarms.load()[f"routine:{r['id']}"]
        self.assertEqual(a["fix"], "retry")
        self.assertTrue(a["open"])
        self.assertEqual(self.mgr.alarms.fix(f"routine:{r['id']}")[:2], "ok")      # Fix = retry
        self.assertEqual(self.mgr.store.get(j["id"])["state"], "Queued")
        for i in range(2):
            self.fail(f"Summarise made-up news {i}", "KeyError: 'x'", routine_id=r["id"])
        self.assertFalse(r["enabled"])
        paused = self.mgr.alarms.load()[f"routine-paused:{r['id']}"]
        self.assertEqual(paused["fix"], "resume")
        self.assertEqual(self.mgr.alarms.fix(f"routine-paused:{r['id']}"), "ok: resumed")
        self.assertTrue(r["enabled"])

    def test_routine_success_clears_its_notice(self):
        r = self.mgr.add_routine({"title": "Morning brief", "task": "Summarise made-up news", "at": "08:00"}, True)
        self.fail("Summarise made-up news", "KeyError: 'x'", routine_id=r["id"])
        job = F.new_job(self.mgr, "Summarise made-up news again", routine_id=r["id"])
        F.run_job(self.mgr, job["id"], [F.init(), F.result("SUMMARY: Three made-up headlines today, all calm.")])
        self.assertEqual(self.mgr.alarms.open(), [])

    def test_watch_errors_raise_one_notice_with_pause(self):
        r = self.mgr.add_routine({"title": "Price watch", "task": "Tell me the made-up price",
                                  "watch": {"source": "url", "url": "https://example.com/p", "every": 15}}, True)

        from merope import watch as W

        def broken(w):
            return W.Look(error="OSError: no network")
        for i in range(5):
            self.mgr.check_watch(r, wall=1000.0 + i * 1000, look=broken)
        opened = [a for a in self.mgr.alarms.open() if a["kind"] == "watch"]
        self.assertEqual(len(opened), 1)
        self.assertGreaterEqual(opened[0]["count"], 1)
        self.assertEqual(len(self.app.telegram.sent), 1)
        self.assertEqual(self.mgr.alarms.fix(opened[0]["key"]), f"ok: paused the routine '{r['title']}'")
        self.assertFalse(r["enabled"])


if __name__ == "__main__":
    unittest.main()
