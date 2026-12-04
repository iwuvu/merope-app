"""The sisters' private notebooks (merope/sisters.py) and the IMPRESSION line of the job contract."""
import tempfile
import unittest
from pathlib import Path

from merope import jobs_core, sisters


class Notebooks(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_each_sister_keeps_her_own_view(self):
        sisters.record("research", "Sleep sources", "Found three reviews.", "Likes primary sources, not blogs.",
                       base=self.base, now=1000)
        sisters.record("shopping", "Desks", "Picked one.", "Careful with money; wants the value pick.",
                       base=self.base, now=1000)
        e = sisters.prompt_block("research", "Electra", base=self.base, now=1000 + 90000)
        t = sisters.prompt_block("shopping", "Taygete", base=self.base, now=1000)
        self.assertIn("primary sources", e)
        self.assertNotIn("Careful with money", e)          # private to Taygete
        self.assertIn("Careful with money", t)
        self.assertIn("yesterday: Sleep sources (done): Found three reviews.", e)
        self.assertIn("IMPRESSION", e)

    def test_none_and_repeats_skipped_and_capped(self):
        for i in range(40):
            sisters.record("data", f"job {i}", "ok", "none" if i % 2 else f"note {i}", base=self.base)
        sisters.record("data", "", "", "note 38", base=self.base)       # a repeat of a recent note
        nb = sisters.notebook("data", base=self.base)
        self.assertLessEqual(len(nb["impressions"]), sisters.MAX_IMPRESSIONS)
        self.assertEqual(len(nb["work"]), sisters.MAX_WORK)
        self.assertEqual([i["text"] for i in nb["impressions"]].count("note 38"), 1)
        self.assertFalse(any(i["text"] == "none" for i in nb["impressions"]))
        sisters.forget("data", base=self.base)
        self.assertEqual(sisters.notebook("data", base=self.base), {"impressions": [], "work": []})

    def test_parse_final_reads_impression(self):
        f = jobs_core.parse_final("SUMMARY: Done.\nIMPRESSION: Works late; prefers short answers.\nLEARNED: x")
        self.assertEqual(f["impression"], "Works late; prefers short answers.")
        self.assertEqual(jobs_core.parse_final("SUMMARY: ok\nIMPRESSION: none")["impression"], "")


if __name__ == "__main__":
    unittest.main()
