"""Merope's own integrations: Google (the user's own OAuth client), email by app password, local apps, logos,
and the two built-in MCP connectors (mcp_google, mcp_mail) over the tiny stdio server (mcp_stdio)."""
import base64
import io
import json
import sys
import threading
import unittest
import urllib.parse
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from merope import integrations as ig  # noqa: E402
from merope import mcp_google as G  # noqa: E402
from merope import mcp_mail as M  # noqa: E402
from merope.mcp_stdio import Server, list_tools_stdio  # noqa: E402


class StubApp:
    def __init__(self):
        self.cfg = {"jobs": {"connections": []}}

    def save_config(self):
        pass


def manager():
    return ig.IntegrationManager(StubApp(), catalog=ig.load_catalog(None), store=ig.DictSecrets())


class Catalog(unittest.TestCase):
    def test_valid_and_has_logos(self):
        cat = ig.load_catalog(None)
        self.assertEqual([p for e in cat for p in ig.validate_entry(e)], [])
        by = {e["id"]: e for e in cat}
        for iid in ("google", "mail", "files", "obsidian"):
            self.assertIn(iid, by)
        self.assertTrue(by["notion"]["icon"].startswith("file:"))
        self.assertTrue(Path(urllib.request.url2pathname(urllib.parse.urlparse(by["notion"]["icon"]).path)).exists()
                        or by["notion"]["icon"])
        self.assertEqual(by["mail"]["glyph"], "mail")
        # every logo file referenced exists
        for e in cat:
            if e["icon"]:
                p = Path(urllib.parse.unquote(urllib.parse.urlparse(e["icon"]).path).lstrip("/"))
                self.assertTrue(p.exists(), e["id"])


class Setup(unittest.TestCase):
    def test_mail_setup_stores_secret_and_writes_stdio_entry(self):
        m = manager()
        ok, msg = m.connect("mail")
        self.assertEqual(msg, "needs_setup")
        m.test = lambda *a, **k: None
        ok, msg = m.connect_setup("mail", {"email": "a@gmail.com", "password": "abcd efgh"})
        self.assertTrue(ok, msg)
        e = m.entry("mail")
        self.assertEqual(e["type"], "stdio")
        self.assertIn("merope.mcp_mail", e["args"])
        self.assertNotIn("abcd", json.dumps(e))                       # the password never goes in the config
        self.assertEqual(json.loads(m.store.get("setup:mail"))["password"], "abcd efgh")
        self.assertEqual(m.status("mail"), "connected")
        m.disconnect("mail")
        self.assertEqual(m.store.get("setup:mail"), "")

    def test_folder_must_exist(self):
        m = manager()
        ok, msg = m.connect_setup("files", {"folder": "Z:/no/such/folder"})
        self.assertFalse(ok)
        m.test = lambda *a, **k: None
        ok, msg = m.connect_setup("files", {"folder": str(Path(__file__).parent)})
        self.assertTrue(ok, msg)
        self.assertIn(str(Path(__file__).parent), m.entry("files")["args"])

    def test_jobs_see_it(self):
        from merope import jobs_core
        m = manager()
        m.test = lambda *a, **k: None
        m.connect_setup("mail", {"email": "a@icloud.com", "password": "x"})
        conf, env, skipped = jobs_core.mcp_servers(m.conns, has_exe=lambda c: True)
        self.assertEqual(conf["mcpServers"]["mail"]["type"], "stdio")


class GoogleFlow(unittest.TestCase):
    def test_needs_client_then_sign_in(self):
        m = manager()
        self.assertEqual(m.connect("google")[1], "needs_client")
        bad = m.connect_google("google", "nope", "x")
        self.assertFalse(bad[0])

        token_calls = []

        def http(method, url, data=None, headers=None, timeout=0):
            token_calls.append((url, data))
            claims = base64.urlsafe_b64encode(json.dumps({"email": "me@gmail.com"}).encode()).decode().rstrip("=")
            return ig.Response(200, {"Content-Type": "application/json"}, json.dumps(
                {"access_token": "at", "refresh_token": "rt", "expires_in": 3600, "id_token": f"x.{claims}.y"}).encode())

        def browser(url):   # plays Google: redirect straight back with a code
            q = dict(urllib.parse.parse_qsl(urllib.parse.urlparse(url).query))
            self.assertEqual(q["access_type"], "offline")
            self.assertIn("gmail.modify", q["scope"])

            def go():
                cb = q["redirect_uri"] + "?" + urllib.parse.urlencode({"code": "c1", "state": q["state"]})
                try:
                    urllib.request.urlopen(cb, timeout=10).read()
                except Exception:  # noqa: BLE001
                    pass
            threading.Thread(target=go, daemon=True).start()
            return True
        m.http, m.open_url = http, browser
        m.test = lambda *a, **k: None
        done = threading.Event()
        res = {}
        ok, _ = m.connect_google("google", "123-abc.apps.googleusercontent.com", "sec",
                                 on_done=lambda o, msg: (res.update(ok=o, msg=msg), done.set()))
        self.assertTrue(ok)
        self.assertTrue(done.wait(20))
        self.assertTrue(res["ok"], res)
        self.assertIn("me@gmail.com", res["msg"])
        meta = json.loads(m.store.get(ig.meta_key("google")))
        self.assertEqual(meta["refresh_token"], "rt")
        self.assertEqual(m.entry("google")["type"], "stdio")
        self.assertEqual(m.status("google"), "connected")


