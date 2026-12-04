"""Update channels and feed controls, with fake feeds and clocks (no network).

    .venv\\Scripts\\python -m unittest tests.test_channels -v
"""
import hashlib
import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from merope import updater  # noqa: E402

spec = importlib.util.spec_from_file_location("release_feed", ROOT / "scripts" / "release_feed.py")
rf = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rf)

DAY = 86400
NOW = 2_000_000_000


def entry(v, sha, epoch):
    return {"version": v, "sha": sha, "epoch": epoch, "bundle": f"update/{v}/merope.tar.gz", "sha256": "ab" * 32}


def feed(stable=None, beta=None, **kw):
    f = {}
    if stable:
        f.update(stable)
    f["channels"] = {k: v for k, v in (("stable", stable), ("beta", beta)) if v}
    f.update(kw)
    return f


S1 = entry("v1.6.1", "s1" * 20, NOW - 10 * DAY)
S2 = entry("v1.6.2", "s2" * 20, NOW - 3 * DAY)
B3 = entry("v1.6.3", "b3" * 20, NOW - 1 * DAY)


class Pick(unittest.TestCase):
    def pick(self, f, channel="stable", cur=S1, bad=(), now=NOW):
        return updater.pick_release(f, channel, cur["sha"], cur["epoch"], cur["version"], bad, now)

    def test_stable_ignores_beta(self):
        p = self.pick(feed(S2, B3), "stable")
        self.assertEqual(p["entry"]["version"], "v1.6.2")
        self.assertEqual(p["behind"], 1)

    def test_beta_takes_the_newer(self):
        self.assertEqual(self.pick(feed(S2, B3), "beta")["entry"]["version"], "v1.6.3")
        # stable newer than beta (a straight-to-stable fix): beta copies take it too
        self.assertEqual(self.pick(feed(S2, entry("v1.6.0b", "x" * 40, NOW - 20 * DAY)), "beta")["entry"]["version"],
                         "v1.6.2")

    def test_old_feed_without_channels_is_stable(self):
        old = dict(S2)
        self.assertEqual(self.pick(old, "beta")["entry"]["version"], "v1.6.2")
        self.assertEqual(self.pick(old, "stable")["entry"]["version"], "v1.6.2")

    def test_up_to_date(self):
        p = self.pick(feed(S2, B3), "stable", cur=S2)
        self.assertEqual(p["behind"], 0)

    def test_withdrawn_is_never_installed(self):
        p = self.pick(feed(S2, B3, withdrawn=["v1.6.3"]), "beta")
        self.assertEqual(p["entry"]["version"], "v1.6.2")
        p = self.pick(feed(S2, B3, withdrawn=["1.6.3", "v1.6.2"]), "beta")
        self.assertIsNone(p["entry"])
        self.assertEqual(p["behind"], 0)

    def test_withdrawn_by_sha_prefix(self):
        p = self.pick(feed(S2, B3, withdrawn=[B3["sha"][:7]]), "beta")
        self.assertEqual(p["entry"]["version"], "v1.6.2")

    def test_running_a_withdrawn_build_moves_to_the_newest_good_one(self):
        # running beta 1.6.3, which is withdrawn: offered 1.6.2 even though it is older, and it is forced
        p = self.pick(feed(S2, B3, withdrawn=["v1.6.3"]), "beta", cur=B3)
        self.assertEqual(p["entry"]["version"], "v1.6.2")
        self.assertEqual(p["behind"], 1)
        self.assertTrue(p["forced"])
        self.assertTrue(p["current_withdrawn"])

    def test_older_good_build_is_not_offered_otherwise(self):
        p = self.pick(feed(S1), "stable", cur=S2)
        self.assertEqual(p["behind"], 0)

    def test_bad_builds_on_this_computer_are_skipped(self):
        p = self.pick(feed(S2, B3), "beta", bad={B3["sha"]})
        self.assertEqual(p["entry"]["version"], "v1.6.2")

    def test_min_version_forces(self):
        self.assertFalse(self.pick(feed(S2), "stable")["forced"])
        p = self.pick(feed(S2, min_version="v1.6.2"), "stable")
        self.assertTrue(p["forced"])
        self.assertIn("min_version", p["why"])
        self.assertFalse(self.pick(feed(S2, min_version="v1.6.0"), "stable")["forced"])

    def test_max_age_days_forces(self):
        f = feed(S2, max_age_days=14)
        self.assertFalse(self.pick(f, now=NOW)["forced"])               # 10 days old
        self.assertTrue(self.pick(f, now=NOW + 5 * DAY)["forced"])      # 15 days old

    def test_channel_floor_overrides(self):
        f = feed(S2, B3)
        f["channels"]["beta"]["min_version"] = "v1.6.3"
        self.assertTrue(self.pick(f, "beta", cur=S2)["forced"])
        self.assertFalse(self.pick(f, "stable")["forced"])

    def test_vtuple(self):
        self.assertEqual(updater.vtuple("v1.6.2"), (1, 6, 2))
        self.assertEqual(updater.vtuple("1.10.0-beta.1"), (1, 10, 0))
        self.assertLess(updater.vtuple("v1.9.9"), updater.vtuple("v1.10.0"))
        self.assertEqual(updater.vtuple("junk"), ())

    def test_settings_channel(self):
        self.assertEqual(updater.settings({})["channel"], "stable")
        self.assertEqual(updater.settings({"update": {"channel": "Beta"}})["channel"], "beta")
        self.assertEqual(updater.settings({"update": {"channel": "nightly"}})["channel"], "stable")
        self.assertEqual(updater.settings({})["check_minutes"], 60)


