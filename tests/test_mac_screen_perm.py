"""macOS Screen Recording (HANDOVER open item 1, "you're on the desktop wallpaper"): preflight plus the
SCShareableContent probe, the system asked once and then the settings page, a Quit & Reopen card, a wallpaper-only
picture never described, and one Doctor row per privacy grant. All with fakes; runs on Windows.

    .venv\\Scripts\\python -m unittest tests.test_mac_screen_perm
"""
import json
import sys
import tempfile
import threading
import time
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from merope import capture, mac_screen_perm as msp  # noqa: E402
from merope.plat.base import Monitor  # noqa: E402

HOST = "/Applications/Merope.app/Contents/MacOS/Merope"


def win(owner, pid, name=None, layer=0, w=800, h=600):
    d = {"kCGWindowOwnerName": owner, "kCGWindowOwnerPID": pid, "kCGWindowLayer": layer, "kCGWindowAlpha": 1.0,
         "kCGWindowBounds": {"X": 0, "Y": 0, "Width": w, "Height": h}}
    if name is not None:
        d["kCGWindowName"] = name
    return d


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.st = msp.Store(Path(self.tmp.name) / "mac-perms.json")
        msp.reset(self.st)

    def tearDown(self):
        msp.reset(None)
        self.tmp.cleanup()


class ScreenState(Base):
    def test_preflight_yes(self):
        prober = mock.Mock()
        self.assertEqual(msp.screen_state(True, self.st, prober), "granted")
        prober.assert_not_called()
        self.assertTrue(self.st.get("screen_ok_at"))

    def test_never_asked_means_no_probe(self):
        # the SCShareableContent probe could show the system prompt: never before the system was asked on purpose
        prober = mock.Mock(return_value={"screen_shareable": True})
        self.assertEqual(msp.screen_state(False, self.st, prober), "missing")
        prober.assert_not_called()

    def test_probe_overrides_a_false_preflight(self):
        self.st.set(screen_asked_at=1.0)
        self.assertEqual(msp.screen_state(False, self.st, lambda: {"screen_preflight": False,
                                                                   "screen_shareable": True}), "granted")
        self.assertEqual(msp.screen_state(False, self.st, lambda: {"screen_shareable": False}), "missing")
        self.assertEqual(msp.screen_state(False, self.st, lambda: {}), "missing")   # no host: not granted


class WallpaperOnly(unittest.TestCase):
    def test_no_window_names_means_blind(self):
        self.assertTrue(msp.looks_blind([win("Safari", 10), win("Mail", 11), win("Merope", 5, "Chat")],
                                        own_pids=(5,)))

    def test_names_present_means_seeing(self):
        self.assertFalse(msp.looks_blind([win("Safari", 10, "Example page"), win("Mail", 11)]))
        self.assertFalse(msp.looks_blind([win("Safari", 10, ""), win("Mail", 11, "")]))   # key present, empty

    def test_too_little_to_tell(self):
        self.assertFalse(msp.looks_blind([win("Safari", 10)]))
        self.assertFalse(msp.looks_blind([]))
        # her own windows, the menu bar layer, tiny and system windows don't count
        self.assertFalse(msp.looks_blind([win("Merope", 5), win("Merope", 6), win("Safari", 10, layer=25),
                                          win("Notes", 12, w=20, h=20), win("Dock", 13), win("Safari", 10)],
                                         own_pids=(5,)))


class Blocked(Base):
    def test_ask_once_then_the_pane(self):
        ask, opened = mock.Mock(), []
        line = msp.blocked(None, self.st, ask_system=ask, open_url=opened.append, now=100.0)
        self.assertIn("Screen Recording", line)
        ask.assert_called_once()
        self.assertEqual(opened, [])
        msp.blocked(None, self.st, ask_system=ask, open_url=opened.append, now=101.0)
        self.assertEqual(opened, [msp.PANES["screen"]])
        self.assertTrue(opened[0].endswith("Privacy_ScreenCapture"))
        msp.blocked(None, self.st, ask_system=ask, open_url=opened.append, now=110.0)   # not again so soon
        self.assertEqual(len(opened), 1)
        msp.blocked(None, self.st, ask_system=ask, open_url=opened.append, now=140.0)
        self.assertEqual(len(opened), 2)
        ask.assert_called_once()     # the system prompt only ever once
        # the "asked" mark survives a restart
        self.assertTrue(json.loads(self.st.path.read_text(encoding="utf-8"))["screen_asked_at"])

    def test_quit_and_reopen_card(self):
        done = threading.Event()
        box = {"r": "allow"}
        consents = types.SimpleNamespace(request_async=mock.Mock(return_value=("id", done, box)))
        app = types.SimpleNamespace(consents=consents)
        reopened = threading.Event()
        done.set()
        msp.blocked(app, self.st, ask_system=mock.Mock(), open_url=mock.Mock(), reopen=reopened.set, now=5.0)
        self.assertTrue(reopened.wait(2))
        title, detail = consents.request_async.call_args[0][:2]
        self.assertEqual(consents.request_async.call_args[1]["allow_label"], "Quit & Reopen")
        self.assertIn("Screen & System Audio Recording", detail)
        for _ in range(50):           # the card thread clears its flag
            if not msp._mem["card_open"]:
                break
            time.sleep(0.02)
        msp.blocked(app, self.st, ask_system=mock.Mock(), open_url=mock.Mock(), reopen=reopened.set, now=60.0)
        self.assertEqual(consents.request_async.call_count, 1)    # once per CARD_AGAIN_S

    def test_card_denied_no_reopen(self):
        done = threading.Event()
        done.set()
        app = types.SimpleNamespace(consents=types.SimpleNamespace(
            request_async=mock.Mock(return_value=("id", done, {"r": "deny"}))))
        reopen = mock.Mock()
        msp.blocked(app, self.st, ask_system=mock.Mock(), open_url=mock.Mock(), reopen=reopen, now=5.0)
        time.sleep(0.2)
        reopen.assert_not_called()

    def test_ask_or_open_for_each_permission(self):
        for what in ("microphone", "accessibility", "automation", "input"):
            ask, opened = mock.Mock(), []
            self.assertEqual(msp.ask_or_open(what, self.st, ask_system=ask, open_url=opened.append), "asked")
            self.assertEqual(msp.ask_or_open(what, self.st, ask_system=ask, open_url=opened.append), "opened")
            ask.assert_called_once()
            self.assertEqual(opened, [msp.PANES[what]])
        self.assertTrue(msp.PANES["automation"].endswith("Privacy_Automation"))