class FakeStore(dict):
    def get(self, k, d=""):
        return dict.get(self, k, d)

    def set(self, k, v):
        self[k] = v


class GoogleTools(unittest.TestCase):
    def setUp(self):
        self.store = FakeStore()
        self.store.set(ig.meta_key("google"), json.dumps({"refresh_token": "rt", "expires_at": 0, "client_id": "c",
                                                          "client_secret": "s", "token_endpoint": G.TOKEN_URL}))
        self.calls = []
        body = base64.urlsafe_b64encode(b"Hello from Alice").decode().rstrip("=")

        def http(method, url, data=None, headers=None):
            self.calls.append((method, url, data))
            if url.startswith(G.TOKEN_URL):
                return 200, json.dumps({"access_token": "fresh", "expires_in": 3600}).encode()
            if "/messages?" in url:
                return 200, json.dumps({"messages": [{"id": "m1"}]}).encode()
            if "/messages/m1" in url:
                return 200, json.dumps({"id": "m1", "threadId": "t1", "snippet": "Hi", "labelIds": ["UNREAD"],
                                        "payload": {"headers": [{"name": "From", "value": "Alice <a@x.com>"},
                                                                {"name": "Subject", "value": "Lunch"}],
                                                    "mimeType": "text/plain", "body": {"data": body}}}).encode()
            if url.endswith("/drafts"):
                return 200, json.dumps({"id": "d1"}).encode()
            return 404, b"{}"
        g = G.Google(G.Creds(self.store, http), http)
        self.server = G.build(("gmail", "calendar", "drive"), g)

    def call(self, name, **args):
        return self.server.call(name, args)

    def test_search_renews_token_and_reads(self):
        r = self.call("gmail_search", query="is:unread")
        self.assertFalse(r.get("isError"), r)
        self.assertIn("Lunch", r["content"][0]["text"])
        self.assertEqual(self.store.get(ig.token_key("google")), "fresh")
        r = self.call("gmail_read", id="m1")
        self.assertIn("Hello from Alice", r["content"][0]["text"])

    def test_draft_reply_in_thread(self):
        r = self.call("gmail_create_draft", body="Sure!", reply_to="m1")
        self.assertIn("d1", r["content"][0]["text"])
        sent = json.loads([c for c in self.calls if c[1].endswith("/drafts")][0][2])
        self.assertEqual(sent["message"]["threadId"], "t1")

    def test_not_connected(self):
        g = G.Google(G.Creds(FakeStore(), lambda *a: (500, b"")))
        r = G.build(("gmail",), g).call("gmail_search", {"query": ""})
        self.assertTrue(r["isError"])
        self.assertIn("Integrations", r["content"][0]["text"])


class MailTools(unittest.TestCase):
    def test_compose_and_guess(self):
        mail = M.Mail({"email": "me@gmail.com", "password": "x", "imap": "", "smtp": "", "drafts": ""})
        self.assertEqual(M.guess("me@outlook.com")[0], "outlook.office365.com")
        msg = mail.compose("a@b.c", "Hi", "Body", in_reply_to="<x@y>")
        self.assertEqual(msg["In-Reply-To"], "<x@y>")


class Stdio(unittest.TestCase):
    def test_protocol(self):
        s = Server("t")

        @s.tool("echo", "echo", {"x": {"type": "string"}}, required=["x"])
        def echo(x):
            return {"x": x}
        inp = io.StringIO("\n".join(json.dumps(m) for m in [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "echo", "arguments": {"x": "hi"}}}]) + "\n")
        out = io.StringIO()
        s.run(inp, out)
        msgs = [json.loads(line) for line in out.getvalue().splitlines()]
        self.assertEqual([m["id"] for m in msgs], [1, 2, 3])
        self.assertEqual(msgs[1]["result"]["tools"][0]["name"], "echo")
        self.assertIn("hi", msgs[2]["result"]["content"][0]["text"])

    def test_real_process(self):
        e = ig.local_entry({"server": "py:merope.mcp_mail"}, {})
        names = [t["name"] for t in list_tools_stdio(e["command"], e["args"], e["env"], timeout=30)]
        self.assertIn("mail_search", names)


if __name__ == "__main__":
    unittest.main()
