"""WhatsApp as a linked device (Tier 1 API), with WhatsApp on screen (macros/whatsapp.py) as the fallback.

The bridge is neonize (github.com/krypton-byte/neonize, Apache-2.0): Python bindings for whatsmeow (the Go library
behind lharries/whatsapp-mcp) that ship the compiled Go core inside the wheel for Windows x64/arm64 and macOS
arm64/x86_64. So no Go toolchain and no C compiler on either machine (whatsapp-mcp needs Go, and CGO/gcc on Windows).
It is installed on first use into data/wa-bridge/py (pip --target, ~25 MB), not into the app's own packages, so its
pinned protobuf etc. never clash with Merope's.

    python -m merope.wa_bridge serve --dir data/wa-bridge --port N      (the worker; Merope starts it)

The worker runs in its own process (the Go core can't take the UI down), supervised: restarted with back-off if it
dies, stopped on quit, and it exits by itself when Merope's process is gone. It listens on 127.0.0.1 only and wants a
per-run token. The session (data/wa-bridge/session.sqlite3) stays on this computer; only WhatsApp's own servers are
contacted. Link once: Settings > Integrations > WhatsApp > Link WhatsApp, then scan the QR from the phone
(WhatsApp > Settings > Linked devices > Link a device).

    status() -> "linked" | "needs_qr" | "off"
    qr() -> {"code": str, "png": "data:image/png;base64,..."} while a QR is waiting, else {}
    contacts() -> [(jid, name)]   people and groups
    send_text(jid, text) / send_file(jid, path, caption) -> {"id": message id, "ts": server time}
    link() / unlink() / start() / stop()
"""
from __future__ import annotations

import argparse
import json
import os
import secrets as _secrets
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

PACKAGE = "neonize==0.12.4"      # the whatsmeow build; bump deliberately (protocol changes come with new versions)
NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0
STATES = ("linked", "needs_qr", "off")


class BridgeError(RuntimeError):
    pass


def _root() -> Path:
    from .config import ROOT
    return ROOT


def mode(cfg: dict | None) -> str:
    """config whatsapp.bridge: "auto" (use it when linked; the default) or "off" (always the app on screen)."""
    v = str(((cfg or {}).get("whatsapp") or {}).get("bridge", "auto")).strip().lower()
    return "off" if v in ("off", "no", "false", "0", "screen", "never") else "auto"