class HostProbe(Base):
    def test_probe_reads_the_hosts_json(self):
        out = {"bundle": "com.iwuvu.merope", "screen_preflight": False, "screen_shareable": True,
               "microphone": "granted", "automation": "ask"}
        run = mock.Mock(return_value=types.SimpleNamespace(stdout="log line\n" + json.dumps(out) + "\n"))
        self.assertEqual(msp.probe(sck=True, host=HOST, run=run, now=1.0), out)
        self.assertEqual(run.call_args[0][0], [HOST, "--merope-probe", "--sck"])
        self.assertEqual(msp.probe(sck=True, host=HOST, run=run, now=2.0), out)   # cached
        self.assertEqual(run.call_count, 1)
        msp.probe(sck=True, host=HOST, run=run, now=2.0 + msp.PROBE_TTL_S)
        self.assertEqual(run.call_count, 2)

    def test_probe_without_host_or_with_garbage(self):
        self.assertEqual(msp.probe(host="", run=mock.Mock()), {})
        bad = mock.Mock(return_value=types.SimpleNamespace(stdout="not json"))
        self.assertEqual(msp.probe(host=HOST, run=bad, cache=False), {})
        boom = mock.Mock(side_effect=OSError("gone"))
        self.assertEqual(msp.probe(host=HOST, run=boom, cache=False), {})

    def test_request_goes_through_the_host(self):
        popen = mock.Mock()
        self.assertTrue(msp.request("screen", host=HOST, popen=popen))
        self.assertEqual(popen.call_args[0][0], [HOST, "--merope-request", "screen"])
        self.assertFalse(msp.request("screen", host="", popen=popen))


class FakeMac:
    def __init__(self, screen=True, blind=False):
        self.screen, self.blind = screen, blind
        self.mon = Monitor(index=1, left=0, top=0, width=400, height=300, primary=True, scale=1.0)

    def permissions(self):
        return {"accessibility": True, "screen_recording": self.screen, "input": True}

    def cursor_pos(self):
        return (10, 10)

    def monitor_at(self, x, y):
        return self.mon

    def grab_image(self, m):
        from PIL import Image
        return Image.new("RGB", (m.width, m.height), (20, 20, 20))

    def screen_looks_blind(self):
        return self.blind


class Capture(unittest.TestCase):
    def grab(self, fake, mode="full"):
        with mock.patch("merope.plat.get", return_value=fake), \
                mock.patch.object(msp, "blocked", return_value=msp.SAY_BLOCKED) as B, \
                mock.patch("builtins.print"):
            shot = capture._grab_mac(mode, 1280, 70, ())
        return shot, B

    def test_no_permission_no_picture(self):
        shot, B = self.grab(FakeMac(screen=False))
        self.assertEqual((shot.images, shot.blocked), ([], "screen_recording"))
        B.assert_called_once()

    def test_wallpaper_only_is_never_sent(self):
        shot, B = self.grab(FakeMac(blind=True))
        self.assertEqual((shot.images, shot.blocked), ([], "screen_recording"))
        B.assert_called_once()

    def test_seeing_sends_the_picture(self):
        shot, B = self.grab(FakeMac())
        self.assertEqual(len(shot.images), 1)
        self.assertEqual(shot.blocked, "")
        B.assert_not_called()

    def test_text_questions_never_ask(self):
        shot, B = self.grab(FakeMac(screen=False), mode="text")
        self.assertEqual(shot.blocked, "")
        B.assert_not_called()

    def test_she_says_so_instead_of_describing(self):
        self.assertIn("Never describe or guess", capture.BLOCKED_NOTE)
        self.assertIn("Quit & Reopen", capture.BLOCKED_NOTE)
        self.assertEqual(capture.Shot().blocked, "")           # Windows shots are unchanged
        main = (ROOT / "merope" / "main.py").read_text(encoding="utf-8")
        self.assertIn("extras.append(capture.BLOCKED_NOTE)", main)


