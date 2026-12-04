"""Google Docs + Sheets in Merope's own Google connector (merope/mcp_google.py), against a fake Google HTTP layer:
markdown -> Docs requests, reading, appending, replacing, Sheets read/append/update/create, the one-use permits on
every write (exact arguments, once), re-consent for sign-ins from before Docs/Sheets, and the two places that issue
permits (live approval for sister jobs, use_api for spoken turns). No real Google calls.

    .venv\\Scripts\\python -m unittest tests.test_gdocs -v
"""
import json
import sys
import tempfile
import threading
import unittest
import urllib.parse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from merope import integrations as ig  # noqa: E402
from merope import jobs_core  # noqa: E402
from merope import live_approval as la  # noqa: E402
from merope import mcp_google as G  # noqa: E402
from merope import permits  # noqa: E402
from merope import effects as _effects  # noqa: E402

_LEDGER = tempfile.TemporaryDirectory()


def setUpModule():          # use_api sends write the voice-turn effects ledger: keep it out of data/
    _effects._voice_dir = _LEDGER.name


def tearDownModule():
    _effects._voice_dir = None

DOC = "1AbCdEfGhIjKlMnOpQrStUvWxYz0123456789"
SHEET = "1ZyXwVuTsRqPoNmLkJiHgFeDcBa9876543210"


class FakeStore(dict):
    def get(self, k, d=""):
        return dict.get(self, k, d)

    def set(self, k, v):
        self[k] = v


class FakeGoogle:
    """Records every call; answers like the Docs/Sheets APIs."""

    def __init__(self):
        self.calls = []
        self.doc = {"documentId": DOC, "title": "Plan",
                    "body": {"content": [{"endIndex": 1, "sectionBreak": {}},
                                         {"endIndex": 7, "paragraph": {"elements": [{"textRun": {"content": "Hello\n"}}],
                                                                       "paragraphStyle": {"namedStyleType": "NORMAL_TEXT"}}}]}}
        self.fail = {}        # url part -> (status, body)

    def __call__(self, method, url, data=None, headers=None):
        body = json.loads(data) if data and not url.startswith(G.TOKEN_URL) else None
        self.calls.append((method, url, body))
        for part, ans in self.fail.items():
            if part in url:
                return ans[0], json.dumps(ans[1]).encode()
        if url.startswith(G.TOKEN_URL):
            return 200, json.dumps({"access_token": "fresh", "expires_in": 3600}).encode()
        if method == "POST" and url == G.DOCS:
            return 200, json.dumps({"documentId": DOC, "title": body["title"]}).encode()
        if method == "POST" and url.endswith(":batchUpdate"):
            reqs = body["requests"]
            if "replaceAllText" in reqs[0]:
                n = 2 if reqs[0]["replaceAllText"]["containsText"]["text"] == "Hello" else 0
                return 200, json.dumps({"replies": [{"replaceAllText": {"occurrencesChanged": n}}]}).encode()
            return 200, json.dumps({"replies": [{} for _ in reqs]}).encode()
        if method == "GET" and url.startswith(f"{G.DOCS}/{DOC}"):
            return 200, json.dumps(self.doc).encode()
        if method == "GET" and url.startswith(f"{G.SHEETS}/{SHEET}?"):
            return 200, json.dumps({"sheets": [{"properties": {"title": "Expenses"}},
                                               {"properties": {"title": "Notes"}}]}).encode()
        if method == "GET" and "/values/" in url:
            return 200, json.dumps({"range": "Expenses!A1:B2", "values": [["Date", "Amount"], ["1 Dec", "12"]]}).encode()
        if method == "POST" and ":append" in url:
            return 200, json.dumps({"updates": {"updatedRows": len(body["values"]),
                                                "updatedRange": "Expenses!A3:B3"}}).encode()
        if method == "PUT" and "/values/" in url:
            return 200, json.dumps({"updatedCells": sum(len(r) for r in body["values"]),
                                    "updatedRange": body["range"]}).encode()
        if method == "POST" and url == G.SHEETS:
            return 200, json.dumps({"spreadsheetId": SHEET,
                                    "spreadsheetUrl": f"https://docs.google.com/spreadsheets/d/{SHEET}/edit"}).encode()
        return 404, b'{"error": {"message": "not found"}}'


