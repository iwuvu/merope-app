"""The optional Chrome tab-group extension's side in Merope: a websocket on 127.0.0.1 that the extension in
apps/chrome-ext connects to after the user pairs it with a one-time code.

When the user wants Merope in THEIR browser instead of her own window (config browser.mode "extension"), the
extension does the page work there: every tab she opens goes into a cyan "Merope" tab group, and she can only act
in one of the user's tabs after the user clicks the extension on it (activeTab). The action set is the same small
one as her own window (own_browser.OPS minus sign_in), and the same gate runs here (own_browser.run_steps: the
never-list for sites, the user's yes plus a one-use permit for every purchase, post or send).

Security:
  * The server listens on 127.0.0.1 only, on config browser.extension.port (0 = a random free port; the Settings
    pairing card shows it).
  * Web pages can open websockets to localhost too, so the handshake must carry an Origin of
    chrome-extension://<id>; anything else gets 403. After the first pairing the extension's id is pinned.
  * Pairing: a code of 8 letters from a 32-letter alphabet (no 0/O/1/I), good once for 15 minutes (the pairing
    pattern in rea-grokbot findings/8, Letta Code channels/pairing.ts; no code copied). A paired extension gets a
    session token; data/browser_ext.json keeps only its SHA-256 and the pinned origin.
  * The extension carries no remote code and has no host permissions; page work is chrome.scripting on tabs the
    user handed over by clicking it.
"""
from __future__ import annotations

import hashlib
import hmac
import itertools
import json
import secrets
import threading
import time
from pathlib import Path

from .config import ROOT

EXT_DIR = ROOT / "apps" / "chrome-ext"
STATE_FILE = "browser_ext.json"
PATH = "/merope-ext"
ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"   # 32 letters, no 0/O/1/I
CODE_LEN = 8
CODE_TTL_S = 15 * 60
CALL_TIMEOUT = 20.0
EXT_OPS = ("open", "navigate", "snapshot", "read_text", "find", "info", "click", "type", "press", "wait_for", "scroll",
           "page_url", "tabs")


class ExtError(Exception):
    def __init__(self, kind: str, message: str):
        super().__init__(f"{kind}: {message}")
        self.kind = kind
        self.message = message


def new_code() -> str:
    return "".join(secrets.choice(ALPHABET) for _ in range(CODE_LEN))


def _sha(s: str) -> str:
    return hashlib.sha256(str(s).encode("utf-8")).hexdigest()


def origin_ok(origin: str) -> bool:
    o = str(origin or "")
    return o.startswith("chrome-extension://") and len(o) > len("chrome-extension://") and "/" not in o[19:]


class Bridge:
    """The websocket server and its one paired extension. call(op, args) -> result (or raises ExtError)."""

    def __init__(self, data_dir: Path | None = None, port: int = 0, host: str = "127.0.0.1"):
        self.data = Path(data_dir) if data_dir is not None else ROOT / "data"
        self.host, self.port = "127.0.0.1" if host not in ("127.0.0.1", "localhost") else host, int(port or 0)
        self._code: tuple[str, float] | None = None
        self._conn = None
        self._ids = itertools.count(1)
        self._wait: dict[int, list] = {}
        self._lock = threading.Lock()
        self._server = None
        self._thread = None

    # ------------------------------------------------------------------ pairing state
    def _state(self) -> dict:
        try:
            d = json.loads((self.data / STATE_FILE).read_text(encoding="utf-8"))
            return d if isinstance(d, dict) else {}
        except (OSError, ValueError):
            return {}

    def _save(self, d: dict) -> None:
        try:
            self.data.mkdir(parents=True, exist_ok=True)
            (self.data / STATE_FILE).write_text(json.dumps(d, indent=1), encoding="utf-8")
        except OSError:
            pass

    def new_code(self) -> str:
        code = new_code()
        self._code = (code, time.time() + CODE_TTL_S)
        return code

    def paired(self) -> bool:
        return bool(self._state().get("token_sha"))

    def unpair(self) -> None:
        self._save({})
        self._code = None
        c = self._conn
        if c is not None:
            try:
                c.close()
            except Exception:  # noqa: BLE001
                pass

    def check_hello(self, msg: dict, origin: str) -> tuple[bool, str, str]:
        """(ok, why, token to send back or ''). A code pairs (and pins the origin); a token reconnects."""
        st = self._state()
        pinned = st.get("origin") or ""
        code = str(msg.get("code") or "").strip().upper().replace(" ", "").replace("-", "")
        if code:
            cur = self._code
            if not cur or time.time() > cur[1] or not hmac.compare_digest(code, cur[0]):
                return False, "that pairing code is wrong or too old; show a new one in Settings", ""
            self._code = None                          # good once
            token = secrets.token_urlsafe(32)
            self._save({"origin": origin, "token_sha": _sha(token), "at": time.time()})
            return True, "paired", token
        token = str(msg.get("token") or "")
        if token and st.get("token_sha") and hmac.compare_digest(_sha(token), st["token_sha"]):
            if pinned and pinned != origin:
                return False, "a different extension; pair it again", ""
            return True, "welcome back", ""
        return False, "not paired; show a pairing code in Settings", ""

    # ------------------------------------------------------------------ server
    def start(self) -> int:
        from websockets.sync.server import serve

        def process_request(connection, request):
            if request.path.split("?")[0] != PATH:
                return connection.respond(404, "not here\n")
            if not origin_ok(request.headers.get("Origin", "")):
                return connection.respond(403, "only the Merope extension may connect\n")
            return None

        self._server = serve(self._handler, self.host, self.port, process_request=process_request,
                             max_size=2 ** 22)
        self.port = int(self._server.socket.getsockname()[1])
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True, name="merope-ext")
        self._thread.start()
        return self.port

    def stop(self) -> None:
        if self._server is not None:
            self._server.shutdown()
            self._server = None
        self._conn = None

    def connected(self) -> bool:
        return self._conn is not None

    def _handler(self, ws) -> None:
        origin = ws.request.headers.get("Origin", "")
        try:
            first = json.loads(ws.recv(timeout=15))
        except Exception:  # noqa: BLE001
            return
        ok, why, token = self.check_hello(first if isinstance(first, dict) else {}, origin)
        if not ok:
            ws.send(json.dumps({"type": "refused", "why": why}))
            return
        ws.send(json.dumps({"type": "paired", "why": why, **({"token": token} if token else {})}))
        old, self._conn = self._conn, ws
        if old is not None and old is not ws:
            try:
                old.close()
            except Exception:  # noqa: BLE001
                pass
        try:
            for raw in ws:
                try:
                    msg = json.loads(raw)
                except ValueError:
                    continue
                if not isinstance(msg, dict) or msg.get("type") != "reply":
                    continue
                with self._lock:
                    slot = self._wait.get(msg.get("id"))
                if slot is not None:
                    slot.append(msg)
                    slot[0].set()
        finally:
            if self._conn is ws:
                self._conn = None

    def call(self, op: str, args: dict | None = None, timeout: float = CALL_TIMEOUT):
        if op not in EXT_OPS:
            raise ExtError("refused", f"'{op}' isn't in the extension's action set")
        ws = self._conn
        if ws is None:
            raise ExtError("no_browser", "the Merope extension isn't connected (pair it in Settings)")
        mid = next(self._ids)
        slot: list = [threading.Event()]
        with self._lock:
            self._wait[mid] = slot
        try:
            ws.send(json.dumps({"type": "request", "id": mid, "op": op, "args": args or {}}))
            if not slot[0].wait(timeout):
                raise ExtError("action_timeout", f"the extension didn't answer {op} in {timeout:.0f} s")
        finally:
            with self._lock:
                self._wait.pop(mid, None)
        reply = slot[1]
        if not reply.get("ok"):
            raise ExtError(str(reply.get("kind") or "page"), str(reply.get("error") or "failed"))
        return reply.get("result")


