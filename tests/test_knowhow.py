"""Compounding know-how (merope/knowhow.py): takeaways extracted with a fake model, merged with seen counts, recalled
for the request on this OS only, promoted into a Hermes skill after 3 tasks, and weakened when contradicted.

    .venv\\Scripts\\python -m unittest tests.test_knowhow -v
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from merope import knowhow as K  # noqa: E402
from merope import skills  # noqa: E402


class KnowHowTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.reply = {"takeaways": []}
        self.prompts = []

        def complete(system, text):
            self.prompts.append(text)
            return "Sure: " + json.dumps(self.reply)
        self.kh = K.KnowHow(root=self.root / "knowhow", complete=complete, skills_base=self.root / "skills",
                            platform="win32")

    def tearDown(self):
        self.tmp.cleanup()

    def test_extract_with_fake_model(self):
        self.reply = {"takeaways": [
            {"text": "WhatsApp Desktop: the search box is Ctrl+F", "app": "WhatsApp", "os": "any", "topic": "whatsapp"},
            {"text": "WhatsApp: Arabic names need Arabic search", "app": "WhatsApp", "os": "any", "topic": "whatsapp"},
            {"text": ""}]}
        got = self.kh.learn("drive", "send hi to Sara on WhatsApp", True, "Finished",
                            {"evidence": ["3. Clicking search: box focused"]}, app_name="WhatsApp")
        self.assertEqual(len(got), 2)
        rows = [json.loads(ln) for ln in (self.root / "knowhow" / "whatsapp.jsonl").read_text("utf-8").splitlines()]
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["raw"], ["3. Clicking search: box focused"])   # the raw finding is kept
        self.assertIn("send hi to Sara", self.prompts[0])

    def test_merge_and_seen_counts(self):
        for i in range(3):
            self.kh.add("Chrome: Ctrl+L focuses the address bar" + ("." if i == 1 else ""), "Chrome", "any",
                        "chrome", raw=f"run {i}", task=f"t{i}")
        rows = self.kh.all()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["seen"], 3)
        self.assertTrue(rows[0]["solid"])
        self.kh.add("Chrome: Ctrl+T opens a new tab", "Chrome", "any", "chrome")
        self.assertEqual(len(self.kh.all()), 2)

    def test_recall_in_the_prompt_extra_matches_request_and_os(self):
        self.kh.add("Windows: Settings pages open with ms-settings: URIs", "Settings", "win", "settings")
        self.kh.add("macOS: System Settings panes open with x-apple.systempreferences: URLs", "Settings", "mac",
                    "settings")
        self.kh.add("Chrome: Ctrl+L focuses the address bar", "Chrome", "any", "chrome")
        line = self.kh.head_start("open the display settings")
        self.assertTrue(line.startswith("What you've learned about this before: "))
        self.assertIn("ms-settings", line)
        self.assertNotIn("x-apple", line)                 # another OS's takeaway is never recalled
        self.assertNotIn("Ctrl+L", line)                  # not relevant to this request
        self.assertLess(len(line), 600)
        mac = K.KnowHow(root=self.root / "knowhow", complete=lambda s, t: "{}", platform="darwin")
        self.assertIn("x-apple", mac.head_start("open the display settings"))
        self.assertEqual(self.kh.head_start("bake a cake"), "")
        self.assertIn("Ctrl+L", self.kh.head_start("something", fg_app="chrome.exe"))

    def test_setup_registers_dynamic_extra(self):
        class App:
            ctx, extras = [], []

            def add_context(self, fn, label=None):
                self.ctx.append(fn)

            def add_prompt_extra(self, fn, dynamic=False):
                self.extras.append((fn, dynamic))
        app = App()
        K.setup(app)
        app.knowhow = self.kh
        self.assertTrue(app.extras[0][1])
        self.assertTrue(app.ctx)

    def test_promotion_to_skill_at_three_tasks(self):
        t = "Notepad: Ctrl+Shift+S opens Save As"
        self.kh.add(t, "Notepad", "win", "notepad", task="save a.txt")
        self.kh.add(t, "Notepad", "win", "notepad", task="save a.txt")    # the same task twice: one task
        self.assertIsNone(skills.view("notepad-know-how", base=self.root / "skills", touch=False))
        self.kh.add(t, "Notepad", "win", "notepad", task="save b.txt")
        self.kh.add(t, "Notepad", "win", "notepad", task="save c.txt")
        md = skills.view("notepad-know-how", base=self.root / "skills", touch=False)
        self.assertIn(t, md)
        t2 = "Notepad: Ctrl+H opens Replace"
        for i in range(3):
            self.kh.add(t2, "Notepad", "win", "notepad", task=f"replace {i}")
        md = skills.view("notepad-know-how", base=self.root / "skills", touch=False)
        self.assertIn(t, md)
        self.assertIn(t2, md)                                             # appended, not a second skill
        self.assertEqual([s["name"] for s in skills.list_skills(self.root / "skills")], ["notepad-know-how"])
        self.assertEqual(md.count(t), 1)

    def test_contradiction_lowers_weight(self):
        self.kh.add("Paint: Ctrl+E opens Image properties", "Paint", "win", "paint")
        before = self.kh.all()[0]["weight"]
        self.reply = {"takeaways": [], "contradicts": ["Paint: Ctrl+E opens Image properties"]}
        self.kh.learn("drive", "resize in paint", False, "Failed", {"why": "Ctrl+E did nothing"}, app_name="Paint")
        row = self.kh.all()[0]
        self.assertLess(row["weight"], before)
        self.assertEqual(row["contradicted"], 1)
        self.assertIn("Paint: Ctrl+E", self.prompts[0])                   # the known takeaway was shown to cite
        self.kh.contradict("Paint: Ctrl+E opens Image properties")
        self.assertEqual(self.kh.head_start("paint image properties"), "")   # too weak to recall


if __name__ == "__main__":
    unittest.main()
