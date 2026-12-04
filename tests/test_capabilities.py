"""capabilities plugin: index (cached), match(), the per-turn prompt line, use_api + consent, timeouts. No network."""
import json
import os
import shutil
import sys
import tempfile
import textwrap
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from merope import capabilities as C  # noqa: E402
from merope import effects as _effects  # noqa: E402
from merope.guard import Guard  # noqa: E402
from merope.tools import ToolRegistry  # noqa: E402

_LEDGER = tempfile.TemporaryDirectory()


def setUpModule():          # use_api sends write the voice-turn effects ledger: keep it out of data/
    _effects._voice_dir = _LEDGER.name


def tearDownModule():
    _effects._voice_dir = None


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

GMAIL_TOOLS = [
    {"name": "send", "description": "Send an email now", "annotations": {"readOnlyHint": False}},
    {"name": "search", "description": "Search the mailbox for emails"},
    {"name": "read", "description": "Read one email by id"},
]
CAL_TOOLS = [{"name": "list_events", "description": "Upcoming calendar events"},
             {"name": "create_event", "description": "Add an event to the calendar"}]


class FakeSession:
    def __init__(self, server, log, tools, behaviour=None):
        self.server, self.log, self.tools, self.behaviour = server, log, tools, behaviour or {}
        self.used = time.time()
        self.closed = False

    def alive(self):
        return not self.closed

    def list_tools(self, timeout=0):
        return self.tools

    def call_tool(self, tool, args, timeout=0):
        self.log.append((self.server, tool, args))
        b = self.behaviour.get(tool)
        if b == "timeout":
            raise TimeoutError("no answer")
        if b == "fail":
            return {"content": [{"type": "text", "text": "mailbox locked"}], "isError": True}
        return {"content": [{"type": "text", "text": f"{tool} ok {json.dumps(args)}"}]}

    def close(self):
        self.closed = True


class FakeApp:
    def __init__(self, conns):
        self.cfg = {"jobs": {"connections": conns}, "permissions": {"mode": "auto"}}
        self.cards = []
        self.answer = "allow"
        self.prompts, self.dynamic, self.context = [], [], []
        self.tools = ToolRegistry(self)

    def save_config(self):
        pass

    def consent(self, title, body, can_always=True):
        self.cards.append((title, body, can_always))
        return self.answer

    def add_prompt_extra(self, fn, dynamic=False):
        (self.dynamic if dynamic else self.prompts).append(fn)

    def add_context(self, fn, label=None):
        self.context.append(fn)


def conns():
    return [{"name": "gmail", "enabled": True, "type": "stdio", "command": "npx", "args": ["-y", "gmail-mcp"]},
            {"name": "calendar", "enabled": True, "type": "stdio", "command": "uvx", "args": ["cal-mcp"]},
            {"name": "off", "enabled": False, "type": "stdio", "command": "npx", "args": ["x"]}]


class CapabilityTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.log, self.opened, self.behaviour = [], [], {}
        self.app = FakeApp(conns())
        self.app.tools.guard = Guard(self.app, data_dir=self.tmp)
        catalog = [{"app": "WhatsApp", "platforms": ["windows", "macos"],
                    "os_native": [{"kind": "url_scheme", "example": "whatsapp://send?phone=1&text=hi"},
                                  {"kind": "applescript", "example": "tell application \"WhatsApp\" to activate"},
                                  {"kind": "com", "example": "WhatsApp.Application"}]}]
        self.caps = C.Capabilities(self.app, self.tmp, get_token=lambda n: "", has_exe=lambda e: True,
                                   catalog=catalog, synth_dir=os.path.join(self.tmp, "synth_ops"),
                                   open_stdio=self._open)
        self.app.capabilities = self.caps

    def _open(self, argv, env, cwd=None):
        self.opened.append(argv)
        server = "gmail" if "gmail-mcp" in argv else "calendar"
        return FakeSession(server, self.log, GMAIL_TOOLS if server == "gmail" else CAL_TOOLS, self.behaviour)

    def _register(self):
        app = self.app
        caps = self.caps
        app.tools.register(C.Tool("use_api", C.USE_API_DESC, "", "ask", lambda a, c: caps.use(a, c),
                                  caps.describe, guard=caps.guard))

    # ---- index
    def test_index_built_and_cached(self):
        self.caps.refresh()
        self.assertEqual(set(self.caps.servers), {"gmail", "calendar"})
        self.assertEqual(len(self.opened), 2)
        with open(os.path.join(self.tmp, C.INDEX_FILE), encoding="utf-8") as f:
            data = json.load(f)
        names = {t["name"] for t in data["servers"]["gmail"]["tools"]}
        self.assertEqual(names, {"send", "search", "read"})
        ro = {t["name"]: t["read_only"] for t in data["servers"]["gmail"]["tools"]}
        self.assertEqual(ro, {"send": False, "search": True, "read": True})
        # a second refresh lists nothing again (same connections, fresh cache); a new instance loads the file
        self.caps.refresh()
        self.assertEqual(len(self.opened), 2)
        again = C.Capabilities(self.app, self.tmp, get_token=lambda n: "", has_exe=lambda e: True, catalog=[],
                               open_stdio=self._open)
        again.load()
        self.assertIn("gmail", again.servers)

    def test_changed_connection_is_listed_again(self):
        self.caps.refresh()
        self.app.cfg["jobs"]["connections"][1]["args"] = ["cal-mcp==2"]
        self.caps.refresh()
        self.assertEqual(len(self.opened), 3)

    def test_listing_failure_is_kept_with_error(self):
        def boom(argv, env, cwd=None):
            raise OSError("npx not found")
        self.caps.open_stdio = boom
        self.caps.refresh()
        self.assertIn("npx not found", self.caps.servers["gmail"]["error"])

    # ---- matching
    def test_match_ranks_send_email_first(self):
        self.caps.refresh()
        hits = self.caps.match("send email to x")
        self.assertEqual((hits[0]["server"], hits[0]["tool"]), ("gmail", "send"))
        self.assertEqual(self.caps.match("what's on my calendar")[0]["tool"], "list_events")
        self.assertEqual(self.caps.match("tell me a joke"), [])

    def test_catalog_entries_follow_this_os(self):
        self.caps.refresh()
        kinds = {e["route"] for e in self.caps.catalog}
        self.assertIn("url_scheme", kinds)
        self.assertEqual("applescript" in kinds, sys.platform == "darwin")
        self.assertEqual("com" in kinds, sys.platform == "win32")
        hit = self.caps.match("message mum on whatsapp")
        self.assertTrue(any(e["kind"] == "catalog" for e in hit))

    def test_prompt_line_lists_matches(self):
        self.caps.refresh()
        self.caps.note_text("send an email to Sara about lunch")
        line = self.caps.prompt_now()
        self.assertIn("Tools you can call directly", line)
        self.assertIn("gmail.send", line)
        self.assertLessEqual(len(line), C.PROMPT_MAX)
        self.caps.note_text("tell me a joke")
        self.assertLess(len(self.caps.prompt_now()), 120)

    # ---- calling
    def test_use_api_calls_right_server_and_tool(self):
        self.caps.refresh()
        self._register()
        out = self.app.tools.run({"name": "use_api", "args": {"server": "calendar", "tool": "list_events",
                                                              "args": {"days": 2}}}, {"text": "my week"})
        self.assertTrue(out.startswith("OK calendar.list_events"), out)
        self.assertEqual(self.log, [("calendar", "list_events", {"days": 2})])
        self.assertEqual(self.app.cards, [])          # a read runs at once
        self.app.tools.run({"name": "use_api", "args": {"tool": "calendar.list_events"}}, {})
        self.assertEqual(sum(1 for a in self.opened if "cal-mcp" in a), 2)  # listed once, then one warm session

    def test_write_tool_needs_consent(self):
        self.caps.refresh()
        self._register()
        self.app.answer = "deny"
        out = self.app.tools.run({"name": "use_api", "args": {"server": "gmail", "tool": "send",
                                                              "args": {"to": "x@y.z"}}}, {"text": "send email to x"})
        self.assertEqual(len(self.app.cards), 1)
        self.assertFalse(self.app.cards[0][2])        # never "Always allow"
        self.assertIn("did not allow", out)
        self.assertEqual(self.log, [])
        self.app.answer = "allow"
        out = self.app.tools.run({"name": "use_api", "args": {"server": "gmail", "tool": "send",
                                                              "args": {"to": "x@y.z"}}}, {"text": "send email"})
        self.assertTrue(out.startswith("OK gmail.send"), out)

    def test_timeout_and_failure_messages(self):
        self.caps.refresh()
        self.behaviour.update({"search": "timeout", "read": "fail"})
        out = self.caps.use({"server": "gmail", "tool": "search", "args": {}})
        self.assertIn("timed out", out)
        self.assertTrue(out.startswith("error"))
        out = self.caps.use({"server": "gmail", "tool": "read", "args": {}})
        self.assertIn("mailbox locked", out)
        self.assertIn("no connected server named 'nope'", self.caps.use({"server": "nope", "tool": "x"}))
        self.assertIn("has no tool 'zap'", self.caps.use({"server": "gmail", "tool": "zap"}))

    def test_setup_registers_tool_and_dynamic_prompt(self):
        app = FakeApp([])
        started = []
        orig = C.Capabilities.start
        C.Capabilities.start = lambda self: started.append(1)
        try:
            C.setup(app)
        finally:
            C.Capabilities.start = orig
        self.assertIn("use_api", app.tools.tools)
        self.assertEqual(len(app.dynamic), 1)
        self.assertEqual(started, [1])


