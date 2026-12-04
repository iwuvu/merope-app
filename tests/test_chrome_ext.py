"""The Merope tab-group extension (apps/chrome-ext): Manifest V3, minimal permissions, no remote code, a local-only
connection, the cyan "Merope" tab group, and the same action set as browser_ext.EXT_OPS.

    PYTHONIOENCODING=utf-8 .venv\\Scripts\\python -m unittest tests.test_chrome_ext -v
"""
import json
import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from merope import browser_ext as X  # noqa: E402

EXT = Path(__file__).resolve().parents[1] / "apps" / "chrome-ext"
MANIFEST = json.loads((EXT / "manifest.json").read_text(encoding="utf-8"))
BG = (EXT / "background.js").read_text(encoding="utf-8")
POPUP_HTML = (EXT / "popup.html").read_text(encoding="utf-8")
POPUP_JS = (EXT / "popup.js").read_text(encoding="utf-8")
ALL_JS = BG + "\n" + POPUP_JS


class Manifest(unittest.TestCase):
    def test_mv3(self):
        self.assertEqual(MANIFEST["manifest_version"], 3)
        self.assertEqual(MANIFEST["name"], "Merope")
        self.assertRegex(MANIFEST["version"], r"^\d+\.\d+\.\d+$")
        self.assertEqual(MANIFEST["background"], {"service_worker": "background.js"})
        self.assertNotIn("persistent", MANIFEST["background"])

    def test_minimal_permissions(self):
        perms = set(MANIFEST.get("permissions") or [])
        self.assertTrue({"tabs", "tabGroups", "activeTab", "scripting"} <= perms)
        self.assertTrue(perms <= {"tabs", "tabGroups", "activeTab", "scripting", "storage"}, perms)
        for key in ("host_permissions", "optional_host_permissions", "optional_permissions", "content_scripts",
                    "externally_connectable", "web_accessible_resources", "declarative_net_request",
                    "update_url", "key", "oauth2"):
            self.assertNotIn(key, MANIFEST, key)
        for bad in ("<all_urls>", "debugger", "cookies", "webRequest", "history", "nativeMessaging", "downloads",
                    "clipboardRead", "management", "proxy"):
            self.assertNotIn(bad, json.dumps(MANIFEST), bad)

    def test_csp_no_remote_code(self):
        csp = MANIFEST["content_security_policy"]["extension_pages"]
        self.assertIn("script-src 'self'", csp)
        self.assertNotIn("unsafe-eval", csp)
        self.assertNotIn("unsafe-inline", csp)
        self.assertNotRegex(csp, r"https?://")
        self.assertIn("connect-src ws://127.0.0.1:*", csp)
        self.assertNotIn("sandbox", MANIFEST.get("content_security_policy", {}))

    def test_files_exist_and_load_only_local_scripts(self):
        self.assertTrue((EXT / MANIFEST["background"]["service_worker"]).is_file())
        self.assertTrue((EXT / MANIFEST["action"]["default_popup"]).is_file())
        srcs = re.findall(r'(?:src|href)="([^"]+)"', POPUP_HTML)
        self.assertTrue(srcs)
        for s in srcs:
            self.assertNotRegex(s, r"^(https?:)?//", s)
            self.assertTrue((EXT / s).is_file(), s)
        self.assertNotRegex(POPUP_HTML, r"<script>(?!</script>)")      # no inline script (MV3 refuses it anyway)
        self.assertNotRegex(POPUP_HTML, r"\son[a-z]+=")                 # no inline handlers

    def test_no_eval_or_remote_fetch(self):
        for pat in (r"\beval\s*\(", r"new\s+Function\s*\(", r"importScripts\s*\(", r"\bfetch\s*\(",
                    r"XMLHttpRequest", r"setTimeout\s*\(\s*['\"]", r"innerHTML\s*=", r"https?://(?!127\.0\.0\.1)"):
            self.assertNotRegex(ALL_JS, pat, pat)

    def test_talks_only_to_localhost(self):
        urls = re.findall(r"ws://[^'\"`]+", ALL_JS)
        self.assertTrue(urls)
        self.assertTrue(all(u.startswith("ws://127.0.0.1:") for u in urls), urls)
        self.assertIn(X.PATH, BG)

    def test_merope_tab_group_is_cyan(self):
        self.assertRegex(BG, r"title:\s*'Merope'")
        self.assertRegex(BG, r"color:\s*'cyan'")
        self.assertIn("chrome.tabs.group(", BG)
        self.assertIn("chrome.tabGroups.update(", BG)

    def test_same_action_set_as_merope(self):
        m = re.search(r"const OPS = \[([^\]]+)\]", BG)
        ops = re.findall(r"'([a-z_]+)'", m.group(1))
        self.assertEqual(tuple(ops), X.EXT_OPS)
        for forbidden in ("evaluate", "cookies", "upload", "screenshot", "download"):
            self.assertNotIn(forbidden, ops)

    def test_scripting_only_on_handed_over_tabs(self):
        self.assertIn("granted.indexOf(s.current) < 0", BG)
        self.assertEqual(len(re.findall(r"chrome\.scripting\.executeScript", BG)), 2)
        self.assertIn("sender.id !== chrome.runtime.id", BG)

    def test_secret_fields_refused_in_the_page(self):
        self.assertIn("this is yours to type", BG)
        self.assertIn("i.type === 'password'", BG)

    def test_pairing_hello_carries_code_or_token(self):
        self.assertIn("type: 'hello'", BG)
        self.assertIn("{ code: code }", BG)
        self.assertIn("{ token: got.token }", BG)


if __name__ == "__main__":
    unittest.main()