# ================================================================================================ the manager
class Bridge:
    """The supervised worker, seen from Merope. Thread-safe; every call is quick and never raises except send_*."""

    def __init__(self, folder: Path | None = None, python: str | None = None):
        self.dir = Path(folder) if folder else _root() / "data" / "wa-bridge"
        self.python = python or sys.executable
        self.proc: subprocess.Popen | None = None
        self.port = 0
        self.token = ""
        self.wanted = False
        self.restarts = 0
        self.last_error = ""
        self.installing = False
        self._lock = threading.RLock()
        self._watch: threading.Thread | None = None
        self._contacts: tuple[float, list] = (0.0, [])

    # ---- files
    @property
    def lib(self) -> Path:
        return self.dir / "py"

    @property
    def session(self) -> Path:
        return self.dir / "session.sqlite3"

    def installed(self) -> bool:
        return (self.lib / "neonize" / "__init__.py").is_file()

    def has_session(self) -> bool:
        return self.session.is_file()

    def install(self) -> tuple[bool, str]:
        """pip install neonize into data/wa-bridge/py (first use). -> (ok, message)."""
        if self.installed():
            return True, "already installed"
        self.installing = True
        try:
            self.dir.mkdir(parents=True, exist_ok=True)
            uv = shutil.which("uv") or next((str(p) for p in (_root() / "bin" / "uv", _root() / "bin" / "uv.exe")
                                             if p.exists()), None)
            cmds = [[self.python, "-m", "pip", "install", "-q", "--disable-pip-version-check", "--upgrade",
                     "--target", str(self.lib), PACKAGE]]
            if uv:
                cmds.append([uv, "pip", "install", "--python", self.python, "--target", str(self.lib), PACKAGE])
            err = ""
            for cmd in cmds:
                try:
                    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                                       timeout=900, creationflags=NO_WINDOW)
                except (OSError, subprocess.TimeoutExpired) as e:
                    err = str(e)
                    continue
                if r.returncode == 0 and self.installed():
                    return True, "installed the WhatsApp bridge"
                err = (r.stderr or r.stdout).strip()[-400:]
            self.last_error = "couldn't install the WhatsApp bridge: " + (err or "pip failed")
            return False, self.last_error
        finally:
            self.installing = False

    # ---- the process
    attached_pid = 0      # a worker another Merope process started (the palette's orchestrator), found via bridge.json

    @property
    def state_file(self) -> Path:
        return self.dir / "bridge.json"

    def running(self) -> bool:
        if self.proc is not None and self.proc.poll() is None:
            return True
        return bool(self.attached_pid) and _parent_alive(self.attached_pid)

    def _attach(self) -> bool:
        """One worker per session: use the one already running (started by another Merope process)."""
        try:
            s = json.loads(self.state_file.read_text(encoding="utf-8"))
            pid, port, token = int(s["pid"]), int(s["port"]), str(s["token"])
        except (OSError, ValueError, KeyError, TypeError):
            return False
        if pid <= 0 or not _parent_alive(pid):
            return False
        old = (self.port, self.token, self.attached_pid)
        self.port, self.token, self.attached_pid = port, token, pid
        try:
            self._call("GET", "/status", timeout=1.5)
            return True
        except BridgeError:
            self.port, self.token, self.attached_pid = old
            return False

    def start(self) -> bool:
        """Start the worker (installed and not running yet). -> True when it is up."""
        with self._lock:
            self.wanted = True
            if self.running():
                return True
            if self._attach():
                return True
            if not self.installed():
                self.last_error = "the WhatsApp bridge isn't installed yet"
                return False
            self._spawn()
            if self._watch is None or not self._watch.is_alive():
                self._watch = threading.Thread(target=self._supervise, name="wa-bridge-watch", daemon=True)
                self._watch.start()
        return self._wait_up(8.0)

    def _spawn(self):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.port = s.getsockname()[1]
        self.token = _secrets.token_urlsafe(24)
        self.dir.mkdir(parents=True, exist_ok=True)
        log = open(self.dir / "bridge.log", "a", encoding="utf-8", errors="replace")  # noqa: SIM115
        env = {**os.environ, "MEROPE_WA_TOKEN": self.token, "PYTHONIOENCODING": "utf-8"}
        env.pop("PYTHONPATH", None)
        self.proc = subprocess.Popen(
            [self.python, "-m", "merope.wa_bridge", "serve", "--dir", str(self.dir), "--port", str(self.port),
             "--parent", str(os.getpid())],
            cwd=str(_root()), env=env, stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
            creationflags=NO_WINDOW)
        log.close()
        self.attached_pid = 0
        try:        # local only (data/ is git-ignored): lets a second Merope process reach this worker
            self.state_file.write_text(json.dumps({"pid": self.proc.pid, "port": self.port, "token": self.token}),
                                       encoding="utf-8")
        except OSError:
            pass

    def _wait_up(self, secs: float) -> bool:
        end = time.monotonic() + secs
        while time.monotonic() < end:
            if not self.running():
                return False
            try:
                self._call("GET", "/status", timeout=1.5)
                return True
            except BridgeError:
                time.sleep(0.25)
        return False

    def _supervise(self):
        wait = 2.0
        while self.wanted:
            time.sleep(1.0)
            with self._lock:
                if not self.wanted:
                    break
                if self.proc is not None and self.proc.poll() is not None:
                    self.restarts += 1
                    self.last_error = f"the WhatsApp bridge stopped (exit {self.proc.returncode}); restarting"
                    time.sleep(min(wait, 60))
                    wait = min(wait * 2, 60)
                    if self.wanted and self.restarts <= 20:
                        self._spawn()
                elif self.running():
                    wait = 2.0

    def stop(self, quit_attached: bool = False):
        """Stop our worker. A worker another Merope process owns is only let go (quit_attached: stop it too)."""
        with self._lock:
            self.wanted = False
            p, self.proc = self.proc, None
            attached, self.attached_pid = self.attached_pid, 0
        if attached and quit_attached and p is None:
            try:
                urllib.request.urlopen(self._req("POST", "/quit", {}), timeout=1.5).read()
            except Exception:  # noqa: BLE001
                pass
        if p is None or p.poll() is not None:
            return
        try:
            urllib.request.urlopen(self._req("POST", "/quit", {}, p_port=self.port), timeout=1.5).read()
        except Exception:  # noqa: BLE001
            pass
        try:
            p.wait(4)
        except subprocess.TimeoutExpired:
            p.kill()

    # ---- HTTP to the worker
    def _req(self, method, path, body=None, p_port=None):
        data = json.dumps(body).encode() if body is not None else None
        r = urllib.request.Request(f"http://127.0.0.1:{p_port or self.port}{path}", data=data, method=method,
                                   headers={"X-Merope-Token": self.token, "Content-Type": "application/json"})
        return r

    def _call(self, method, path, body=None, timeout=10.0) -> dict:
        if not self.running():
            raise BridgeError("the WhatsApp bridge isn't running")
        try:
            with urllib.request.urlopen(self._req(method, path, body), timeout=timeout) as r:
                out = json.loads(r.read().decode("utf-8") or "{}")
        except urllib.error.HTTPError as e:
            try:
                msg = json.loads(e.read().decode("utf-8")).get("error") or str(e)
            except Exception:  # noqa: BLE001
                msg = str(e)
            raise BridgeError(msg) from e
        except (OSError, ValueError) as e:
            raise BridgeError(f"the WhatsApp bridge didn't answer ({e})") from e
        if isinstance(out, dict) and out.get("error"):
            raise BridgeError(out["error"])
        return out

    # ---- the API
    def info(self) -> dict:
        try:
            return self._call("GET", "/status", timeout=3.0)
        except BridgeError as e:
            return {"error": str(e)}

    def status(self) -> str:
        if not self.running() and not self._attach():
            return "off"
        s = self.info()
        if s.get("error"):
            return "off"
        return "linked" if s.get("linked") else "needs_qr"

    def wait_linked(self, secs: float = 8.0) -> bool:
        """A saved session reconnects in a few seconds after start: wait for it (False if it needs a QR)."""
        end = time.monotonic() + secs
        while time.monotonic() < end:
            s = self.info()
            if s.get("linked"):
                return True
            if s.get("error") or s.get("qr"):
                return False
            time.sleep(0.3)
        return False

    def qr(self) -> dict:
        s = self.info() if self.running() else {}
        return {"code": s["qr"], "png": s.get("png", "")} if s.get("qr") else {}

    def contacts(self, max_age: float = 60.0) -> list:
        t, cached = self._contacts
        if cached and time.monotonic() - t < max_age:
            return list(cached)
        rows = self._call("GET", "/contacts", timeout=20.0).get("contacts") or []
        out = [(str(r[0]), str(r[1])) for r in rows if len(r) >= 2 and str(r[1]).strip()]
        self._contacts = (time.monotonic(), out)
        return list(out)

    def send_text(self, jid: str, text: str) -> dict:
        return self._call("POST", "/send_text", {"jid": jid, "text": text}, timeout=45.0)

    def send_file(self, jid: str, path: str, caption: str = "") -> dict:
        return self._call("POST", "/send_file", {"jid": jid, "path": str(path), "caption": caption or ""},
                          timeout=180.0)

    def link(self) -> tuple[bool, str]:
        """Install if needed and start: the worker then shows a QR (or reconnects a saved session)."""
        if not self.installed():
            ok, msg = self.install()
            if not ok:
                return False, msg
        if not self.start():
            return False, self.last_error or "the WhatsApp bridge didn't start (see data/wa-bridge/bridge.log)"
        return True, "scan the QR with your phone" if self.status() != "linked" else "linked"

    def unlink(self) -> tuple[bool, str]:
        """Log this linked device out (it disappears from the phone's Linked devices) and forget the session."""
        msg = "unlinked"
        if self.running():
            try:
                self._call("POST", "/logout", {}, timeout=15.0)
            except BridgeError as e:
                msg = f"unlinked here (WhatsApp didn't confirm: {e}); remove it on the phone too"
        self.stop(quit_attached=True)
        for suffix in ("", "-wal", "-shm", "-journal"):
            try:
                Path(str(self.session) + suffix).unlink()
            except OSError:
                pass
        try:
            self.state_file.unlink()
        except OSError:
            pass
        self._contacts = (0.0, [])
        return True, msg


