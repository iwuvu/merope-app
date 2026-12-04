"""Merope.app's identity on macOS (findings/16-mac-native.md §1): the native host is the main executable, Python runs
inside it, and every child Merope starts goes through it, so macOS lists her as "Merope", never "Python 3.12".

Runs anywhere: the Mac pieces take their inputs as arguments, and the Swift / plist / workflow files are checked as
text and parsed.

    .venv\\Scripts\\python -m unittest tests.test_mac_identity
"""
import importlib.util
import os
import plistlib
import shutil
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from merope import mac_identity  # noqa: E402

MAC = ROOT / "packaging" / "mac"
APP = "/Applications/Example.app"
HOST = "/Applications/Merope.app/Contents/MacOS/Merope"


def exists_only(*paths):
    return lambda p: p in paths


class HostPath(unittest.TestCase):
    def test_host_from_env_or_executable(self):
        self.assertEqual(mac_identity.host_path({"MEROPE_HOST": HOST}, "/x/python3.12", exists_only(HOST)), HOST)
        self.assertEqual(mac_identity.host_path({}, HOST, exists_only(HOST)), HOST)
        self.assertEqual(mac_identity.host_path({"MEROPE_HOST": HOST}, "/x/python", exists_only()), "")
        self.assertEqual(mac_identity.host_path({"MEROPE_HOST": "/tmp/Merope"}, "/x/python",
                                                exists_only("/tmp/Merope")), "")   # not inside an app

    def test_app_path(self):
        self.assertEqual(mac_identity.app_path({}, HOST, exists_only(HOST)), "/Applications/Merope.app")
        self.assertEqual(mac_identity.app_path({"MEROPE_APP": APP}, "/x/python", exists_only()), APP)
        self.assertEqual(mac_identity.app_path({}, "/x/python", exists_only()), "")

    def test_mode(self):
        self.assertEqual(mac_identity.mode({}, HOST, "win32", exists_only(HOST)), "")
        self.assertEqual(mac_identity.mode({}, "/x/python3.12", "darwin", exists_only()), "python")
        self.assertEqual(mac_identity.mode({}, HOST, "darwin", exists_only(HOST)), "embedded")
        self.assertEqual(mac_identity.mode({"MEROPE_HOST": HOST, "MEROPE_HOST_MODE": "child"}, "/v/bin/python",
                                           "darwin", exists_only(HOST)), "child")

    def test_python_cmd_goes_through_the_host_on_a_mac_only(self):
        env = {"MEROPE_HOST": HOST, "MEROPE_HOST_MODE": "child"}
        self.assertEqual(mac_identity.python_cmd(env, "/v/bin/python", "darwin", exists_only(HOST)), [HOST])
        self.assertEqual(mac_identity.python_cmd({}, "/v/bin/python", "darwin", exists_only()), ["/v/bin/python"])
        self.assertEqual(mac_identity.python_cmd(env, r"C:\v\python.exe", "win32", exists_only(HOST)),
                         [r"C:\v\python.exe"])


class EmbeddedArgs(unittest.TestCase):
    def test_isolation_flags_keep_the_venv_reachable(self):
        f = mac_identity.embedded_args
        self.assertEqual(f(["-m", "merope.fx"]), ["-m", "merope.fx"])
        self.assertEqual(f(["-I", "-m", "x", "-I"]), ["-sP", "-m", "x", "-I"])   # only options before -m change
        self.assertEqual(f(["-E", "-u", "-c", "print(1)"]), ["-u", "-c", "print(1)"])
        self.assertEqual(f(["-IB", "script.py", "-E"]), ["-sPB", "script.py", "-E"])
        self.assertEqual(f(["-X", "utf8", "-W", "ignore", "-m", "m"]), ["-X", "utf8", "-W", "ignore", "-m", "m"])
        self.assertEqual(f(["-Xutf8", "-cimport os"]), ["-Xutf8", "-cimport os"])
        self.assertEqual(f(["--check-hash-based-pycs", "never", "-m", "m"]),
                         ["--check-hash-based-pycs", "never", "-m", "m"])
        self.assertEqual(f([]), [])

    def test_swift_mirror_has_the_same_rules(self):
        src = (MAC / "Host.swift").read_text(encoding="utf-8")
        body = src[src.index("func embeddedArgs"):src.index("var childPid")]
        for bit in ('if ch == "E" { continue }', 'flags += "sP"', '"cmWX"', '"--check-hash-based-pycs"'):
            self.assertIn(bit, body)