def store(scope=" ".join(G.SCOPES)):
    s = FakeStore()
    s.set(ig.meta_key("google"), json.dumps({"refresh_token": "rt", "expires_at": 0, "client_id": "c",
                                             "client_secret": "s", "token_endpoint": G.TOKEN_URL, "scope": scope}))
    return s


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp()) / "permits"
        permits.use_folder(self.dir)
        self.addCleanup(permits.use_folder, None)
        self.http = FakeGoogle()
        self.store = store()
        self.g = G.Google(G.Creds(self.store, self.http), self.http)
        self.server = G.build(G.SERVICES, self.g)

    def call(self, name, approve=True, **args):
        if approve:
            self.assertTrue(G.issue_permit("mcp__google__" + name, args))
        r = self.server.call(name, args)
        text = r["content"][0]["text"]
        return r.get("isError", False), (json.loads(text) if text.startswith("{") else text)

    def writes(self):
        return [c for c in self.http.calls if c[0] != "GET" and not c[1].startswith(G.TOKEN_URL)]


class Markdown(unittest.TestCase):
    def test_headings_bullets_bold(self):
        md = "# Plan\n\nSome **bold** and *soft* words\n\n- one\n  - nested **b**\n- two\n\n1. first\n2. second\n## End"
        reqs, text = G.md_requests(md, 1)
        self.assertEqual(text, "Plan\nSome bold and soft words\none\n\tnested b\ntwo\nfirst\nsecond\nEnd")
        self.assertEqual(reqs[0], {"insertText": {"location": {"index": 1}, "text": text}})
        styles = [(r["updateParagraphStyle"]["range"]["startIndex"], r["updateParagraphStyle"]["paragraphStyle"]
                   ["namedStyleType"]) for r in reqs if "updateParagraphStyle" in r]
        self.assertEqual(styles[0], (1, "HEADING_1"))
        self.assertEqual(styles[-1][1], "HEADING_2")
        bold = [r["updateTextStyle"]["range"] for r in reqs if "updateTextStyle" in r
                and r["updateTextStyle"]["textStyle"].get("bold") is True]
        self.assertEqual(text[bold[0]["startIndex"] - 1:bold[0]["endIndex"] - 1], "bold")
        self.assertEqual(text[bold[1]["startIndex"] - 1:bold[1]["endIndex"] - 1], "b")
        italic = [r for r in reqs if "updateTextStyle" in r and r["updateTextStyle"]["textStyle"].get("italic") is True]
        self.assertEqual(len(italic), 1)
        bullets = [r["createParagraphBullets"] for r in reqs if "createParagraphBullets" in r]
        self.assertEqual([b["bulletPreset"] for b in bullets], ["NUMBERED_DECIMAL_ALPHA_ROMAN",
                                                                 "BULLET_DISC_CIRCLE_SQUARE"])   # bottom up
        self.assertLess(bullets[0]["range"]["startIndex"], 99)
        self.assertGreater(bullets[0]["range"]["startIndex"], bullets[1]["range"]["endIndex"] - 1)
        # bullets come after every style request (they remove the nesting tabs and shift later text)
        last_style = max(i for i, r in enumerate(reqs) if "updateTextStyle" in r or "updateParagraphStyle" in r)
        self.assertLess(last_style, min(i for i, r in enumerate(reqs) if "createParagraphBullets" in r))

    def test_utf16_indexes_and_append_newline(self):
        reqs, text = G.md_requests("**😀 hi**", 10, lead_newline=True)
        self.assertEqual(text, "\n😀 hi")
        b = [r["updateTextStyle"]["range"] for r in reqs if "updateTextStyle" in r
             and r["updateTextStyle"]["textStyle"].get("bold") is True][0]
        self.assertEqual((b["startIndex"], b["endIndex"]), (11, 11 + 5))      # the emoji is 2 code units

    def test_code_fence_kept_and_empty_refused(self):
        _, text = G.md_requests("```\n# not a heading\n```", 1)
        self.assertEqual(text, "# not a heading")
        with self.assertRaises(Exception):
            G.md_requests("  \n\n", 1)

    def test_ids_from_links(self):
        self.assertEqual(G.doc_id(f"https://docs.google.com/document/d/{DOC}/edit#heading=h.1"), DOC)
        self.assertEqual(G.sheet_id(f"https://docs.google.com/spreadsheets/u/0/d/{SHEET}/edit?gid=0"), SHEET)
        self.assertEqual(G.doc_id(DOC), DOC)
        with self.assertRaises(Exception):
            G.doc_id("my plan doc")

    def test_doc_text(self):
        d = {"lists": {"L": {"listProperties": {"nestingLevels": [{"glyphType": "DECIMAL"}]}}},
             "body": {"content": [
                 {"paragraph": {"elements": [{"textRun": {"content": "Title\n"}}],
                                "paragraphStyle": {"namedStyleType": "HEADING_2"}}},
                 {"paragraph": {"elements": [{"textRun": {"content": "item\n"}}], "bullet": {"listId": "L"}}},
                 {"table": {"tableRows": [{"tableCells": [
                     {"content": [{"paragraph": {"elements": [{"textRun": {"content": "a\n"}}]}}]},
                     {"content": [{"paragraph": {"elements": [{"textRun": {"content": "b\n"}}]}}]}]}]}}]}}
        self.assertEqual(G.doc_text(d), "## Title\n1. item\na | b")


