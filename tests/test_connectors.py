"""connectors plugin: find (local search) -> add (local stdio only) -> saved as a job connection. No network."""
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from merope import connectors as C  # noqa: E402

RESULTS = {"query": "notion", "ms": 3.1, "results": [
    {"kind": "mcp", "name": "com.foreverworks/notion", "group_label": "🏠 local free MCP server",
     "id": "registry:com.foreverworks/notion", "repo_url": "https://github.com/foreverworks/mcps",
     "launch": "npx -y @foreverworks/mcp-notion@0.1.3", "description": "Notion pages and databases"},
    {"kind": "mcp", "name": "suekou/mcp-notion-server", "group_label": "🏠 local free MCP server",
     "id": "awesome:suekou", "repo_url": "https://github.com/suekou/mcp-notion-server", "launch": "",
     "description": "Notion API"},
    {"kind": "mcp", "name": "notion-cloud", "group_label": "☁️ remote MCP server", "id": "r:x",
     "launch": "npx -y x", "description": "hosted"},
    {"kind": "api", "name": "Notion API", "auth": "OAuth", "url": "https://developers.notion.com",
     "description": "official", "id": "api:notion"},
]}


class FakeTools:
    def __init__(self):
        self.tools = {}

    def register(self, t):
        self.tools[t.name] = t


class FakeApp:
    def __init__(self):
        self.cfg = {}
        self.saved = 0
        self.tools = FakeTools()
        self.prompts = []

    def save_config(self):
        self.saved += 1

    def add_prompt_extra(self, fn, dynamic=False):
        self.prompts.append(fn())


class ConnectorTests(unittest.TestCase):
    def setUp(self):
        self.app = FakeApp()
        self.out = C.find_connector({"query": "notion"}, {}, app=self.app, search=lambda q, limit: RESULTS)

    def test_find_lists_status(self):
        self.assertIn("ready to add", self.out)
        self.assertIn("repo only", self.out)
        self.assertIn("[API · OAuth] Notion API", self.out)

    def test_add_local_saves_connection(self):
        with mock.patch.object(C.shutil, "which", return_value="npx"):
            msg = C.add_connector({"number": 1}, {}, app=self.app)
        self.assertTrue(msg.startswith("OK"), msg)
        conn = self.app.cfg["jobs"]["connections"][0]
        self.assertEqual(conn["name"], "notion")
        self.assertTrue(conn["enabled"])
        if sys.platform == "win32":
            self.assertEqual(conn["command"], "cmd")
            self.assertEqual(conn["args"][:3], ["/c", "npx", "-y"])
        self.assertEqual(self.app.saved, 1)
        again = C.find_connector({"query": "notion"}, {}, app=self.app, search=lambda q, limit: RESULTS)
        self.assertIn("· added]", again)
        self.assertIn("already added", C.add_connector({"number": 1}, {}, app=self.app))

    def test_same_repo_name_from_two_owners(self):
        rows = {"query": "telegram", "ms": 1, "results": [
            {"kind": "mcp", "name": "chaindead/telegram-mcp", "group_label": "🏠 local", "id": "a",
             "launch": "npx -y @chaindead/telegram-mcp"},
            {"kind": "mcp", "name": "chigwell/telegram-mcp", "group_label": "🏠 local", "id": "b",
             "launch": "uvx telegram-mcp"}]}
        C.find_connector({"query": "telegram"}, {}, app=self.app, search=lambda q, limit: rows)
        with mock.patch.object(C.shutil, "which", return_value="x"):
            self.assertTrue(C.add_connector({"number": 1}, {}, app=self.app).startswith("OK"))
            self.assertTrue(C.add_connector({"number": 2}, {}, app=self.app).startswith("OK"))
        names = [c["name"] for c in self.app.cfg["jobs"]["connections"]]
        self.assertEqual(names, ["telegram-mcp", "chigwell-telegram-mcp"])

    def test_refuses_remote_unknown_and_api(self):
        self.assertIn("no install command", C.add_connector({"number": 2}, {}, app=self.app))
        self.assertIn("hosted", C.add_connector({"number": 3}, {}, app=self.app))
        self.assertIn("web API", C.add_connector({"number": 4}, {}, app=self.app))
        self.assertEqual(self.app.cfg.get("jobs", {}).get("connections", []), [])

    def test_missing_launcher(self):
        with mock.patch.object(C.shutil, "which", return_value=None):
            self.assertIn("not installed", C.add_connector({"number": 1}, {}, app=self.app))

    def test_jobs_get_the_connection(self):
        from merope import jobs_core
        with mock.patch.object(C.shutil, "which", return_value="npx"):
            C.add_connector({"number": "notion"}, {}, app=self.app)
        servers, _env, skipped = jobs_core.mcp_servers(self.app.cfg["jobs"]["connections"])
        self.assertIn("notion", servers.get("mcpServers", servers))
        self.assertEqual(skipped, [])

    def test_setup_registers_tools_prompt_and_refresh(self):
        app = FakeApp()
        with mock.patch.object(C.threading, "Thread") as T:
            C.setup(app)
        self.assertEqual(set(app.tools.tools), {"find_connector", "add_connector"})
        self.assertEqual(app.tools.tools["add_connector"].risk, "ask")
        self.assertIn("find_connector", app.prompts[0])
        T.assert_called_once()

    def test_refresh_caps_registry_pages(self):
        seen = {}
        C.refresh_once(sync_all=lambda **kw: seen.update(kw) or {})
        self.assertEqual(seen["options"]["registry"]["max_pages"], C.REGISTRY_PAGES_PER_RUN)


if __name__ == "__main__":
    unittest.main()