_BRIDGE: Bridge | None = None
_BLOCK = threading.Lock()


def get() -> Bridge:
    global _BRIDGE
    with _BLOCK:
        if _BRIDGE is None:
            _BRIDGE = Bridge()
        return _BRIDGE


def status() -> str:
    return get().status()


def qr() -> dict:
    return get().qr()


def contacts() -> list:
    return get().contacts()


def send_text(jid: str, text: str) -> dict:
    return get().send_text(jid, text)


def send_file(jid: str, path: str, caption: str = "") -> dict:
    return get().send_file(jid, path, caption)


def setup(app):
    """At startup: reconnect a linked device in the background (config whatsapp.bridge != off) and stop the worker
    when Merope quits."""
    b = get()
    try:
        app.wa_bridge = b
    except Exception:  # noqa: BLE001
        pass
    qt = getattr(app, "qt", None)
    if qt is not None and hasattr(qt, "aboutToQuit"):
        try:
            qt.aboutToQuit.connect(b.stop)
        except Exception:  # noqa: BLE001
            pass
    import atexit
    atexit.register(b.stop)
    try:   # a linked device graduates WhatsApp tasks to Tier 2 (merope/tiers/ladder.py)
        from .tiers import ladder
        ladder.register_mcp_hook(
            lambda name: "whatsapp-link" if "whatsapp" in name.lower() and b.status() == "linked" else None)
    except Exception:  # noqa: BLE001
        pass
    if qt is None:              # not the running app (a test or a script): never start WhatsApp from here
        return
    if mode(getattr(app, "cfg", None)) != "off" and b.installed() and b.has_session():
        threading.Thread(target=b.start, name="wa-bridge-start", daemon=True).start()


