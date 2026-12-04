""""Done when" + proof (merope/proof.py, jobs.py): a job is Done only with evidence that matches its criterion,
otherwise "Needs a look" with the reason. Reproduces findings/12 §3 (S1: Done with no proof; S3: Done although the
summary says "not sent") with a fake Claude CLI; both now fail safe. Fakes only, made-up data.

    .venv\\Scripts\\python -m unittest tests.test_job_proof -v
"""
import hashlib
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fake_claude as F  # noqa: E402

from merope import jobs_core, jobs_ui  # noqa: E402
from merope import proof as PF  # noqa: E402


class Pure(unittest.TestCase):
    def test_criterion_from_the_brief(self):
        self.assertEqual(PF.criterion("Email Dana Example the weekly report")["kind"], "send")
        self.assertEqual(PF.criterion("Turn notes.txt into a one-page summary docx")["kind"], "file")
        self.assertEqual(PF.criterion("Find the three best free OCR libraries")["kind"], "answer")
        self.assertEqual(PF.criterion("Remove the date from my bar", "task")["kind"], "delete")
        self.assertEqual(PF.criterion("Make the bar font bigger", "task")["kind"], "change")
        self.assertTrue(PF.criterion("Pay the electricity bill")["text"])

    def test_contradiction_catches_failure_words(self):
        for s in ("I could not find the Send button, so the message was not sent.",
                  "The upload failed after two tries.", "I wasn't able to sign in.", "Unable to open the sheet."):
            self.assertTrue(PF.contradiction(s), s)
        for s in ("I sent the message to Dana.", "All 12 tests passed, 0 failed.", "Saved the report."):
            self.assertEqual(PF.contradiction(s), "", s)

    def test_goal_failed_looks_at_the_jobs_goal_only(self):
        send_dw = "message sent to Dana Example"
        # flagged: the done-when action itself failed, or a final status line says so
        self.assertTrue(PF.goal_failed("I could not find the Send button, so the message was not sent.",
                                       kind="send", done_when=send_dw))
        self.assertTrue(PF.goal_failed("Dana Example didn't get it: the chat was blocked.", kind="send",
                                       done_when=send_dw))
        self.assertTrue(PF.goal_failed("Here is what I found.", kind="answer", status="STATUS: failed, the site "
                                       "never loaded"))
        self.assertTrue(PF.goal_failed("Tried twice.", kind="file", status="RESULT: not saved"))
        # not flagged: a negative sentence about something else is a result, not a failure
        self.assertEqual(PF.goal_failed("I couldn't find a cheaper flight than 212 rials.", kind="answer"), "")
        self.assertEqual(PF.goal_failed("There is no free option; I couldn't find any under 5 rials.",
                                        "No luck finding a free one.", kind="answer"), "")
        self.assertEqual(PF.goal_failed("Sent it to Dana Example. I couldn't find her old thread, so I started a "
                                        "new one.", kind="send", done_when=send_dw), "")
        self.assertEqual(PF.goal_failed("I couldn't find a template, so I made one from scratch.", kind="file",
                                        done_when=PF.TEXT["file"]), "")
        self.assertEqual(PF.goal_failed("Here it is.", kind="answer", status="STATUS: ok"), "")

    def test_parse_final_reads_done_when_and_evidence_none(self):
        fin = jobs_core.parse_final("DONE_WHEN: a file in output/\nSUMMARY: Nope.\nEVIDENCE: none")
        self.assertEqual(fin["done_when"], "a file in output/")
        self.assertTrue(fin["evidence_none"])
        self.assertEqual(fin["evidence"], "")

    def test_the_contracts_ask_for_done_when_and_proof(self):
        for c in (jobs_core.SYSTEM_CONTRACT, jobs_core.TASK_CONTRACT):
            self.assertIn("DONE_WHEN:", c)
            self.assertIn("Assistant claims are not proof.", c)
            self.assertIn("EVIDENCE:", c)
        self.assertIn("Check", jobs_core.STATES)