class Docs(Base):
    def test_create_with_markdown(self):
        err, out = self.call("docs_create", title="Plan", markdown="# Plan\n- one")
        self.assertFalse(err, out)
        self.assertEqual(out["id"], DOC)
        self.assertIn(f"/document/d/{DOC}/edit", out["url"])
        posts = self.writes()
        self.assertEqual(posts[0][2], {"title": "Plan"})
        self.assertTrue(posts[1][1].endswith(f"{DOC}:batchUpdate"))
        self.assertEqual(posts[1][2]["requests"][0]["insertText"]["location"]["index"], 1)

    def test_read(self):
        err, out = self.call("docs_read", approve=False, id=f"https://docs.google.com/document/d/{DOC}/edit")
        self.assertFalse(err, out)
        self.assertEqual((out["title"], out["text"]), ("Plan", "Hello"))
        self.assertEqual(self.writes(), [])

    def test_append_goes_before_the_last_newline(self):
        err, out = self.call("docs_append", id=DOC, markdown="**More**")
        self.assertFalse(err, out)
        ins = self.writes()[-1][2]["requests"][0]["insertText"]
        self.assertEqual(ins, {"location": {"index": 6}, "text": "\nMore"})

    def test_replace(self):
        err, out = self.call("docs_replace_text", id=DOC, find="Hello", replace="Hi")
        self.assertEqual((err, out["replaced"]), (False, 2))
        err, out = self.call("docs_replace_text", id=DOC, find="Nope", replace="x")
        self.assertEqual(out["replaced"], 0)
        self.assertIn("nothing changed", out["note"])


class Sheets(Base):
    def test_read_whole_first_tab(self):
        err, out = self.call("sheets_read", approve=False, id=f"https://docs.google.com/spreadsheets/d/{SHEET}/edit")
        self.assertFalse(err, out)
        self.assertEqual(out["tabs"], ["Expenses", "Notes"])
        self.assertEqual(out["rows"][1], ["1 Dec", "12"])
        url = [c[1] for c in self.http.calls if "/values/" in c[1]][0]
        self.assertIn("/values/" + urllib.parse.quote("'Expenses'", safe=""), url)

    def test_append_update_create(self):
        err, out = self.call("sheets_append", id=SHEET, range="Expenses!A:B", rows=[["2 Dec", 7.5]])
        self.assertFalse(err, out)
        self.assertEqual(out["appended_rows"], 1)
        m, url, body = self.writes()[-1]
        self.assertIn(":append?", url)
        self.assertIn("valueInputOption=USER_ENTERED", url)
        self.assertEqual(body, {"values": [["2 Dec", 7.5]]})
        err, out = self.call("sheets_update", id=SHEET, range="Expenses!B2", rows=["13"])   # a flat list = one row
        self.assertEqual((err, out["updated_cells"]), (False, 1))
        self.assertEqual(self.writes()[-1][0], "PUT")
        err, out = self.call("sheets_create", title="Budget")
        self.assertEqual((err, out["id"]), (False, SHEET))

    def test_bad_rows(self):
        err, out = self.call("sheets_append", id=SHEET, range="A1", rows=[])
        self.assertTrue(err)
        self.assertIn("rows", out)


