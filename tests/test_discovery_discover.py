"""discover() pipeline (merope/discovery/discover.py): local cache search, unofficial catalog match, free GitHub
fallback with README launch commands, synth suggestion, ranked routes, result file. No network (fake fetch).

    PYTHONIOENCODING=utf-8 .venv/Scripts/python.exe -m unittest tests.test_discovery_discover
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from merope.discovery import _http  # noqa: E402
from merope.discovery import discover as D  # noqa: E402
from merope.discovery import registry_harvester as H  # noqa: E402
from tests.test_discovery_harvester import FakeFetch, fx, ok, raw_routes  # noqa: E402

CATALOG = """
apps:
  - app: WhatsApp
    aliases: [whatsapp desktop]
    category: messaging
    platforms: [windows, macos, web]
    tier1:
      - {name: Baileys, repo: WhiskeySockets/Baileys, kind: unofficial_api}
    tier2_mcp:
      - {name: whatsapp-mcp, repo: lharries/whatsapp-mcp}
    os_native:
      - {scheme: "whatsapp://send?phone={phone}&text={text}"}
    recommended: tier1
  - app: Spotify
    category: music
    platforms: [windows, macos]
    tier1: [spotify web api]
"""


class Discover(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.cdir = self.root / "cache"
        self.cat = self.root / "unofficial_apis.yaml"
        self.cat.write_text(CATALOG, encoding="utf-8")
        H.harvest(fetch=FakeFetch(raw_routes()), cdir=self.cdir)

    def tearDown(self):
        H.close_indexes()
        self.tmp.cleanup()

    def run_discover(self, target, **kw):
        kw.setdefault("offline", True)
        return D.discover(target, catalog_path=self.cat, data_dir=self.root / "data", cdir=self.cdir, **kw)

    def test_offline_catalog_and_cache(self):
        res = self.run_discover("whatsapp")
        self.assertEqual([a["app"] for a in res["unofficial"]], ["WhatsApp"])
        self.assertEqual(res["github"], [])
        self.assertEqual(res["github_status"], "skipped (offline)")
        kinds = [r["kind"] for r in res["ranked_routes"]]
        self.assertEqual(kinds[:4], ["recommended", "unofficial_api", "os_native", "mcp_catalog"])
        self.assertEqual(res["ranked_routes"][1]["ref"], "Baileys")
        self.assertEqual(kinds[-1], "synth")
        self.assertEqual(res["synth_suggestion"]["engine"], "api-anything")      # "web" platform -> website route
        saved = json.loads(Path(res["path"]).read_text(encoding="utf-8"))
        self.assertEqual(saved["target"], "whatsapp")
        self.assertTrue(res["path"].endswith("whatsapp.json"))

    def test_local_results_first_then_apis_remote_last(self):
        res = self.run_discover("browser")
        self.assertLess(res["search_ms"], 50)
        groups = [r["group"] for r in res["results"]]
        self.assertEqual(groups, sorted(groups))
        routes = res["ranked_routes"]
        self.assertEqual(routes[0]["launch"], "npx -y @playwright/mcp@latest")
        remote = [r for r in routes if r["kind"] == "mcp_remote"]
        self.assertEqual(len(remote), 1)
        self.assertGreater(routes.index(remote[0]), max(i for i, r in enumerate(routes) if r["kind"] == "mcp"))
        self.assertEqual(self.run_discover("Spotify desktop")["synth_suggestion"]["engine"], "mitmproxy")
        self.assertEqual(self.run_discover("example.com")["synth_suggestion"]["kind"], "website")

    def test_online_readme_enrich_and_github_fallback(self):
        routes = {
            "https://raw.githubusercontent.com/chigwell/telegram-mcp/main/README.md": ok(fx("discovery_repo_readme.md")),
            H.GITHUB_SEARCH: ok(fx("discovery_github_search.json")),
            "https://raw.githubusercontent.com/someone/tg-mcp/": _http.Resp(404),
        }
        res = self.run_discover("telegram", offline=False, fetch=FakeFetch(routes))
        tg = [r for r in res["mcp"] if r["name"] == "chigwell/telegram-mcp"][0]
        self.assertEqual((tg["launch"], tg["launch_source"]), ("uvx telegram-mcp --session-dir ~/.tg", "github-readme"))
        self.assertEqual(res["github"], [])                       # cache had a local hit: no search spent
        # nothing in the cache -> unauthenticated GitHub search (README commands for the top match)
        res2 = self.run_discover("zzqxv", offline=False, fetch=FakeFetch(routes))
        self.assertEqual(res2["github"][0]["repo"], "chigwell/telegram-mcp")
        gh = [r for r in res2["ranked_routes"] if r["kind"] == "github_mcp"][0]
        self.assertEqual(gh["launch"], "uvx telegram-mcp --session-dir ~/.tg")

    def test_gh_cli_only_when_rest_fails(self):
        class P:
            returncode = 0
            stdout = json.dumps([{"fullName": "a/b", "description": "d", "stargazersCount": 3,
                                  "updatedAt": "2026-01-01", "licenseInfo": {"key": "mit"}, "url": "u"}])

        limited = FakeFetch({H.GITHUB_SEARCH: _http.Resp(403, b"rate limit", {"x-ratelimit-remaining": "0"})})
        res = self.run_discover("zzqxv", offline=False, fetch=limited, gh_runner=lambda *a, **k: P())
        self.assertEqual(res["github"][0]["repo"], "a/b")
        self.assertIn("rate_limited", res["github_status"])

    def test_missing_catalog_is_empty(self):
        self.assertEqual(D.load_catalog(self.root / "absent.yaml"), [])
        self.assertEqual(D.match_catalog("whatsapp", []), [])


if __name__ == "__main__":
    unittest.main()
