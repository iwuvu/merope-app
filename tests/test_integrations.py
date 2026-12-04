"""Integrations: catalog, MCP OAuth 2.1 client (discovery, DCR, PKCE, loopback callback, token exchange, refresh),
config/secret writes and the Qt backend. A fake authorization + MCP server runs on 127.0.0.1; no vendor is
contacted, no config.json or secrets.bin is written (a dict secret store and a stub app are used).

    .venv\\Scripts\\python -m unittest tests.test_integrations -v
"""
import base64
import hashlib
import http.server
import json
import os
import socketserver
import sys
import threading
import time
import unittest
import urllib.parse
import urllib.request
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ.setdefault("QT_QPA_FONTDIR", os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from merope import integrations as ig  # noqa: E402
from merope import jobs_core  # noqa: E402


# ============================================================================================ fake server
class FakeAuth:
    """An MCP server + OAuth authorization server in one (like many vendors), on 127.0.0.1."""

    def __init__(self, dcr=True, prm_path=True, deny=False, sse=True, expires_in=3600):
        self.dcr, self.prm_path, self.deny, self.sse, self.expires_in = dcr, prm_path, deny, sse, expires_in
        self.clients, self.codes, self.tokens, self.refresh = {}, {}, set(), {}
        self.log = []
        outer = self

        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, code, obj=None, headers=None, raw=None, ctype="application/json"):
                body = raw if raw is not None else (json.dumps(obj).encode() if obj is not None else b"")
                self.send_response(code)
                for k, v in (headers or {}).items():
                    self.send_header(k, v)
                if body:
                    self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):  # noqa: N802
                outer.handle_get(self)

            def do_POST(self):  # noqa: N802
                n = int(self.headers.get("Content-Length") or 0)
                outer.handle_post(self, self.rfile.read(n))

            def do_DELETE(self):  # noqa: N802
                self._send(204)

        class S(socketserver.ThreadingMixIn, http.server.HTTPServer):
            daemon_threads = True

        self.httpd = S(("127.0.0.1", 0), H)
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        self.mcp = self.base + "/mcp"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()

    # ---- GET: metadata + authorize
    def handle_get(self, h):
        u = urllib.parse.urlsplit(h.path)
        self.log.append(("GET", u.path))
        if u.path == ("/.well-known/oauth-protected-resource/mcp" if self.prm_path else "/.well-known/oauth-protected-resource"):
            return h._send(200, {"resource": self.mcp, "authorization_servers": [self.base + "/as"],
                                 "scopes_supported": ["read"]})
        if u.path == "/.well-known/oauth-authorization-server/as":
            meta = {"issuer": self.base + "/as", "authorization_endpoint": self.base + "/as/authorize",
                    "token_endpoint": self.base + "/as/token", "code_challenge_methods_supported": ["S256"],
                    "token_endpoint_auth_methods_supported": ["none"]}
            if self.dcr:
                meta["registration_endpoint"] = self.base + "/as/register"
            return h._send(200, meta)
        if u.path == "/as/authorize":
            q = dict(urllib.parse.parse_qsl(u.query))
            assert q["code_challenge_method"] == "S256" and q["client_id"] in self.clients
            assert q["resource"] == self.mcp
            if self.deny:
                loc = q["redirect_uri"] + "?" + urllib.parse.urlencode({"error": "access_denied", "state": q["state"]})
            else:
                code = "code-" + str(len(self.codes))
                self.codes[code] = q
                loc = q["redirect_uri"] + "?" + urllib.parse.urlencode({"code": code, "state": q["state"]})
            return h._send(302, headers={"Location": loc})
        h._send(404, {"error": "not_found"})

    # ---- POST: register, token, MCP
    def handle_post(self, h, body):
        path = urllib.parse.urlsplit(h.path).path
        self.log.append(("POST", path))
        if path == "/as/register":
            j = json.loads(body)
            assert j["redirect_uris"][0].startswith("http://127.0.0.1:") and j["redirect_uris"][0].endswith("/callback")
            cid = "client-" + str(len(self.clients))
            self.clients[cid] = j
            return h._send(201, {"client_id": cid, "token_endpoint_auth_method": "none"})
        if path == "/as/token":
            f = dict(urllib.parse.parse_qsl(body.decode()))
            if f["grant_type"] == "authorization_code":
                q = self.codes.pop(f["code"], None)
                if not q:
                    return h._send(400, {"error": "invalid_grant"})
                chal = base64.urlsafe_b64encode(hashlib.sha256(f["code_verifier"].encode()).digest()).rstrip(b"=").decode()
                if chal != q["code_challenge"] or f["redirect_uri"] != q["redirect_uri"] or f["resource"] != self.mcp:
                    return h._send(400, {"error": "invalid_grant", "error_description": "PKCE mismatch"})
            elif f["grant_type"] == "refresh_token":
                if f["refresh_token"] not in self.refresh:
                    return h._send(400, {"error": "invalid_grant"})
                self.tokens.discard(self.refresh.pop(f["refresh_token"]))
            else:
                return h._send(400, {"error": "unsupported_grant_type"})
            n = len(self.tokens) + len(self.refresh) + int(time.time() * 1000) % 100000
            at, rt = f"at-{n}", f"rt-{n}"
            self.tokens.add(at)
            self.refresh[rt] = at
            return h._send(200, {"access_token": at, "token_type": "Bearer", "expires_in": self.expires_in,
                                 "refresh_token": rt, "workspace_name": "Test workspace"})
        if path == "/mcp":
            auth = h.headers.get("Authorization", "")
            if auth.removeprefix("Bearer ") not in self.tokens:
                return h._send(401, {"error": "unauthorized"}, headers={
                    "WWW-Authenticate": f'Bearer realm="mcp", resource_metadata="{self.base}/.well-known/oauth-protected-resource'
                                        f'{"/mcp" if self.prm_path else ""}"'})
            msg = json.loads(body)
            if "id" not in msg:
                return h._send(202)
            if msg["method"] == "initialize":
                return h._send(200, {"jsonrpc": "2.0", "id": msg["id"], "result": {"protocolVersion": ig.PROTOCOL_VERSION,
                               "capabilities": {"tools": {}}, "serverInfo": {"name": "fake"}}},
                               headers={"Mcp-Session-Id": "s1"})
            if msg["method"] == "tools/list":
                cursor = (msg.get("params") or {}).get("cursor")
                res = ({"tools": [{"name": "c"}]} if cursor else {"tools": [{"name": "a"}, {"name": "b"}], "nextCursor": "p2"})
                out = {"jsonrpc": "2.0", "id": msg["id"], "result": res}
                if self.sse:
                    return h._send(200, raw=f"event: message\ndata: {json.dumps(out)}\n\n".encode(), ctype="text/event-stream")
                return h._send(200, out)
        h._send(404, {"error": "not_found"})


