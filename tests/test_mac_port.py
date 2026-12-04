"""The macOS port, checked on any OS: every module imports as if on a Mac (sys.platform "darwin", no Windows
ctypes, no winreg / keyboard / comtypes / msvcrt), plus the pure pieces: hotkey mapping and hold-to-talk,
secrets backend selection, the LaunchAgent plist, requirements markers, whisper device choice.

    .venv\\Scripts\\python -m unittest tests.test_mac_port -v
"""
import json
import plistlib
import subprocess
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

# modules that are Windows-only by design, with the reason (everything else must import on macOS)
WINDOWS_ONLY = {
    "merope.plat.win": "the Windows backend of merope.plat (UI Automation through comtypes, WinDLL); "
                       "plat.get() picks plat.mac on darwin",
}

DARWIN_IMPORT_SCRIPT = r'''
import ctypes, importlib, json, pkgutil, sys
sys.path.insert(0, ROOT)
import merope
names = ["merope"] + [m.name for m in pkgutil.walk_packages(merope.__path__, "merope.")]
# load third-party and stdlib dependencies on the real OS first, then forget every merope module
for n in names:
    try:
        importlib.import_module(n)
    except Exception:
        pass
for k in [k for k in sys.modules if k == "merope" or k.startswith("merope.")]:
    del sys.modules[k]
for a in ("windll", "WinDLL", "oledll", "OleDLL", "WINFUNCTYPE", "HRESULT", "FormatError", "GetLastError",
          "get_last_error", "set_last_error", "WinError"):
    if hasattr(ctypes, a):
        delattr(ctypes, a)
for m in ("winreg", "keyboard", "comtypes", "comtypes.client", "comtypes.gen", "win32api", "win32con", "msvcrt",
          "_winapi", "winsound"):
    sys.modules[m] = None
sys.platform = "darwin"
out = {}
for n in names:
    try:
        importlib.import_module(n)
        out[n] = "ok"
    except Exception as e:
        out[n] = f"{type(e).__name__}: {e}"
from merope import winput, winutil, inputblock, secrets, oshelp
out["@winput.send"] = winput.send.__module__
out["@winutil.idle_seconds"] = winutil.idle_seconds.__module__
out["@InputBlocker"] = [c.__name__ for c in inputblock.InputBlocker.__mro__][:2]
out["@secrets"] = secrets.backend_name()
out["@NO_WINDOW"] = oshelp.NO_WINDOW
print("RESULT " + json.dumps(out))
'''


class ImportsAsMac(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        code = "ROOT = %r\n" % str(ROOT) + DARWIN_IMPORT_SCRIPT
        r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=600, cwd=ROOT,
                           env={**__import__("os").environ, "QT_QPA_PLATFORM": "offscreen"})
        line = next((ln for ln in r.stdout.splitlines() if ln.startswith("RESULT ")), None)
        if line is None:
            raise AssertionError(f"import run failed (rc {r.returncode}):\n{r.stdout[-2000:]}\n{r.stderr[-3000:]}")
        cls.res = json.loads(line[7:])

    def test_every_module_imports_or_is_windows_only(self):
        mods = {k: v for k, v in self.res.items() if not k.startswith("@")}
        self.assertGreater(len(mods), 60)
        bad = {k: v for k, v in mods.items() if v != "ok" and k not in WINDOWS_ONLY}
        self.assertEqual(bad, {}, "modules that don't import on macOS")
        for k in WINDOWS_ONLY:
            self.assertIn(k, mods)

    def test_drive_and_friends_import(self):
        for n in ("merope.drive", "merope.macros", "merope.browser_cdp", "merope.main", "merope.fx",
                  "merope.fx_scroll", "merope.ui.shell", "merope.plat.mac", "merope.hotkeys"):
            self.assertEqual(self.res.get(n), "ok", n)

    def test_mac_implementations_are_swapped_in(self):
        self.assertEqual(self.res["@winput.send"], "merope.winput_mac")
        self.assertEqual(self.res["@winutil.idle_seconds"], "merope.winutil_mac")
        self.assertEqual(self.res["@InputBlocker"], ["InputBlocker", "MacBlocker"])
        self.assertEqual(self.res["@secrets"], "keychain")
        self.assertEqual(self.res["@NO_WINDOW"], 0)


