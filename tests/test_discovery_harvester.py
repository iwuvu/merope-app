"""Free raw registry harvester (merope/discovery/registry_harvester.py): README parsers, launch-command extraction,
24 h cache with revalidation and stale fallback, free GitHub search, quick_search ranking. No network: fixtures.

    PYTHONIOENCODING=utf-8 .venv/Scripts/python.exe -m unittest tests.test_discovery_harvester
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from merope.discovery import _http  # noqa: E402
from merope.discovery import registry_harvester as H  # noqa: E402

FX = Path(__file__).parent / "fixtures"


def fx(name: str) -> str:
    return (FX / name).read_text(encoding="utf-8")


class FakeFetch:
    """url -> Resp; records calls (url, headers)."""

    def __init__(self, routes: dict):
        self.routes, self.calls = routes, []

    def __call__(self, url, headers=None, timeout=30.0):
        self.calls.append((url, dict(headers or {})))
        for prefix, resp in self.routes.items():
            if url.startswith(prefix):
                return resp(url, headers) if callable(resp) else resp
        return _http.Resp(404, b"", {}, "HTTP 404")


def ok(text: str, headers=None) -> _http.Resp:
    return _http.Resp(200, text.encode("utf-8"), headers or {})


def raw_routes():
    return {H.URLS["awesome"]: ok(fx("discovery_awesome.md"), {"etag": '"a1"'}),
            H.URLS["servers"]: ok(fx("discovery_servers.md")),
            H.URLS["public_apis"]: ok(fx("discovery_public_apis.md"))}


class ParseAwesome(unittest.TestCase):
    def test_entries_tags_and_launch(self):
        rows = H.parse_awesome(fx("discovery_awesome.md"))
        names = [r["name"] for r in rows]
        self.assertEqual(names, ["microsoft/playwright-mcp", "acme/cloud-browser", "pyuser/browser-tools",
                                 "chigwell/telegram-mcp", "csharp/dotnet-chat"])   # Frameworks section skipped
        pw = rows[0]
        self.assertTrue(pw["official"] and pw["is_local_free"] and not pw["is_remote"])
        self.assertEqual(pw["language"], "typescript")
        self.assertEqual(pw["os_support"], ["macos", "windows", "linux"])
        self.assertEqual(pw["category"], "Browser Automation")
        self.assertEqual((pw["owner"], pw["repo"]), ("microsoft", "playwright-mcp"))
        self.assertTrue(pw["description"].startswith("Browser automation"))
        self.assertEqual(pw["launch"][0]["text"], "npx -y @playwright/mcp@latest")
        cloud = rows[1]
        self.assertTrue(cloud["is_remote"] and not cloud["is_local_free"])
        self.assertEqual(rows[2]["launch"][0]["text"], "uvx browser-tools-mcp")     # en-dash separator handled
        self.assertEqual(rows[4]["language"], "csharp")                              # #️⃣ keycap emoji
        self.assertEqual(rows[3]["category"], "Communication")


class ParseServersAndApis(unittest.TestCase):
    def test_reference_servers(self):
        rows = {r["name"]: r for r in H.parse_servers_readme(fx("discovery_servers.md"))}
        self.assertEqual(set(rows), {"Everything", "Git", "Memory", "Puppeteer"})
        self.assertEqual(rows["Memory"]["launch"][0]["text"], "npx -y @modelcontextprotocol/server-memory")
        self.assertEqual(rows["Git"]["launch"][0]["text"], "uvx mcp-server-git")
        self.assertEqual(rows["Everything"]["launch"], [])           # never guessed
        self.assertTrue(rows["Everything"]["repo_url"].endswith("/servers/tree/main/src/everything"))
        self.assertTrue(rows["Puppeteer"]["archived"] and not rows["Puppeteer"]["is_local_free"])
        self.assertTrue(all(r["official"] for r in rows.values()))

    def test_public_apis_tables(self):
        apis, mcps = H.parse_public_apis(fx("discovery_public_apis.md"))
        by = {a["name"]: a for a in apis}
        self.assertEqual(set(by), {"Cat Facts", "Cats", "Telegram Bot", "Telegram MTProto", "Weird"})  # promo skipped
        self.assertEqual(by["Cat Facts"], {"name": "Cat Facts", "category": "Animals", "auth": "none", "https": True,
                                           "cors": "yes", "url": "https://catfact.ninja/",
                                           "description": "Random cat facts"})
        self.assertEqual(by["Cats"]["auth"], "apiKey")
        self.assertEqual(by["Telegram MTProto"]["auth"], "OAuth")
        self.assertEqual(by["Weird"]["auth"], "other")
        self.assertFalse(by["Weird"]["https"])
        m = {x["name"]: x for x in mcps}
        self.assertTrue(m["12happy"]["is_local_free"] and not m["12happy"]["is_remote"])
        self.assertTrue(m["aamio"]["is_remote"] and not m["aamio"]["is_local_free"])
        self.assertEqual(m["12happy"]["owner"], "12happyhq")


class LaunchCommands(unittest.TestCase):
    def test_readme_extraction(self):
        cmds = H.extract_launch_commands(fx("discovery_repo_readme.md"))
        texts = [c["text"] for c in cmds]
        self.assertIn("uvx telegram-mcp --session-dir ~/.tg", texts)
        self.assertIn("npx -y telegram-mcp-node", texts)          # cmd /c npx JSON block unwrapped
        self.assertIn("docker run -i --rm -e TG_API_ID -e TG_API_HASH ghcr.io/chigwell/telegram-mcp:latest", texts)
        self.assertEqual(cmds[-1]["kind"], "oci")                  # docker last
        self.assertFalse(any("your-package" in t for t in texts))  # placeholders refused
        docker = [c for c in cmds if c["kind"] == "oci"][0]
        self.assertEqual(docker["package"], "ghcr.io/chigwell/telegram-mcp:latest")

    def test_setup_calls_last_and_generic_tools_dropped(self):
        text = ("First `npx -y @chaindead/telegram-mcp auth --api-id 1`, then run `npx -y @chaindead/telegram-mcp`.\n"
                "Skills: `npx -y skills add lightpanda-io/agent-skill`; debug with "
                "`npx @modelcontextprotocol/inspector uvx my-srv`; `uvx pip install x`")
        texts = [c["text"] for c in H.extract_launch_commands(text)]
        self.assertEqual(texts[0], "npx -y @chaindead/telegram-mcp")
        self.assertEqual(texts[-1], "npx -y @chaindead/telegram-mcp auth --api-id 1")
        self.assertFalse(any("skills" in t or "inspector" in t or "pip" in t for t in texts))

    def test_continuations_detached_docker_and_setup_exes(self):
        text = ("```sh\nuvx --from fast-mcp-telegram fast-mcp-telegram-setup \\\n  --api-id 1\n```\n"
                "```sh\nuvx --from fast-mcp-telegram fast-mcp-telegram\n```\n"
                "`docker run -d --name lp -p 9222:9222 lightpanda/browser:latest`")
        cmds = H.extract_launch_commands(text)
        self.assertEqual([c["text"] for c in cmds], ["uvx --from fast-mcp-telegram fast-mcp-telegram",
                                                     "uvx --from fast-mcp-telegram fast-mcp-telegram-setup --api-id 1"])

    def test_npx_without_y_gets_y(self):
        self.assertEqual(H.extract_launch_commands("start: `npx @scope/srv --port 1`")[0]["args"],
                         ["-y", "@scope/srv", "--port", "1"])


class Cache(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Path(self.tmp.name)

    def tearDown(self):
        H.close_indexes()
        self.tmp.cleanup()

    def test_ttl_revalidate_and_stale(self):
        t = [1000.0]
        f = FakeFetch({"https://x/": ok("v1", {"etag": '"e1"', "last-modified": "Mon"})})
        r = H.fetch_cached("k", "https://x/r", cdir=self.d, fetch=f, now=lambda: t[0])
        self.assertEqual((r["status"], r["text"]), ("fresh", "v1"))
        self.assertEqual(f.calls[0][1]["User-Agent"], H.UA)        # generic UA, nothing personal
        t[0] += 3600
        self.assertEqual(H.fetch_cached("k", "https://x/r", cdir=self.d, fetch=f, now=lambda: t[0])["status"], "cached")
        self.assertEqual(len(f.calls), 1)
        t[0] += H.TTL
        f.routes = {"https://x/": _http.Resp(304)}
        r = H.fetch_cached("k", "https://x/r", cdir=self.d, fetch=f, now=lambda: t[0])
        self.assertEqual((r["status"], r["text"]), ("revalidated", "v1"))
        self.assertEqual(f.calls[-1][1].get("If-None-Match"), '"e1"')
        self.assertEqual(f.calls[-1][1].get("If-Modified-Since"), "Mon")
        f.routes = {"https://x/": _http.Resp(0, error="URLError: offline")}
        r = H.fetch_cached("k", "https://x/r", cdir=self.d, fetch=f, refresh=True, now=lambda: t[0])
        self.assertEqual((r["status"], r["text"]), ("stale", "v1"))
        r = H.fetch_cached("other", "https://x/o", cdir=self.d, fetch=f, now=lambda: t[0])
        self.assertEqual((r["status"], r["text"]), ("error", ""))

    def test_harvest_files_index_and_quick_search(self):
        rep = H.harvest(fetch=FakeFetch(raw_routes()), cdir=self.d)
        self.assertEqual(rep["mcp_total"], 5 + 4 + 2)
        self.assertEqual(rep["apis_total"], 5)
        self.assertEqual(rep["apis_no_auth"], 1)
        for name in ("mcp_servers.json", "public_apis.json", "index.db", "raw/awesome.md", "raw/awesome.meta.json"):
            self.assertTrue((self.d / name).exists(), name)
        self.assertEqual(len(json.loads((self.d / "public_apis.json").read_text(encoding="utf-8"))), 5)
        # second harvest inside the TTL: no network at all
        f2 = FakeFetch({})
        rep2 = H.harvest(fetch=f2, cdir=self.d)
        self.assertEqual(f2.calls, [])
        self.assertEqual(rep2["sources"]["awesome"]["status"], "cached")

        res = H.quick_search("browser", cdir=self.d)
        self.assertLess(res["ms"], 50)
        names = [r["name"] for r in res["results"]]
        self.assertEqual(res["results"][0]["group"], 0)            # 🏠 local first
        self.assertLess(names.index("microsoft/playwright-mcp"), names.index("acme/cloud-browser"))
        self.assertEqual(res["results"][-1]["name"], "acme/cloud-browser")   # ☁️ remote last
        pw = res["results"][names.index("microsoft/playwright-mcp")]
        self.assertEqual(pw["launch"], "npx -y @playwright/mcp@latest")
        self.assertEqual(pw["launch_source"], "readme-entry")

        tg = H.quick_search("telegram", cdir=self.d)["results"]
        kinds = [(r["kind"], r["group"]) for r in tg]
        self.assertEqual(kinds[0], ("mcp", 0))
        self.assertEqual(sorted(r["name"] for r in tg if r["kind"] == "api"), ["Telegram Bot", "Telegram MTProto"])
        self.assertTrue(all(r["group"] == 3 for r in tg if r["kind"] == "api"))     # key/OAuth APIs after MCP
        self.assertTrue(tg[0]["launch"].startswith(H.UNKNOWN_LAUNCH))    # no command in its entry, nothing cached

        cats = H.quick_search("cat", cdir=self.d)["results"]
        self.assertEqual([r["name"] for r in cats if r["kind"] == "api"][:2], ["Cat Facts", "Cats"])  # No-auth first


class GithubFree(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_search_and_readme_launch(self):
        f = FakeFetch({
            H.GITHUB_SEARCH: ok(fx("discovery_github_search.json")),
            "https://raw.githubusercontent.com/chigwell/telegram-mcp/main/README.md": _http.Resp(404),
            "https://raw.githubusercontent.com/chigwell/telegram-mcp/master/README.md": ok(fx("discovery_repo_readme.md")),
            "https://raw.githubusercontent.com/someone/tg-mcp/main/README.md": ok("no commands here"),
        })
        res = H.search_github_free("telegram", fetch=f, cdir=self.d)
        self.assertEqual(res["status"], "ok")
        url, hdr = f.calls[0]
        self.assertIn("q=telegram+mcp+server", url)
        self.assertIn("sort=stars", url)
        self.assertEqual(hdr["User-Agent"], H.UA)
        self.assertNotIn("Authorization", hdr)
        top = res["items"][0]
        self.assertEqual((top["repo"], top["stars"], top["license"]), ("chigwell/telegram-mcp", 900, "Apache-2.0"))
        self.assertEqual(top["launch"][0]["text"], "uvx telegram-mcp --session-dir ~/.tg")   # master fallback used
        self.assertEqual(res["items"][1]["launch"], [])
        n = len(f.calls)
        self.assertEqual(H.search_github_free("telegram", fetch=f, cdir=self.d)["status"], "cached")
        self.assertEqual(len(f.calls), n)
        self.assertEqual(H.cached_repo_launch("chigwell", "telegram-mcp", cdir=self.d)[0]["package"], "telegram-mcp")

    def test_rate_limited_is_graceful(self):
        f = FakeFetch({H.GITHUB_SEARCH: _http.Resp(403, b'{"message":"API rate limit exceeded"}',
                                                    {"x-ratelimit-remaining": "0", "x-ratelimit-reset": "1765000000"})})
        res = H.search_github_free("slack", fetch=f, cdir=self.d)
        self.assertEqual(res["status"], "rate_limited")
        self.assertEqual(res["items"], [])
        self.assertIn("60/h", res["error"])


if __name__ == "__main__":
    unittest.main()