def browser(url):
    """Plays the user's browser: GET the authorize URL and follow the redirect to the loopback callback."""
    def go():
        try:
            urllib.request.urlopen(url, timeout=10).read()
        except Exception:  # noqa: BLE001  (an error page is a 400)
            pass
    threading.Thread(target=go, daemon=True).start()
    return True


class StubApp:
    def __init__(self):
        self.cfg = {"jobs": {"connections": [dict(jobs_core.BROWSER_DEFAULT)]}}
        self.saves = 0

    def save_config(self):
        self.saves += 1

    def ui(self, fn, *a):
        fn(*a)


def fake_http(table):
    """http function from {(method, url): Response | dict(json)}; anything else -> 404."""
    calls = []

    def http(method, url, data=None, headers=None, timeout=0):
        calls.append((method, url))
        r = table.get((method, url))
        if r is None:
            return ig.Response(404, {}, b"")
        return r if isinstance(r, ig.Response) else ig.Response(200, {"Content-Type": "application/json"}, json.dumps(r).encode())
    http.calls = calls
    return http


# ============================================================================================ catalog
class Catalog(unittest.TestCase):
    def test_entries_valid(self):
        cat = ig.load_catalog(None)
        self.assertGreaterEqual(len(cat), 12)
        ids = [e["id"] for e in cat]
        self.assertEqual(len(ids), len(set(ids)))
        for e in cat:
            self.assertEqual(ig.validate_entry(e), [], e["id"])
            self.assertEqual(jobs_core.safe_name(e["id"]), e["id"])     # the MCP server name jobs see
            self.assertTrue(e["source"].startswith("https://"))
            self.assertTrue(e["monogram"] and len(e["monogram"]) <= 2)
            self.assertRegex(e["color"], r"^#[0-9A-Fa-f]{6}$")
            if e["auth"] == "token":
                self.assertTrue(e.get("token_hint"))
        self.assertIn("notion", ids)
        self.assertEqual(next(e for e in cat if e["id"] == "notion")["url"], "https://mcp.notion.com/mcp")

    def test_file_override_and_bad_entries(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "c.json"
            p.write_text(json.dumps({"integrations": [
                {"id": "acme", "name": "Acme Tools", "category": "Test", "url": "https://mcp.acme.test/mcp",
                 "auth": "oauth", "docs": "https://acme.test/docs", "description": "Acme"},
                {"id": "Bad Id", "name": "x"}]}), encoding="utf-8")
            cat = ig.load_catalog(p)
        ids = [e["id"] for e in cat]
        self.assertIn("acme", ids)
        self.assertNotIn("Bad Id", ids)
        self.assertEqual(next(e for e in cat if e["id"] == "acme")["monogram"], "AT")

    def test_monogram_and_search(self):
        self.assertEqual(ig.monogram("Notion"), "No")
        self.assertEqual(ig.monogram("PayPal"), "PP")
        self.assertEqual(ig.monogram("Hugging Face"), "HF")
        e = {"name": "Linear", "category": "Project management", "description": "issues", "id": "linear"}
        self.assertEqual(ig.search_score(e, "lin"), 100)
        self.assertGreater(ig.search_score(e, "project"), 0)
        self.assertGreater(ig.search_score(e, "lnr"), 0)
        self.assertEqual(ig.search_score(e, "zzz"), 0)


# ============================================================================================ OAuth pieces
class Pieces(unittest.TestCase):
    def test_pkce_and_state(self):
        v, c = ig.make_pkce()
        self.assertTrue(43 <= len(v) <= 128)
        self.assertRegex(v, r"^[A-Za-z0-9\-._~]+$")
        self.assertEqual(c, base64.urlsafe_b64encode(hashlib.sha256(v.encode()).digest()).rstrip(b"=").decode())
        self.assertNotEqual(ig.make_pkce()[0], v)
        s1, s2 = ig.make_state(), ig.make_state()
        self.assertNotEqual(s1, s2)
        self.assertGreaterEqual(len(s1), 24)

    def test_www_authenticate(self):
        p = ig.parse_www_authenticate('Bearer realm="x", error="invalid_token", '
                                      'resource_metadata="https://a.test/.well-known/oauth-protected-resource/mcp", scope="a b"')
        self.assertEqual(p["scheme"], "bearer")
        self.assertEqual(p["resource_metadata"], "https://a.test/.well-known/oauth-protected-resource/mcp")
        self.assertEqual(p["scope"], "a b")
        self.assertEqual(ig.parse_www_authenticate(""), {})

    def test_well_known_urls(self):
        self.assertEqual(ig.protected_resource_urls("https://m.test/v1/mcp"),
                         ["https://m.test/.well-known/oauth-protected-resource/v1/mcp",
                          "https://m.test/.well-known/oauth-protected-resource"])
        self.assertEqual(ig.auth_server_metadata_urls("https://auth.test/tenant"),
                         ["https://auth.test/.well-known/oauth-authorization-server/tenant",
                          "https://auth.test/.well-known/openid-configuration/tenant",
                          "https://auth.test/tenant/.well-known/openid-configuration"])
        self.assertEqual(ig.auth_server_metadata_urls("https://auth.test"),
                         ["https://auth.test/.well-known/oauth-authorization-server",
                          "https://auth.test/.well-known/openid-configuration"])

    def test_discover_from_challenge_and_oidc(self):
        http = fake_http({
            ("GET", "https://m.test/custom-prm"): {"resource": "https://m.test/mcp", "authorization_servers": ["https://auth.test"],
                                                   "scopes_supported": ["x"]},
            ("GET", "https://auth.test/.well-known/openid-configuration"): {
                "issuer": "https://auth.test", "authorization_endpoint": "https://auth.test/a", "token_endpoint": "https://auth.test/t",
                "registration_endpoint": "https://auth.test/r", "code_challenge_methods_supported": ["S256"]}})
        d = ig.discover("https://m.test/mcp", http, {"resource_metadata": "https://m.test/custom-prm", "scope": "read write"})
        self.assertEqual(d["authorization_endpoint"], "https://auth.test/a")
        self.assertEqual(d["registration_endpoint"], "https://auth.test/r")
        self.assertEqual(d["scope"], "read write")       # the challenge's scope wins over scopes_supported
        self.assertEqual(d["resource"], "https://m.test/mcp")
        self.assertEqual(http.calls[0], ("GET", "https://m.test/custom-prm"))

    def test_discover_root_prm_and_failures(self):
        http = fake_http({
            ("GET", "https://m.test/.well-known/oauth-protected-resource"): {"authorization_servers": ["https://m.test"]},
            ("GET", "https://m.test/.well-known/oauth-authorization-server"): {
                "authorization_endpoint": "https://m.test/authorize", "token_endpoint": "https://m.test/token"}})
        d = ig.discover("https://m.test/mcp", http)
        self.assertEqual(d["token_endpoint"], "https://m.test/token")
        self.assertEqual(d["scope"], "")
        with self.assertRaises(ig.OAuthError) as cm:
            ig.register_client(d, "http://127.0.0.1:1/callback", http)
        self.assertEqual(cm.exception.kind, "RegistrationFailed")
        bad = fake_http({("GET", "https://m.test/.well-known/oauth-protected-resource"): {"authorization_servers": ["https://x.test"]}})
        with self.assertRaises(ig.OAuthError) as cm:
            ig.discover("https://m.test/mcp", bad)
        self.assertEqual(cm.exception.kind, "DiscoveryFailed")
        plain = fake_http({("GET", "https://m.test/.well-known/oauth-protected-resource"): {"authorization_servers": ["https://m.test"]},
                           ("GET", "https://m.test/.well-known/oauth-authorization-server"): {
                               "authorization_endpoint": "a", "token_endpoint": "t", "code_challenge_methods_supported": ["plain"]}})
        with self.assertRaises(ig.OAuthError):
            ig.discover("https://m.test/mcp", plain)

    def test_authorize_url(self):
        d = {"authorization_endpoint": "https://a.test/auth?x=1", "resource": "https://m.test/mcp", "scope": "read"}
        q = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(ig.authorize_url(d, "cid", "http://127.0.0.1:5/callback", "CH", "ST")).query))
        self.assertEqual(q, {"x": "1", "response_type": "code", "client_id": "cid", "redirect_uri": "http://127.0.0.1:5/callback",
                             "state": "ST", "code_challenge": "CH", "code_challenge_method": "S256",
                             "resource": "https://m.test/mcp", "scope": "read"})

    def test_account_label(self):
        claims = base64.urlsafe_b64encode(json.dumps({"email": "a@b.test"}).encode()).rstrip(b"=").decode()
        self.assertEqual(ig.account_label({"id_token": f"h.{claims}.s"}), "a@b.test")
        self.assertEqual(ig.account_label({"workspace_name": "WS"}), "WS")
        self.assertEqual(ig.account_label({}), "")