class HotkeyMapping(unittest.TestCase):
    def test_names(self):
        from merope.hotkeys import display_name, mac_key
        self.assertEqual(mac_key("right ctrl"), ((61,), True))             # default: right option
        self.assertEqual(mac_key("right ctrl", {"mac_ptt_key": "fn"}), ((63,), True))
        self.assertEqual(mac_key("Right Ctrl", {"mac_ptt_key": "right cmd"}), ((54,), True))
        self.assertEqual(mac_key("right ctrl", {"mac_ptt_key": "right ctrl"}), ((62,), True))
        self.assertEqual(mac_key("right alt"), ((61,), True))
        self.assertEqual(mac_key("alt"), ((58, 61), True))
        self.assertEqual(mac_key("windows"), ((54, 55), True))
        self.assertEqual(mac_key("f8"), ((100,), False))
        self.assertEqual(mac_key("esc"), ((53,), False))
        self.assertEqual(mac_key("a"), ((0,), False))
        with self.assertRaises(ValueError):
            mac_key("hyper")
        with self.assertRaises(ValueError):
            mac_key("")
        self.assertEqual(display_name("right ctrl"), "Right Option")
        self.assertEqual(display_name("right ctrl", {"mac_ptt_key": "fn"}), "Fn")

    def test_modifier_down_tells_sides_apart(self):
        from merope.hotkeys import modifier_down
        option = 1 << 19
        self.assertTrue(modifier_down(61, option | 0x40))     # right option down
        self.assertFalse(modifier_down(61, option | 0x20))    # only left option is down
        self.assertFalse(modifier_down(61, 0))
        self.assertTrue(modifier_down(63, 1 << 23))
        self.assertFalse(modifier_down(10, 0xFFFFFFFF))       # not a modifier

    def _hk(self, held=True, mouse=False):
        from merope.hotkeys import HoldPTT, MacHotkeys
        timers = []

        class T:
            def __init__(self, delay, fn):
                self.fn, self.cancelled = fn, False
                timers.append(self)

            def cancel(self):
                self.cancelled = True

        ev = []
        hk = MacHotkeys(hold_delay=0.2)
        hk.bind("push_to_talk", "right ctrl", lambda: ev.append("press"), lambda: ev.append("release"), ptt=True)
        hk.bind("stop", "esc", lambda: ev.append("stop"))
        hk.bind("dictation", "f8", lambda: ev.append("d-down"), lambda: ev.append("d-up"))
        b = hk.bindings[0]["ptt"]
        self.assertIsInstance(b, HoldPTT)
        b.timer, b.key_held, b.mouse_busy = T, (lambda: held), (lambda: mouse)
        return hk, ev, timers

    def fire(self, timers):
        t = timers[-1]
        if not t.cancelled:
            t.fn()

    def test_hold_to_talk(self):
        hk, ev, timers = self._hk()
        hk.handle("flags", 61, (1 << 19) | 0x40)
        self.assertEqual(ev, [])
        self.fire(timers)
        self.assertEqual(ev, ["press"])
        hk.handle("flags", 61, 0)
        self.assertEqual(ev, ["press", "release"])

    def test_quick_tap_and_shortcut_do_not_talk(self):
        hk, ev, timers = self._hk()
        hk.handle("flags", 61, (1 << 19) | 0x40)
        hk.handle("flags", 61, 0)            # released before the hold delay
        self.fire(timers)
        hk.handle("flags", 61, (1 << 19) | 0x40)
        hk.handle("down", 0)                 # Option+A: a shortcut
        self.fire(timers)
        hk.handle("flags", 61, 0)
        self.assertEqual(ev, [])

    def test_mouse_held_does_not_talk(self):
        hk, ev, timers = self._hk(mouse=True)
        hk.handle("flags", 61, (1 << 19) | 0x40)
        self.fire(timers)
        self.assertEqual(ev, [])

    def test_plain_keys_and_autorepeat(self):
        hk, ev, _ = self._hk()
        hk.handle("down", 53)
        hk.handle("up", 53)
        hk.handle("down", 100)
        hk.handle("down", 100, autorepeat=True)
        hk.handle("down", 100)               # a repeat without the flag is still the same press
        hk.handle("up", 100)
        self.assertEqual(ev, ["stop", "d-down", "d-up"])


