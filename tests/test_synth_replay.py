"""Replay ladder (merope/synth/replay.py) and drift repair (repair.py) with fake executors: http 403 -> page_fetch,
writes never use the DOM, derived values resolved live, jar cookies/secret headers attached, retries, repair saved
only after a successful replay.

    PYTHONIOENCODING=utf-8 .venv/Scripts/python.exe -m unittest tests.test_synth_replay
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from merope.synth import cookies as jars  # noqa: E402
from merope.synth.learn import learn_from_samples  # noqa: E402
from merope.synth.operation import Operation  # noqa: E402
from merope.synth.repair import Repairer  # noqa: E402
from merope.synth.replay import RawResponse, Replayer  # noqa: E402
from merope.synth.store import OperationStore  # noqa: E402

FX = Path(__file__).parent / "fixtures"
IN_A = {"query": "red shoes", "page": 1, "item": 1001}
IN_B = {"query": "blue hat", "page": 2, "item": 2002}


def js(obj, status=200, **headers):
    return RawResponse(status, {"content-type": "application/json", **headers}, json.dumps(obj).encode())


class FakeHttp:
    """(method, path) -> RawResponse or a list (consumed in order)."""

    def __init__(self, routes):
        self.routes, self.sent = routes, []

    def _answer(self, req):
        from urllib.parse import urlsplit
        key = (req["method"], urlsplit(req["url"]).path)
        r = self.routes.get(key, RawResponse(404))
        if isinstance(r, list):
            return r.pop(0) if len(r) > 1 else r[0]
        return r

    def send(self, req, timeout):
        self.sent.append(req)
        return self._answer(req)


class FakePage(FakeHttp):
    def fetch(self, req, origin, timeout):
        self.sent.append(req)
        return self._answer(req)


class FakeDom:
    def __init__(self):
        self.calls = []

    def extract(self, page_url, selector, timeout):
        self.calls.append((page_url, selector))
        return ["Item A", "Item B"]


def search_op(**kw):
    return Operation(id="search", site="shop.test", method="GET", url_template="https://shop.test/api/search",
                     query={"q": "{{query}}"}, params={"query": {"type": "string", "source": "query"}},
                     response_shape={"items": [{"id": "integer"}], "total": "integer"}, **kw)


class Ladder(unittest.TestCase):
    def setUp(self):
        jars.set_store(jars.MemoryStore())

    def tearDown(self):
        jars.set_store(None)

    def test_http_403_escalates_to_page_fetch(self):
        http = FakeHttp({("GET", "/api/search"): RawResponse(403, {}, b"forbidden")})
        page = FakePage({("GET", "/api/search"): js({"items": [{"id": 1}], "total": 1})})
        res = Replayer(http=http, page=page, sleep=lambda s: None).replay(search_op(), {"query": "hat"})
        self.assertTrue(res.ok, res.error)
        self.assertEqual((res.tier_used, res.status), ("page_fetch", 200))
        self.assertEqual(res.data["total"], 1)
        self.assertEqual([a["tier"] for a in res.attempts], ["http", "page_fetch"])
        self.assertEqual(http.sent[0]["headers"]["user-agent"][:11], "Mozilla/5.0")   # realistic UA

    def test_challenge_page_escalates(self):
        http = FakeHttp({("GET", "/api/search"): RawResponse(200, {"content-type": "text/html"},
                                                              b"<html><title>Just a moment...</title>cf-chl</html>")})
        page = FakePage({("GET", "/api/search"): js({"items": [], "total": 0})})
        self.assertEqual(Replayer(http=http, page=page).replay(search_op(), {"query": "x"}).tier_used, "page_fetch")

    def test_read_falls_to_dom(self):
        http = FakeHttp({("GET", "/api/search"): RawResponse(403)})
        dom = FakeDom()
        op = search_op(dom={"page_url": "https://shop.test/search?q={{query}}", "selector": ".title"})
        res = Replayer(http=http, dom=dom).replay(op, {"query": "red hat"})
        self.assertEqual((res.ok, res.tier_used, res.data), (True, "dom", ["Item A", "Item B"]))
        self.assertEqual(dom.calls, [("https://shop.test/search?q=red%20hat", ".title")])

    def test_write_never_uses_dom(self):
        op = Operation(id="cart", site="shop.test", method="POST", url_template="https://shop.test/api/cart",
                       body={"q": "{{q}}"}, body_kind="json", params={"q": {"type": "string"}}, write=True,
                       dom={"page_url": "https://shop.test/cart"})
        dom = FakeDom()
        res = Replayer(http=FakeHttp({("POST", "/api/cart"): RawResponse(403)}),
                       page=FakePage({("POST", "/api/cart"): RawResponse(403)}), dom=dom).replay(op, {"q": "x"})
        self.assertFalse(res.ok)
        self.assertEqual([a["tier"] for a in res.attempts], ["http", "page_fetch"])
        self.assertEqual(dom.calls, [])

    def test_retries(self):
        sleeps = []
        http = FakeHttp({("GET", "/api/search"): [RawResponse(429, {"retry-after": "2"}), RawResponse(503),
                                                  js({"items": [], "total": 0})]})
        res = Replayer(http=http, sleep=sleeps.append).replay(search_op(), {"query": "x"})
        self.assertTrue(res.ok)
        self.assertEqual(len(http.sent), 3)
        self.assertGreaterEqual(sleeps[0], 2.0)
        w = Operation(id="w", site="s", method="POST", url_template="https://shop.test/api/w", write=True)
        http2 = FakeHttp({("POST", "/api/w"): [RawResponse(500), js({})]})
        res2 = Replayer(http=http2, sleep=lambda s: None).replay(w, {})
        self.assertEqual((res2.ok, res2.status, len(http2.sent)), (False, 500, 1))     # a write isn't resent on 5xx

    def test_learned_op_with_derive_jar_and_secret_headers(self):
        jars.set_store(jars.MemoryStore())
        ops = {o.id: o for o in learn_from_samples(FX / "synth_run_a.har", FX / "synth_run_b.har", IN_A, IN_B,
                                                   site="shop.test")}
        http = FakeHttp({
            ("GET", "/"): RawResponse(200, {"content-type": "text/html"},
                                      b'<html><head><meta name="csrf-token" content="csrfLIVE9"></head></html>',
                                      set_cookies={"session": "sessLIVE"}),
            ("GET", "/api/session"): js({"token": "tokLIVE77", "user": {"id": 7}}),
            ("POST", "/api/cart"): js({"ok": True, "cart_id": "c9"}),
        })
        res = Replayer(http=http).replay(ops["post_api_cart"], {"query": "green"})
        self.assertTrue(res.ok, res.error)
        sent = http.sent[-1]
        body = json.loads(sent["body"])
        self.assertEqual((body["csrf"], body["auth"], body["q"], body["qty"]), ("csrfLIVE9", "tokLIVE77", "green", 1))
        self.assertEqual(sent["headers"]["x-csrf-token"], "csrfLIVE9")
        self.assertEqual(sent["headers"]["authorization"], "Bearer secretB")          # from the jar's header store
        self.assertIn("session=sessLIVE", sent["headers"]["cookie"])                   # jar updated by Set-Cookie
        self.assertEqual(len(body["nonce"]), 36)
        self.assertEqual([r["url"] for r in http.sent[:2]], ["https://shop.test/", "https://shop.test/api/session"])


class Repair(unittest.TestCase):
    def setUp(self):
        jars.set_store(jars.MemoryStore())
        self.tmp = tempfile.TemporaryDirectory()
        self.store = OperationStore(self.tmp.name)
        self.op = self.store.save(search_op())

    def tearDown(self):
        jars.set_store(None)
        self.tmp.cleanup()

    def candidate(self, op, res):
        c = Operation.from_dict(op.to_dict())
        c.url_template = "https://shop.test/api/v2/search"
        c.response_shape = {"results": [{"id": "integer"}]}
        return c

    def test_drift_repaired_and_saved_after_success(self):
        http = FakeHttp({("GET", "/api/search"): js({"results": [{"id": 1}]}),       # drifted
                         ("GET", "/api/v2/search"): js({"results": [{"id": 2}]})})
        res = Repairer(self.store, Replayer(http=http), self.candidate).run(self.op, {"query": "x"})
        self.assertTrue(res.ok and res.repaired)
        self.assertEqual(self.store.versions("shop.test", "search"), [1, 2])          # old version kept
        self.assertEqual(self.store.get("shop.test", "search").url_template, "https://shop.test/api/v2/search")
        self.assertEqual(self.store.get("shop.test", "search", 1).url_template, "https://shop.test/api/search")

    def test_failed_candidate_not_saved(self):
        http = FakeHttp({("GET", "/api/search"): js({"results": [{"id": 1}]}),
                         ("GET", "/api/v2/search"): RawResponse(404)})
        res = Repairer(self.store, Replayer(http=http), self.candidate).run(self.op, {"query": "x"})
        self.assertFalse(res.ok)
        self.assertIn("repair candidate failed", res.error)
        self.assertEqual(self.store.versions("shop.test", "search"), [1])

    def test_4xx_on_previously_working_op(self):
        ok = FakeHttp({("GET", "/api/search"): js({"items": [{"id": 1}], "total": 1})})
        self.assertTrue(Repairer(self.store, Replayer(http=ok)).run(self.op, {"query": "x"}).ok)
        self.assertIsNotNone(self.store.last_ok("shop.test", "search"))
        gone = FakeHttp({("GET", "/api/search"): RawResponse(410),
                         ("GET", "/api/v2/search"): js({"results": [{"id": 2}]})})
        res = Repairer(self.store, Replayer(http=gone), self.candidate).run(self.op, {"query": "x"})
        self.assertTrue(res.repaired)
        self.assertEqual(self.store.versions("shop.test", "search"), [1, 2])
        no_hook = Repairer(self.store, Replayer(http=gone)).run(self.store.get("shop.test", "search", 1), {"query": "x"})
        self.assertIn("no repair available", no_hook.error)


if __name__ == "__main__":
    unittest.main()