# ============================================================================================ callback
class Callback(unittest.TestCase):
    def get(self, url):
        try:
            with urllib.request.urlopen(url, timeout=5) as r:
                return r.status, r.read().decode()
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode()

    def test_state_mismatch_rejected(self):
        cb = ig.CallbackServer("good-state", "Notion")
        self.assertTrue(cb.redirect_uri.startswith("http://127.0.0.1:"))
        status, page = self.get(cb.redirect_uri + "?code=c&state=evil")
        self.assertEqual(status, 400)
        self.assertIn("didn", page)
        with self.assertRaises(ig.OAuthError) as cm:
            cb.wait(2)
        self.assertEqual(cm.exception.kind, "StateMismatch")

    def test_success_page_and_code(self):
        cb = ig.CallbackServer("s", "Notion")
        status, page = self.get(cb.redirect_uri + "?code=abc&state=s")
        self.assertEqual(status, 200)
        self.assertIn("Connected", page)
        self.assertIn("#09090B", page)
        self.assertEqual(cb.wait(2), "abc")

    def test_denied_timeout_cancel(self):
        cb = ig.CallbackServer("s")
        self.get(cb.redirect_uri + "?error=access_denied&state=s")
        with self.assertRaises(ig.OAuthError) as cm:
            cb.wait(2)
        self.assertEqual(cm.exception.kind, "AuthorizationDenied")
        cb = ig.CallbackServer("s")
        with self.assertRaises(ig.OAuthError) as cm:
            cb.wait(0.2)
        self.assertEqual(cm.exception.kind, "TimedOut")
        cb = ig.CallbackServer("s")
        cb.cancel()
        with self.assertRaises(ig.OAuthError) as cm:
            cb.wait(2)
        self.assertEqual(cm.exception.kind, "Cancelled")


