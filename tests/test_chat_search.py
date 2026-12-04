"""Chat search: ChatStore.search over saved conversations and the current one (merope/ui/chat.py).

    .venv\\Scripts\\python -m unittest tests.test_chat_search -v
"""
import json
import os
import sys
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from merope.ui.chat import ChatStore, _snippet  # noqa: E402


def save(folder, sid, title, updated, msgs):
    data = {"id": sid, "title": title, "created": updated - 60, "updated": updated,
            "messages": [{"id": f"{sid}-{i}", "role": r, "text": t, "name": n} for i, (r, t, n) in enumerate(msgs)]}
    p = Path(folder) / f"{sid}.json"
    p.write_text(json.dumps(data), encoding="utf-8")
    os.utime(p, (updated, updated))


class ChatSearch(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        now = time.time()
        save(self.tmp.name, "old", "Mac setup", now - 86400 * 3, [
            ("user", "How do I make a GitHub key for updates?", ""),
            ("assistant", "Open Settings, Updates, and paste the key there.", "Merope")])
        save(self.tmp.name, "new", "Groceries", now - 3600, [
            ("user", "Add milk and eggs", ""),
            ("assistant", "Added milk and eggs to your list.", "Taygete"),
            ("tool", "github internal noise", "")])
        self.store = ChatStore(SimpleNamespace(), Path(self.tmp.name))

    def tearDown(self):
        self.tmp.cleanup()

    def test_finds_messages_across_conversations_newest_first(self):
        hits = self.store.search("milk")
        self.assertEqual([(h["sid"], h["role"], h["name"]) for h in hits],
                         [("new", "user", "You"), ("new", "assistant", "Taygete")])
        hits = self.store.search("github")
        self.assertEqual([(h["sid"], h["msgId"]) for h in hits], [("old", "old-0")])   # tool lines are skipped

    def test_word_prefix_every_word_case_insensitive(self):
        self.assertEqual(len(self.store.search("GITH KEY")), 1)
        self.assertEqual(self.store.search("github banana"), [])
        self.assertEqual(self.store.search("ithub"), [])        # prefixes of words, not any substring
        self.assertEqual(self.store.search("  "), [])

    def test_title_match_is_a_result(self):
        hits = self.store.search("groceries")
        self.assertEqual(hits[0]["sid"], "new")
        self.assertEqual(hits[0]["msgId"], "")

    def test_current_conversation_is_searched(self):
        self.store.session["messages"].append({"id": "u9", "role": "user", "text": "remind me about the dentist"})
        hits = self.store.search("dentist")
        self.assertEqual([(h["sid"], h["msgId"]) for h in hits], [(self.store.session["id"], "u9")])

    def test_cache_rereads_a_changed_file(self):
        self.assertEqual(self.store.search("bread"), [])
        save(self.tmp.name, "new", "Groceries", time.time() + 5, [("user", "and bread", "")])
        self.assertEqual(len(self.store.search("bread")), 1)

    def test_snippet(self):
        text = "word " * 40 + "the GitHub key you made " + "tail " * 40
        s = _snippet(text, "github")
        self.assertIn("GitHub key", s)
        self.assertTrue(s.startswith("…") and s.endswith("…"))
        self.assertLessEqual(len(s), 115)


if __name__ == "__main__":
    unittest.main()
