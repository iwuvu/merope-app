"""Local feature flags (merope/flags.py) and the five features wired to them.

    .venv\\Scripts\\python -m unittest tests.test_flags -v
"""
import json
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from merope import flags  # noqa: E402


class Typed(unittest.TestCase):
    def test_defaults_without_a_flags_block(self):
        for name in ("barge_in", "live_approval", "apppage", "filler", "backchannels"):
            self.assertTrue(flags.on({}, name), name)
        self.assertEqual(flags.all_flags({}), flags.DEFAULTS)

    def test_off(self):
        self.assertFalse(flags.on({"flags": {"barge_in": False}}, "barge_in"))
        self.assertTrue(flags.on({"flags": {"barge_in": False}}, "filler"))

    def test_loose_values(self):
        for v, want in (("false", False), ("OFF", False), ("0", False), (0, False), ("yes", True), (1, True),
                        ("garbage", True), (None, True), ([], True)):
            self.assertEqual(flags.on({"flags": {"filler": v}}, "filler"), want, repr(v))

    def test_typed_get(self):
        cfg = {"flags": {"n": "7", "x": "1.5", "s": 3, "bad": "x"}}
        self.assertEqual(flags.get(cfg, "n", 2), 7)
        self.assertEqual(flags.get(cfg, "x", 1.0), 1.5)
        self.assertEqual(flags.get(cfg, "s", "dflt"), "dflt")
        self.assertEqual(flags.get(cfg, "bad", 4), 4)
        self.assertIsNone(flags.get(cfg, "unknown"))
        self.assertEqual(flags.get(cfg, "unknown", 9), 9)

    def test_accepts_the_app(self):
        self.assertFalse(flags.on(SimpleNamespace(cfg={"flags": {"apppage": False}}), "apppage"))
        self.assertTrue(flags.on(SimpleNamespace(), "apppage"))
        self.assertTrue(flags.on({"flags": "not a dict"}, "apppage"))

    def test_default_config_lists_every_flag(self):
        cfg = json.loads((ROOT / "config.default.json").read_text(encoding="utf-8"))
        self.assertEqual(set(cfg["flags"]), set(flags.DEFAULTS))
        self.assertEqual(flags.all_flags(cfg), flags.DEFAULTS)


class Wired(unittest.TestCase):
    def test_barge_in(self):
        from merope import bargein as B
        app = SimpleNamespace(cfg={"voice": {"barge_in": True}}, paused=False)
        bi = B.BargeIn(app, vad=object())
        with mock.patch.object(B, "mic_name", return_value="Microphone (USB Audio)"), \
                mock.patch.object(B.A, "is_bluetooth", return_value=False):
            self.assertTrue(bi.enabled())
            app.cfg["flags"] = {"barge_in": False}
            self.assertFalse(bi.enabled())

    def test_live_approval(self):
        from merope import jobs
        mgr = SimpleNamespace(cfg={"live_approval": True}, app=SimpleNamespace(cfg={}))
        self.assertTrue(jobs.JobManager.live_on(mgr))
        mgr.app.cfg["flags"] = {"live_approval": False}
        self.assertFalse(jobs.JobManager.live_on(mgr))

    def test_filler_and_backchannels(self):
        from merope import filler as F
        app = SimpleNamespace(cfg={"voice": {"first_sound": True, "backchannels": True}})
        f = SimpleNamespace(app=app)
        cfg = F.Filler.cfg.fget(f)
        self.assertTrue(cfg["first_sound"] and cfg["backchannels"])
        app.cfg["flags"] = {"filler": False}
        cfg = F.Filler.cfg.fget(f)
        self.assertFalse(cfg["first_sound"])
        self.assertTrue(cfg["backchannels"])
        app.cfg["flags"] = {"backchannels": "off"}
        cfg = F.Filler.cfg.fget(f)
        self.assertTrue(cfg["first_sound"])
        self.assertFalse(cfg["backchannels"])
        # the user's own setting still wins when the flag is on
        app.cfg = {"voice": {"backchannels": False}}
        self.assertFalse(F.Filler.cfg.fget(SimpleNamespace(app=app))["backchannels"])


if __name__ == "__main__":
    unittest.main()


class AppPageKillSwitch(unittest.TestCase):
    def test_flag_off_disables_route(self):
        from merope import apppage

        class App:
            cfg = {"apppage": {"enabled": True}, "flags": {"apppage": False}}
        self.assertIsNone(apppage.manager(App()))

    def test_flag_default_keeps_route(self):
        from merope import apppage

        class App:
            cfg = {"apppage": {"enabled": True}}
        self.assertIsNotNone(apppage.manager(App()))
