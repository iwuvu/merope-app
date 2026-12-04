"""call_route() (merope/synth/api.py) against a local http.server: inline GET, POST with confirm True/False,
duplicate refusal, dry run; a learned synth_op route; and the MCP server exposing learned ops (in-process SDK client).

    PYTHONIOENCODING=utf-8 .venv/Scripts/python.exe -m unittest tests.test_synth_api
"""
import asyncio
import json
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from merope.synth import cookies as jars  # noqa: E402
from merope.synth.api import call_route, learn  # noqa: E402
from merope.synth.guards import Guard, RateLimiter  # noqa: E402

FX = Path(__file__).parent / "fixtures"


class Handler(BaseHTTPRequestHandler):
    log: list = []

    def _send(self, obj, status=200):
        b = json.dumps(obj).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):  # noqa: N802
        u = urlsplit(self.path)
        Handler.log.append(("GET", self.path, dict(self.headers), None))
        if u.path == "/echo":
            self._send({"name": parse_qs(u.query).get("name", [""])[0], "cookie": self.headers.get("Cookie")})
        elif u.path == "/api/search":
            q = parse_qs(u.query)
            self._send({"items": [{"id": 1, "name": q.get("q", [""])[0], "price": 1.0}], "total": 1})
        else:
            self._send({"error": "nope"}, 404)

    def do_POST(self):  # noqa: N802
        n = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(n) or b"null")
        Handler.log.append(("POST", self.path, dict(self.headers), body))
        self._send({"created": body}, 201)

    def log_message(self, *a):
        pass


class Route(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        cls.base = f"http://127.0.0.1:{cls.srv.server_address[1]}"
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()

    def setUp(self):
        Handler.log.clear()
        self.tmp = tempfile.TemporaryDirectory()
        self.mem = jars.MemoryStore()
        jars.set_store(self.mem)
        self.guard = None

    def tearDown(self):
        jars.set_store(None)
        self.tmp.cleanup()

    def call(self, route, params, confirm=lambda t, d: True, dry_run=False):
        g = Guard(self.tmp.name, confirm, limiter=RateLimiter(0, (0, 0)))
        return call_route(route, params, dry_run=dry_run, confirm=confirm, data_dir=self.tmp.name, guard=g)

    def test_inline_get_with_jar(self):
        jars.save_jar("local", {"sid": "S3CRET"})
        route = {"request": {"method": "GET", "url": self.base + "/echo", "query": {"name": "{{who}}"},
                             "cookies_ref": "local"}}
        res = self.call(route, {"who": "Ann Lee"})
        self.assertEqual((res["ok"], res["tier_used"], res["status"], res["error"]), (True, "http", 200, None))
        self.assertEqual(res["data"], {"name": "Ann Lee", "cookie": "sid=S3CRET"})
        self.assertFalse(self.call(route, {})["ok"])                     # missing param -> error, nothing sent
        self.assertEqual(len(Handler.log), 1)

    def test_inline_post_confirm_and_duplicates(self):
        route = {"request": {"method": "POST", "url": self.base + "/items",
                             "body": {"name": "{{name}}", "qty": "{{qty}}"}}}
        asked = []
        no = self.call(route, {"name": "pen", "qty": 2}, confirm=lambda t, d: asked.append(t) or False)
        self.assertFalse(no["ok"])
        self.assertIn("refused", no["error"])
        self.assertEqual(Handler.log, [])                                # nothing reached the server
        self.assertIn("/items", asked[0])
        yes = self.call(route, {"name": "pen", "qty": 2})
        self.assertEqual((yes["ok"], yes["status"]), (True, 201))
        self.assertEqual(Handler.log[0][3], {"name": "pen", "qty": 2})   # qty kept as a number
        dup = self.call(route, {"name": "pen", "qty": 2})
        self.assertFalse(dup["ok"])
        self.assertIn("same arguments", dup["error"])
        self.assertEqual(len(Handler.log), 1)

    def test_dry_run_sends_nothing_and_masks(self):
        jars.save_jar("j", {"sid": "S3CRET"})
        route = {"request": {"method": "POST", "url": self.base + "/login", "cookies_ref": "j",
                             "headers": {"Authorization": "Bearer {{tok}}"}, "body": {"password": "{{pw}}"}}}
        res = self.call(route, {"tok": "T0K", "pw": "hunter2"}, dry_run=True)
        self.assertTrue(res["ok"])
        self.assertIsNone(res["tier_used"])
        text = json.dumps(res)
        for s in ("T0K", "hunter2", "S3CRET"):
            self.assertNotIn(s, text)
        self.assertEqual(Handler.log, [])

    def test_learned_synth_op_route(self):
        learned = learn("shop.test", FX / "synth_run_a.har", FX / "synth_run_b.har",
                        {"query": "red shoes", "page": 1, "item": 1001}, {"query": "blue hat", "page": 2, "item": 2002},
                        data_dir=self.tmp.name)
        self.assertIn("shop.test/get_api_search", [x["op"] for x in learned])
        # point the learned op at the local server (same path), then call it through the router entry point
        from merope.synth.store import OperationStore
        st = OperationStore(Path(self.tmp.name) / "synth_ops")
        op = st.get("shop.test", "get_api_search")
        op.url_template = self.base + "/api/search"
        st.save(op)
        res = self.call({"synth_op": "shop.test/get_api_search"}, {"query": "lamp", "page": 1})
        self.assertTrue(res["ok"], res["error"])
        self.assertEqual(res["data"]["items"][0]["name"], "lamp")
        self.assertIn("session=sessBBBB", Handler.log[0][2].get("Cookie", ""))   # cookies from the jar only
        self.assertFalse(self.call({"synth_op": "shop.test/nope"}, {})["ok"])
        self.assertFalse(self.call({}, {})["ok"])

    def test_mcp_server_tools(self):
        learn("shop.test", FX / "synth_run_a.har", FX / "synth_run_b.har",
              {"query": "red shoes", "page": 1, "item": 1001}, {"query": "blue hat", "page": 2, "item": 2002},
              data_dir=self.tmp.name)
        from mcp import Client

        from merope.synth.mcp_server import build_server

        async def go(allow):
            async with Client(build_server("shop.test", self.tmp.name, allow_writes=allow)) as c:
                tools = {t.name: t for t in (await c.list_tools()).tools}
                out = None
                if "shop_test__get_api_search" in tools:
                    r = await c.call_tool("shop_test__get_api_search", {"query": "x", "page": 3, "dry_run": True})
                    out = json.loads(r.content[0].text)
                return tools, out

        tools, out = asyncio.run(go(False))
        self.assertNotIn("shop_test__post_api_cart", tools)            # writes hidden without --allow-writes
        schema = tools["shop_test__get_api_search"].input_schema
        self.assertEqual(set(schema["required"]), {"query", "page"})
        self.assertEqual(schema["properties"]["page"]["type"], "integer")
        self.assertTrue(out["dry_run"])
        self.assertIn("page=3", out["request"]["url"])
        tools_w, _ = asyncio.run(go(True))
        self.assertIn("confirmed", tools_w["shop_test__post_api_cart"].input_schema["properties"])


if __name__ == "__main__":
    unittest.main()
