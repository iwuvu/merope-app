"""Two-sample learning (merope/synth/learn.py + har.py + operation.py) on synthetic HAR fixtures: parameters,
CSRF/token derived from earlier responses, volatile timestamp/uuid, GraphQL, write detection, cookies by reference.

    PYTHONIOENCODING=utf-8 .venv/Scripts/python.exe -m unittest tests.test_synth_learn
"""
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from merope.synth import cookies as jars  # noqa: E402
from merope.synth.har import api_entries, load_har  # noqa: E402
from merope.synth.learn import learn_from_samples  # noqa: E402
from merope.synth.operation import Operation, RenderError, shape_matches, shape_of  # noqa: E402

FX = Path(__file__).parent / "fixtures"
HAR_A, HAR_B = FX / "synth_run_a.har", FX / "synth_run_b.har"
IN_A = {"query": "red shoes", "page": 1, "item": 1001}
IN_B = {"query": "blue hat", "page": 2, "item": 2002}


class Har(unittest.TestCase):
    def test_normalize_and_filter(self):
        ents = load_har(HAR_A)
        self.assertEqual(len(ents), 8)
        api = api_entries(ents)
        self.assertEqual([e["path"] for e in api], ["/api/session", "/api/search", "/api/cart", "/graphql",
                                                    "/graphql", "/api/items/1001"])   # document + script dropped
        search = api[1]
        self.assertEqual(search["query"], {"q": "red shoes", "page": "1", "_": "1764000000000"})
        self.assertNotIn("cookie", search["headers"])
        self.assertNotIn("user-agent", search["headers"])
        self.assertNotIn("sec-ch-ua", search["headers"])
        self.assertEqual(search["req_cookies"], {"session": "sessAAAA"})
        cart = api[2]
        self.assertEqual(cart["secret_headers"], {"authorization": "Bearer secretA"})
        self.assertNotIn("authorization", cart["headers"])
        self.assertEqual(api[3]["graphql"]["operationName"], "GetUser")
        self.assertFalse(api[3]["graphql"]["mutation"])
        self.assertTrue(api[4]["graphql"]["mutation"])
        self.assertEqual(ents[0]["set_cookies"], {"session": "sessAAAA"})


class Learn(unittest.TestCase):
    def setUp(self):
        self.store = jars.MemoryStore()
        jars.set_store(self.store)
        self.ops = {op.id: op for op in learn_from_samples(HAR_A, HAR_B, IN_A, IN_B, site="shop.test")}

    def tearDown(self):
        jars.set_store(None)

    def test_ops_found(self):
        self.assertEqual(set(self.ops), {"get_api_session", "get_api_search", "post_api_cart", "getuser", "addfav",
                                         "get_api_items"})

    def test_params_and_volatile(self):
        op = self.ops["get_api_search"]
        self.assertEqual(op.url_template, "https://shop.test/api/search")
        self.assertEqual(op.query["q"], "{{query}}")
        self.assertEqual(op.query["page"], "{{page}}")
        self.assertEqual(op.params["page"]["type"], "integer")
        self.assertEqual(op.params["query"]["source"], "query")
        gens = {v["where"]: v["generator"] for v in op.volatile}
        self.assertEqual(gens, {"_": "epoch_ms", "x-request-id": "uuid"})
        self.assertEqual(op.headers["x-app-version"], "3.1")            # constant kept
        self.assertFalse(op.write)
        self.assertEqual(op.response_shape, {"items": [{"id": "integer", "name": "string", "price": "number"}],
                                             "total": "integer"})
        items = self.ops["get_api_items"]
        self.assertEqual(items.url_template, "https://shop.test/api/items/{{item}}")
        self.assertEqual(items.params["item"], {"type": "integer", "source": "path", "required": True})

    def test_derived_csrf_and_token(self):
        op = self.ops["post_api_cart"]
        self.assertTrue(op.write)
        by_name = {d["name"]: d for d in op.derive}
        csrf = [d for d in op.derive if "regex" in d]
        tok = [d for d in op.derive if "json_path" in d]
        self.assertEqual(len(csrf), 1)                                   # body csrf + x-csrf-token share one rule
        self.assertEqual(csrf[0]["from_request_index"], 0)
        self.assertEqual(csrf[0]["from"]["url_template"], "https://shop.test/")
        self.assertIn("csrf", csrf[0]["regex"])
        self.assertEqual(tok[0]["json_path"], ["token"])
        self.assertEqual(tok[0]["from_request_index"], 1)
        self.assertEqual(op.body["csrf"], "{{" + csrf[0]["name"] + "}}")
        self.assertEqual(op.headers["x-csrf-token"], "{{" + csrf[0]["name"] + "}}")
        self.assertEqual(op.body["auth"], "{{" + tok[0]["name"] + "}}")
        self.assertEqual(op.body["q"], "{{query}}")
        self.assertEqual(op.body["qty"], 1)
        self.assertEqual([v["generator"] for v in op.volatile], ["uuid"])   # nonce
        self.assertEqual(len(by_name), 2)
        self.assertEqual(op.notes, [])

    def test_graphql(self):
        self.assertFalse(self.ops["getuser"].write)                      # a POST query is a read
        self.assertEqual(self.ops["getuser"].graphql_op, "GetUser")
        fav = self.ops["addfav"]
        self.assertTrue(fav.write)
        self.assertEqual(fav.body["variables"]["q"], "{{query}}")

    def test_cookies_by_reference_only(self):
        spec = json.dumps([op.to_dict() for op in self.ops.values()])
        for secret in ("sessAAAA", "sessBBBB", "secretA", "secretB"):
            self.assertNotIn(secret, spec)
        op = self.ops["post_api_cart"]
        self.assertEqual(op.cookies_ref, "synth:shop.test")
        self.assertEqual(op.secret_headers, ["authorization"])
        self.assertEqual(jars.load_jar("synth:shop.test"), {"session": "sessBBBB"})
        self.assertEqual(jars.load_headers("synth:shop.test"), {"authorization": "Bearer secretB"})
        self.assertTrue(self.store.data)                                 # stored only in the secrets store

    def test_render_roundtrip(self):
        op = Operation.from_dict(json.loads(json.dumps(self.ops["get_api_search"].to_dict())))
        r = op.render({"query": "green / hat", "page": "3"})
        self.assertTrue(r["url"].startswith("https://shop.test/api/search?q=green+%2F+hat&page=3&_=17"))
        with self.assertRaises(RenderError):
            op.render({"query": "x"})
        with self.assertRaises(RenderError):
            op.render({"query": "x", "page": "three"})
        with self.assertRaises(RenderError):
            op.render({"query": "x", "page": 1, "extra": 1})
        items = self.ops["get_api_items"].render({"item": 5})
        self.assertEqual(items["url"], "https://shop.test/api/items/5")
        cart = self.ops["post_api_cart"]
        names = {d["name"]: "D" + d["name"] for d in cart.derive}
        body = json.loads(cart.render({"query": "q1"}, names)["body"])
        self.assertEqual(body["qty"], 1)
        self.assertTrue(body["csrf"].startswith("D_"))

    def test_shapes(self):
        a = shape_of({"a": 1, "b": [{"c": "x"}]})
        self.assertTrue(shape_matches(a, shape_of({"a": 2, "b": [{"c": "y", "d": 1}], "new": True})))
        self.assertFalse(shape_matches(a, shape_of({"a": 2})))
        self.assertFalse(shape_matches(a, shape_of({"a": "2", "b": []})))


if __name__ == "__main__":
    unittest.main()
