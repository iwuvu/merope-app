"""The box screen, brought to this PC: a 127.0.0.1 relay to the box's noVNC (websockify over TLS).

The shell's box view (and, without the shell, the browser) opens http://127.0.0.1:<port>/vnc.html. Each connection
is passed byte for byte to the box over TLS, checked against the paired certificate, so the viewer never meets the
self-signed certificate and nothing on this PC listens beyond 127.0.0.1. noVNC itself (MPL-2.0) is served by the
box from Ubuntu's novnc package; Merope ships none of its code.
"""
from __future__ import annotations

import select
import socket
import ssl
import threading
from urllib.parse import urlencode

from .client import pinned_socket

BUF = 64 * 1024


class Relay:
    def __init__(self, address: str, port: int, fingerprint: str, connect=None):
        self.address, self.port, self.fingerprint = address, int(port), fingerprint
        self.connect = connect or (lambda: pinned_socket(self.address, self.port, self.fingerprint)[0])
        self.sock: socket.socket | None = None
        self.local_port = 0
        self._stop = threading.Event()

    def start(self) -> int:
        if self.sock is not None:
            return self.local_port
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.bind(("127.0.0.1", 0))
        s.listen(16)
        self.sock, self.local_port = s, s.getsockname()[1]
        threading.Thread(target=self._accept, daemon=True, name=f"box-relay-{self.address}").start()
        return self.local_port

    def _accept(self):
        while not self._stop.is_set():
            try:
                c, addr = self.sock.accept()
            except OSError:
                return
            if addr[0] != "127.0.0.1":
                c.close()
                continue
            threading.Thread(target=self._pipe, args=(c,), daemon=True).start()

    def _pipe(self, local):
        """One viewer connection <-> one TLS connection to the box, in one thread (a TLS socket must not be read and
        written from two threads at once). No idle timeout: a still screen sends nothing for minutes."""
        try:
            remote = self.connect()
        except Exception:  # noqa: BLE001 - the box is down or its certificate changed: drop the viewer's connection
            local.close()
            return
        def send(sock, data):
            sock.settimeout(None)          # blocking while writing ...
            try:
                sock.sendall(data)
            finally:
                if sock is remote:
                    sock.setblocking(False)   # ... and never block reading TLS: a record may hold no data (tickets)

        try:
            local.settimeout(None)
            remote.setblocking(False)
            other = {local: remote, remote: local}
            while not self._stop.is_set():
                ready = [remote] if remote.pending() else select.select([local, remote], [], [], 1.0)[0]
                for a in ready:
                    try:
                        data = a.recv(BUF)
                    except (ssl.SSLWantReadError, ssl.SSLWantWriteError, BlockingIOError):
                        continue
                    if not data:
                        return
                    send(other[a], data)
        except (OSError, ValueError):
            pass
        finally:
            for x in (local, remote):
                try:
                    x.close()
                except OSError:
                    pass

    def stop(self):
        self._stop.set()
        if self.sock is not None:
            try:
                self.sock.close()
            except OSError:
                pass
        self.sock = None


def viewer_url(local_port: int, password: str, view_only: bool = True, path: str = "websockify") -> str:
    """noVNC's own page with its documented query options (autoconnect, resize, view_only, path, password)."""
    q = {"autoconnect": 1, "resize": "scale", "reconnect": 1, "show_dot": 1, "path": path,
         "view_only": 1 if view_only else 0, "password": password}
    return f"http://127.0.0.1:{local_port}/vnc.html?" + urlencode(q)