class Jobs(unittest.TestCase):
    def setUp(self):
        self.mgr, self.app, self.tmp = F.manager()
        self.addCleanup(self.tmp.cleanup)

    # ---- the three reproduced failures (findings/12 §3), now failing safe
    def test_S1_claim_without_proof_is_not_done(self):
        job = F.new_job(self.mgr, "Update the budget sheet with this month's numbers")
        j, _ = F.run_job(self.mgr, job["id"], [F.init(), F.say("working"), F.result("SUMMARY: I updated the sheet.")])
        self.assertEqual(j["state"], "Check")
        self.assertIn("proof", j["check_reason"] + j["detail"].lower())
        self.assertTrue(j["detail"].startswith("Needs a look"))
        self.assertEqual(jobs_ui.job_row(j, cfg=self.app.cfg)["stateLabel"], "Needs a look")
        self.assertTrue(jobs_ui.job_row(j, cfg=self.app.cfg)["canRetry"])

    def test_S3_summary_saying_not_sent_is_not_done(self):
        job = F.new_job(self.mgr, "Send Dana Example 'see you at noon' on the chat app")
        j, _ = F.run_job(self.mgr, job["id"], [F.init(), F.result(
            "SUMMARY: I could not find the Send button, so the message was not sent.")])
        self.assertEqual(j["state"], "Check")
        self.assertIn("Her own summary says it didn't work", j["check_reason"])
        self.assertIn("not sent", j["check_reason"])
        said = " ".join(self.app.speaker.said)
        self.assertNotIn("It's done", said)

    def test_S2_task_without_evidence_is_not_done(self):
        job = F.new_job(self.mgr, "Make the bar font bigger", kind="task")
        j, _ = F.run_job(self.mgr, job["id"], [F.init(), F.result("SUMMARY: I changed the bar config.")])
        self.assertEqual(j["state"], "Check")

    # ---- what counts as proof
    def test_file_proof_with_size_and_hash_makes_it_done(self):
        job = F.new_job(self.mgr, "Turn the notes into a one-page summary file")
        out = Path(job["folder"]) / "output"
        out.mkdir(parents=True, exist_ok=True)
        (out / "summary.md").write_text("# Summary\nMade-up notes.\n", encoding="utf-8")
        j, _ = F.run_job(self.mgr, job["id"], [F.init(), F.say("DONE_WHEN: output/summary.md exists"),
                                               F.result("SUMMARY: Saved a one-page summary.\nEVIDENCE: file: "
                                                        "output/summary.md")])
        self.assertEqual(j["state"], "Done", j.get("check_reason"))
        sha = hashlib.sha256((out / "summary.md").read_bytes()).hexdigest()
        self.assertIn(sha[:12], j["evidence"])
        self.assertTrue(any(e.get("sha256") == sha for e in j["proof"]["items"]))
        self.assertEqual(j["done_when"], "output/summary.md exists")
        self.assertEqual(j["done_when_by"], "sister")

    def test_a_claimed_file_that_is_missing_needs_a_look(self):
        job = F.new_job(self.mgr, "Write a report file about the made-up project")
        j, _ = F.run_job(self.mgr, job["id"], [F.init(), F.result(
            "SUMMARY: Saved the report.\nEVIDENCE: file: output/report.docx")])
        self.assertEqual(j["state"], "Check")
        self.assertIn("isn't there", j["check_reason"])

    def test_exit_codes_are_checked_for_tasks(self):
        job = F.new_job(self.mgr, "Make the bar font bigger", kind="task")
        j, _ = F.run_job(self.mgr, job["id"], [F.init(), F.result(
            "SUMMARY: Bigger font, reloaded the bar.\nEVIDENCE: exit: bar --reload -> 0")])
        self.assertEqual(j["state"], "Done", j.get("check_reason"))
        job = F.new_job(self.mgr, "Make the clock font bigger", kind="task")
        j, _ = F.run_job(self.mgr, job["id"], [F.init(), F.result(
            "SUMMARY: Bigger font, reloaded the bar.\nEVIDENCE: exit: bar --reload -> 1")])
        self.assertEqual(j["state"], "Check")
        self.assertIn("exit code 1", j["check_reason"])

    def test_an_answer_is_its_own_quoted_proof(self):
        job = F.new_job(self.mgr, "Find the three best free OCR libraries for Arabic")
        j, _ = F.run_job(self.mgr, job["id"], [F.init(), F.result(
            "SUMMARY: Tesseract, EasyOCR and PaddleOCR are the best free ones.\n"
            "ANSWER: 1. Tesseract https://example.org/t 2. EasyOCR 3. PaddleOCR")])
        self.assertEqual(j["state"], "Done", j.get("check_reason"))
        self.assertTrue(j["evidence"])

    def test_research_answer_with_a_negative_finding_is_done(self):
        job = F.new_job(self.mgr, "Find a cheaper made-up flight to London than 212 rials")
        j, _ = F.run_job(self.mgr, job["id"], [F.init(), F.result(
            "SUMMARY: I couldn't find a cheaper flight than 212 rials; Oman Air at 212 is still the lowest.\n"
            "ANSWER: No cheaper fare on the three sites I checked (https://example.org/fares).")])
        self.assertEqual(j["state"], "Done", j.get("check_reason"))

    def test_research_status_line_failed_needs_a_look(self):
        job = F.new_job(self.mgr, "Find a cheaper made-up flight to London than 212 rials")
        j, _ = F.run_job(self.mgr, job["id"], [F.init(), F.result(
            "STATUS: failed, every fare site timed out\nSUMMARY: Here is what I have so far, from memory.")])
        self.assertEqual(j["state"], "Check")
        self.assertIn("timed out", j["check_reason"])

    def test_send_with_receipt_and_an_unrelated_negative_is_done(self):
        job = F.new_job(self.mgr, "Email Dana Example the weekly report")
        j, _ = F.run_job(self.mgr, job["id"], [F.init(), F.say("DONE_WHEN: email sent to Dana Example"), F.result(
            "SUMMARY: Sent the report to Dana Example. I couldn't find last week's thread, so I started a new one."
            "\nEVIDENCE: sent: to dana@example.com, message id m-1")])
        self.assertEqual(j["state"], "Done", j.get("check_reason"))

    def test_evidence_none_needs_a_look(self):
        job = F.new_job(self.mgr, "Find the cheapest made-up flight")
        j, _ = F.run_job(self.mgr, job["id"], [F.init(), F.result(
            "SUMMARY: I looked but the site kept loading forever.\nEVIDENCE: none")])
        self.assertEqual(j["state"], "Check")

    def test_criterion_is_set_at_start_and_shown(self):
        job = F.new_job(self.mgr, "Email Dana Example the weekly report")
        self.assertEqual(job["proof_kind"], "send")
        self.assertTrue(job["done_when"])
        self.assertEqual(job["done_when_by"], "merope")
        row = jobs_ui.job_row(job, cfg=self.app.cfg)
        self.assertEqual(row["doneWhen"], job["done_when"])
        self.assertIn("done when:", self.mgr.status_text(job["id"]))

    def test_accept_and_retry_from_needs_a_look(self):
        job = F.new_job(self.mgr, "Update the budget sheet with this month's numbers")
        F.run_job(self.mgr, job["id"], [F.init(), F.result("SUMMARY: I updated the sheet.")])
        self.assertIn("NOT done", self.mgr.status_text(job["id"]))
        self.assertTrue(self.mgr.retry(job["id"]).startswith("ok"))
        prompt = self.mgr.pending.pop(job["id"])
        self.assertIn("couldn't confirm", prompt)
        self.mgr.store.update(job["id"], state="Check")
        self.assertTrue(self.mgr.accept(job["id"]).startswith("ok"))
        j = self.mgr.store.get(job["id"])
        self.assertEqual(j["state"], "Done")
        self.assertIn("checked by the user", j["evidence"])
        self.assertTrue(self.mgr.accept(job["id"]).startswith("error"))

    def test_routine_silent_run_still_done(self):
        r = self.mgr.add_routine({"title": "Mail check", "task": "Check made-up mail", "every_minutes": 60}, True)
        job = F.new_job(self.mgr, "Check made-up mail", routine_id=r["id"])
        j, _ = F.run_job(self.mgr, job["id"], [F.init(), F.result("SUMMARY: [SILENT]")])
        self.assertEqual(j["state"], "Done")


if __name__ == "__main__":
    unittest.main()