class PermitGate(Base):
    def test_no_permit_no_write(self):
        err, out = self.call("docs_create", approve=False, title="Plan")
        self.assertTrue(err)
        self.assertIn("Nothing was written", out)
        self.assertEqual(self.writes(), [])

    def test_permit_is_for_exact_content_and_once(self):
        G.issue_permit("mcp__google__docs_append", {"id": DOC, "markdown": "approved text"})
        err, out = self.call("docs_append", approve=False, id=DOC, markdown="other text")
        self.assertTrue(err)                                          # changed text: no permit
        err, out = self.call("docs_append", approve=False, id=DOC, markdown="approved text")
        self.assertFalse(err, out)
        err, out = self.call("docs_append", approve=False, id=DOC, markdown="approved text")
        self.assertTrue(err)                                          # used once already
        self.assertIn("a few minutes ago", out)
        self.assertEqual(len([w for w in self.writes() if w[1].endswith(":batchUpdate")]), 1)

    def test_failed_before_writing_gives_the_permit_back(self):
        self.http.fail = {"/values/": (500, {"error": {"message": "backend error"}})}
        args = {"id": SHEET, "range": "A1", "rows": [["x"]]}
        err, out = self.call("sheets_update", **args)
        self.assertTrue(err)
        self.http.fail = {}
        err, out = self.call("sheets_update", approve=False, **args)   # the same approval still works
        self.assertFalse(err, out)

    def test_names(self):
        self.assertEqual(G.gated("mcp__google__sheets_append"), "sheets_append")
        self.assertEqual(G.gated("google.docs_create"), "docs_create")
        self.assertIsNone(G.gated("mcp__google__docs_read"))
        self.assertIsNone(G.gated("mcp__notion__docs_create"))
        self.assertFalse(G.issue_permit("mcp__google__gmail_search", {}))
        for t in G.WRITE_TOOLS:
            self.assertFalse(self.server.tools[t]["spec"]["annotations"]["readOnlyHint"])
        self.assertTrue(self.server.tools["docs_read"]["spec"]["annotations"]["readOnlyHint"])


class Reconsent(unittest.TestCase):
    def test_old_sign_in_is_asked_to_sign_in_again(self):
        old = " ".join(s for s in G.SCOPES if s not in (G.DOCS_SCOPE, G.SHEETS_SCOPE))
        http = FakeGoogle()
        g = G.Google(G.Creds(store(old), http), http)
        r = G.build(("docs", "sheets"), g).call("docs_read", {"id": DOC})
        self.assertTrue(r["isError"])
        self.assertIn("Sign in again", r["content"][0]["text"])
        self.assertEqual([c for c in http.calls if "docs.googleapis" in c[1]], [])      # no call made
        self.assertEqual(ig.google_missing_scopes({"scope": old}), [G.DOCS_SCOPE, G.SHEETS_SCOPE])
        self.assertEqual(ig.google_missing_scopes({"scope": " ".join(G.SCOPES)}), [])
        self.assertEqual(ig.google_missing_scopes({}), [])

    def test_403_insufficient_scope_reads_as_sign_in_again(self):
        http = FakeGoogle()
        http.fail = {"sheets.googleapis": (403, {"error": {"message": "Request had insufficient authentication "
                                                                      "scopes."}})}
        g = G.Google(G.Creds(store(""), http), http)
        r = G.build(("sheets",), g).call("sheets_read", {"id": SHEET, "range": "A1"})
        self.assertIn("Sign in again", r["content"][0]["text"])

    def test_integrations_row_says_sign_in_again(self):
        class App:
            cfg = {"jobs": {"connections": []}}

            def save_config(self):
                pass
        m = ig.IntegrationManager(App(), catalog=ig.load_catalog(None), store=ig.DictSecrets())
        m.conns.append({"name": "google", "integration": "google", "enabled": True})
        old = " ".join(s for s in G.SCOPES if s != G.DOCS_SCOPE)
        m.store.set(ig.token_key("google"), "tok")
        m.store.set(ig.meta_key("google"), json.dumps({"refresh_token": "rt", "scope": old}))
        self.assertEqual(m.status("google"), "needs_more_access")
        m.store.set(ig.meta_key("google"), json.dumps({"refresh_token": "rt", "scope": " ".join(G.SCOPES)}))
        self.assertEqual(m.status("google"), "connected")
        steps = " ".join(ig.GOOGLE_SETUP)
        self.assertIn("Google Docs API", steps)
        self.assertIn("Google Sheets API", steps)


