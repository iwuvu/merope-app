"""AutoLoader (merope/discovery/autoload.py): launch specs, approval and zero-cost rules, persistence, and one real
stdio MCP server (tests/fixtures/echo_mcp_server.py, official SDK) started, called and stopped through the
background event-loop thread.

    PYTHONIOENCODING=utf-8 .venv/Scripts/python.exe -m unittest tests.test_discovery_autoload
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from merope.discovery.autoload import AutoLoader, AutoloadError, launch_spec  # noqa: E402
from merope.synth import apianything  # noqa: E402

ECHO = Path(__file__).parent / "fixtures" / "echo_mcp_server.py"


def entry(kind=None, pkg=None, ver=None, **kw):
    inst = {"kind": kind, "package": pkg, "version": ver, "transport": kw.pop("transport", "stdio"),
            "args": kw.pop("args", []), "env": kw.pop("env", [])} if kind else kw.pop("install", None)
    return {"id": kw.pop("id", "registry:io.github.acme/tool"), "name": kw.pop("name", "io.github.acme/tool"),
            "install": inst, "license": kw.pop("license", "MIT"), "source": "registry", **kw}


class Specs(unittest.TestCase):
    def test_package_kinds(self):
        self.assertEqual(launch_spec(entry("npm", "@acme/tool", "1.2.3", args=["serve"])),
                         {"name": "tool", "command": "npx", "args": ["-y", "@acme/tool@1.2.3", "serve"], "env": {},
                          "transport": "stdio"})
        self.assertEqual(launch_spec(entry("pypi", "acme-tool", "0.4"))["args"], ["acme-tool==0.4"])
        self.assertEqual(launch_spec(entry("pypi", "acme-tool", "latest"))["args"], ["acme-tool"])
        s = launch_spec(entry("oci", "ghcr.io/acme/tool", "2.0", env=[{"name": "TOKEN", "secret": True}]))
        self.assertEqual(s["args"], ["run", "-i", "--rm", "-e", "TOKEN", "ghcr.io/acme/tool:2.0"])
        self.assertEqual(s["env"], {"TOKEN": ""})
        self.assertEqual(launch_spec(entry("oci", "ghcr.io/acme/tool:9", "2.0"))["args"][-1], "ghcr.io/acme/tool:9")

    def test_readme_command_and_remote(self):
        e = entry(install={"kind": "pypi", "package": "telegram-mcp", "command": "uvx",
                           "args": ["telegram-mcp", "--session-dir", "x"], "transport": "stdio"})
        self.assertEqual(launch_spec(e)["args"], ["telegram-mcp", "--session-dir", "x"])
        r = launch_spec(entry(remote_url="https://x.test/mcp", remote_type="streamable-http",
                              remote_headers=["Authorization"]))
        self.assertEqual((r["transport"], r["url"], r["headers"]), ("streamable-http", "https://x.test/mcp",
                                                                    {"Authorization": ""}))
        with self.assertRaises(AutoloadError):
            launch_spec(entry(remote_url="https://x.test/sse", remote_type="sse"))
        with self.assertRaises(AutoloadError):
            launch_spec(entry(install=None))

    def test_api_anything_spec(self):
        s = apianything.launch_spec()
        self.assertEqual(s["args"], ["-y", "api-anything@0.6.0", "mcp"])
        self.assertEqual(s["env"], {"API_ANYTHING_LOCAL_ONLY": "1"})          # shared catalog off
        self.assertNotIn("--local-only", s["args"])                            # `mcp` rejects that flag
        self.assertIn("--allow-writes", apianything.launch_spec(allow_writes=True)["args"])


class Persistence(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.al = AutoLoader(self.tmp.name)

    def tearDown(self):
        self.al.stop_all()
        self.tmp.cleanup()

    def test_approval_required_and_recorded(self):
        e = entry("npm", "@acme/tool", "1.0.0", license="Apache-2.0", repo_url="https://github.com/acme/tool")
        with self.assertRaises(PermissionError):
            self.al.enable(e)
        with self.assertRaises(PermissionError):
            self.al.enable(e, approved="yes")       # only the literal True counts
        rec = self.al.enable(e, approved=True)
        self.assertEqual((rec["license"], rec["version"]), ("Apache-2.0", "1.0.0"))
        self.assertTrue(self.al.has("tool"))
        data = json.loads((Path(self.tmp.name) / "mcp_autoload.json").read_text(encoding="utf-8"))
        self.assertEqual(data["tool"]["spec"]["command"], "npx")
        self.assertTrue(self.al.disable("tool"))
        self.assertFalse(self.al.has("tool"))

    def test_remote_needs_its_own_approval(self):
        e = entry(remote_url="https://paid.example/mcp", remote_type="streamable-http")
        with self.assertRaises(PermissionError):
            self.al.enable(e, approved=True)
        self.assertEqual(self.al.enable(e, approved=True, allow_remote=True)["spec"]["transport"], "streamable-http")

    def test_not_enabled(self):
        self.assertFalse(self.al.call_tool("nope", "x", {})["ok"])


class LiveStdio(unittest.TestCase):
    def test_start_call_stop(self):
        with tempfile.TemporaryDirectory() as d:
            al = AutoLoader(d)
            spec = {"name": "echo", "command": sys.executable, "args": [str(ECHO)], "env": {}, "transport": "stdio"}
            al.enable({"id": "test:echo", "name": "echo", "license": "MIT"}, approved=True, spec=spec)
            try:
                tools = {t["name"] for t in al.list_tools("echo")}
                self.assertEqual(tools, {"echo", "add"})
                res = al.call_tool("echo", "echo", {"text": "hi"})
                self.assertTrue(res["ok"], res)
                self.assertEqual(res["text"], "echo: hi")
                self.assertTrue(al.health("echo"))
                bad = al.call_tool("echo", "add", {"a": "x", "b": 1})
                self.assertFalse(bad["ok"])
                self.assertEqual([s["running"] for s in al.servers()], [True])
            finally:
                al.stop_all()
            self.assertEqual([s["running"] for s in al.servers()], [False])


if __name__ == "__main__":
    unittest.main()