class Processes(unittest.TestCase):
    def test_is_host_process(self):
        f = mac_identity.is_host_process
        self.assertTrue(f("Merope", HOST, [HOST, "-m", "merope.main"]))
        self.assertTrue(f("Merope", HOST, [HOST, "-m", "merope.fx"]))
        self.assertFalse(f("Merope", HOST, [HOST]))                       # the app being launched, not Python
        self.assertFalse(f("Merope", HOST, [HOST, "-m", "merope.restart", "--finish"]))   # a restart helper
        self.assertFalse(f("Safari", "/Applications/Safari.app/Contents/MacOS/Safari", ["Safari"]))

    def test_restart_recognises_python_inside_the_host(self):
        from merope import restart
        proc = mock.Mock()
        proc.name.return_value = "Merope"
        proc.exe.return_value = HOST
        proc.cmdline.return_value = [HOST, "-m", "merope.main"]
        with mock.patch.object(restart.sys, "platform", "darwin"):
            self.assertTrue(restart._is_merope(proc))
            proc.cmdline.return_value = [HOST]
            self.assertFalse(restart._is_merope(proc))
            py = mock.Mock()
            py.name.return_value = "python3.12"
            py.exe.return_value = "/v/bin/python3.12"
            py.cmdline.return_value = ["/v/bin/python3.12", "-m", "merope.fx"]
            self.assertTrue(restart._is_merope(py))

    def test_restart_helper_and_overlay_start_through_the_host(self):
        from merope import fxclient, restart
        with mock.patch("merope.mac_identity.python_cmd", return_value=[HOST]), \
                mock.patch.object(fxclient.subprocess, "Popen") as P:
            fxclient.FxClient._popen_fx()
        self.assertEqual(P.call_args[0][0], [HOST, "-m", "merope.fx"])
        with mock.patch("merope.mac_identity.python_cmd", return_value=[HOST]), \
                mock.patch.object(restart, "save_state", return_value={"jobs": []}), \
                mock.patch.object(restart.subprocess, "Popen") as P, mock.patch("builtins.print"):
            restart.restart_now()
        self.assertEqual(P.call_args[0][0], [HOST, "-m", "merope.restart", "--finish"])


class QuitAndReopen(unittest.TestCase):
    def test_script_waits_then_opens_a_new_instance(self):
        s = mac_identity.relaunch_script("/Applications/My Apps/Merope.app", [4242, 17])
        self.assertIn("kill -0 4242", s)
        self.assertIn("kill -0 17", s)
        self.assertTrue(s.endswith("/usr/bin/open -n '/Applications/My Apps/Merope.app'"))
        self.assertLess(s.index("while"), s.index("open -n"))
        bash = shutil.which("bash")
        if bash:
            self.assertEqual(subprocess.run([bash, "-n", "-c", s]).returncode, 0)

    def test_quits_after_starting_the_helper(self):
        order = []
        popen = mock.Mock(side_effect=lambda *a, **k: order.append("helper"))
        ok = mac_identity.quit_and_reopen(app="/Applications/Merope.app", pids=[99], popen=popen,
                                          quit_fn=lambda: order.append("quit"))
        self.assertTrue(ok)
        self.assertEqual(order, ["helper", "quit"])
        args, kw = popen.call_args
        self.assertEqual(args[0][:2], ["/bin/sh", "-c"])
        self.assertIn("open -n /Applications/Merope.app", args[0][2])
        self.assertTrue(kw["start_new_session"])

    def test_no_app_no_quit(self):
        quit_fn, popen = mock.Mock(), mock.Mock()
        self.assertFalse(mac_identity.quit_and_reopen(app="", popen=popen, quit_fn=quit_fn))
        quit_fn.assert_not_called()
        popen.assert_not_called()

    def test_app_object_quits_on_its_gui_thread(self):
        app = types.SimpleNamespace(quit=mock.Mock(), ui=mock.Mock())
        mac_identity.quit_and_reopen(app, app="/Applications/Merope.app", pids=[1], popen=mock.Mock())
        app.ui.assert_called_once_with(app.quit)


