"""The web shell (apps/shell, Tauri) as Merope's face: start it, open its view windows, keep QML as the fallback.

Plugin (main.PLUGINS "web_shell"). At startup, when the shell binary is present and config `shell.enabled` is on
(the default when it is present):

1. the face bus (merope/face_bus.py) listens to Merope's signals;
2. an Orchestrator WebSocket server runs inside this process (127.0.0.1, random port, per-launch token);
3. the shell starts as a child with MEROPE_SHELL_VIEWS=island,ask,chat,voice, MEROPE_ORCH_PORT and
   MEROPE_RPC_TOKEN (apps/shell/src-tauri/src/host.rs). It creates one hidden window per view
   (`index.html?view=<view>`), says `MEROPE_SHELL_READY` on stdout and takes JSON commands on stdin;
4. while it is live, the island, the Ask bar and Chat open as shell windows (`take(app, view)` is called by
   ui/island.py, ui/quickask.py and ui/shell.py) and the QML ones stay hidden. Settings and the rest stay QML.

Supervision: if the shell exits on its own it is restarted once; a second exit (or no READY in time) leaves it
off for this run and the QML island / Ask bar / Chat are used again. Quitting Merope closes its stdin and the
shell exits (host.rs never outlives her); a stuck one is killed.

Binary lookup (first that exists): $MEROPE_SHELL; <merope>/shell/<platform>/merope-shell[.exe] (packaged by the
release workflow, delivered by the updater too); <merope>/target/{release,debug}/merope-shell[.exe] (a dev build).
Zero cost when absent: nothing is started and the face bus never ticks.
"""
from __future__ import annotations

import json
import os
import secrets
import subprocess
import sys
import threading
import time
import traceback
from pathlib import Path
from typing import Any

from .config import ROOT

VIEWS = ("island", "ask", "chat", "voice")
READY_TIMEOUT_S = 25.0
SERVER_TIMEOUT_S = 20.0
STOP_WAIT_S = 3.0
MAX_RESTARTS = 1
VOICE_HIDE_S = 1.2          # the voice orb stays this long after she stops listening/speaking
LOG_MAX = 1_000_000


def platform_dir(sys_platform: str = sys.platform) -> str:
    return "win-x64" if sys_platform == "win32" else "mac" if sys_platform == "darwin" else "linux"


def exe_name(sys_platform: str = sys.platform) -> str:
    return "merope-shell.exe" if sys_platform == "win32" else "merope-shell"


def find_exe(root: Path = ROOT, sys_platform: str = sys.platform, env: dict | None = None) -> Path | None:
    env = os.environ if env is None else env
    if env.get("MEROPE_SHELL"):
        p = Path(env["MEROPE_SHELL"])
        return p if p.is_file() else None
    name = exe_name(sys_platform)
    for p in (root / "shell" / platform_dir(sys_platform) / name,
              root / "target" / "release" / name, root / "target" / "debug" / name):
        if p.is_file():
            return p
    return None


def enabled(cfg: dict, exe: Path | None, env: dict | None = None) -> bool:
    """On by default when the binary is there; config shell.enabled false or MEROPE_NO_SHELL=1 turns it off."""
    env = os.environ if env is None else env
    if exe is None or env.get("MEROPE_NO_SHELL") == "1":
        return False
    return bool(((cfg or {}).get("shell") or {}).get("enabled", True))


def clean_old(root: Path = ROOT):
    """The updater renames a running shell binary aside (*.old-<n>) before writing the new one: drop those."""
    d = root / "shell"
    if not d.is_dir():
        return
    for p in d.rglob("*.old-*"):
        try:
            p.unlink()
        except OSError:
            pass