class DoctorRows(unittest.TestCase):
    def run_check(self, fn, perms=None, probe=None, mic=None, mode="embedded"):
        from merope.ui import doctor
        perms = perms or {"accessibility": True, "screen_recording": True, "input": True}
        with mock.patch.object(doctor, "IS_MAC", True), \
                mock.patch.object(doctor, "mac_permissions", lambda: perms), \
                mock.patch.object(doctor, "mac_probe", lambda sck=False: probe or {}), \
                mock.patch.object(doctor, "mac_mic_status", lambda: mic), \
                mock.patch.object(doctor, "mac_mode", lambda: mode):
            return fn(None)

    def test_four_rows_and_input_each_with_a_fix(self):
        from merope.ui import doctor
        ids = [c[0] for c in doctor.MAC_CHECKS]
        self.assertEqual(ids, ["mac_microphone", "mac_screen", "mac_accessibility", "mac_automation", "mac_input"])
        for fid in ("mac_microphone", "mac_screen_recording", "mac_accessibility", "mac_automation", "mac_input",
                    "mac_reopen"):
            self.assertIn(fid, doctor.FIXES)
            self.assertIn(fid, doctor.OPEN_ONLY)

    def test_microphone(self):
        from merope.ui import doctor
        self.assertEqual(self.run_check(doctor.check_mac_microphone, mic=True)["state"], "ok")
        r = self.run_check(doctor.check_mac_microphone, mic=False)
        self.assertEqual((r["state"], r["fix"]), ("fail", "mac_microphone"))
        r = self.run_check(doctor.check_mac_microphone, mic=None, probe={"microphone": "ask"})
        self.assertEqual((r["state"], r["fix"]), ("warn", "mac_microphone"))
        self.assertEqual(self.run_check(doctor.check_mac_microphone, mic=None,
                                        probe={"microphone": "granted"})["state"], "ok")

    def test_screen(self):
        from merope.ui import doctor
        self.assertEqual(self.run_check(doctor.check_mac_screen)["state"], "ok")
        off = {"accessibility": True, "screen_recording": False, "input": True}
        r = self.run_check(doctor.check_mac_screen, perms=off)
        self.assertEqual((r["state"], r["fix"]), ("fail", "mac_screen_recording"))
        self.assertIn("wallpaper", r["detail"])
        r = self.run_check(doctor.check_mac_screen, perms=off, probe={"screen_shareable": True})
        self.assertEqual((r["state"], r["fix"], r["fixLabel"]), ("warn", "mac_reopen", "Quit & Reopen"))
        r = self.run_check(doctor.check_mac_screen, perms=off, mode="python")
        self.assertIn("bare Python", r["detail"])

    def test_accessibility_automation_input(self):
        from merope.ui import doctor
        self.assertEqual(self.run_check(doctor.check_mac_accessibility)["state"], "ok")
        r = self.run_check(doctor.check_mac_accessibility, perms={"accessibility": False})
        self.assertEqual(r["fix"], "mac_accessibility")
        self.assertEqual(self.run_check(doctor.check_mac_automation, probe={"automation": "granted"})["state"], "ok")
        for st, want in (("denied", "fail"), ("ask", "warn"), ("unknown", "warn"), (None, "warn")):
            r = self.run_check(doctor.check_mac_automation, probe={"automation": st} if st else {})
            self.assertEqual((r["state"], r["fix"]), (want, "mac_automation"), st)
        r = self.run_check(doctor.check_mac_input, perms={"input": False})
        self.assertEqual(r["fix"], "mac_input")

    def test_skipped_off_a_mac(self):
        from merope.ui import doctor
        with mock.patch.object(doctor, "IS_MAC", False):
            for _id, _t, _s, fn in doctor.MAC_CHECKS:
                self.assertEqual(fn(None)["state"], "skip")

    def test_fix_asks_once_then_opens_the_page(self):
        from merope.ui import doctor
        with mock.patch.object(msp, "ask_or_open", side_effect=["asked", "opened"]) as A:
            first = doctor.FIXES["mac_screen_recording"](None, lambda *a: None)
            second = doctor.FIXES["mac_screen_recording"](None, lambda *a: None)
        self.assertEqual(A.call_args_list[0][0][0], "screen")
        self.assertIn("click Allow", first)
        self.assertIn("Quit & Reopen", second)
        with mock.patch.object(msp, "ask_or_open", return_value="opened") as A:
            self.assertIn("Automation", doctor.FIXES["mac_automation"](None, lambda *a: None))
        self.assertEqual(A.call_args[0][0], "automation")

    def test_reopen_fix(self):
        from merope.ui import doctor
        with mock.patch("merope.mac_identity.quit_and_reopen", return_value=True) as Q:
            self.assertIn("Reopening", doctor.FIXES["mac_reopen"]("APP", lambda *a: None))
        Q.assert_called_once_with("APP")


if __name__ == "__main__":
    unittest.main()