# ============================================================================================ full flow
class Flow(unittest.TestCase):
    def setUp(self):
        self.srv = FakeAuth()

    def tearDown(self):
        self.srv.close()

    def test_sign_in_exchange_refresh_and_tools(self):
        steps = []
        rec = ig.sign_in(self.srv.mcp, "Fake", open_url=browser, on_step=steps.append, timeout=10)
        self.assertEqual(steps, ["discover", "register", "browser", "exchange"])
        self.assertIn(rec["access_token"], self.srv.tokens)
        self.assertTrue(rec["refresh_token"])
        self.assertEqual(rec["account"], "Test workspace")
        self.assertAlmostEqual(rec["expires_at"], time.time() + 3600, delta=30)
        self.assertEqual(rec["client_id"], "client-0")
        self.assertEqual(self.srv.clients["client-0"]["client_name"], "Merope")
        self.assertEqual(len(ig.list_tools(self.srv.mcp, rec["access_token"])), 3)     # SSE + paging
        new = ig.refresh_tokens(rec)
        self.assertNotEqual(new["access_token"], rec["access_token"])
        self.assertNotIn(rec["access_token"], self.srv.tokens)
        self.assertEqual(new["account"], "Test workspace")
        with self.assertRaises(PermissionError):
            ig.list_tools(self.srv.mcp, rec["access_token"])
        with self.assertRaises(ig.OAuthError) as cm:
            ig.refresh_tokens({**rec, "refresh_token": "nope"})
        self.assertEqual(cm.exception.kind, "RefreshFailed")

    def test_denied_and_no_dcr(self):
        self.srv.deny = True
        with self.assertRaises(ig.OAuthError) as cm:
            ig.sign_in(self.srv.mcp, open_url=browser, timeout=10)
        self.assertEqual(cm.exception.kind, "AuthorizationDenied")
        self.srv.dcr = False
        with self.assertRaises(ig.OAuthError) as cm:
            ig.sign_in(self.srv.mcp, open_url=browser, timeout=10)
        self.assertEqual(cm.exception.kind, "RegistrationFailed")

    def test_root_prm_and_json_tools(self):
        self.srv.prm_path, self.srv.sse = False, False
        rec = ig.sign_in(self.srv.mcp, open_url=browser, timeout=10)
        self.assertEqual(len(ig.list_tools(self.srv.mcp, rec["access_token"])), 3)