class Secrets(unittest.TestCase):
    def test_backend_selection(self):
        from merope import secrets
        self.assertEqual(secrets.backend_name("darwin"), "keychain")
        self.assertEqual(secrets.backend_name("win32"), "dpapi")
        self.assertEqual(secrets.backend_name(), "keychain" if sys.platform == "darwin" else "dpapi")

    def test_keychain_round_trip(self):
        from merope import secrets
        store = {}
        kr = types.SimpleNamespace(
            get_password=lambda s, k: store.get((s, k)),
            set_password=lambda s, k, v: store.__setitem__((s, k), v),
            delete_password=lambda s, k: store.pop((s, k)))
        with mock.patch.object(sys, "platform", "darwin"), mock.patch.dict(sys.modules, {"keyring": kr}), \
                mock.patch.dict("os.environ", {"OPENAI_API_KEY": "env-key"}):
            self.assertEqual(secrets.get_key("anthropic"), "")
            secrets.set_key("anthropic", "sk-ant-1")
            self.assertEqual(store, {("Merope", "anthropic"): "sk-ant-1"})
            self.assertEqual(secrets.get_key("anthropic"), "sk-ant-1")
            secrets.set_key("anthropic", "")
            self.assertEqual(store, {})
            secrets.set_key("anthropic", "")          # deleting a missing key is fine
            self.assertEqual(secrets.get_key("openai"), "env-key")


class LaunchAgent(unittest.TestCase):
    def test_plist(self):
        from merope import extras
        data = plistlib.loads(extras.launch_agent_plist(python=Path("/Users/me/merope/.venv/bin/python"),
                                                        root=Path("/Users/me/merope")))
        self.assertEqual(data["Label"], "com.merope.app")
        self.assertEqual(data["ProgramArguments"], ["/Users/me/merope/.venv/bin/python", "-m", "merope.main"])
        self.assertEqual(data["WorkingDirectory"], "/Users/me/merope")
        self.assertIs(data["RunAtLoad"], True)
        self.assertIs(data["KeepAlive"], False)
        self.assertEqual(data["StandardOutPath"], "/Users/me/merope/data/merope.log")
        self.assertIn("/opt/homebrew/bin", data["EnvironmentVariables"]["PATH"].split(":"))
        self.assertEqual(extras.launch_agent_path().name, "com.merope.app.plist")
        self.assertEqual(extras.launch_agent_path().parent.name, "LaunchAgents")

    def test_set_launch_on_mac_writes_and_removes_the_file(self):
        import tempfile
        from merope import extras
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "LaunchAgents" / "com.merope.app.plist"
            with mock.patch.object(sys, "platform", "darwin"), mock.patch.object(extras, "launch_agent_path",
                                                                                lambda: p), \
                    mock.patch.object(extras, "ROOT", Path(d)):
                self.assertFalse(extras.launch_enabled())
                extras.set_launch(True)
                self.assertTrue(p.exists())
                self.assertEqual(plistlib.loads(p.read_bytes())["Label"], "com.merope.app")
                self.assertTrue(extras.launch_enabled())
                extras.set_launch(False)
                self.assertFalse(p.exists())


