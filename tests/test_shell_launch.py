"""Web shell launch (merope/web_shell.py): binary lookup, config switch, the READY/VISIBLE/stdin protocol with a
fake shell process, restart once then fall back to QML, routing of island/ask/chat, the updater's locked-binary
swap. Set MEROPE_TEST_REAL_SHELL=1 to also start the built Tauri shell (target/debug) against a real in-process
Orchestrator and wait for its hub window to say sys.hello."""
import time
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ["MEROPE_NO_MOTOR"] = "1"

from merope import web_shell as W  # noqa: E402

FAKE = r'''
import json, os, sys
views = os.environ.get("MEROPE_SHELL_VIEWS", "")
print("MEROPE_SHELL_READY views=" + views, flush=True)
if os.environ.get("FAKE_DIE"):
    sys.exit(3)
for line in sys.stdin:
    c = json.loads(line)
    if c["cmd"] == "quit":
        break
    on = {"show": 1, "hide": 0}.get(c["cmd"], 1)
    print("MEROPE_SHELL_VISIBLE view=%s on=%d" % (c["view"], on), flush=True)
'''


class App:
    def __init__(self):
        self.cfg = {}
        self.shell = None
        self.ran = []

    def ui(self, fn, *a):
        self.ran.append(fn)
        fn(*a)


def wait(pred, t=10.0):
    end = time.time() + t
    while time.time() < end:
        if pred():
            return True
        time.sleep(0.02)
    return False


class LookupTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def test_find_exe_order(self):
        self.assertIsNone(W.find_exe(self.root, "win32", env={}))
        dev = self.root / "target" / "debug" / "merope-shell.exe"
        dev.parent.mkdir(parents=True)
        dev.write_bytes(b"x")
        self.assertEqual(W.find_exe(self.root, "win32", env={}), dev)
        pkg = self.root / "shell" / "win-x64" / "merope-shell.exe"
        pkg.parent.mkdir(parents=True)
        pkg.write_bytes(b"x")
        self.assertEqual(W.find_exe(self.root, "win32", env={}), pkg, "the packaged one wins")
        mac = self.root / "shell" / "mac" / "merope-shell"
        mac.parent.mkdir(parents=True)
        mac.write_bytes(b"x")
        self.assertEqual(W.find_exe(self.root, "darwin", env={}), mac)
        self.assertEqual(W.find_exe(self.root, "win32", env={"MEROPE_SHELL": str(mac)}), mac)
        self.assertIsNone(W.find_exe(self.root, "win32", env={"MEROPE_SHELL": str(self.root / "nope")}))

    def test_enabled_switch(self):
        exe = Path("x")
        self.assertTrue(W.enabled({}, exe, env={}), "on by default when present")
        self.assertFalse(W.enabled({}, None, env={}))
        self.assertFalse(W.enabled({"shell": {"enabled": False}}, exe, env={}))
        self.assertFalse(W.enabled({}, exe, env={"MEROPE_NO_SHELL": "1"}))

    def test_clean_old_binaries(self):
        d = self.root / "shell" / "win-x64"
        d.mkdir(parents=True)
        (d / "merope-shell.exe").write_bytes(b"new")
        (d / "merope-shell.exe.old-123").write_bytes(b"old")
        W.clean_old(self.root)
        self.assertEqual(sorted(p.name for p in d.iterdir()), ["merope-shell.exe"])

    def test_updater_swaps_a_locked_binary(self):
        from merope import updater
        target = self.root / "merope-shell.exe"
        target.write_bytes(b"old")
        tmp = self.root / "merope-shell.exe.new"
        tmp.write_bytes(b"new")
        real = os.replace
        calls = []

        def locked(src, dst):          # Windows: a running exe can be renamed but not overwritten
            calls.append((Path(src).name, Path(dst).name))
            if Path(dst) == target and Path(src) == tmp and len(calls) == 1:
                raise PermissionError("in use")
            return real(src, dst)
        updater.os.replace = locked
        try:
            updater._replace(tmp, target)
        finally:
            updater.os.replace = real
        self.assertEqual(target.read_bytes(), b"new")
        self.assertEqual(len(list(self.root.glob("merope-shell.exe.old-*"))), 1)


class FakeShellTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        (self.tmp / "data").mkdir()
        self.script = self.tmp / "fake_shell.py"
        self.script.write_text(FAKE, encoding="utf-8")
        self.spawned = []

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def popen(self, die_times=0):
        count = {"n": 0}

        def go(argv, **kw):
            count["n"] += 1
            env = dict(kw.pop("env"))
            if count["n"] <= die_times:
                env["FAKE_DIE"] = "1"
            self.spawned.append(env)
            return subprocess.Popen([sys.executable, str(self.script)], env=env, **kw)
        return go

    def shell(self, die_times=0, app=None):
        from merope.face_bus import FaceBus
        bus = FaceBus()
        ws = W.WebShell(app or App(), self.script, bus=bus, popen=self.popen(die_times), root=self.tmp,
                        serve_orch=False)
        return ws, bus

    def test_ready_views_and_stdin_commands(self):
        app = App()
        ws, bus = self.shell(app=app)
        app.web_shell = ws
        self.assertFalse(W.take(app, "chat"), "not live yet: the QML window opens")
        self.assertTrue(ws.start())
        self.assertTrue(ws.live)
        env = self.spawned[0]
        self.assertEqual(env["MEROPE_SHELL_VIEWS"], "island,ask,chat,voice,box")
        self.assertEqual(env["MEROPE_SPAWN_MOTOR"], "0")
        self.assertEqual(len(env["MEROPE_RPC_TOKEN"]), 64)
        self.assertTrue(W.take(app, "chat"))
        self.assertTrue(wait(lambda: "chat" in ws.visible))
        self.assertTrue(bus.views_visible, "cursor streaming turns on while a view is visible")
        self.assertTrue(W.take(app, "chat"), "already open: taken without a second command")
        self.assertFalse(W.take(app, "settings"), "only the four views move to the shell")
        ws.hide("chat")
        self.assertTrue(wait(lambda: not ws.visible))
        self.assertFalse(bus.views_visible)
        self.assertTrue(W.take_toggle(app, "ask"))
        self.assertTrue(wait(lambda: "ask" in ws.visible))
        ws.stop()
        self.assertTrue(wait(lambda: ws.proc.poll() is not None))
        self.assertEqual(ws.restarts, 0, "a quit is not a crash")
        self.assertFalse(W.take(app, "chat"))
        self.assertTrue((self.tmp / "data" / "merope-shell.log").exists())

    def test_voice_orb_never_pops_up(self):
        """The owner removed the pop-up voice orb: listening or speaking never opens it; an open one closes on idle."""
        app = App()
        ws, _ = self.shell(app=app)
        self.assertTrue(ws.start())
        ws.note_state("listening")
        ws.note_state("speaking")
        time.sleep(0.2)
        self.assertNotIn("voice", ws.visible)
        self.assertTrue(ws.show("voice"))
        self.assertTrue(wait(lambda: "voice" in ws.visible))
        W.VOICE_HIDE_S, old = 0.05, W.VOICE_HIDE_S
        try:
            ws.note_state("idle")
            self.assertTrue(wait(lambda: "voice" not in ws.visible))
        finally:
            W.VOICE_HIDE_S = old
            ws.stop()

    def test_crash_restarts_once(self):
        ws, _ = self.shell(die_times=1)
        self.assertTrue(ws.start())
        self.assertTrue(wait(lambda: len(self.spawned) == 2 and ws.live))
        self.assertEqual(ws.restarts, 1)
        self.assertFalse(ws.failed)
        ws.stop()

    def test_second_crash_falls_back_to_qml(self):
        app = App()
        ws, _ = self.shell(die_times=2, app=app)
        app.web_shell = ws
        ws.start()
        self.assertTrue(wait(lambda: ws.failed))
        self.assertEqual(len(self.spawned), 2)
        self.assertFalse(ws.live)
        self.assertFalse(W.take(app, "island"), "QML island again")

    def test_no_ready_falls_back(self):
        silent = self.tmp / "silent.py"
        silent.write_text("import time; time.sleep(30)", encoding="utf-8")
        W.READY_TIMEOUT_S, old = 0.5, W.READY_TIMEOUT_S
        try:
            ws = W.WebShell(App(), silent, popen=lambda a, **kw: subprocess.Popen([sys.executable, str(silent)], **kw),
                            root=self.tmp, serve_orch=False)
            self.assertFalse(ws.start())
            self.assertTrue(ws.failed)
            self.assertTrue(wait(lambda: ws.proc.poll() is not None))
        finally:
            W.READY_TIMEOUT_S = old

    def test_missing_binary_starts_nothing(self):
        ws = W.WebShell(App(), None, root=self.tmp)
        self.assertFalse(ws.start())
        self.assertIsNone(ws.proc)


class ServerEnvTests(unittest.TestCase):
    def test_in_process_orchestrator_port_and_face_handlers(self):
        from merope.face_bus import FaceBus
        tmp = Path(tempfile.mkdtemp())
        try:
            bus = FaceBus()
            ws = W.WebShell(App(), Path(sys.executable), bus=bus, root=tmp)
            self.assertTrue(ws._start_server())
            self.assertTrue(ws.port)
            self.assertEqual(ws.env()["MEROPE_ORCH_PORT"], str(ws.port))
            self.assertIn("ask.send", ws.orch.handlers)
            self.assertIsNone(ws.orch.motor, "Merope's own server never starts Motor")
            ws.server.shutdown()
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


@unittest.skipUnless(os.environ.get("MEROPE_TEST_REAL_SHELL") == "1", "set MEROPE_TEST_REAL_SHELL=1")
class RealShellTests(unittest.TestCase):
    """The built Tauri shell in hosted mode: windows created, READY, the hub connects (face.state flows), show/hide."""

    def test_hosted_shell(self):
        from merope.face_bus import FaceBus
        root = Path(__file__).resolve().parents[1]
        exe = W.find_exe(root)
        self.assertIsNotNone(exe, "build it: pnpm --filter @merope/shell tauri build --debug --no-bundle")
        tmp = Path(tempfile.mkdtemp())
        (tmp / "data").mkdir()
        bus = FaceBus(quiet_fn=lambda: False)
        ws = W.WebShell(App(), exe, bus=bus, root=tmp)
        t0 = time.time()
        try:
            self.assertTrue(ws.start())
            ready_s = time.time() - t0
            self.assertTrue(wait(lambda: bus.active, 30), "the shell's hub window said sys.hello")
            print(f"\n[real shell] READY after {ready_s:.1f}s, hub connected after {time.time() - t0:.1f}s")
            self.assertTrue(ws.show("chat"))
            self.assertTrue(wait(lambda: "chat" in ws.visible))
            ws.hide("chat")
            self.assertTrue(wait(lambda: not ws.visible))
        finally:
            ws.stop()
            print((tmp / "data" / "merope-shell.log").read_text(encoding="utf-8", errors="replace")[-1500:])
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