def shutdown(app=None):
    if _BRIDGE is not None:
        _BRIDGE.stop()


# ================================================================================================ the worker
def _prepare_imports(lib: Path):
    sys.path.insert(0, str(lib))
    import typing
    if not hasattr(typing, "Self"):         # neonize uses typing.Self (3.11+); Merope's Windows venv is 3.10
        import typing_extensions
        typing.Self = typing_extensions.Self
    try:
        import magic  # noqa: F401           # python-magic needs libmagic on the Mac (Homebrew); not required here
    except Exception:  # noqa: BLE001
        import mimetypes
        import types
        stub = types.ModuleType("magic")

        def from_buffer(buf, mime=True):
            head = bytes(buf[:16])
            for sig, mt in ((b"\x89PNG", "image/png"), (b"\xff\xd8", "image/jpeg"), (b"%PDF", "application/pdf"),
                            (b"GIF8", "image/gif"), (b"PK\x03\x04", "application/zip"), (b"RIFF", "image/webp")):
                if head.startswith(sig):
                    return mt
            return "application/octet-stream"

        def from_file(path, mime=True):
            return mimetypes.guess_type(str(path))[0] or "application/octet-stream"
        stub.from_buffer, stub.from_file = from_buffer, from_file
        sys.modules["magic"] = stub


