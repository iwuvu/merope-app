"""HTTPS client for a box agent, pinned to the box's own certificate.

The box makes a self-signed certificate at install. Pairing gives Merope the first 16 hex digits of its SHA-256
(inside the pairing code); Merope checks them, then keeps the full fingerprint and refuses any other certificate.
No system CA is involved, so a box can't be impersonated by someone with a "real" certificate either.
"""
from __future__ import annotations

import hashlib
import http.client
import json
import socket
import ssl
from urllib.parse import urlencode


class BoxError(Exception):
    def __init__(self, msg: str, status: int = 0, code: str = ""):
        super().__init__(msg)
        self.status = status
        self.code = code


class Unreachable(BoxError):
    pass


class StaleFence(BoxError):
    pass


def _ctx() -> ssl.SSLContext:
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE        # trust comes from the pinned fingerprint, checked after the handshake
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    return ctx


def pinned_socket(host: str, port: int, fingerprint: str, timeout: float = 10.0, prefix: bool = False):
    """A TLS socket to host:port whose certificate matches `fingerprint` (full hex, or a prefix when prefix=True).
    Returns (ssl socket, full fingerprint)."""
    raw = socket.create_connection((host, port), timeout=timeout)
    try:
        s = _ctx().wrap_socket(raw, server_hostname=None)
    except Exception:
        raw.close()
        raise
    fp = hashlib.sha256(s.getpeercert(binary_form=True) or b"").hexdigest()
    want = (fingerprint or "").lower().replace(":", "")
    ok = bool(want) and (fp.startswith(want) if prefix else fp == want)
    if not ok:
        s.close()
        raise BoxError("The box's certificate doesn't match the one Merope paired with.", code="cert_mismatch")
    return s, fp


class _PinnedConn(http.client.HTTPSConnection):
    def __init__(self, host, port, fingerprint, prefix=False, timeout=10.0):
        super().__init__(host, port, timeout=timeout, context=_ctx())
        self._fp, self._prefix = fingerprint, prefix
        self.seen_fp = ""

    def connect(self):
        self.sock, self.seen_fp = pinned_socket(self.host, self.port, self._fp, self.timeout, self._prefix)


class BoxClient:
    """One box agent. scheme "http" only for in-process tests (no TLS, no pin)."""

    def __init__(self, address: str, port: int, token: str, fingerprint: str = "", *, prefix: bool = False,
                 scheme: str = "https", timeout: float = 10.0):
        self.address, self.port, self.token = address, int(port), token
        self.fingerprint, self.prefix, self.scheme = fingerprint, prefix, scheme
        self.timeout = timeout
        self.seen_fp = ""

    def _conn(self, timeout):
        if self.scheme == "http":
            return http.client.HTTPConnection(self.address, self.port, timeout=timeout)
        return _PinnedConn(self.address, self.port, self.fingerprint, self.prefix, timeout)

    def call(self, method: str, path: str, body: dict | None = None, query: dict | None = None,
             timeout: float | None = None, raw: bool = False):
        url = path + ("?" + urlencode(query) if query else "")
        data = json.dumps(body).encode("utf-8") if body is not None else None
        headers = {"Authorization": f"Bearer {self.token}", "Content-Type": "application/json"}
        c = self._conn(timeout or self.timeout)
        try:
            c.request(method, url, body=data, headers=headers)
            r = c.getresponse()
            payload = r.read()
            self.seen_fp = getattr(c, "seen_fp", "") or self.seen_fp
        except BoxError:
            raise
        except (OSError, http.client.HTTPException) as e:
            raise Unreachable(f"The box at {self.address} isn't answering ({type(e).__name__}).") from e
        finally:
            c.close()
        if r.status >= 400:
            try:
                err = json.loads(payload.decode("utf-8"))
            except ValueError:
                err = {}
            code = str(err.get("error") or "")
            msg = {401: "The box doesn't know this pairing code (it was unpaired or paired again).",
                   403: "The box refused: this PC isn't on its allowed network."}.get(
                r.status, str(err.get("detail") or code or f"HTTP {r.status}"))
            cls = StaleFence if code == "stale_fence" else BoxError
            raise cls(msg, r.status, code)
        if raw:
            return payload
        return json.loads(payload.decode("utf-8") or "{}")

    # ------------------------------------------------------------------ the API, by name
    def health(self):
        return self.call("GET", "/health", timeout=4)

    def status(self):
        return self.call("GET", "/status", timeout=6)

    def screen(self):
        return self.call("GET", "/screen", timeout=6)

    def unpair(self):
        return self.call("POST", "/unpair", {})

    def create(self, brief: dict, lease_s: float):
        return self.call("POST", "/jobs", {"brief": brief, "lease_s": lease_s}, timeout=30)

    def job(self, jid):
        return self.call("GET", f"/jobs/{jid}")

    def lines(self, jid, since: int, wait: float = 20.0):
        return self.call("GET", f"/jobs/{jid}/lines", query={"since": since, "wait": wait}, timeout=wait + 15)

    def input(self, jid, fence, line: str):
        return self.call("POST", f"/jobs/{jid}/input", {"fence": fence, "line": line})

    def close_input(self, jid, fence):
        return self.call("POST", f"/jobs/{jid}/close_input", {"fence": fence})

    def renew(self, jid, fence, lease_s: float):
        return self.call("POST", f"/jobs/{jid}/lease", {"fence": fence, "lease_s": lease_s})

    def take(self, jid, lease_s: float):
        return self.call("POST", f"/jobs/{jid}/take", {"lease_s": lease_s})

    def stop(self, jid, fence):
        return self.call("POST", f"/jobs/{jid}/stop", {"fence": fence})

    def takeover(self, jid, fence, on: bool):
        return self.call("POST", f"/jobs/{jid}/takeover", {"fence": fence, "on": bool(on)})

    def handoff_end(self, jid, fence, note: str = ""):
        return self.call("POST", f"/jobs/{jid}/handoff_end", {"fence": fence, "note": note})

    def files(self, jid):
        return self.call("GET", f"/jobs/{jid}/files").get("files", [])

    def file(self, jid, path: str) -> bytes:
        return self.call("GET", f"/jobs/{jid}/file", query={"path": path}, raw=True, timeout=60)


def parse_code(code: str) -> tuple[str, str]:
    """Pairing code "<token>.<cert prefix>" -> (token, prefix)."""
    c = "".join(str(code or "").split())
    tok, _, fp = c.rpartition(".")
    if not tok:
        return c, ""
    return tok, fp.lower()
