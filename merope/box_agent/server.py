"""The box's job API: HTTPS on the LAN address only, bearer pairing token, JSON in and out.

    GET  /health                         no token: {"ok", "version"} (LAN callers only; says nothing else)
    GET  /status                         the box: name, desktop parts, Claude CLI, jobs running
    GET  /screen                         {"ready", "port", "password"} for the noVNC viewer (TLS, LAN only)
    POST /unpair                         forget the token (a new `pair` on the box is needed)
    POST /jobs                           {"brief", "lease_s"} -> {"job", "fence"}
    GET  /jobs/<id>                      the job's state
    GET  /jobs/<id>/lines?since=&wait=   stream-json lines (long poll)
    POST /jobs/<id>/input                {"fence", "line"}
    POST /jobs/<id>/close_input          {"fence"}
    POST /jobs/<id>/lease                {"fence"} renew
    POST /jobs/<id>/take                 a new fence for a new holder
    POST /jobs/<id>/stop                 {"fence"}
    POST /jobs/<id>/takeover             {"fence", "on"}
    POST /jobs/<id>/handoff_end          {"fence", "note"}
    GET  /jobs/<id>/files                the output files
    GET  /jobs/<id>/file?path=           one output file (bytes)

A second, plain-HTTP server on 127.0.0.1 only takes the hand-off tool's call from inside a job
(POST /internal/handoff {"job", "secret", "reason"}); it blocks until the user is done.
Errors: 400 bad request, 401 token, 403 not on the LAN, 404, 409 stale fence / busy.
"""
from __future__ import annotations

import json
import threading
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

from . import VERSION
from . import config as C
from .runner import BriefError, BusyError, FenceError, Runner

MAX_BODY = 80 * 1024 * 1024


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, addr, handler, *, cfg, runner, desktop=None, ssl_ctx=None):
        self.cfg, self.runner, self.desktop = cfg, runner, desktop
        self.ssl_ctx = ssl_ctx
        super().__init__(addr, handler)

    def get_request(self):
        sock, addr = super().get_request()
        if self.ssl_ctx is not None:
            sock.settimeout(15)
            sock = self.ssl_ctx.wrap_socket(sock, server_side=True)   # handshake in the handler thread is fine
            sock.settimeout(None)
        return sock, addr


