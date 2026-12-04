"""Two-tier memory (merope/memory_profile.py, merope/memory_recall.py, merope/memory.py history + budget).

    PYTHONIOENCODING=utf-8 .venv\\Scripts\\python -m unittest tests.test_memory_profile -v

Temp folders only; no model, no Qt.
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from merope import memory_profile as P  # noqa: E402
from merope import memory_recall as R  # noqa: E402
from merope.learn import Learner  # noqa: E402
from merope.memory import MemoryStore  # noqa: E402


def make(tmp, max_items=0, max_chars=0):
    d = Path(tmp) / "memory"
    hist = P.History(d / "history")
    st = MemoryStore(d / "log.json", history=hist, archive_path=d / "archive.jsonl", max_items=max_items,
                     max_chars=max_chars)
    return P.MemoryTiers(d, st, hist, P.Profile(d / "profile.json", history=hist))


class ProfileTests(unittest.TestCase):
    def test_fields_instructions_cap_and_prompt(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = make(tmp)
            self.assertEqual(t.profile.prompt_block(), "")
            self.assertTrue(t.profile.set_field("name", "Sam", by="user")[0])
            self.assertTrue(t.profile.set_field("place", "Lisbon, Portugal")[0])
            self.assertTrue(t.profile.add_instruction("Always use metric units.")[0])
            self.assertEqual(t.profile.text(),
                             "Name: Sam | Place: Lisbon, Portugal\nStanding instructions: Always use metric units")
            self.assertIn("standing instructions", t.profile.prompt_block())
            # persisted
            again = P.Profile(Path(tmp) / "memory" / "profile.json")
            self.assertEqual(again.fields["place"], "Lisbon, Portugal")
            # hard cap
            for i in range(11):
                t.profile.add_instruction(f"Instruction number {i} " + "x" * 150)
            self.assertLessEqual(len(t.profile.text()), P.PROFILE_CAP)
            ok, msg = t.profile.set_field("projects", "y" * 220)
            self.assertLessEqual(len(t.profile.text()), P.PROFILE_CAP)
            if not ok:
                self.assertIn("full", msg)
            # secrets are never stored
            ok, msg = t.profile.set_field("preferences", "my api_key = sk-abcdefghijklmnopqrstuv")
            self.assertFalse(ok)
            self.assertNotIn("sk-abc", json.dumps(t.profile.snapshot()))

    def test_undo_profile_and_history_by(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = make(tmp)
            t.profile.set_field("name", "Ana", by="user")
            t.profile.set_field("name", "Anna", by="merope")
            recs = t.history.records()
            self.assertEqual([r["by"] for r in recs[:2]], ["merope", "user"])
            ok, msg = t.undo_last()
            self.assertTrue(ok)
            self.assertIn("name", msg)
            self.assertEqual(t.profile.fields["name"], "Ana")
            t.undo_last()
            self.assertNotIn("name", t.profile.fields)
            self.assertFalse(t.undo_last()[0])


class LogTests(unittest.TestCase):
    def test_history_and_undo_of_log_changes(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = make(tmp)
            m, _ = t.store.add("Likes green tea", source="told")
            self.assertTrue(m["day"])
            t.store.add("Uses Figma for UI work", source="learned")
            t.store.remove(m["id"])
            recs = t.history.records()
            self.assertEqual([(r["op"], r["by"]) for r in recs[:3]],
                             [("remove", "user"), ("add", "merope"), ("add", "user")])
            t.undo_last()
            self.assertIsNotNone(t.store.get(m["id"]))
            t.undo_last()
            self.assertEqual([x["text"] for x in t.store.items], ["Likes green tea"])
            # merge then undo
            a, _ = t.store.add("Lives in Lisbon", source="told")
            b, _ = t.store.add("Has a cat named Miso", source="told")
            t.store.merge([m["id"], b["id"]], "Likes green tea and has a cat named Miso")
            self.assertEqual(len(t.store.items), 2)
            t.undo_last()
            self.assertEqual(len(t.store.items), 3)
            # reload from disk keeps it all
            st2 = MemoryStore(Path(tmp) / "memory" / "log.json")
            self.assertEqual(len(st2.items), 3)

    def test_budget_archives_oldest_background_first(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = make(tmp, max_items=5)
            told, _ = t.store.add("Told fact zero about sailing", source="told", now=100)
            for i in range(1, 7):
                t.store.add(f"Learned fact {i} about topic{i}", source="learned", now=100 + i)
            self.assertEqual(len(t.store.items), 5)
            self.assertIsNotNone(t.store.get(told["id"]))           # what the user told moves last
            arch = (Path(tmp) / "memory" / "archive.jsonl").read_text(encoding="utf-8").splitlines()
            self.assertEqual([json.loads(x)["text"] for x in arch],
                             ["Learned fact 1 about topic1", "Learned fact 2 about topic2"])
            self.assertTrue(all(json.loads(x)["moved"] for x in arch))
            # undoing the add brings the archived item back
            t.undo_last()
            self.assertIn("Learned fact 2 about topic2", [m["text"] for m in t.store.items])


class RecallTests(unittest.TestCase):
    def test_recall_only_when_relevant_and_before_message(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = make(tmp)
            t.store.add("Sister Mariam studies medicine in Cairo", source="told", now=1000)
            t.store.add("Prefers the Toyota service centre in Seeb", source="learned", now=2000)
            t.store.add("Export Figma frames with the REST API", source="agent", now=3000)
            self.assertIsNone(t.recall_block("hello there"))
            block = t.recall_block("When does Mariam finish medicine?")
            self.assertTrue(block.startswith(R.OPEN))
            self.assertIn("Mariam studies medicine", block)
            self.assertNotIn("Toyota", block)
            self.assertNotIn("Figma", t.recall_block("open figma please now") or "")   # agent notes need 2 words
            self.assertIn("Figma", t.recall_block("export figma frames"))
            self.assertEqual(R.with_recall(block, "Q"), block + "\n\nQ")

    def test_recall_ranks_by_overlap_then_recency(self):
        items = [{"id": "m1", "text": "Car is a white Toyota", "created": 1},
                 {"id": "m2", "text": "Toyota service due in May", "created": 5},
                 {"id": "m3", "text": "Toyota service centre in Seeb is preferred", "created": 2}]
        got = R.recall_items(items, "book the toyota service")
        self.assertEqual([m["id"] for m in got], ["m2", "m3", "m1"])

    def test_redaction_and_statements(self):
        txt, n = R.redact_secrets("token: abcdefghijkl and ghp_" + "a" * 30)
        self.assertEqual(n, 2)
        self.assertNotIn("abcdefghijkl", txt)
        self.assertEqual(R.statements("From now on answer in English. What time is it?"), ["answer in English"])


class LearnerWithTiers(unittest.TestCase):
    def test_profile_comes_from_tiers_and_context_skips_it(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = make(tmp)

            class App:
                cfg = {"memory": {}}
                provider = None
                history = []
            lr = Learner(App(), t.store, data_dir=None, threaded=False, tiers=t)
            t.store.add("Goes by Ana", category="identity")
            self.assertEqual(lr.profile_text(), "")         # nothing silently promoted
            lr.set_profile_field("place", "Lisbon")
            self.assertEqual(lr.profile_text(), "Place: Lisbon")
            self.assertEqual(t.history.records()[0]["by"], "user")
            self.assertIsNone(lr.context("Goes by what name?"))   # the log is recalled separately
            lr.forget_all()
            self.assertEqual(t.profile.text(), "")
            self.assertEqual(t.store.items, [])


if __name__ == "__main__":
    unittest.main()
