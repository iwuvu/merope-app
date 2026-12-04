"""Authenticated flows (merope/synth/auth_flows.py) with a fake CDP browser: reuse of a signed-in profile, waiting
for the human to sign in, cookie export to the jar, timeout; and MCP tool specs from operations.

    PYTHONIOENCODING=utf-8 .venv/Scripts/python.exe -m unittest tests.test_synth_auth
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from merope.synth import cookies as jars  # noqa: E402
from merope.synth.auth_flows import AuthFlow, compile_flow_to_tools, ensure_session, playwright_mcp_spec  # noqa: E402
from merope.synth.operation import Operation  # noqa: E402


class FakeBrowser:
    def __init__(self, signed_in_after: int):
        self.n, self.after, self.opened = 0, signed_in_after, []

    def connect(self):
        pass

    def open(self, url, new=False):
        self.opened.append(url)
        return "tab1"

    def call(self, method, params=None, tab=None, timeout=15):
        if method == "Network.getCookies":
            self.n += 1
            return {"cookies": [{"name": "sid", "value": "V"}] if self.n > self.after else []}
        return {"result": {"value": "https://app.test/home"}}


class Auth(unittest.TestCase):
    def setUp(self):
        jars.set_store(jars.MemoryStore())

    def tearDown(self):
        jars.set_store(None)

    def flow(self, **kw):
        return AuthFlow(site="app.test", login_url="https://app.test/login", success={"cookie_name": "sid"}, **kw)

    def test_already_signed_in(self):
        res = ensure_session(self.flow(), browser=FakeBrowser(0), sleep=lambda s: None)
        self.assertEqual((res["ok"], res["already"], res["cookies"]), (True, True, 1))
        self.assertEqual(jars.load_jar("synth:app.test"), {"sid": "V"})

    def test_waits_for_human(self):
        told = []
        res = ensure_session(self.flow(), browser=FakeBrowser(3), notify=told.append, sleep=lambda s: None)
        self.assertTrue(res["ok"] and not res["already"])
        self.assertIn("sign in to app.test", told[0])

    def test_timeout(self):
        clock = [0.0]

        def sleep(s):
            clock[0] += s

        res = ensure_session(self.flow(timeout=10), browser=FakeBrowser(10**6), sleep=sleep, now=lambda: clock[0])
        self.assertFalse(res["ok"])
        self.assertIn("not finished", res["error"])
        self.assertEqual(jars.load_jar("synth:app.test"), {})

    def test_specs(self):
        with self.assertRaises(ValueError):
            AuthFlow(site="x", login_url="https://x/login")
        self.assertIn("--user-data-dir", playwright_mcp_spec(self.flow(profile_dir="p"))["args"])
        ops = [Operation(id="get", site="app.test", method="GET", url_template="https://app.test/a",
                         params={"q": {"type": "string"}}),
               Operation(id="send", site="app.test", method="POST", url_template="https://app.test/b", write=True)]
        t = compile_flow_to_tools(ops)
        self.assertEqual(t[0]["inputSchema"]["required"], ["q"])
        self.assertTrue(t[0]["annotations"]["readOnlyHint"])
        self.assertIn("confirmed", t[1]["inputSchema"]["properties"])
        self.assertTrue(t[1]["annotations"]["destructiveHint"])


if __name__ == "__main__":
    unittest.main()