class Handler(BaseHTTPRequestHandler):
    server: Server
    protocol_version = "HTTP/1.1"
    server_version = "merope-box/" + VERSION
    sys_version = ""

    def log_message(self, fmt, *args):   # quiet: no tokens or prompts in logs
        pass

    # ------------------------------------------------------------------ plumbing
    def _send(self, code: int, body, ctype="application/json"):
        data = body if isinstance(body, bytes) else json.dumps(body).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _body(self) -> dict:
        n = int(self.headers.get("Content-Length") or 0)
        if n > MAX_BODY:
            raise BriefError("request too big")
        raw = self.rfile.read(n) if n else b"{}"
        try:
            d = json.loads(raw.decode("utf-8") or "{}")
        except ValueError as e:
            raise BriefError("body must be JSON") from e
        if not isinstance(d, dict):
            raise BriefError("body must be an object")
        return d

    def _authed(self) -> bool:
        h = self.headers.get("Authorization") or ""
        tok = h[7:].strip() if h.lower().startswith("bearer ") else ""
        return C.check_token(self.server.cfg, tok)

    def _route(self, method: str):
        cfg = self.server.cfg
        if not C.lan_ok(cfg, self.client_address[0]):
            return self._send(403, {"error": "not on the LAN"})
        u = urlsplit(self.path)
        parts = [p for p in u.path.split("/") if p]
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        try:
            if parts == ["health"] and method == "GET":
                return self._send(200, {"ok": True, "version": VERSION})
            if parts and parts[0] == "internal":
                return self._internal(method, parts, q)
            if not self._authed():
                return self._send(401, {"error": "pairing token missing or wrong"})
            return self._api(method, parts, q)
        except FenceError as e:
            return self._send(409, {"error": "stale_fence", "detail": str(e)})
        except BusyError as e:
            return self._send(409, {"error": "busy", "detail": str(e)})
        except (BriefError, ValueError) as e:
            return self._send(400, {"error": "bad_request", "detail": str(e)})
        except (KeyError, FileNotFoundError):
            return self._send(404, {"error": "not_found"})
        except PermissionError as e:
            return self._send(403, {"error": "forbidden", "detail": str(e)})
        except Exception as e:  # noqa: BLE001
            traceback.print_exc()
            return self._send(500, {"error": "internal", "detail": type(e).__name__})

    def do_GET(self):  # noqa: N802
        self._route("GET")

    def do_POST(self):  # noqa: N802
        self._route("POST")

    # ------------------------------------------------------------------ the API
    def _api(self, method, parts, q):
        r: Runner = self.server.runner
        d = self.server.desktop
        if parts == ["status"] and method == "GET":
            return self._send(200, {"name": self.server.cfg.get("name"), "version": VERSION,
                                    "desktop": d.status() if d else {"test": True},
                                    "jobs": r.status(), "recovered_uncertain": r.recovered})
        if parts == ["screen"] and method == "GET":
            return self._send(200, d.screen() if d else {"ready": False, "detail": "no desktop in test mode"})
        if parts == ["unpair"] and method == "POST":
            C.unpair(self.server.cfg)
            if d:
                d.rotate_vnc_password()
            return self._send(200, {"ok": True})
        if parts == ["jobs"] and method == "POST":
            body = self._body()
            job = r.create(body.get("brief") or {}, body.get("lease_s"))
            return self._send(200, {"job": job.id, "fence": job.fence, "lease_until": job.lease_until,
                                    "box_dir": str(job.dir)})
        if len(parts) >= 2 and parts[0] == "jobs":
            jid = parts[1]
            if len(parts) == 2 and method == "GET":
                return self._send(200, r.get(jid).info())
            op = parts[2] if len(parts) > 2 else ""
            if op == "lines" and method == "GET":
                return self._send(200, r.lines(jid, int(q.get("since") or 0), float(q.get("wait") or 0)))
            if op == "files" and method == "GET":
                return self._send(200, {"files": r.files(jid)})
            if op == "file" and method == "GET":
                return self._send(200, r.read_file(jid, q.get("path") or ""), "application/octet-stream")
            if method != "POST":
                raise KeyError(op)
            body = self._body()
            fence = body.get("fence")
            if op == "input":
                return self._send(200, {"ok": r.input(jid, fence, str(body.get("line") or ""))})
            if op == "close_input":
                r.close_input(jid, fence)
                return self._send(200, {"ok": True})
            if op == "lease":
                return self._send(200, r.renew(jid, fence, body.get("lease_s")))
            if op == "take":
                return self._send(200, r.take(jid, body.get("lease_s")))
            if op == "stop":
                return self._send(200, r.stop(jid, fence))
            if op == "takeover":
                return self._send(200, r.takeover(jid, fence, bool(body.get("on"))))
            if op == "handoff_end":
                return self._send(200, {"ok": r.handoff_end(jid, fence, str(body.get("note") or ""))})
        raise KeyError("/".join(parts))

    def _internal(self, method, parts, q):
        """Only from this machine (the hand-off tool inside a job), only on the internal server."""
        if not getattr(self.server, "internal", False) or self.client_address[0] not in ("127.0.0.1", "::1"):
            raise KeyError("internal")
        if parts == ["internal", "handoff"] and method == "POST":
            body = self._body()
            note = self.server.runner.handoff_begin(str(body.get("job") or ""), str(body.get("secret") or ""),
                                                    str(body.get("reason") or ""))
            return self._send(200, {"result": note})
        raise KeyError("/".join(parts))


def serve(cfg: dict, runner: Runner, desktop=None, ready=None):
    """Start the LAN API (TLS) and the 127.0.0.1 internal server; returns (api, internal) servers."""
    ctx = C.server_context(cfg)
    if ctx is None and not cfg.get("test"):
        raise SystemExit("No TLS certificate: run the install script (it makes one) or pass --test.")
    api = Server((cfg["bind"], int(cfg["api_port"])), Handler, cfg=cfg, runner=runner, desktop=desktop, ssl_ctx=ctx)
    internal = Server(("127.0.0.1", int(cfg["internal_port"])), Handler, cfg=cfg, runner=runner, desktop=desktop)
    internal.internal = True
    for s, name in ((api, "box-api"), (internal, "box-internal")):
        threading.Thread(target=s.serve_forever, daemon=True, name=name).start()
    if ready:
        ready(api, internal)
    return api, internal
