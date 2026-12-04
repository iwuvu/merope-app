"""Official MCP Registry sync (merope/discovery/registry_sync.py): page parsing, latest-version wins, deleted entries,
incremental updated_since, /v0 fallback. No network (fixture JSON). One live page only with MEROPE_LIVE_TESTS=1.

    PYTHONIOENCODING=utf-8 .venv/Scripts/python.exe -m unittest tests.test_discovery_registry
"""
import json
import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from merope.discovery import _http  # noqa: E402
from merope.discovery import registry_sync as R  # noqa: E402
from merope.discovery.index import McpIndex  # noqa: E402

PAGE = json.loads((Path(__file__).parent / "fixtures" / "discovery_registry_page.json").read_text(encoding="utf-8"))


class Parse(unittest.TestCase):
    def test_parse_page(self):
        entries, cursor = R.parse_page(PAGE)
        self.assertEqual(cursor, "io.github.old/gone:0.1.0")
        notes = entries[0]
        self.assertEqual(notes["id"], "registry:io.github.acme/notes")
        self.assertEqual(notes["install"]["kind"], "npm")           # npm preferred over pypi
        self.assertEqual(notes["install"]["args"], ["serve"])
        self.assertEqual((notes["status"], notes["is_latest"]), ("active", True))
        self.assertEqual(notes["updated_at"], "2026-11-20T00:00:00Z")
        self.assertEqual(notes["repo_url"], "https://github.com/acme/notes-mcp")
        hosted = entries[2]
        self.assertIsNone(hosted["install"])
        self.assertEqual((hosted["remote_url"], hosted["remote_type"]), ("https://example.com/mcp", "streamable-http"))
        self.assertEqual(hosted["remote_headers"], ["Authorization"])
        self.assertEqual(entries[3]["status"], "deleted")


class Sync(unittest.TestCase):
    def test_sync_latest_deleted_incremental(self):
        idx = McpIndex()
        idx.upsert({"id": "registry:io.github.old/gone", "name": "io.github.old/gone", "source": "registry",
                    "description": "Removed server", "is_latest": True})
        calls = []

        def fetch(url, headers=None, timeout=30):
            calls.append(url)
            if "cursor=" in url:
                return _http.Resp(200, json.dumps({"servers": [], "metadata": {}}).encode())
            return _http.Resp(200, json.dumps(PAGE).encode())

        rep = R.sync_registry(idx, base="https://reg.test", fetch=fetch, now=lambda: 1_764_000_000.0)
        self.assertEqual(rep["status"], "ok")
        self.assertEqual((rep["pages"], rep["deleted"]), (2, 1))
        self.assertIn("/v0.1/servers?limit=100", calls[0])
        self.assertEqual(idx.get("registry:io.github.acme/notes")["version"], "1.2.0")   # old version didn't win
        self.assertTrue(idx.get("registry:io.github.old/gone")["deleted"])
        self.assertEqual(idx.search("removed"), [])
        self.assertEqual(idx.get_meta(R.META_LAST), "2025-11-24T16:00:00Z")
        calls.clear()
        R.sync_registry(idx, base="https://reg.test", fetch=fetch)
        self.assertIn("updated_since=2025-11-24T16%3A00%3A00Z", calls[0])

    def test_resume_after_page_cap(self):
        idx = McpIndex()
        pages = {None: ("c1", "a"), "c1": ("c2", "b"), "c2": (None, "c")}
        seen = []

        def fetch(url, headers=None, timeout=30):
            from urllib.parse import parse_qs, urlsplit
            cur = (parse_qs(urlsplit(url).query).get("cursor") or [None])[0]
            seen.append(cur)
            nxt, name = pages[cur]
            doc = {"servers": [{"server": {"name": f"x/{name}"}, "_meta": {}}], "metadata": {"nextCursor": nxt}}
            return _http.Resp(200, json.dumps(doc).encode())

        rep = R.sync_registry(idx, base="https://reg.test", fetch=fetch, max_pages=2, now=lambda: 1000.0)
        self.assertEqual((rep["status"], rep["pages"]), ("partial", 2))
        self.assertIsNone(idx.get_meta(R.META_LAST))
        rep = R.sync_registry(idx, base="https://reg.test", fetch=fetch, now=lambda: 5000.0)
        self.assertTrue(rep["resumed"])
        self.assertEqual(seen, [None, "c1", "c2"])                     # picked up at the next page
        self.assertEqual(rep["status"], "ok")
        self.assertEqual(idx.get_meta(R.META_LAST), "1970-01-01T00:16:40Z")   # the first pass's start time
        self.assertIsNone(idx.get_meta(R.META_RESUME))
        self.assertEqual(idx.count("registry"), 3)

    def test_v0_fallback_and_errors(self):
        idx = McpIndex()
        seen = []

        def fetch(url, headers=None, timeout=30):
            seen.append(url)
            if "/v0.1/" in url:
                return _http.Resp(404, b"", {}, "HTTP 404")
            return _http.Resp(200, json.dumps({"servers": PAGE["servers"][:1], "metadata": {}}).encode())

        rep = R.sync_registry(idx, base="https://reg.test", fetch=fetch)
        self.assertEqual((rep["status"], rep["api"]), ("ok", "v0"))
        self.assertIn("/v0/servers", seen[1])
        rep = R.sync_registry(McpIndex(), base="https://reg.test",
                              fetch=lambda u, h=None, t=30: _http.Resp(500, error="HTTP 500"))
        self.assertEqual(rep["status"], "error")


@unittest.skipUnless(os.environ.get("MEROPE_LIVE_TESTS") == "1", "live network test (MEROPE_LIVE_TESTS=1)")
class Live(unittest.TestCase):
    def test_one_live_page(self):
        idx = McpIndex()
        rep = R.sync_registry(idx, max_pages=1, limit=20)
        self.assertIn(rep["status"], ("ok", "partial"))
        self.assertGreater(idx.count("registry"), 0)


if __name__ == "__main__":
    unittest.main()