# ============================================================================================ manager
class Manager(unittest.TestCase):
    def setUp(self):
        self.srv = FakeAuth()
        self.app = StubApp()
        cat = [{"id": "fake", "name": "Fake App", "category": "Test", "url": self.srv.mcp, "auth": "oauth",
                "docs": "https://fake.test", "description": "Fake"},
               {"id": "keyed", "name": "Keyed", "category": "Test", "url": self.srv.mcp, "auth": "token",
                "docs": "https://keyed.test", "description": "Keyed", "token_hint": "a key"},
               {"id": "open", "name": "Open", "category": "Test", "url": self.srv.mcp, "auth": "none",
                "docs": "https://open.test", "description": "Open"}]
        for e in cat:
            e.update(monogram=ig.monogram(e["name"]), color=ig.tile_color(e["id"]))
        self.store = ig.DictSecrets({"other": "keep"})
        self.mgr = ig.IntegrationManager(self.app, catalog=cat, store=self.store, open_url=browser)
        self.events = []
        self.mgr.listeners.append(lambda: self.events.append(1))

    def tearDown(self):
        self.srv.close()

    def wait(self, cond, timeout=10):
        end = time.time() + timeout
        while time.time() < end and not cond():
            time.sleep(0.05)
        self.assertTrue(cond())

    def test_connect_writes_cfg_and_secrets_then_disconnect(self):
        self.assertEqual(self.mgr.status("fake"), "available")
        done = []
        ok, _ = self.mgr.connect("fake", on_done=lambda ok, msg: done.append((ok, msg)))
        self.assertTrue(ok)
        self.wait(lambda: done)
        self.assertTrue(done[0][0], done)
        entry = self.mgr.entry("fake")
        self.assertEqual({k: entry[k] for k in ("name", "type", "url", "enabled", "integration")},
                         {"name": "fake", "type": "http", "url": self.srv.mcp, "enabled": True, "integration": "fake"})
        self.assertGreater(self.app.saves, 0)
        tok = self.store.get("mcp:fake")
        self.assertIn(tok, self.srv.tokens)
        meta = json.loads(self.store.get("mcp-oauth:fake"))
        self.assertNotIn("access_token", meta)
        self.assertTrue(meta["refresh_token"])
        self.assertEqual(self.mgr.status("fake"), "connected")
        # jobs get it through jobs_core's mcp.json with no jobs code changes
        conf, env, skipped = jobs_core.mcp_servers(self.app.cfg["jobs"]["connections"], lambda n: self.store.get(f"mcp:{n}"))
        self.assertEqual(conf["mcpServers"]["fake"]["headers"]["Authorization"], "Bearer ${MEROPE_MCP_TOKEN_FAKE}")
        self.assertEqual(env["MEROPE_MCP_TOKEN_FAKE"], tok)
        self.assertNotIn(tok, json.dumps(conf))
        # the test after connecting counted the tools
        self.wait(lambda: self.mgr.row("fake")["tools"] == 3)
        self.assertEqual(self.mgr.row("fake")["account"], "Test workspace")
        # disconnect cleans everything
        self.assertTrue(self.mgr.disconnect("fake"))
        self.assertIsNone(self.mgr.entry("fake"))
        self.assertEqual(self.store.get("mcp:fake"), "")
        self.assertEqual(self.store.get("mcp-oauth:fake"), "")
        self.assertEqual(self.store.get("other"), "keep")
        self.assertEqual(self.mgr.status("fake"), "available")
        self.assertTrue(any(c["name"] == "browser" for c in self.app.cfg["jobs"]["connections"]))

    def test_refresh_before_expiry(self):
        now = [time.time()]
        self.mgr.now = lambda: now[0]
        done = []
        self.mgr.connect("fake", on_done=lambda ok, msg: done.append(ok))
        self.wait(lambda: done)
        old = self.store.get("mcp:fake")
        self.assertTrue(self.mgr.ensure_fresh("fake"))          # an hour left: nothing to do
        self.assertEqual(self.store.get("mcp:fake"), old)
        now[0] += 3600 - 60                                      # inside the margin
        self.mgr.refresh_due()
        new = self.store.get("mcp:fake")
        self.assertNotEqual(new, old)
        self.assertIn(new, self.srv.tokens)
        self.assertGreater(json.loads(self.store.get("mcp-oauth:fake"))["expires_at"], now[0] + 3000)
        # a refused refresh: status turns to error, token kept for the user to see
        meta = json.loads(self.store.get("mcp-oauth:fake"))
        meta.update(refresh_token="revoked", expires_at=now[0] - 1)
        self.store.set("mcp-oauth:fake", json.dumps(meta))
        self.assertFalse(self.mgr.ensure_fresh("fake"))
        self.assertEqual(self.mgr.status("fake"), "error")
        meta.update(refresh_token="")
        self.store.set("mcp-oauth:fake", json.dumps(meta))
        self.mgr.live["fake"] = {}
        self.assertEqual(self.mgr.status("fake"), "expired")
        self.assertTrue(ig.ensure_fresh(self.app, "browser"))    # not an integration: the hook is a no-op

    def test_token_app_and_errors(self):
        self.assertEqual(self.mgr.connect("keyed"), (False, "needs_token"))
        self.assertFalse(self.mgr.connect_token("keyed", "")[0])
        self.assertFalse(self.mgr.connect_token("keyed", "has space")[0])
        ok, msg = self.mgr.connect_token("keyed", "  secret-key  ")
        self.assertTrue(ok, msg)
        self.assertEqual(self.store.get("mcp:keyed"), "secret-key")
        self.wait(lambda: self.mgr.row("keyed")["tested"])
        self.assertEqual(self.mgr.status("keyed"), "error")       # the fake server doesn't know that key
        self.assertIn("refused", self.mgr.row("keyed")["error"])
        self.srv.tokens.add("good-key")
        self.mgr.connect_token("keyed", "good-key")
        self.wait(lambda: self.mgr.row("keyed")["tools"] == 3 and not self.mgr.row("keyed")["testing"])
        self.assertEqual(self.mgr.status("keyed"), "connected")

    def test_no_auth_app_and_name_clash(self):
        self.mgr.test = lambda iid, wait=False: None   # the fake server wants a token; this app is "no sign-in"
        done = []
        self.mgr.connect("open", on_done=lambda ok, msg: done.append(ok))
        self.wait(lambda: done)
        self.assertTrue(done[0])
        self.assertEqual(self.mgr.status("open"), "connected")
        self.app.cfg["jobs"]["connections"].append({"name": "fake", "type": "http", "url": "https://x.test", "enabled": True})
        ok, msg = self.mgr.connect("fake")
        self.assertFalse(ok)
        self.assertIn("exists", msg)
        self.assertEqual(self.mgr.status("fake"), "available")
        self.assertFalse(self.mgr.is_integration("fake"))

    def test_cancel_while_waiting(self):
        self.mgr.open_url = lambda url: True        # the user never finishes in the browser
        done = []
        self.mgr.connect("fake", on_done=lambda ok, msg: done.append((ok, msg)))
        self.wait(lambda: self.mgr.row("fake")["step"] == "browser")
        self.assertEqual(self.mgr.status("fake"), "connecting")
        self.mgr.cancel("fake")
        self.wait(lambda: done)
        self.assertFalse(done[0][0])
        self.assertEqual(self.mgr.status("fake"), "available")
        self.assertEqual(self.mgr.row("fake")["error"], "")
        self.assertIsNone(self.mgr.entry("fake"))