class FeedCheck(unittest.TestCase):
    """updater.check() over a fake feed (the archive path a packaged copy takes)."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        updater.write_build(S1["sha"], S1["epoch"], self.tmp / "BUILD")
        (self.tmp / "VERSION").write_text("1.6.1\n", encoding="utf-8")
        self.feed = feed(S2, B3)
        self.applied = []

    def api(self, url, tok, accept="", timeout=60):
        return json.dumps(self.feed).encode()

    def run_check(self, cfg, **kw):
        with mock.patch.object(updater, "_api", self.api), \
                mock.patch.object(updater, "mode", lambda: "archive"), \
                mock.patch.object(updater, "token", lambda: ""), \
                mock.patch.object(updater, "BUILD", self.tmp / "BUILD"), \
                mock.patch.object(updater, "ROOT", self.tmp), \
                mock.patch.object(updater, "archive_apply",
                                  lambda info, repo, tok: self.applied.append(info) or {"code_changed": True}):
            return updater.check(cfg, **kw)

    def tearDown(self):
        updater.state["pending_restart"] = False

    def test_stable_and_beta(self):
        self.run_check({"update": {"channel": "stable"}})
        self.assertEqual(self.applied[-1]["version"], "v1.6.2")
        self.assertTrue(self.applied[-1]["bundle"].endswith("/update/v1.6.2/merope.tar.gz"))
        self.run_check({"update": {"channel": "beta"}})
        self.assertEqual(self.applied[-1]["version"], "v1.6.3")

    def test_busy_defers(self):
        msg = self.run_check({}, busy=lambda: "a task is running")
        self.assertEqual(self.applied, [])
        self.assertEqual(updater.state["deferred"], "a task is running")
        self.assertIn("when I'm free", msg)
        self.run_check({}, busy=lambda: "")
        self.assertEqual(len(self.applied), 1)
        self.assertEqual(updater.state["deferred"], "")

    def test_updates_off_take_only_forced(self):
        msg = self.run_check({"update": {"enabled": False}}, only_forced=True)
        self.assertEqual(self.applied, [])
        self.assertIn("an update is out", msg)
        self.feed["min_version"] = "v1.6.2"
        self.run_check({"update": {"enabled": False}}, only_forced=True)
        self.assertEqual(len(self.applied), 1)

    def test_malformed_feed(self):
        self.feed = {"channels": {}}
        msg = self.run_check({})
        self.assertIn("MER-E0102", msg)

    def test_withdrawn_everywhere(self):
        self.feed["withdrawn"] = ["v1.6.2", "v1.6.3"]
        msg = self.run_check({"update": {"channel": "beta"}})
        self.assertEqual(self.applied, [])
        self.assertIn("up to date", msg)


class ReleaseFeed(unittest.TestCase):
    """merope/scripts/release_feed.py: what the release and promote workflows write."""

    def setUp(self):
        self.pub = Path(tempfile.mkdtemp())
        self.src = Path(tempfile.mkdtemp())
        self.tar = self.src / "merope.tar.gz"
        self.tar.write_bytes(b"bundle-1")
        self.inst = self.src / "Merope_Setup.exe"
        self.inst.write_bytes(b"exe")

    def latest(self):
        return json.loads((self.pub / "latest.json").read_text(encoding="utf-8"))

    def test_migrates_an_old_feed(self):
        (self.pub / "update").mkdir()
        (self.pub / "update" / "merope.tar.gz").write_bytes(b"old")
        (self.pub / "latest.json").write_text(json.dumps(
            {"version": "v1.6.1", "sha": "a" * 40, "epoch": 1, "bundle": "update/merope.tar.gz",
             "sha256": hashlib.sha256(b"old").hexdigest()}), encoding="utf-8")
        rf.publish(self.pub, "beta", "v1.6.2", "b" * 40, 2, self.tar, [self.inst])
        f = self.latest()
        self.assertEqual(f["version"], "v1.6.1")                       # old clients still see stable
        self.assertEqual(f["channels"]["stable"]["bundle"], "update/merope.tar.gz")
        self.assertEqual(f["channels"]["beta"]["version"], "v1.6.2")
        self.assertEqual(f["channels"]["beta"]["sha256"], hashlib.sha256(b"bundle-1").hexdigest())
        self.assertTrue((self.pub / "update" / "merope.tar.gz").exists())  # still named by stable
        self.assertTrue((self.pub / "beta" / "Merope_Setup.exe").exists())
        self.assertFalse((self.pub / "Merope_Setup.exe").exists())

    def test_never_overwrites(self):
        rf.publish(self.pub, "beta", "v1.6.2", "b" * 40, 2, self.tar)
        with self.assertRaises(rf.FeedError):
            rf.publish(self.pub, "beta", "v1.6.2", "c" * 40, 3, self.tar)
        with self.assertRaises(rf.FeedError):
            rf.publish(self.pub, "stable", "1.6.2", "c" * 40, 3, self.tar)

    def test_promote_copies_beta(self):
        rf.publish(self.pub, "stable", "v1.6.1", "a" * 40, 1, self.tar)
        self.tar.write_bytes(b"bundle-2")
        rf.publish(self.pub, "beta", "v1.6.2", "b" * 40, 2, self.tar, [self.inst])
        with self.assertRaises(rf.FeedError):
            rf.promote(self.pub, "v1.6.9")
        rf.promote(self.pub, "v1.6.2")
        f = self.latest()
        self.assertEqual(f["version"], "v1.6.2")
        self.assertEqual(f["channels"]["stable"], f["channels"]["beta"])
        self.assertTrue((self.pub / "Merope_Setup.exe").exists())
        self.assertFalse((self.pub / "update" / "v1.6.1").exists())     # pruned: no channel names it
        with self.assertRaises(rf.FeedError):
            rf.promote(self.pub, "v1.6.2")                              # already stable
        # what the client picks from what the script wrote
        p = updater.pick_release(f, "stable", "a" * 40, 1, "v1.6.1")
        self.assertEqual(p["entry"]["version"], "v1.6.2")

    def test_promote_refuses_a_damaged_bundle(self):
        rf.publish(self.pub, "beta", "v1.6.2", "b" * 40, 2, self.tar)
        (self.pub / "update" / "v1.6.2" / "merope.tar.gz").write_bytes(b"tampered")
        with self.assertRaises(rf.FeedError):
            rf.promote(self.pub, "v1.6.2")

    def test_withdraw_and_floor(self):
        rf.publish(self.pub, "beta", "v1.6.2", "b" * 40, 2, self.tar)
        rf.withdraw(self.pub, "v1.6.2")
        self.assertEqual(self.latest()["withdrawn"], ["v1.6.2"])
        with self.assertRaises(rf.FeedError):
            rf.promote(self.pub, "v1.6.2")
        rf.withdraw(self.pub, "1.6.2", undo=True)
        self.assertNotIn("withdrawn", self.latest())
        rf.floor(self.pub, "v1.6.2", "14")
        self.assertEqual((self.latest()["min_version"], self.latest()["max_age_days"]), ("v1.6.2", 14))
        rf.floor(self.pub, "", "0")
        self.assertNotIn("min_version", self.latest())
        self.assertNotIn("max_age_days", self.latest())

    def test_cli(self):
        rc = rf.main(["publish", "--dir", str(self.pub), "--channel", "beta", "--version", "v1.6.2", "--sha",
                      "b" * 40, "--epoch", "2", "--bundle", str(self.tar)])
        self.assertEqual(rc, 0)
        self.assertIn("Beta: v1.6.2", (self.pub / "README.md").read_text(encoding="utf-8"))
        rc = rf.main(["promote", "--dir", str(self.pub), "--version", "v1.6.5"])
        self.assertEqual(rc, 1)


class ChangelogStyle(unittest.TestCase):
    def test_headline_two_lines_rest_folded(self):
        with tempfile.TemporaryDirectory() as d:
            c = Path(d) / "CHANGELOG.md"
            c.write_text("# What's new\n\n---\n\n## v1.6.2 · Dec 5, 2026: Safer updates\n\n**New**\n"
                         "- **Beta and stable.** This PC gets builds first.\n"
                         "- She checks a new build stayed up two minutes. Then more words here.\n"
                         "- **Crash lines.** One line to your phone.\n\n**Safer**\n- **Flags.** Turn things off.\n"
                         "  - a nested detail\n\n---\n\n## v1.6.1 · x: old\n- **Old.** no\n", encoding="utf-8")
            d1 = updater.whats_new_digest(c)
            self.assertEqual(d1["version"], "v1.6.2")
            self.assertEqual(d1["headline"], "Safer updates")
            self.assertEqual(d1["lines"], ["Beta and stable.", "She checks a new build stayed up two minutes."])
            self.assertEqual(d1["more"], 2)
            self.assertEqual(updater.format_whats_new(d1),
                             "v1.6.2: Safer updates\n- Beta and stable.\n"
                             "- She checks a new build stayed up two minutes.\nAnd 2 more.")
            self.assertEqual(updater.whats_new(c), ("v1.6.2", "Safer updates"))   # the old call still works

    def test_real_changelog(self):
        d = updater.whats_new_digest(ROOT / "CHANGELOG.md")
        self.assertTrue(d["version"].startswith("v"))
        self.assertLessEqual(len(d["lines"]), 2)


if __name__ == "__main__":
    unittest.main()