# ================================================================================================ the driver
class ExtDriver:
    """own_browser.Driver over the extension (the tab it is working in)."""

    def __init__(self, bridge: Bridge):
        self.br = bridge

    def _s(self, op, **a) -> str:
        got = self.br.call(op, a)
        return got if isinstance(got, str) else json.dumps(got, ensure_ascii=False)

    def open(self, url):
        from . import never_list
        blk = never_list.check_site(url)
        if blk:
            raise ExtError("refused", never_list.your_turn(blk, f"open {str(url)[:80]}"))
        return self._s("open", url=str(url))

    def snapshot(self, query=""):
        return self._s("snapshot", query=query)

    def read_text(self, ref=None):
        return self._s("read_text", ref=ref)

    def find(self, role, name):
        return str(self.br.call("find", {"role": role, "name": name}) or "")

    def info(self, ref):
        got = self.br.call("info", {"ref": ref})
        return got if isinstance(got, dict) else {}

    def click(self, ref):
        return self._s("click", ref=ref)

    def type(self, ref, text):
        return self._s("type", ref=ref, text=text)

    def press(self, key):
        return self._s("press", key=key)

    def wait_for(self, text, timeout=10):
        return self._s("wait_for", text=text, timeout=timeout)

    def scroll(self, direction):
        return self._s("scroll", direction=direction)

    def page_url(self):
        return str(self.br.call("page_url", {}) or "")

    def sign_in(self, url, ask):
        raise ExtError("refused", "in your own browser you're signed in already; sign in there yourself")


class ExtPort:
    """own_browser.RouterPort's extension half."""

    def __init__(self, bridge: Bridge, ask=None):
        self.br, self.ask = bridge, ask

    def has(self) -> bool:
        return self.br.connected()

    def run(self, url: str, steps: list[dict], dry_run: bool = False, confirm=None, step_event=None) -> dict:
        from .own_browser import run_steps
        steps = ([{"op": "open", "url": url}] if url else []) + [dict(s) for s in steps or []]
        if dry_run:
            return {"ok": True, "steps": steps, "dry_run": True, "where": "extension"}
        out = run_steps(ExtDriver(self.br), steps, confirm=confirm, ask=self.ask, step_event=step_event)
        return {"ok": True, "results": out, "where": "your browser (Merope tab group)"}


# ================================================================================================ plugin
def _cfg(app) -> dict:
    return ((getattr(app, "cfg", None) or {}).get("browser") or {}).get("extension") or {}


def bridge(app) -> Bridge | None:
    return getattr(app, "browser_ext", None)


def _apply(app) -> None:
    on = bool(_cfg(app).get("enabled"))
    br = bridge(app)
    if on and br is None:
        br = Bridge(port=int(_cfg(app).get("port") or 0))
        try:
            br.start()
        except OSError:
            br = Bridge(port=0)
            br.start()
        app.browser_ext = br
    elif not on and br is not None:
        br.stop()
        app.browser_ext = None


def setup(app) -> None:
    app.browser_ext = None
    _apply(app)
    cb = getattr(app, "config_bridge", None)
    if cb is not None and hasattr(cb, "add_hook"):
        cb.add_hook("browser.extension.enabled", lambda _k: _apply(app))


def shutdown(app) -> None:
    br = bridge(app)
    if br is not None:
        br.stop()
        app.browser_ext = None