class Requirements(unittest.TestCase):
    def reqs(self):
        from packaging.requirements import Requirement
        out = []
        for line in (ROOT / "requirements.txt").read_text(encoding="utf-8").splitlines():
            line = line.split("#", 1)[0].strip()
            if line:
                out.append(Requirement(line))
        return out

    def wanted(self, sys_platform):
        env = {"sys_platform": sys_platform, "platform_system": "Darwin" if sys_platform == "darwin" else "Windows",
               "os_name": "posix" if sys_platform == "darwin" else "nt", "python_version": "3.11",
               "python_full_version": "3.11.9", "platform_machine": "arm64" if sys_platform == "darwin" else "AMD64",
               "implementation_name": "cpython"}
        return {r.name.lower() for r in self.reqs() if r.marker is None or r.marker.evaluate(env)}

    def test_markers(self):
        mac, win = self.wanted("darwin"), self.wanted("win32")
        win_only = {"nvidia-cublas-cu12", "nvidia-cudnn-cu12", "comtypes", "keyboard"}
        mac_only = {"pyobjc-core", "pyobjc-framework-quartz", "pyobjc-framework-applicationservices",
                    "pyobjc-framework-cocoa", "keyring"}
        both = {"numpy", "sounddevice", "mss", "pillow", "pyside6-essentials", "faster-whisper", "edge-tts",
                "psutil", "websocket-client", "requests", "anthropic", "moderngl", "trimesh", "soundfile"}
        self.assertTrue(win_only <= win and not win_only & mac, (win_only & mac))
        self.assertTrue(mac_only <= mac and not mac_only & win, (mac_only & win))
        self.assertTrue(both <= mac and both <= win, both - (mac & win))


class Whisper(unittest.TestCase):
    def test_device_attempts(self):
        from merope.stt import device_attempts
        self.assertEqual(device_attempts("large-v3-turbo", "auto", "win32"),
                         [("large-v3-turbo", "cuda", "float16"), ("small", "cpu", "int8")])
        self.assertEqual(device_attempts("large-v3-turbo", "auto", "darwin"), [("small", "cpu", "int8")])
        self.assertEqual(device_attempts("large-v3-turbo", "cpu", "darwin"), [("large-v3-turbo", "cpu", "int8")])
        self.assertEqual(device_attempts("large-v3-turbo", "cuda", "darwin"), [("small", "cpu", "int8")])

    def test_mac_setup_downloads_the_model_the_app_loads(self):
        from pathlib import Path

        from merope.stt import first_model
        self.assertEqual(first_model({"model": "large-v3-turbo"}, "darwin"), "small")
        self.assertEqual(first_model({"model": "large-v3-turbo", "device": "cpu"}, "darwin"), "large-v3-turbo")
        self.assertEqual(first_model({}, "win32"), "large-v3-turbo")          # Windows: the GPU attempt first
        sh = (Path(__file__).resolve().parents[1] / "scripts" / "setup_mac.sh").read_text(encoding="utf-8")
        ears = sh[sh.index("begin ears"):sh.index("done_ ears")]
        self.assertIn("first_model(", ears)                 # one source of truth, no hard-coded model name
        self.assertNotIn("large-v3-turbo", ears)


class OsHelp(unittest.TestCase):
    def test_flags_and_stubs(self):
        from merope import oshelp
        if sys.platform == "win32":
            self.assertEqual(oshelp.NO_WINDOW, 0x08000000)
            self.assertEqual(oshelp.DETACHED, 0x8)
        stub = oshelp.NoWinDLL("user32")
        stub.GetCursorPos.argtypes = [int]
        stub.GetCursorPos.restype = int
        with self.assertRaises(OSError):
            stub.GetCursorPos(0)
        self.assertEqual(oshelp.VK_TO_MAC[0x1B], 53)
        self.assertEqual(oshelp.VK_BUTTON[0x01], 0)

    def test_doctor_mac_permission_check(self):
        from merope.ui import doctor
        with mock.patch.object(doctor, "IS_MAC", True), mock.patch.object(
                doctor, "mac_permissions", lambda: {"accessibility": True, "screen_recording": False, "input": False}):
            r = doctor.check_mac_permissions(None)
        self.assertEqual(r["state"], "fail")
        self.assertEqual(r["fix"], "mac_screen_recording")
        self.assertIn("Screen Recording and Input Monitoring", r["detail"])
        for k in ("mac_accessibility", "mac_screen_recording", "mac_input"):
            self.assertIn(k, doctor.FIXES)
        self.assertTrue(all(u.startswith("x-apple.systempreferences:") for u in doctor.MAC_PANES.values()))
        with mock.patch.object(doctor, "IS_MAC", True), mock.patch.object(
                doctor, "mac_permissions", lambda: {"accessibility": True, "screen_recording": True, "input": True}):
            self.assertEqual(doctor.check_mac_permissions(None)["state"], "ok")


if __name__ == "__main__":
    unittest.main()
