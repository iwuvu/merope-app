"""Client for the Rust Motor daemon (crates/motor).

Transports:
- PipeTransport: \\\\.\\pipe\\merope-motor-<user> (Windows) or $TMPDIR/merope-motor.sock (macOS/Linux),
  u32-LE length-prefixed frames.
- StdioTransport: spawn `merope-motor --stdio` (newline-delimited JSON); used by tests and when no daemon is up.

MotorClient.call() is synchronous and thread-safe; notifications (mutex.preempted, ax.window_moved, ...) go to
the on_event callback from a reader thread.
"""
from __future__ import annotations

import getpass
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .protocol import PROTOCOL_VERSION, RpcError, decode_frames, encode_frame, make_request

ROOT = Path(__file__).resolve().parents[2]


def pipe_path() -> str:
    if sys.platform == "win32":
        return rf"\\.\pipe\merope-motor-{getpass.getuser()}"
    return str(Path(os.environ.get("TMPDIR", tempfile.gettempdir())) / "merope-motor.sock")


def motor_binary() -> str | None:
    """Locate merope-motor: env, dev build, then PATH."""
    env = os.environ.get("MEROPE_MOTOR")
    if env and Path(env).exists():
        return env
    exe = "merope-motor.exe" if sys.platform == "win32" else "merope-motor"
    for prof in ("debug", "release"):
        p = ROOT / "target" / prof / exe
        if p.exists():
            return str(p)
    return shutil.which("merope-motor")


class _Transport:
    def send(self, msg: dict) -> None: ...
    def recv(self) -> dict | None: ...
    def close(self) -> None: ...


class PipeTransport(_Transport):
    def __init__(self, path: str | None = None, timeout: float = 2.0):
        self.path = path or pipe_path()
        self._buf = bytearray()
        self._pending: list[dict] = []
        if sys.platform == "win32":
            self._f = open(self.path, "r+b", buffering=0)  # noqa: SIM115 - held for the client's lifetime
            self._sock = None
        else:
            s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            s.settimeout(timeout)
            s.connect(self.path)
            s.settimeout(None)
            self._sock = s
            self._f = None

    def send(self, msg: dict) -> None:
        data = encode_frame(msg)
        if self._f is not None:
            self._f.write(data)
        elif self._sock is not None:
            self._sock.sendall(data)

    def _win_read(self) -> bytes:
        # A synchronous pipe handle serialises ReadFile/WriteFile: a reader thread blocked in read() would
        # deadlock the writer (sys.hello). Peek first and only read what is already there.
        import ctypes
        import msvcrt
        assert self._f is not None
        h = msvcrt.get_osfhandle(self._f.fileno())
        avail = ctypes.c_ulong(0)
        peek = ctypes.windll.kernel32.PeekNamedPipe
        while True:
            if not peek(ctypes.c_void_p(h), None, 0, None, ctypes.byref(avail), None):
                return b""  # pipe closed
            if avail.value:
                return self._f.read(min(avail.value, 65536)) or b""
            time.sleep(0.004)

    def recv(self) -> dict | None:
        while not self._pending:
            chunk = self._win_read() if self._f is not None else (self._sock.recv(65536) if self._sock else b"")
            if not chunk:
                return None
            self._buf.extend(chunk)
            self._pending.extend(decode_frames(self._buf))
        return self._pending.pop(0)

    def close(self) -> None:
        for h in (self._f, self._sock):
            try:
                if h is not None:
                    h.close()
            except OSError:
                pass


class StdioTransport(_Transport):
    def __init__(self, binary: str | None = None, extra_env: dict | None = None):
        exe = binary or motor_binary()
        if not exe:
            raise FileNotFoundError("merope-motor binary not found (build it: cargo build -p merope-motor)")
        env = {**os.environ, **(extra_env or {})}
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        self.proc = subprocess.Popen([exe, "--stdio"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.DEVNULL, env=env, creationflags=flags)

    def send(self, msg: dict) -> None:
        assert self.proc.stdin is not None
        self.proc.stdin.write((json.dumps(msg, ensure_ascii=False) + "\n").encode("utf-8"))
        self.proc.stdin.flush()

    def recv(self) -> dict | None:
        assert self.proc.stdout is not None
        line = self.proc.stdout.readline()
        if not line:
            return None
        return json.loads(line.decode("utf-8"))

    def close(self) -> None:
        try:
            if self.proc.stdin:
                self.proc.stdin.close()
            self.proc.wait(timeout=2)
        except Exception:
            self.proc.kill()


class MotorClient:
    """Synchronous RPC client. Implements the router's MotorPort (call(method, params) -> result)."""

    def __init__(self, transport: _Transport, on_event: Callable[[str, dict], None] | None = None,
                 timeout: float = 15.0):
        self.t = transport
        self.on_event = on_event
        self.timeout = timeout
        self._lock = threading.Lock()
        self._waiters: dict[Any, tuple[threading.Event, list]] = {}
        self._closed = False
        self._reader = threading.Thread(target=self._read_loop, name="motor-rpc", daemon=True)
        self._reader.start()

    @classmethod
    def connect(cls, on_event: Callable[[str, dict], None] | None = None, prefer: str = "pipe") -> MotorClient:
        """Pipe to a running daemon if possible, else spawn one over stdio."""
        transport: _Transport
        if prefer == "pipe":
            try:
                transport = PipeTransport()
            except OSError:
                transport = StdioTransport()
        else:
            transport = StdioTransport()
        c = cls(transport, on_event)
        c.call("sys.hello", {"protocol_version": PROTOCOL_VERSION, "role": "orchestrator",
                             **({"token": os.environ["MEROPE_RPC_TOKEN"]} if os.environ.get("MEROPE_RPC_TOKEN") else {})})
        return c

    def _read_loop(self) -> None:
        while not self._closed:
            try:
                msg = self.t.recv()
            except (OSError, ValueError):
                msg = None
            if msg is None:
                break
            if "id" in msg and msg.get("id") is not None and ("result" in msg or "error" in msg):
                w = self._waiters.pop(msg["id"], None)
                if w:
                    w[1].append(msg)
                    w[0].set()
            elif "method" in msg and self.on_event:
                try:
                    self.on_event(msg["method"], msg.get("params") or {})
                except Exception:
                    pass
        for ev, box in list(self._waiters.values()):
            box.append({"error": {"code": -32000, "message": "motor connection closed"}})
            ev.set()

    def call(self, method: str, params: dict | None = None, **meta: Any) -> Any:
        req = make_request(method, params, **meta)
        ev = threading.Event()
        box: list = []
        self._waiters[req["id"]] = (ev, box)
        with self._lock:
            self.t.send(req)
        if not ev.wait(self.timeout):
            self._waiters.pop(req["id"], None)
            raise RpcError(f"motor timeout on {method}")
        resp = box[0]
        if "error" in resp:
            raise RpcError.from_error(resp["error"])
        return resp.get("result")

    def close(self) -> None:
        self._closed = True
        self.t.close()
