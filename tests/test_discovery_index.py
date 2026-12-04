"""MCP index ranking (merope/discovery/index.py): bm25 + boosts, 🏠 local first, repo merge, deleted rows hidden.

    PYTHONIOENCODING=utf-8 .venv/Scripts/python.exe -m unittest tests.test_discovery_index
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from merope.discovery.index import McpIndex, fts_query, repo_key  # noqa: E402

NOW = 1_764_000_000.0      # 2025-11-24


def e(id_, name, desc, **kw):
    return {"id": id_, "name": name, "title": kw.pop("title", ""), "description": desc,
            "source": kw.pop("source", "awesome"), **kw}


class Ranking(unittest.TestCase):
    def setUp(self):
        self.idx = McpIndex(now=lambda: NOW)
        self.idx.upsert_many([
            e("registry:io.github.x/slack", "io.github.x/slack", "Slack messaging server", source="registry",
              status="active", is_latest=True, updated_at="2025-11-01T00:00:00Z", license="MIT",
              install={"kind": "npm", "package": "@x/slack", "version": "1.0.0", "transport": "stdio"},
              repo_url="https://github.com/x/slack-mcp"),
            e("awesome:x/slack-mcp", "x/slack-mcp", "Slack messaging server", tags=["local", "typescript"],
              repo_url="https://github.com/X/slack-mcp.git"),
            e("awesome:old/slack-cloud", "old/slack-cloud", "Slack messaging gateway", tags=["cloud"],
              updated_at="2019-01-01T00:00:00Z"),
            e("registry:io.github.y/slackish", "io.github.y/slackish", "Messaging for Slack teams",
              source="registry", status="active", is_latest=False),
            e("awesome:z/unrelated", "z/unrelated", "Weather forecasts"),
        ])

    def test_ranked_and_merged(self):
        hits = self.idx.search("slack")
        ids = [h["id"] for h in hits]
        self.assertEqual(ids[0], "registry:io.github.x/slack")              # active+latest, recent, stdio, MIT
        self.assertEqual(hits[0]["sources"], ["registry", "awesome"])        # same repo merged
        self.assertNotIn("awesome:x/slack-mcp", ids)
        self.assertLess(ids.index("registry:io.github.y/slackish"), ids.index("awesome:old/slack-cloud"))
        self.assertEqual(ids[-1], "awesome:old/slack-cloud")                 # ☁️ only, stale: last
        self.assertNotIn("awesome:z/unrelated", ids)

    def test_local_beats_cloud_and_or_fallback(self):
        self.idx.upsert(e("awesome:a/notes-cloud", "a/notes-cloud", "Notes sync", tags=["cloud"]))
        self.idx.upsert(e("awesome:b/notes-local", "b/notes-local", "Notes sync", tags=["local"]))
        ids = [h["id"] for h in self.idx.search("notes sync")]
        self.assertLess(ids.index("awesome:b/notes-local"), ids.index("awesome:a/notes-cloud"))
        self.assertTrue(self.idx.search("slack nonexistentword"))            # AND finds nothing -> OR

    def test_deleted_and_latest_rules(self):
        self.assertTrue(self.idx.mark_deleted("awesome:old/slack-cloud"))
        self.assertNotIn("awesome:old/slack-cloud", [h["id"] for h in self.idx.search("slack")])
        stale = e("registry:io.github.x/slack", "io.github.x/slack", "older", source="registry", is_latest=False)
        self.assertFalse(self.idx.upsert(stale))                             # never replaces the latest version
        self.assertEqual(self.idx.get("registry:io.github.x/slack")["description"], "Slack messaging server")

    def test_helpers(self):
        self.assertEqual(repo_key("https://github.com/Foo/Bar.git"), "github.com/foo/bar")
        self.assertEqual(repo_key("https://github.com/foo/bar/tree/main/src/x"), "github.com/foo/bar")
        self.assertEqual(fts_query('a "b" OR c*'), '"a"* AND "b"* AND "or"* AND "c"*')
        self.assertEqual(self.idx.search(""), [])
        self.assertEqual(self.idx.search('"); DROP TABLE entries; --'), [])


if __name__ == "__main__":
    unittest.main()