def _parent_alive(pid: int) -> bool:
    if pid <= 0:
        return True
    try:
        import psutil
        return psutil.pid_exists(pid)
    except ImportError:
        pass
    if sys.platform == "win32":
        import ctypes
        h = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)    # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return False
        code = ctypes.c_ulong()
        ctypes.windll.kernel32.GetExitCodeProcess(h, ctypes.byref(code))
        ctypes.windll.kernel32.CloseHandle(h)
        return code.value == 259                                      # STILL_ACTIVE
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


IMAGE_EXT = {".jpg", ".jpeg", ".png"}


def serve(folder: Path, port: int, token: str, parent: int = 0):   # pragma: no cover - needs WhatsApp itself
    import hmac
    import mimetypes
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    _prepare_imports(folder / "py")
    import segno
    from neonize.client import NewClient
    from neonize.events import ConnectedEv, LoggedOutEv, PairStatusEv
    from neonize.proto.Neonize_pb2 import JID

    state = {"qr": "", "png": "", "linked": False, "error": "", "me": ""}
    client = NewClient(str(folder / "session.sqlite3"))

    def on_qr(_c, data: bytes):
        code = data.decode("utf-8", "replace") if isinstance(data, (bytes, bytearray)) else str(data)
        state.update(qr=code, png=segno.make_qr(code).png_data_uri(scale=6, border=2), linked=False)
        print("[wa-bridge] waiting for the QR to be scanned", flush=True)

    client.event.qr(on_qr)

    @client.event(ConnectedEv)
    def _connected(_c, _ev):
        state.update(linked=True, qr="", png="", error="")
        print("[wa-bridge] connected", flush=True)

    @client.event(PairStatusEv)
    def _paired(_c, ev):
        if getattr(ev, "Error", ""):
            state["error"] = "pairing failed: " + str(ev.Error)
        print("[wa-bridge] paired" if not getattr(ev, "Error", "") else "[wa-bridge] pairing failed", flush=True)

    @client.event(LoggedOutEv)
    def _logged_out(_c, _ev):
        state.update(linked=False)
        print("[wa-bridge] logged out by the phone", flush=True)

    def jid_of(s: str):
        s = str(s or "").strip()
        user, _, server = s.partition("@")
        user = "".join(ch for ch in user if ch.isdigit() or ch in "-.:") if not server else user
        return JID(User=user, Server=server or "s.whatsapp.net", Device=0, RawAgent=0, Integrator=0, IsEmpty=False)

    def jid_str(j) -> str:
        return f"{j.User}@{j.Server}" if j.User else ""

    def do_contacts():
        out, seen = [], set()
        for c in client.contact.get_all_contacts():
            i = c.Info
            name = i.FullName or i.FirstName or i.BusinessName or i.PushName
            j = jid_str(c.JID)
            if j and name and j not in seen:
                seen.add(j)
                out.append([j, name])
        try:
            for g in client.get_joined_groups():
                j = jid_str(g.JID)
                if j and g.GroupName.Name and j not in seen:
                    seen.add(j)
                    out.append([j, g.GroupName.Name])
        except Exception as e:  # noqa: BLE001
            print(f"[wa-bridge] groups: {e}", flush=True)
        return {"contacts": out}

    def linked_now() -> bool:
        try:
            return bool(state["linked"] and client.is_logged_in)
        except Exception:  # noqa: BLE001
            return bool(state["linked"])

    def need_link():
        if not linked_now():
            raise RuntimeError("WhatsApp isn't linked (scan the QR in Settings > Integrations > WhatsApp)")

    def do_send_text(b):
        need_link()
        r = client.send_message(jid_of(b["jid"]), str(b["text"]))
        return {"id": getattr(r, "ID", ""), "ts": getattr(r, "Timestamp", 0)}

    def do_send_file(b):
        need_link()
        p = Path(b["path"])
        data = p.read_bytes()
        cap = str(b.get("caption") or "") or None
        if p.suffix.lower() in IMAGE_EXT:
            try:
                r = client.send_image(jid_of(b["jid"]), data, caption=cap)
                return {"id": getattr(r, "ID", ""), "ts": getattr(r, "Timestamp", 0), "as": "image"}
            except Exception as e:  # noqa: BLE001 - send it as a document instead
                print(f"[wa-bridge] image send failed, sending as a document: {e}", flush=True)
        mt = mimetypes.guess_type(p.name)[0] or "application/octet-stream"
        r = client.send_document(jid_of(b["jid"]), data, caption=cap, filename=p.name, title=p.name, mimetype=mt)
        return {"id": getattr(r, "ID", ""), "ts": getattr(r, "Timestamp", 0), "as": "document"}

    def do_logout(_b):
        try:
            client.logout()
        finally:
            state.update(linked=False)
        return {"ok": True}

    quit_ev = threading.Event()
    routes = {("GET", "/status"): lambda b: {"linked": linked_now(), "qr": state["qr"], "png": state["png"],
                                             "error": state["error"] and not linked_now() and state["error"] or ""},
              ("GET", "/contacts"): lambda b: (need_link(), do_contacts())[1],
              ("POST", "/send_text"): do_send_text,
              ("POST", "/send_file"): do_send_file,
              ("POST", "/logout"): do_logout,
              ("POST", "/quit"): lambda b: (quit_ev.set(), {"ok": True})[1]}

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _go(self, method):
            if not hmac.compare_digest(self.headers.get("X-Merope-Token", ""), token):
                return self._out(403, {"error": "forbidden"})
            fn = routes.get((method, self.path))
            if fn is None:
                return self._out(404, {"error": "no such route"})
            n = int(self.headers.get("Content-Length") or 0)
            try:
                body = json.loads(self.rfile.read(n).decode("utf-8") or "{}") if n else {}
                return self._out(200, fn(body))
            except Exception as e:  # noqa: BLE001
                return self._out(500, {"error": str(e)[:300] or type(e).__name__})

        def _out(self, code, obj):
            raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self):
            self._go("GET")

        def do_POST(self):
            self._go("POST")

    srv = ThreadingHTTPServer(("127.0.0.1", port), H)
    threading.Thread(target=srv.serve_forever, name="wa-http", daemon=True).start()

    def run_client():
        try:
            client.connect()
        except Exception as e:  # noqa: BLE001
            state["error"] = f"connect failed: {e}"
            print(f"[wa-bridge] {state['error']}", flush=True)
        quit_ev.set()

    threading.Thread(target=run_client, name="wa-client", daemon=True).start()
    print(f"[wa-bridge] listening on 127.0.0.1:{port}", flush=True)
    while not quit_ev.wait(2.0):
        if not _parent_alive(parent):
            print("[wa-bridge] Merope is gone; stopping", flush=True)
            break
    try:
        client.stop()
    except Exception:  # noqa: BLE001
        pass
    srv.shutdown()
    os._exit(0)


def _main(argv=None):   # pragma: no cover
    ap = argparse.ArgumentParser(prog="merope.wa_bridge")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("serve")
    s.add_argument("--dir", required=True)
    s.add_argument("--port", type=int, required=True)
    s.add_argument("--parent", type=int, default=0)
    sub.add_parser("status")
    a = ap.parse_args(argv)
    if a.cmd == "serve":
        token = os.environ.get("MEROPE_WA_TOKEN", "")
        if not token:
            sys.exit("MEROPE_WA_TOKEN is not set")
        serve(Path(a.dir), a.port, token, a.parent)
    else:
        b = get()
        print(json.dumps({"installed": b.installed(), "session": b.has_session(), "status": b.status()}))


if __name__ == "__main__":
    _main()
