"""The v1.6.0-v1.6.4 feature checklist (CLAUDE.md §3): every feature has a verb-first palette action with a valid
[Tier 1-4] badge and human halo step words, palette.run sends the right words or opens the Ask bar, and the update
digest has a summary, permissions and a "Try This Now" for each release.

    .venv\\Scripts\\python -m unittest tests.test_palette_actions -v
"""
import json
import os
import re
import secrets
import shutil
import sys
import tempfile
import threading
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ["MEROPE_NO_MOTOR"] = "1"

from websockets.sync.client import connect  # noqa: E402

from merope import orchestrator, palette_features as pf, step_words  # noqa: E402
from merope.ui.chat import tool_label  # noqa: E402

SPEC_KEYS = {"action_id", "verb", "label", "shortcut", "tier_badge", "group"}


class CatalogTests(unittest.TestCase):
    def test_every_listed_feature_has_an_action(self):
        have = {a["feature"] for a in pf.FEATURES}
        self.assertEqual(sorted(set(pf.CHECKLIST) - have), [])
        for f in ("meeting_start", "meeting_stop", "team_plan", "team_undo", "memory_review", "memory_undo",
                  "memory_import", "own_browser", "pair_extension", "update_channel", "watch_me", "mac_permissions"):
            self.assertIn(f, have)

    def test_ids_unique_and_tiers_valid(self):
        orch = orchestrator.Orchestrator(Path(tempfile.mkdtemp()), motor=False)
        acts = orch.palette_actions()
        ids = [a["action_id"] for a in acts]
        self.assertEqual(len(ids), len(set(ids)), [i for i in ids if ids.count(i) > 1])
        for a in pf.FEATURES:
            self.assertIn(a["action_id"], ids)
            self.assertLessEqual(SPEC_KEYS, set(a))
            self.assertIn(a["tier_badge"], (1, 2, 3, 4), a["action_id"])
            self.assertEqual(a["group"], "Merope")
            self.assertTrue(a["action_id"].startswith("merope."))
            self.assertTrue(a["verb"][:1].isupper() and len(a["verb"]) <= 40, a["verb"])
            # exactly one way to run: words to send, words to finish in the Ask bar, or the shell itself
            self.assertEqual(sum(bool(a.get(k)) for k in ("prompt", "prefill", "local")), 1, a["action_id"])
            self.assertRegex(a["since"], r"^1\.6\.[0-4]$")

    def test_verbs_named_in_the_brief(self):
        verbs = {a["verb"] for a in pf.FEATURES}
        for v in ("Take meeting notes", "Watch me do it", "Make a team for…", "Review memory suggestions",
                  "Open Merope's browser", "Pair the Chrome extension", "Switch update channel"):
            self.assertIn(v, verbs)

    def test_step_words_are_human(self):
        for a in pf.FEATURES:
            s = a["step"]
            self.assertTrue(s and len(s) <= 80, a["action_id"])
            self.assertNotEqual(s, "Getting it done", a["feature"])     # every feature has its own words
            self.assertIsNone(re.search(r"[_{}\[\]]|merope\.|\bmcp\b", s), s)
        self.assertEqual(step_words.feature_step("meeting_start"), "Taking meeting notes")
        self.assertEqual(step_words.feature_step("nope"), "Getting it done")
        for tool in step_words.FEATURE_TOOLS:
            line, _ = tool_label(tool)
            self.assertNotIn("_", line)
            self.assertFalse(line.startswith("Used "), line)
        self.assertEqual(tool_label("propose_team")[0], "Planned a team")

    def test_tap_to_talk_shortcut_follows_config(self):
        tap = next(a for a in pf.actions({"hotkey": "right alt"}) if a["feature"] == "tap_to_talk")
        self.assertIn(tap["shortcut"], ("Right Alt", "Right Option"))
        self.assertEqual(pf.pretty_key("ctrl+alt+space", mac=False), "Ctrl+Alt+Space")

    def test_run_text(self):
        team = pf.BY_ID["merope.team"]
        self.assertEqual(pf.run_text(team, {}), "")
        self.assertEqual(pf.run_text(team, {"text": "plan a trip to Nizwa"}), "Make me a team to plan a trip to Nizwa")
        self.assertEqual(pf.run_text(team, {"text": "Make me a team to fix the bike"}), "Make me a team to fix the bike")
        self.assertEqual(pf.run_text(pf.BY_ID["merope.meeting_start"], {}), "Take notes of this meeting.")


class PaletteRunTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        cls.token = secrets.token_hex(8)     # made up per run
        ready, box = threading.Event(), {}

        def on_ready(port, server, orch):
            box.update(port=port, server=server, orch=orch)
            ready.set()
        threading.Thread(target=orchestrator.serve, kwargs={"port": 0, "token": cls.token, "data_dir": Path(cls.tmp),
                                                            "on_ready": on_ready}, daemon=True).start()
        assert ready.wait(20)
        cls.port, cls.server, cls.orch = box["port"], box["server"], box["orch"]
        cls.asked = []
        cls.orch.handlers["ask.send"] = lambda p: cls.asked.append(p["text"]) or {"queued": True}

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def _ws(self):
        ws = connect(f"ws://127.0.0.1:{self.port}")
        ws.send(json.dumps({"jsonrpc": "2.0", "id": 0, "method": "sys.hello",
                            "params": {"protocol_version": "1.1.0", "role": "shell", "token": self.token}}))
        json.loads(ws.recv(timeout=5))
        return ws

    def _call(self, ws, i, method, params=None, notes=None):
        ws.send(json.dumps({"jsonrpc": "2.0", "id": i, "method": method, "params": params or {}}))
        while True:
            m = json.loads(ws.recv(timeout=10))
            if m.get("id") == i:
                return m
            if notes is not None:
                notes.append(m)

    def test_listed_over_rpc(self):
        ws = self._ws()
        acts = self._call(ws, 1, "palette.list_actions")["result"]
        meet = next(a for a in acts if a["action_id"] == "merope.meeting_start")
        self.assertEqual((meet["verb"], meet["tier_badge"], meet["step"]), ("Take meeting notes", 1,
                                                                             "Taking meeting notes"))
        ws.close()

    def test_prompt_action_sends_words_and_a_human_step(self):
        ws, notes = self._ws(), []
        self.asked.clear()
        r = self._call(ws, 1, "palette.run", {"action_id": "merope.meeting_start"}, notes)["result"]
        self.assertEqual(r["step"], "Taking meeting notes")
        self.assertEqual(self.asked, ["Take notes of this meeting."])
        step = next(n["params"] for n in notes if n.get("method") == "tier.step")
        self.assertEqual(step, {"tier": 1, "step": 1, "of": 1, "label": "Taking meeting notes"})
        ws.close()

    def test_prefill_action_opens_the_ask_bar(self):
        ws = self._ws()
        self.asked.clear()
        r = self._call(ws, 1, "palette.run", {"action_id": "merope.team"})["result"]
        self.assertEqual((r["open"], r["prefill"]), ("ask", "Make me a team to "))
        self.assertEqual(self.asked, [])
        self._call(ws, 2, "palette.run", {"action_id": "merope.team", "params": {"text": "plan Eid lunch"}})
        self.assertEqual(self.asked, ["Make me a team to plan Eid lunch"])
        ws.close()

    def test_mac_check_returns_checks(self):
        ws = self._ws()
        r = self._call(ws, 1, "palette.run", {"action_id": "merope.mac_permissions"})["result"]
        self.assertTrue(all({"check", "ok"} <= set(c) for c in r["checks"]))
        ws.close()

    def test_inbox_when_merope_is_not_in_process(self):
        orch = orchestrator.Orchestrator(Path(tempfile.mkdtemp()), motor=False)
        orch.run_feature(pf.BY_ID["merope.memory_review"], {})
        line = (orch.data_dir / "inbox" / "palette_prompts.jsonl").read_text(encoding="utf-8").strip()
        self.assertEqual(json.loads(line), {"text": "Walk me through your memory suggestions."})


class DigestTests(unittest.TestCase):
    def setUp(self):
        d = json.loads((ROOT / "CHANGELOG_ONBOARDING.json").read_text(encoding="utf-8"))
        self.rel = {r["version"]: r for r in d["releases"]}

    def test_1_6_x_digests_complete(self):
        for v in ("1.6.0", "1.6.1", "1.6.2", "1.6.3", "1.6.4"):
            r = self.rel[v]
            self.assertEqual(len([s for s in re.split(r"[.!?](?:\s|$)", r["summary"]) if s.strip()]), 1, v)
            self.assertTrue(1 <= len(r["try_this_now"]) <= 4, v)
            self.assertTrue(r["highlights"], v)
            for p in r["permissions"]:
                self.assertRegex(p, r"^(windows|macos|os|motor|tool)\.[a-z0-9_]+$")
            for h in r["highlights"]:     # each feature line says what it needs ("No new permissions" included)
                self.assertRegex(h["text"], r"(?i)needs|permission")

    def test_1_6_4_browser_and_mac(self):
        r = self.rel["1.6.4"]
        self.assertIn("macos.screen_recording", r["permissions"])
        text = json.dumps(r).lower()
        for w in ("browser", "extension", "mac"):
            self.assertIn(w, text)


if __name__ == "__main__":
    unittest.main()