class WebShell:
    def __init__(self, app, exe: Path | None, bus=None, popen=subprocess.Popen, root: Path = ROOT,
                 serve_orch: bool = True):
        self.app = app
        self.exe = exe
        self.bus = bus
        self.popen = popen
        self.root = root
        self.serve_orch = serve_orch
        self.proc: subprocess.Popen | None = None
        self.live = False
        self.failed = False
        self.quitting = False
        self.restarts = 0
        self.visible: set[str] = set()
        self.port: int | None = None
        self.token = secrets.token_hex(32)
        self.server: Any = None
        self.orch: Any = None
        self._ready = threading.Event()
        self._lock = threading.Lock()
        self._voice_timer: threading.Timer | None = None

    # ------------------------------------------------------------------ start / stop
    def start(self) -> bool:
        """Blocking (run it on a thread): the in-process Orchestrator, then the shell."""
        if self.exe is None:
            return False
        clean_old(self.root)
        if self.serve_orch and not self._start_server():
            self.failed = True
            return False
        return self._spawn()

    def _start_server(self) -> bool:
        from . import orchestrator
        got = threading.Event()

        def ready(port, server, orch):
            self.port, self.server, self.orch = port, server, orch
            got.set()

        def run():
            try:
                orch = orchestrator.Orchestrator(self.root / "data", motor=False)
                if self.bus is not None:
                    self.bus.register(orch)
                orchestrator.serve(0, self.token, orch=orch, on_ready=ready)
            except Exception:  # noqa: BLE001
                traceback.print_exc()
                got.set()
        threading.Thread(target=run, daemon=True, name="shell-orchestrator").start()
        if not got.wait(SERVER_TIMEOUT_S) or not self.port:
            print("[shell] the in-process Orchestrator did not start; using the QML windows", flush=True)
            return False
        print(f"[shell] orchestrator on 127.0.0.1:{self.port}", flush=True)
        return True

    def env(self) -> dict:
        e = dict(os.environ)
        e.update({"MEROPE_SHELL_VIEWS": ",".join(VIEWS), "MEROPE_ROOT": str(self.root), "MEROPE_SPAWN_MOTOR": "0",
                  "MEROPE_RPC_TOKEN": self.token})
        if self.port:
            e["MEROPE_ORCH_PORT"] = str(self.port)
        return e

    def _log_file(self):
        p = self.root / "data" / "merope-shell.log"
        try:
            p.parent.mkdir(parents=True, exist_ok=True)
            mode = "w" if p.exists() and p.stat().st_size > LOG_MAX else "a"
            f = open(p, mode, encoding="utf-8")
            f.write(f"\n=== shell start {time.strftime('%Y-%m-%d %H:%M:%S')} ===\n")
            f.flush()
            return f
        except OSError:
            return subprocess.DEVNULL

    def _spawn(self) -> bool:
        self._ready.clear()
        self.live = False
        log = self._log_file()
        try:
            self.proc = self.popen([str(self.exe)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=log,
                                   env=self.env(), cwd=str(self.exe.parent))
        except Exception as e:  # noqa: BLE001
            print(f"[shell] could not start {self.exe}: {e}; using the QML windows", flush=True)
            self.failed = True
            return False
        finally:
            if hasattr(log, "close"):
                log.close()           # the child has its own handle
        proc = self.proc
        threading.Thread(target=self._read, args=(proc,), daemon=True, name="shell-stdout").start()
        if not self._ready.wait(READY_TIMEOUT_S):
            print("[shell] no READY from the shell; using the QML windows", flush=True)
            self._kill(proc)
            self.failed = True
            return False
        print(f"[shell] live (pid {proc.pid})", flush=True)
        return True

    def _read(self, proc):
        try:
            for raw in proc.stdout:
                self.on_line(raw.decode("utf-8", "replace").strip() if isinstance(raw, bytes) else str(raw).strip())
        except Exception:  # noqa: BLE001
            pass
        code = proc.wait()
        if proc is self.proc:
            self.on_exit(code)

    def on_line(self, line: str):
        if line.startswith("MEROPE_SHELL_READY"):
            self.live = True
            self._ready.set()
            self._hide_qml()
        elif line.startswith("MEROPE_SHELL_VISIBLE"):
            kv = dict(x.split("=", 1) for x in line.split()[1:] if "=" in x)
            view, on = kv.get("view", ""), kv.get("on") == "1"
            with self._lock:
                (self.visible.add if on else self.visible.discard)(view)
                any_visible = bool(self.visible)
            if self.bus is not None:
                self.bus.views_visible = any_visible

    def on_exit(self, code):
        with self._lock:
            self.live = False
            self.visible.clear()
        if self.bus is not None:
            self.bus.views_visible = False
        if self.quitting:
            return
        if self.restarts < MAX_RESTARTS:
            self.restarts += 1
            print(f"[shell] exited ({code}); restarting it once", flush=True)
            threading.Thread(target=self._spawn, daemon=True, name="shell-restart").start()
        else:
            self.failed = True
            print(f"[shell] exited again ({code}); back to the QML island, Ask bar and Chat for this run", flush=True)

    def stop(self):
        self.quitting = True
        self.live = False
        proc = self.proc
        if proc is not None and proc.poll() is None:
            try:
                self._send({"cmd": "quit"})
                proc.stdin.close()
            except Exception:  # noqa: BLE001
                pass
            try:
                proc.wait(STOP_WAIT_S)
            except Exception:  # noqa: BLE001
                self._kill(proc)
        if self.server is not None:
            try:
                self.server.shutdown()
            except Exception:  # noqa: BLE001
                pass
        if self.bus is not None:
            self.bus.stop()

    @staticmethod
    def _kill(proc):
        try:
            proc.kill()
        except Exception:  # noqa: BLE001
            pass

    # ------------------------------------------------------------------ views
    def _send(self, cmd: dict) -> bool:
        proc = self.proc
        if proc is None or proc.poll() is not None or proc.stdin is None:
            return False
        try:
            with self._lock:
                proc.stdin.write((json.dumps(cmd) + "\n").encode("utf-8"))
                proc.stdin.flush()
            return True
        except Exception:  # noqa: BLE001
            return False

    def show(self, view: str) -> bool:
        """True when the shell took it (the caller then leaves its QML window closed)."""
        if not self.live or view not in VIEWS:
            return False
        if view in self.visible and view != "ask":
            return True
        return self._send({"cmd": "show", "view": view})

    def hide(self, view: str) -> bool:
        return self.live and self._send({"cmd": "hide", "view": view})

    def toggle(self, view: str) -> bool:
        return self.live and view in VIEWS and self._send({"cmd": "toggle", "view": view})

    def _hide_qml(self):
        """The shell is up: close the QML island and Ask bar if they happen to be open."""
        def go():
            sh = getattr(self.app, "shell", None)
            try:
                if sh is not None and getattr(sh, "island", None) is not None and sh.island._open:
                    sh.island.close_island("shell")
            except Exception:  # noqa: BLE001
                pass
            try:
                qa = getattr(self.app, "quick_ask", None)
                if qa is not None and qa._get_opened():
                    qa.close(give_back=False)
            except Exception:  # noqa: BLE001
                pass
        try:
            self.app.ui(go)
        except Exception:  # noqa: BLE001
            pass

    def note_state(self, state: str = "", **_):
        """The voice orb: shown while she listens or speaks, hidden a moment after."""
        if not self.live or not ((self.app.cfg.get("shell") or {}).get("voice_window", True)):
            return
        if state in ("listening", "speaking"):
            if self._voice_timer is not None:
                self._voice_timer.cancel()
                self._voice_timer = None
            self.show("voice")
        elif state == "idle" and "voice" in self.visible and self._voice_timer is None:
            t = threading.Timer(VOICE_HIDE_S, self._voice_done)
            t.daemon = True
            self._voice_timer = t
            t.start()

    def _voice_done(self):
        self._voice_timer = None
        self.hide("voice")


# ---------------------------------------------------------------------------------------------- the app's hooks
def get(app) -> WebShell | None:
    return app.__dict__.get("web_shell") if hasattr(app, "__dict__") else None


def take(app, view: str) -> bool:
    """ui/island.py, ui/quickask.py, ui/shell.py: open `view` in the web shell instead of the QML window.
    False (the QML window opens) when the shell is missing, off, starting or gone."""
    ws = get(app)
    try:
        return bool(ws is not None and ws.show(view))
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        return False


def take_toggle(app, view: str) -> bool:
    ws = get(app)
    try:
        return bool(ws is not None and ws.toggle(view))
    except Exception:  # noqa: BLE001
        return False


def setup(app):
    from .face_bus import FaceBus
    bus = FaceBus().attach(app)
    app.face_bus = bus
    if not getattr(app, "need_mic", True):        # --selftest: no shell
        return
    exe = find_exe()
    if not enabled(app.cfg, exe):
        if exe is None:
            print("[shell] web shell not installed; using the QML windows", flush=True)
        return
    ws = WebShell(app, exe, bus=bus)
    app.web_shell = ws
    app.on("state", ws.note_state)
    bus.start()
    threading.Thread(target=ws.start, daemon=True, name="shell-start").start()


def shutdown(app):
    ws = get(app)
    if ws is not None:
        ws.stop()
    bus = app.__dict__.get("face_bus") if hasattr(app, "__dict__") else None
    if bus is not None:
        bus.stop()