# ============================================================================================ Qt backend
class Backend(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from merope.ui import make_qt_app
        cls.qt = make_qt_app()

    def test_models_search_and_slots(self):
        from merope.ui.integrations_backend import IntegrationsBackend
        app = StubApp()
        mgr = ig.IntegrationManager(app, catalog=ig.load_catalog(None), store=ig.DictSecrets(),
                                    http=fake_http({}), open_url=lambda u: True)
        mgr.test = lambda iid, wait=False: None
        b = IntegrationsBackend(app, manager=mgr)
        self.assertEqual(b.connected.count, 0)
        self.assertEqual(b.available.count, len(mgr.catalog))
        self.assertEqual(b.connectApp("github")["needsToken"], True)
        r = b.connectToken("github", "ghp_x")
        self.assertTrue(r["ok"], r)
        b.refresh()
        self.assertEqual(b.connected.get(0)["id"], "github")
        self.assertEqual(b.connected.get(0)["statusLabel"], "Connected")
        self.assertTrue(b.isIntegration("github"))
        b.search("noti")
        self.assertEqual([b.available.get(i)["id"] for i in range(b.available.count)][0], "notion")
        self.assertEqual(b.connected.count, 0)
        b.search("")
        b.disconnectApp("github")
        self.assertEqual(b.connected.count, 0)
        self.assertEqual(app.cfg["jobs"]["connections"][0]["name"], "browser")


if __name__ == "__main__":
    unittest.main()