class LaunchTests(unittest.TestCase):
    def test_windows_wrapper_dropped_off_windows(self):
        argv = C.launch_argv("cmd", ["/c", "npx", "-y", "pkg"])
        if sys.platform == "win32":
            self.assertEqual(argv, ["cmd", "/c", "npx", "-y", "pkg"])
        else:
            self.assertTrue(argv[0].endswith("npx"))
            self.assertEqual(argv[1:], ["-y", "pkg"])

    def test_read_only_classifier(self):
        self.assertTrue(C.is_read_only({"name": "gmail_search"}))
        self.assertFalse(C.is_read_only({"name": "gmail_mark_read", "annotations": {"readOnlyHint": False}}))
        self.assertFalse(C.is_read_only({"name": "delete_file"}))
        self.assertTrue(C.is_read_only({"name": "weather", "description": "Get the forecast"}))
        self.assertFalse(C.is_read_only({"name": "thing", "description": "Does stuff"}))


SERVER = textwrap.dedent("""
    import time
    from merope.mcp_stdio import Server
    s = Server("t")
    @s.tool("echo", "Echo text back", {"text": {"type": "string"}})
    def echo(text):
        return "echo:" + text
    @s.tool("slow", "Sleep", {})
    def slow():
        time.sleep(30)
        return "late"
    s.run()
""")


class RealStdioTests(unittest.TestCase):
    """The real StdioSession against a tiny mcp_stdio server (Windows and POSIX)."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.script = os.path.join(self.tmp, "srv.py")
        with open(self.script, "w", encoding="utf-8") as f:
            f.write(SERVER)

    def test_list_call_timeout(self):
        s = C.StdioSession([sys.executable, self.script], {"PYTHONPATH": ROOT, "PYTHONIOENCODING": "utf-8"}).start(30)
        try:
            self.assertEqual({t["name"] for t in s.list_tools(30)}, {"echo", "slow"})
            res = s.call_tool("echo", {"text": "hi"}, 30)
            self.assertEqual(C.result_text(res), (False, "echo:hi"))
            with self.assertRaises(TimeoutError):
                s.call_tool("slow", {}, 1)
        finally:
            s.close()
        self.assertFalse(s.alive())


if __name__ == "__main__":
    unittest.main()