class Issuers(unittest.TestCase):
    """Who issues the permits: the live approval card (sister jobs) and use_api (spoken turns)."""

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        permits.use_folder(self.dir / "permits")
        self.addCleanup(permits.use_folder, None)

    def test_live_approval_allow_issues_one_permit_and_never_always(self):
        class Cards:
            def __init__(self):
                self.cards = []

            def request_async(self, title, detail, allow_label="Allow", can_always=True, live=None):
                done, box = threading.Event(), {"r": "always"}
                self.cards.append({"detail": detail, "canAlways": can_always})
                done.set()
                return "c1", done, box

            def close_card(self, *a):
                pass

        class App:
            consents = Cards()

            def earcon(self, *a):
                pass
        app = App()
        rules = la.Rules(self.dir / "rules.json")
        b = la.Broker(app, rules)
        inp = {"id": DOC, "markdown": "# Notes"}
        payload, how = b.decide({"id": "j1"}, {"key": "maia", "name": "Maia"},
                                {"request_id": "r1", "tool": "mcp__google__docs_append", "input": inp})
        self.assertEqual(payload["response"]["response"]["behavior"], "allow")
        self.assertFalse(app.consents.cards[0]["canAlways"])
        self.assertIn("# Notes", app.consents.cards[0]["detail"])           # the exact content on the card
        self.assertIsNone(rules.get("maia", "mcp__google__docs_append"))   # "always" was not stored
        self.assertTrue(permits.consume("google.docs_append", inp))
        self.assertFalse(permits.consume("google.docs_append", inp))
        # a read never needs a permit and an ordinary tool keeps its "always"
        b.decide({"id": "j1"}, {"key": "maia"}, {"request_id": "r2", "tool": "mcp__notion__create_page",
                                                 "input": {"t": 1}})
        self.assertEqual(rules.get("maia", "mcp__notion__create_page"), "always")

    def test_use_api_issues_a_permit_for_google_writes(self):
        from merope import capabilities as C
        caps = C.Capabilities.__new__(C.Capabilities)
        seen = []
        caps.call = lambda server, tool, a: seen.append((server, tool, a)) or "OK"
        caps.use({"server": "google", "tool": "sheets_append", "args": {"id": SHEET, "range": "A1", "rows": [[1]]}})
        self.assertTrue(permits.consume("google.sheets_append", {"id": SHEET, "range": "A1", "rows": [[1]]}))
        caps.use({"server": "google", "tool": "gmail_search", "args": {"query": "x"}})
        self.assertEqual(len(seen), 2)

    def test_live_jobs_always_ask_for_google_writes(self):
        cmd = jobs_core.build_command("claude", "p", model="sonnet", folder="f", tools=["Read", "mcp__google"],
                                      system="s", permission_mode="auto", live=True)
        rules = json.loads(cmd[cmd.index("--settings") + 1])["permissions"]["ask"]
        self.assertIn("mcp__google__docs_create", rules)
        self.assertNotIn("mcp__google__docs_read", rules)
        old = jobs_core.build_command("claude", "p", model="sonnet", folder="f", tools=["Read"], system="s")
        self.assertNotIn("--settings", old)


if __name__ == "__main__":
    unittest.main()