class SiteCustomize(unittest.TestCase):
    def load(self):
        spec = importlib.util.spec_from_file_location("merope_host_site", MAC / "host" / "sitecustomize.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod

    def test_adds_the_venv_and_cleans_the_environment(self):
        mod = self.load()
        with tempfile.TemporaryDirectory() as venv:
            sp = os.path.join(venv, "lib", "python3.12", "site-packages")
            os.makedirs(sp)
            fake_sys = types.SimpleNamespace(version_info=(3, 12, 7), path=["/base/lib/python312.zip",
                                             "/base/lib/python3.12", "/base/lib/python3.12/site-packages"],
                                             prefix="/base", exec_prefix="/base", executable="/x")
            site_mod = types.SimpleNamespace(addsitedir=lambda p: fake_sys.path.append(p))
            env = {"MEROPE_VENV": venv, "MEROPE_HOST": HOST, "PYTHONHOME": "/base", "PYTHONPATH": "/app/host"}
            mod.boot(env, fake_sys, site_mod)
        self.assertEqual(fake_sys.path, ["/base/lib/python312.zip", "/base/lib/python3.12", sp,
                                         "/base/lib/python3.12/site-packages"])
        self.assertEqual((fake_sys.prefix, fake_sys.exec_prefix), (venv, venv))
        self.assertEqual(fake_sys.executable, HOST)
        self.assertNotIn("PYTHONHOME", env)
        self.assertNotIn("PYTHONPATH", env)


class Packaging(unittest.TestCase):
    def test_host_runs_python_inside_itself(self):
        src = (MAC / "Host.swift").read_text(encoding="utf-8")
        for bit in ("Py_BytesMain", "RTLD_GLOBAL", "PYTHONHOME", "Contents/Resources/host", "merope-launch",
                    "--merope-probe", "--merope-request", "CGPreflightScreenCaptureAccess",
                    "CGRequestScreenCaptureAccess", "SCShareableContent", "AEDeterminePermissionToAutomateTarget",
                    "AVCaptureDevice", "AXIsProcessTrusted", "MEROPE_HOST_MODE", "__PYVENV_LAUNCHER__"):
            self.assertIn(bit, src)
        # the only exec is into the bash launcher; the venv's python runs as a child (Process), never exec'd
        self.assertEqual(src.count("execOrDie("), 2)    # its definition and the launcher
        self.assertIn('execOrDie("/bin/bash"', src)
        self.assertIn('Process()', src[src.index("no libpython"):])

    def test_info_plist(self):
        raw = (MAC / "Info.plist").read_text(encoding="utf-8").replace("__VERSION__", "1.0.0")
        d = plistlib.loads(raw.encode("utf-8"))
        self.assertEqual(d["CFBundleIdentifier"], "com.iwuvu.merope")
        self.assertEqual(d["CFBundleName"], "Merope")
        self.assertEqual(d["CFBundleExecutable"], "Merope")
        for k in ("NSMicrophoneUsageDescription", "NSSpeechRecognitionUsageDescription",
                  "NSAppleEventsUsageDescription", "NSScreenCaptureUsageDescription"):
            self.assertTrue(d.get(k, "").startswith("Merope"), k)

    def test_entitlements(self):
        d = plistlib.loads((MAC / "Merope.entitlements").read_bytes())
        for k in ("com.apple.security.automation.apple-events", "com.apple.security.device.audio-input",
                  "com.apple.security.cs.disable-library-validation"):
            self.assertIs(d.get(k), True, k)
        self.assertNotIn("com.apple.security.app-sandbox", d)

    def test_launcher_execs_the_host(self):
        sh = (MAC / "Merope").read_text(encoding="utf-8")
        self.assertNotIn("\r", sh)
        self.assertIn('exec "$MEROPE_HOST" -m merope.main', sh)
        self.assertLess(sh.index('exec "$MEROPE_HOST"'), sh.index('exec "$HOME_DIR/.venv/bin/python"'))
        self.assertIn("*/Contents/MacOS/Merope\\ *", sh)     # another copy's host counts as another Merope
        bash = shutil.which("bash")
        if bash:
            self.assertEqual(subprocess.run([bash, "-n", str(MAC / "Merope")]).returncode, 0)

    def test_release_workflow_builds_and_signs_the_host(self):
        import yaml
        wf = ROOT.parent / ".github" / "workflows" / "release-merope.yml"
        if not wf.exists():
            self.skipTest("workflow is outside this checkout")
        doc = yaml.safe_load(wf.read_text(encoding="utf-8"))
        run = "\n".join(s.get("run", "") for s in doc["jobs"]["mac"]["steps"])
        self.assertIn("packaging/mac/Host.swift", run)
        self.assertIn("-weak_framework -Xlinker ScreenCaptureKit", run)
        self.assertIn('"$APP/Contents/MacOS/merope-launch"', run)
        self.assertIn("host/sitecustomize.py", run)
        self.assertIn("--options runtime --entitlements merope/packaging/mac/Merope.entitlements", run)
        self.assertNotIn("--deep", run)


if __name__ == "__main__":
    unittest.main()
