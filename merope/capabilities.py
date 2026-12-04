"""What Merope can call without the screen, and the use_api tool that calls it (CLAUDE.md §0.3: Tier 1/2 first).

* An index of every connected MCP server's tools (jobs.connections, the same launch config background jobs get from
  jobs_core.mcp_servers), learned synthesized APIs (merope/synth store) and no-key entries of the unofficial catalog
  (URL schemes, AppleScript on the Mac, COM on Windows, free CLIs) for this OS. Listing a server is slow (npx/uvx may
  download), so it runs in the background with a timeout and is cached in data/capabilities.json; a server is listed
  again when its connection changes, after TOOLS_TTL_S, or RETRY_FAILED_S after a failure.
* match(text): local keyword ranking, no model call. Each turn the user's words pick the top few, and a dynamic prompt
  line tells her to use them FIRST, so the user never has to name them.
* use_api {"server","tool","args"} calls an MCP tool directly: stdio servers stay warm (one process per server, reused,
  stopped after IDLE_STOP_S), remote servers go over streamable HTTP with the stored sign-in.
  {"api": "<site>/<op>", "args"} replays a synthesized API (synth.api.call_route).
* Reads run at once; anything that sends, writes or deletes passes merope/guard.py (a card, never "Always allow").

Windows and macOS: Windows-made launch lines ("cmd /c npx ...") lose the cmd wrapper on the Mac; npx/uvx/docker are
found on PATH plus the Homebrew/Volta/local bin folders a GUI app on the Mac doesn't inherit; on Windows a .cmd shim is
run through cmd /c. Child servers start in their own process group (POSIX) and are killed as a group / tree.
"""
from __future__ import annotations

import hashlib
import json
import os
import queue
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
import traceback
from pathlib import Path

from .tools import Tool

ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = ROOT / "data"
INDEX_FILE = "capabilities.json"
FIRST_DELAY_S = 45            # let the app settle before launching anything
REFRESH_EVERY_S = 180         # cheap check: only changed / stale / failed servers are listed again
TOOLS_TTL_S = 6 * 3600
RETRY_FAILED_S = 10 * 60
LIST_TIMEOUT_S = 90.0         # npx/uvx may download the package on first start
CALL_TIMEOUT_S = 60.0
IDLE_STOP_S = 15 * 60
RESULT_CAP = 4000
PROMPT_MAX = 800
TOP_N = 8
PROTOCOL = "2025-06-18"

OS_KEY = "macos" if sys.platform == "darwin" else "windows" if sys.platform == "win32" else "linux"

# ------------------------------------------------------------------------------------------------ words
STOP = {"to", "the", "a", "an", "my", "me", "for", "of", "in", "on", "and", "or", "please", "can", "could", "you",
        "i", "it", "this", "that", "with", "from", "is", "are", "what", "about", "all", "some", "her", "him", "them",
        "now", "just", "do", "be", "at", "by", "up", "out", "if", "so", "your", "our", "we", "x", "mcp", "server",
        "merope", "tool", "tools", "want", "need", "would", "like", "let", "lets", "hey", "ok", "okay"}
SYNONYMS = [
    {"email", "mail", "gmail", "inbox", "imap", "smtp", "ايميل", "بريد"},
    {"message", "msg", "chat", "dm", "text", "رسالة", "رساله"},
    {"send", "post", "ارسل", "أرسل"},
    {"calendar", "event", "meeting", "appointment", "schedule", "موعد"},
    {"file", "document", "doc", "drive", "folder", "ملف"},
    {"search", "find", "lookup", "look", "query", "ابحث"},
    {"read", "open", "show", "get", "fetch", "view", "check", "list"},
    {"delete", "remove", "trash", "erase"},
    {"create", "make", "new", "add", "write", "draft"},
    {"whatsapp", "wa", "واتساب", "واتس"},
    {"telegram", "tg"},
    {"web", "page", "url", "website", "site", "browser"},
    {"play", "music", "song", "spotify"},
    {"note", "obsidian", "notion"},
]
_SYN = {w: g for g in SYNONYMS for w in g}
VERBS = {"send", "post", "search", "find", "read", "open", "show", "get", "fetch", "list", "create", "make", "add",
         "write", "draft", "delete", "remove", "trash", "update", "edit", "reply", "forward", "play", "book", "check"}
READ_VERBS = {"get", "list", "search", "read", "find", "fetch", "query", "lookup", "show", "describe", "count",
              "view", "check", "events", "status", "info", "browse", "download", "export", "inspect"}
WRITE_VERBS = {"send", "create", "delete", "remove", "update", "write", "post", "add", "set", "move", "trash",
               "archive", "reply", "forward", "upload", "edit", "modify", "pay", "buy", "order", "book", "share",
               "publish", "cancel", "mark", "label", "draft", "rename", "invite", "submit", "insert", "put", "patch",
               "execute", "run", "deploy", "apply", "merge", "approve", "transfer", "unlabel", "untrash", "spam"}
SEND_WORDS = {"send", "reply", "forward", "post", "publish", "share", "invite", "submit", "message"}
DELETE_WORDS = {"delete", "remove", "trash", "erase", "archive", "cancel"}
PAY_WORDS = {"pay", "buy", "order", "checkout", "purchase", "transfer", "book"}


def _stem(w: str) -> str:
    if len(w) > 5 and w.endswith("ing"):
        return w[:-3]
    if len(w) > 4 and w.endswith("ies"):
        return w[:-3] + "y"
    if len(w) > 3 and w.endswith("s") and not w.endswith("ss"):
        return w[:-1]
    return w


def tokens(text: str) -> set[str]:
    """Lower-case words: snake_case, kebab-case, dotted and camelCase names are split; plurals folded."""
    out = set()
    for raw in re.split(r"[\W_]+", str(text or "")):
        parts = {raw.lower()} | {p.lower() for p in re.sub(r"([a-z])([A-Z])", r"\1 \2", raw).split()}
        for w in parts:          # "sendMessage" -> sendmessage, send, message; "WhatsApp" keeps whatsapp
            if w and w not in STOP and not w.isdigit():
                out.add(_stem(w))
    return out


def _expand(t: str) -> set[str]:
    return set(_SYN.get(t, ())) | {t}


def is_read_only(spec: dict) -> bool:
    """An MCP tool spec -> True when it only looks. The server's own annotations win; then the name; then the
    first words of its description. Unknown = not read-only (it asks)."""
    ann = spec.get("annotations") or {}
    if ann.get("destructiveHint") is True:
        return False
    if isinstance(ann.get("readOnlyHint"), bool):
        return ann["readOnlyHint"]
    name = tokens(spec.get("name", ""))
    if name & WRITE_VERBS:
        return False
    if name & READ_VERBS:
        return True
    first = list(tokens(" ".join(str(spec.get("description") or "").split()[:4])))
    if set(first) & WRITE_VERBS:
        return False
    return bool(set(first) & READ_VERBS)


# ------------------------------------------------------------------------------------------------ launching
EXTRA_BIN_MAC = ("/opt/homebrew/bin", "/usr/local/bin", "~/.local/bin", "~/.volta/bin", "~/.cargo/bin",
                 "~/.bun/bin", "/opt/local/bin")


def search_path(env: dict | None = None) -> str:
    """PATH for finding and running launchers. A GUI app on the Mac starts with a short PATH (no Homebrew)."""
    path = (env or {}).get("PATH") or os.environ.get("PATH", "")
    if sys.platform == "darwin":
        have = path.split(os.pathsep)
        extra = [os.path.expanduser(p) for p in EXTRA_BIN_MAC if os.path.expanduser(p) not in have]
        path = os.pathsep.join([*have, *extra])
    return path


def launch_argv(command: str, args: list, env: dict | None = None) -> list[str]:
    """A connection's command line made right for this OS (see the module doc)."""
    cmd, rest = str(command or ""), [str(a) for a in args or []]
    wrapped = cmd.lower() in ("cmd", "cmd.exe") and rest[:1] and rest[0].lower() == "/c" and len(rest) > 1
    if sys.platform == "win32":
        if wrapped:
            return [cmd, *rest]
        found = shutil.which(cmd, path=search_path(env)) or cmd
        if found.lower().endswith((".cmd", ".bat")):
            return ["cmd", "/c", cmd, *rest]   # cmd finds the shim itself (no quoting trouble with spaces)
        return [found, *rest]
    if wrapped:                                  # a config written on Windows, run on the Mac / Linux
        cmd, rest = rest[1], rest[2:]
    return [shutil.which(cmd, path=search_path(env)) or cmd, *rest]


def child_env(env: dict | None) -> dict:
    e = {**os.environ, **{str(k): str(v) for k, v in (env or {}).items()}}
    e["PATH"] = search_path(e)
    return e


def kill_tree(p: subprocess.Popen) -> None:
    """Stop a server and everything it started (npx -> node): its own process group on POSIX, the tree on Windows."""
    if p.poll() is None:
        if os.name != "nt":
            try:
                os.killpg(p.pid, signal.SIGKILL)   # started with start_new_session=True: pgid == pid
            except Exception:  # noqa: BLE001
                pass
        else:
            try:
                from .discovery.autoload import _kill_tree
                _kill_tree([p.pid])
            except Exception:  # noqa: BLE001
                pass
    try:
        p.kill()
    except Exception:  # noqa: BLE001
        pass
    try:
        p.wait(3)
    except Exception:  # noqa: BLE001
        pass
    for f in (p.stdin, p.stdout):
        try:
            f.close()
        except Exception:  # noqa: BLE001
            pass


class McpError(RuntimeError):
    pass


class StdioSession:
    """One running stdio MCP server (newline-delimited JSON-RPC), kept open and reused for many calls."""

    def __init__(self, argv: list[str], env: dict | None = None, cwd=None):
        kw = {"creationflags": 0x08000000} if os.name == "nt" else {"start_new_session": True}
        self.proc = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                     text=True, encoding="utf-8", errors="replace", env=child_env(env), cwd=cwd,
                                     **kw)
        self._waiters: dict[int, queue.Queue] = {}
        self._lock = threading.Lock()
        self._next = 0
        self.used = time.time()
        threading.Thread(target=self._read, daemon=True, name="capabilities-mcp-read").start()

    def _read(self):
        try:
            for line in self.proc.stdout:
                try:
                    m = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(m, dict):
                    continue
                if "method" in m and m.get("id") is not None:      # a request from the server (ping, roots/list)
                    reply = {"jsonrpc": "2.0", "id": m["id"]}
                    reply.update({"result": {}} if m["method"] == "ping" else
                                 {"error": {"code": -32601, "message": "not supported"}})
                    self._send(reply)
                    continue
                q = self._waiters.get(m.get("id"))
                if q is not None:
                    q.put(m)
        except Exception:  # noqa: BLE001 - pipe closed
            pass
        for q in list(self._waiters.values()):
            q.put(None)

    def _send(self, obj):
        with self._lock:
            self.proc.stdin.write(json.dumps(obj, ensure_ascii=False) + "\n")
            self.proc.stdin.flush()

    def alive(self) -> bool:
        return self.proc.poll() is None

    def request(self, method: str, params: dict | None = None, timeout: float = CALL_TIMEOUT_S) -> dict:
        with self._lock:
            self._next += 1
            mid = self._next
        q: queue.Queue = queue.Queue()
        self._waiters[mid] = q
        try:
            try:
                self._send({"jsonrpc": "2.0", "id": mid, "method": method, "params": params or {}})
            except (OSError, ValueError) as e:
                raise McpError("the server has stopped") from e
            try:
                m = q.get(timeout=timeout)
            except queue.Empty:
                raise TimeoutError(f"no answer in {timeout:.0f} s") from None
            if m is None:
                raise McpError("the server has stopped")
            if m.get("error"):
                raise McpError(str(m["error"].get("message") or m["error"])[:300])
            self.used = time.time()
            return m.get("result") or {}
        finally:
            self._waiters.pop(mid, None)

    def start(self, timeout: float = LIST_TIMEOUT_S):
        self.request("initialize", {"protocolVersion": PROTOCOL, "capabilities": {},
                                    "clientInfo": {"name": "Merope", "version": "1"}}, timeout)
        self._send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        return self

    def list_tools(self, timeout: float = LIST_TIMEOUT_S) -> list[dict]:
        tools, cursor = [], None
        for _ in range(30):
            res = self.request("tools/list", {"cursor": cursor} if cursor else {}, timeout)
            tools += [t for t in res.get("tools") or [] if isinstance(t, dict)]
            cursor = res.get("nextCursor")
            if not cursor:
                break
        return tools

    def call_tool(self, tool: str, args: dict, timeout: float = CALL_TIMEOUT_S) -> dict:
        return self.request("tools/call", {"name": tool, "arguments": args or {}}, timeout)

    def close(self):
        kill_tree(self.proc)


def http_session(url: str, headers: dict, http=None):
    """(call(obj) -> Response, close()) for one streamable-HTTP MCP session (integrations.py's client)."""
    from . import integrations as ig
    http = http or ig.http_request
    base = {"Accept": "application/json, text/event-stream", "MCP-Protocol-Version": ig.PROTOCOL_VERSION,
            **(headers or {})}
    state = {"sid": None}

    def call(obj):
        h = dict(base)
        if state["sid"]:
            h["Mcp-Session-Id"] = state["sid"]
        r = ig.post_json(http, url, obj, h)
        if r.status in (401, 403):
            raise PermissionError("the service refused the sign-in (sign in again in Integrations)")
        if r.status >= 400:
            raise McpError(f"HTTP {r.status}")
        return r

    r = call({"jsonrpc": "2.0", "id": 1, "method": "initialize",
              "params": {"protocolVersion": ig.PROTOCOL_VERSION, "capabilities": {},
                         "clientInfo": {"name": ig.CLIENT_NAME, "version": "1"}}})
    ig._rpc_result(r, 1)
    state["sid"] = r.headers.get("mcp-session-id") or r.headers.get("Mcp-Session-Id")
    call({"jsonrpc": "2.0", "method": "notifications/initialized"})

    def close():
        if state["sid"]:
            try:
                http("DELETE", url, None, dict(base, **{"Mcp-Session-Id": state["sid"]}))
            except Exception:  # noqa: BLE001
                pass
    return call, close


def http_call_tool(url: str, headers: dict, tool: str, args: dict, http=None) -> dict:
    from . import integrations as ig
    call, close = http_session(url, headers, http)
    try:
        return ig._rpc_result(call({"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                                    "params": {"name": tool, "arguments": args or {}}}), 2)
    finally:
        close()


def _with_timeout(fn, timeout: float):
    """Run fn() on a helper thread; TimeoutError if it takes longer (the thread is left to finish on its own)."""
    box: dict = {}

    def go():
        try:
            box["v"] = fn()
        except BaseException as e:  # noqa: BLE001
            box["e"] = e
    t = threading.Thread(target=go, daemon=True, name="capabilities-call")
    t.start()
    t.join(timeout)
    if t.is_alive():
        raise TimeoutError(f"no answer in {timeout:.0f} s")
    if "e" in box:
        raise box["e"]
    return box.get("v")


def result_text(res: dict) -> tuple[bool, str]:
    """An MCP tools/call result -> (is_error, text)."""
    parts = []
    for c in res.get("content") or []:
        if not isinstance(c, dict):
            continue
        if c.get("type") == "text":
            parts.append(str(c.get("text", "")))
        elif c.get("type") == "resource":
            r = c.get("resource") or {}
            parts.append(str(r.get("text") or r.get("uri") or "[resource]"))
        else:
            parts.append(f"[{c.get('type', 'item')}]")
    text = "\n".join(p for p in parts if p)
    if not text and res.get("structuredContent") is not None:
        text = json.dumps(res["structuredContent"], ensure_ascii=False)
    return bool(res.get("isError")), text


# ------------------------------------------------------------------------------------------------ catalog
def _os_ok(platforms, example: str = "", kind: str = "") -> bool:
    plats = [str(p).lower() for p in platforms or []]
    if plats and OS_KEY in ("windows", "macos") and OS_KEY not in plats:
        return False
    if kind == "applescript" and sys.platform != "darwin":
        return False
    if kind == "com" and sys.platform != "win32":
        return False
    low = example.strip().lower()
    if low.startswith("windows:") and sys.platform != "win32":
        return False
    if low.startswith(("macos:", "mac:")) and sys.platform != "darwin":
        return False
    return True


def catalog_entries(catalog: list[dict]) -> list[dict]:
    """No-key routes of the unofficial catalog usable on this OS: URL schemes (Windows URI / macOS URL schemes),
    AppleScript on the Mac, COM on Windows, and free (auth: none) CLIs / APIs."""
    out = []
    for app in catalog or []:
        if not _os_ok(app.get("platforms")):
            continue
        name = str(app.get("app"))
        aliases = [str(a) for a in app.get("aliases") or []]
        for r in app.get("os_native") or []:
            if not isinstance(r, dict):
                continue
            kind, ex = str(r.get("kind") or ""), str(r.get("example") or "")
            if kind in ("url_scheme", "applescript", "com", "cli") and ex and _os_ok(None, ex, kind):
                how = {"url_scheme": "link", "applescript": "AppleScript", "com": "COM"}.get(kind, "command")
                out.append({"kind": "catalog", "server": name, "aliases": aliases, "tool": how, "desc": ex[:160],
                            "read_only": False, "route": kind})
        for r in app.get("tier1") or []:
            if isinstance(r, dict) and str(r.get("auth") or "").lower() == "none" and r.get("name"):
                if not _os_ok(None, str(r.get("notes") or ""), str(r.get("kind") or "")):
                    continue
                out.append({"kind": "catalog", "server": name, "aliases": aliases, "tool": str(r["name"]),
                            "desc": (f"free, no key ({r.get('kind')}): " + str(r.get("notes") or r.get("url") or ""))[:160],
                            "read_only": False, "route": "free"})
    return out


# ------------------------------------------------------------------------------------------------ the index
def _secret_get(name):
    try:
        from . import secrets
        return secrets.get_key(f"mcp:{name}") or ""
    except Exception:  # noqa: BLE001
        return ""


def _fill(value, env: dict):
    """${VAR} placeholders (jobs_core.mcp_servers keeps tokens out of files) -> the real token, in memory only."""
    if isinstance(value, str):
        return re.sub(r"\$\{([A-Z0-9_]+)\}", lambda m: env.get(m.group(1), m.group(0)), value)
    if isinstance(value, dict):
        return {k: _fill(v, env) for k, v in value.items()}
    if isinstance(value, list):
        return [_fill(v, env) for v in value]
    return value


class Capabilities:
    def __init__(self, app, data_dir=None, *, get_token=None, has_exe=None, catalog=None, synth_dir=None,
                 open_stdio=None, http=None, clock=time.time):
        self.app = app
        self.data = Path(data_dir) if data_dir else DATA_DIR
        self.path = self.data / INDEX_FILE
        self.get_token = get_token or _secret_get
        self.has_exe = has_exe or (lambda exe: bool(shutil.which(exe, path=search_path())))
        self._catalog = catalog
        self.synth_dir = Path(synth_dir) if synth_dir else None
        self.open_stdio = open_stdio or (lambda argv, env, cwd=None: StdioSession(argv, env, cwd).start())
        self.http = http
        self.clock = clock
        self.lock = threading.RLock()
        self.servers: dict[str, dict] = {}     # name -> {sig, type, tools: [{name, desc, read_only}], listed, error}
        self.synth: list[dict] = []
        self.catalog: list[dict] = []
        self.sessions: dict[str, tuple[str, object]] = {}   # name -> (sig, StdioSession)
        self.text = ""                           # the user's words this turn (for the prompt line)
        self.wake = threading.Event()
        self.stop_ev = threading.Event()
        self._hooked = False

    # ---- config
    def configs(self) -> dict[str, dict]:
        """name -> {"sig", "conf" (placeholders), "env" (tokens)} for every enabled, launchable connection."""
        from . import jobs_core as core
        conns = (getattr(self.app, "cfg", None) or {}).get("jobs", {}).get("connections", [])
        conf, env, _skipped = core.mcp_servers(conns, self.get_token, self.has_exe)
        out = {}
        for name, c in conf["mcpServers"].items():
            sig = hashlib.sha1(json.dumps([c, sys.platform], sort_keys=True).encode()).hexdigest()[:12]
            out[name] = {"sig": sig, "conf": c, "env": {k: v for k, v in env.items() if "${" + k + "}" in json.dumps(c)}}
        return out

    # ---- cache
    def load(self):
        try:
            d = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        with self.lock:
            self.servers = {k: v for k, v in (d.get("servers") or {}).items() if isinstance(v, dict)}
            self.synth = list(d.get("synth") or [])
            self.catalog = list(d.get("catalog") or [])

    def save(self):
        with self.lock:
            d = {"updated": self.clock(), "os": OS_KEY, "servers": self.servers, "synth": self.synth,
                 "catalog": self.catalog}
        try:
            self.data.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(d, indent=1, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, self.path)
        except OSError:
            traceback.print_exc()

    # ---- listing
    def _list(self, conf: dict, env: dict) -> list[dict]:
        live = _fill(conf, env)
        if live.get("type") == "http":
            from . import integrations as ig
            return _with_timeout(lambda: ig.list_tools(live["url"], "", self.http or ig.http_request,
                                                       live.get("headers") or {}), LIST_TIMEOUT_S)
        argv = launch_argv(live["command"], live.get("args") or [], live.get("env"))

        def go():
            s = self.open_stdio(argv, live.get("env") or {})
            try:
                return s.list_tools(LIST_TIMEOUT_S)
            finally:
                s.close()
        return _with_timeout(go, LIST_TIMEOUT_S + 10)

    def _due(self, name: str, sig: str, now: float) -> bool:
        rec = self.servers.get(name)
        if not rec or rec.get("sig") != sig:
            return True
        if rec.get("error"):
            return now - rec.get("listed", 0) > RETRY_FAILED_S
        return now - rec.get("listed", 0) > TOOLS_TTL_S

    def refresh(self, force: bool = False) -> dict:
        """List changed / stale servers (each with a timeout), re-read synth + catalog, save. Returns the index."""
        cfgs = self.configs()
        now = self.clock()
        for name, c in cfgs.items():
            with self.lock:
                due = force or self._due(name, c["sig"], now)
            if not due:
                continue
            rec = {"sig": c["sig"], "type": c["conf"].get("type", "stdio"), "listed": now, "tools": [], "error": ""}
            try:
                specs = self._list(c["conf"], c["env"])
                rec["tools"] = [{"name": str(t.get("name")), "desc": " ".join(str(t.get("description") or "")
                                                                               .split())[:160],
                                 "read_only": is_read_only(t)} for t in specs if t.get("name")]
            except Exception as e:  # noqa: BLE001 - offline, not installed, timed out: keep the old tools
                rec["error"] = f"{type(e).__name__}: {e}"[:200]
                with self.lock:
                    rec["tools"] = (self.servers.get(name) or {}).get("tools") or []
            with self.lock:
                self.servers[name] = rec
        with self.lock:
            for gone in set(self.servers) - set(cfgs):
                self.servers.pop(gone, None)
        self.synth = self._synth_entries()
        self.catalog = catalog_entries(self._catalog if self._catalog is not None else self._load_catalog())
        self.save()
        return self.servers

    @staticmethod
    def _load_catalog() -> list[dict]:
        try:
            from .discovery.discover import load_catalog
            return load_catalog()
        except Exception:  # noqa: BLE001
            return []

    def _store(self):
        from .synth import DATA_DIR as SD
        from .synth import OPS_DIRNAME
        from .synth.store import OperationStore
        return OperationStore(self.synth_dir or (SD / OPS_DIRNAME))

    def _synth_entries(self) -> list[dict]:
        try:
            store = self._store()
            return [{"kind": "synth", "server": site, "tool": op.id, "desc": (op.description or op.method)[:160],
                     "read_only": not op.write, "api": op.key}
                    for site in store.sites() for op in store.list_ops(site)]
        except Exception:  # noqa: BLE001
            traceback.print_exc()
            return []

    # ---- matching
    def entries(self) -> list[dict]:
        with self.lock:
            out = [{"kind": "mcp", "server": name, "tool": t["name"], "desc": t.get("desc", ""),
                    "read_only": bool(t.get("read_only"))}
                   for name, rec in self.servers.items() for t in rec.get("tools") or []]
            return out + list(self.synth) + list(self.catalog)

    def match(self, text: str, limit: int = TOP_N) -> list[dict]:
        q = tokens(text)
        if not q:
            return []
        first_verb = next((_stem(w) for w in re.split(r"[\W_]+", str(text).lower()) if _stem(w) in VERBS), None)
        scored = []
        for e in self.entries():
            name_t = tokens(e["tool"])
            srv_t = tokens(" ".join([e["server"], *(e.get("aliases") or [])]))
            desc_t = tokens(e.get("desc", ""))
            s, strong = 0, 0
            for w in q:
                g = _expand(w)
                if g & name_t:
                    s, strong = s + 3, strong + 1
                elif g & srv_t:
                    s, strong = s + 2, strong + 1
                elif g & desc_t:
                    s += 1
            if first_verb and _expand(first_verb) & name_t:
                s += 2
            if e["kind"] == "catalog" and not q & srv_t:
                continue                  # catalog routes only when the app itself is named
            if strong or s >= 2:
                rank = {"mcp": 0, "synth": 1, "catalog": 2}[e["kind"]]
                scored.append((-s, rank, not e.get("read_only"), e["server"], e["tool"], e))
        scored.sort(key=lambda x: x[:5])          # ties: connected MCP first, then reads (safer) first
        return [x[-1] for x in scored[:limit]]

    @staticmethod
    def line_for(e: dict) -> str:
        desc = e.get("desc", "")
        if e["kind"] == "synth":
            return f"api {e['api']} — {desc[:70]}"
        if e["kind"] == "catalog":
            return f"{e['server']} {e['tool']} — {desc[:90]}"
        return f"{e['server']}.{e['tool']} — {desc[:70]}"

    def prompt_line(self, text: str) -> str:
        if not str(text or "").strip():
            return ""
        hits = self.match(text)
        if not hits:
            return "No connected tool or API fits these words; for an app task, try find_connector before the screen."
        head = ("Tools you can call directly (use these FIRST, before recipes, shell, browser or the screen; the user "
                "never has to name them). server.tool and api lines: call with use_api; app links/commands: open "
                "or run them yourself:")
        out = head
        for e in hits:
            item = "\n- " + self.line_for(e)
            if len(out) + len(item) > PROMPT_MAX:
                break
            out += item
        return out

    # ---- calling
    def entry(self, server: str, tool: str) -> dict | None:
        with self.lock:
            rec = self.servers.get(server) or {}
            t = next((t for t in rec.get("tools") or [] if t.get("name") == tool), None)
        return t

    def _stdio(self, name: str, c: dict):
        with self.lock:
            cur = self.sessions.get(name)
            if cur and cur[0] == c["sig"] and cur[1].alive():
                return cur[1]
            self.sessions.pop(name, None)
        if cur:
            cur[1].close()
        live = _fill(c["conf"], c["env"])
        argv = launch_argv(live["command"], live.get("args") or [], live.get("env"))
        s = _with_timeout(lambda: self.open_stdio(argv, live.get("env") or {}), LIST_TIMEOUT_S)
        with self.lock:
            self.sessions[name] = (c["sig"], s)
        return s

    def call(self, server: str, tool: str, args: dict, timeout: float = CALL_TIMEOUT_S) -> str:
        try:
            from . import integrations
            integrations.ensure_fresh(self.app, server)     # renew a sign-in about to expire
        except Exception:  # noqa: BLE001
            pass
        cfgs = self.configs()
        c = cfgs.get(server)
        if c is None:
            names = ", ".join(sorted(cfgs)) or "none"
            return f"error: no connected server named '{server}' (connected: {names}). find_connector can add one."
        rec = self.servers.get(server) or {}
        if rec.get("tools") and not self.entry(server, tool):
            some = ", ".join(t["name"] for t in rec["tools"][:20])
            return f"error: {server} has no tool '{tool}'. Its tools: {some}"
        label = f"{server}.{tool}"
        try:
            if c["conf"].get("type") == "http":
                live = _fill(c["conf"], c["env"])
                res = _with_timeout(lambda: http_call_tool(live["url"], live.get("headers") or {}, tool, args,
                                                           self.http), timeout)
            else:
                s = self._stdio(server, c)
                try:
                    res = s.call_tool(tool, args, timeout)
                except (McpError, TimeoutError):
                    with self.lock:
                        self.sessions.pop(server, None)
                    s.close()                              # a broken or stuck server: the next call starts fresh
                    raise
        except TimeoutError:
            return f"error: {label} timed out after {timeout:.0f} s (no answer from the {server} server)."
        except PermissionError as e:
            return f"error: {label} failed: {e}"
        except Exception as e:  # noqa: BLE001
            return f"error: {label} failed: {type(e).__name__}: {e}"[:400]
        is_err, text = result_text(res or {})
        if is_err:
            return f"error: {label} said: {text[:1500] or 'it failed'}"
        text = text or "(done, no output)"
        if len(text) > RESULT_CAP:
            text = text[:RESULT_CAP] + f"\n…[{len(text) - RESULT_CAP} more chars]"
        return f"OK {label}:\n{text}"

    def call_api(self, op: str, args: dict) -> str:
        from .synth import api as S
        data_dir = self.synth_dir.parent if self.synth_dir else None
        try:   # the consent card (guard) already approved a write, so the synth confirm gate says yes
            out = S.call_route({"synth_op": op}, args or {}, dry_run=False, confirm=lambda _t, _d: True,
                               data_dir=data_dir)
        except Exception as e:  # noqa: BLE001
            return f"error: api {op} failed: {type(e).__name__}: {e}"[:400]
        if not out.get("ok"):
            return f"error: api {op} failed: {out.get('error') or out.get('status')}"
        text = json.dumps(out.get("data"), ensure_ascii=False, default=str)
        if len(text) > RESULT_CAP:
            text = text[:RESULT_CAP] + f"\n…[{len(text) - RESULT_CAP} more chars]"
        return f"OK api {op} ({out.get('tier_used')}, HTTP {out.get('status')}):\n{text}"

    # ---- the tool
    @staticmethod
    def parse(args: dict) -> tuple[str, str, dict]:
        server, tool = str(args.get("server") or "").strip(), str(args.get("tool") or "").strip()
        if not server and "." in tool:
            server, tool = tool.split(".", 1)
        elif not tool and "." in server:
            server, tool = server.split(".", 1)
        a = args.get("args") if isinstance(args.get("args"), dict) else {}
        return server, tool, a

    def use(self, args: dict, ctx=None) -> str:
        if args.get("api"):
            return self.call_api(str(args["api"]), args.get("args") if isinstance(args.get("args"), dict) else {})
        server, tool, a = self.parse(args)
        if not server or not tool:
            return 'error: give {"server": ..., "tool": ..., "args": {...}} (see "Tools you can call directly")'
        if server == "google":
            try:      # the guard's card approved exactly this call: a one-use permit for the Google connector
                from .mcp_google import issue_permit
                issue_permit(tool, a)
            except Exception:  # noqa: BLE001
                pass
        return self._ledgered_call(server, tool, a)

    def _ledgered_call(self, server: str, tool: str, a: dict) -> str:
        """A voice-turn send / post / delete through a connector (Telegram, Gmail, ...) goes in the effects ledger
        (merope/effects.py), so the same call after a crash asks first instead of going out twice."""
        from . import effects as E
        name = f"{server}.{tool}"
        try:
            ro = self.is_read({"server": server, "tool": tool})
        except Exception:  # noqa: BLE001
            ro = None
        if ro or E.classify(name, a) is None:
            return self.call(server, tool, a)

        detail = self.describe({"server": server, "tool": tool, "args": a})

        def ask(question):
            try:
                v = self.app.consent("This may already have gone out", f"{question}\n\n{detail}", can_always=False)
            except Exception:  # noqa: BLE001 - no card: don't send twice on a guess
                return False
            return v in ("allow", "always")
        k, why = E.voice_begin(name, a, ask=ask, via="use_api")
        if why:
            return f"error: {why}. Ask the user whether it went out before trying again."
        try:
            out = self.call(server, tool, a)
        except BaseException:
            E.voice_end(k, None, "stopped while calling")
            raise
        if out.startswith("OK"):
            E.voice_end(k, True, out[:200])
        elif "timed out" in out:            # no answer: it may or may not have gone out
            E.voice_end(k, None, out[:200])
        else:
            E.voice_end(k, False, out[:200])
        return out

    def is_read(self, args: dict) -> bool | None:
        if args.get("api"):
            e = next((e for e in self.synth if e.get("api") == args["api"]), None)
            return None if e is None else bool(e["read_only"])
        server, tool, _ = self.parse(args)
        t = self.entry(server, tool)
        return None if t is None else bool(t.get("read_only"))

    def guard(self, args: dict, ctx, g):
        from . import guard as G
        server, tool, a = self.parse(args)
        label = f"api {args['api']}" if args.get("api") else f"{server}.{tool}"
        summary = f"use_api {label} {json.dumps(a or args.get('args') or {}, ensure_ascii=False)[:300]}"
        ro = self.is_read(args)
        if ro:
            return G.allow("read", "It only reads.", summary)
        words = tokens(tool or str(args.get("api") or ""))
        if words & PAY_WORDS:
            cat, why = "purchase", "It may spend money."
        elif words & SEND_WORDS:
            cat, why = "send", f"It sends something through {server or 'that service'}."
        elif words & DELETE_WORDS:
            cat, why = "delete", f"It deletes or removes something in {server or 'that service'}."
        elif ro is None:
            cat, why = "network", f"I don't know yet what {label} does."
        else:
            cat, why = "network", f"It changes something in {server or 'that service'}."
        return G.ask(cat, why, summary, can_always=False)

    def describe(self, args: dict) -> str:
        server, tool, a = self.parse(args)
        label = f"the learned API {args['api']}" if args.get("api") else f"{tool} on {server}"
        body = json.dumps(a or args.get("args") or {}, ensure_ascii=False, indent=1)
        return f"Use {label}?\n{body[:600]}"

    # ---- background
    def note_text(self, text, shot=None):
        self.text = str(text or "")
        return None

    def prompt_now(self) -> str:
        return self.prompt_line(self.text)

    def _hook(self):
        mgr = getattr(self.app, "integrations", None)
        if mgr is not None and not self._hooked and hasattr(mgr, "listeners"):
            mgr.listeners.append(self.wake.set)
            self._hooked = True

    def stop_idle(self, now: float | None = None):
        now = now or time.time()
        with self.lock:
            old = [(n, s) for n, (_sig, s) in self.sessions.items() if now - s.used > IDLE_STOP_S or not s.alive()]
            for n, _s in old:
                self.sessions.pop(n, None)
        for _n, s in old:
            s.close()

    def _loop(self):
        if self.stop_ev.wait(FIRST_DELAY_S):
            return
        while not self.stop_ev.is_set():
            self._hook()
            try:
                self.refresh()
            except Exception:  # noqa: BLE001
                traceback.print_exc()
            self.stop_idle()
            self.wake.wait(REFRESH_EVERY_S)
            self.wake.clear()
            if self.stop_ev.wait(2):      # a burst of connection changes is listed once
                return

    def start(self):
        threading.Thread(target=self._loop, daemon=True, name="capabilities-index").start()

    def close(self):
        self.stop_ev.set()
        self.wake.set()
        with self.lock:
            sess, self.sessions = list(self.sessions.values()), {}
        for _sig, s in sess:
            s.close()


USE_API_DESC = ("call a connected MCP tool or learned API directly, no screen (see 'Tools you can call directly'); "
                "reads run at once, sending/changing asks the user")


def _use_and_learn(app, caps, args, ctx):
    """use_api, then a know-how note from the call (merope/knowhow.py: lessons build up across tasks)."""
    out = caps.use(args, ctx)
    try:
        from . import knowhow
        a = args or {}
        api = a.get("api") or f"{a.get('server', '')}.{a.get('tool', '')}"
        bad = str(out).lower().startswith(("error", "failed", "use_api:", "couldn't", "could not"))
        knowhow.note_api_call(app, api, not bad, str(out)[:300], (ctx or {}).get("text", ""))
    except Exception:  # noqa: BLE001
        pass
    return out


def setup(app):
    caps = Capabilities(app)
    caps.load()
    app.capabilities = caps
    app.tools.register(Tool("use_api", USE_API_DESC,
                            '{"server": str, "tool": str, "args": {...}} or {"api": "<site>/<op>", "args": {...}}',
                            "ask", lambda a, c: _use_and_learn(app, caps, a, c), caps.describe,
                            max_result=RESULT_CAP + 200, guard=caps.guard))
    if hasattr(app, "add_context"):
        app.add_context(caps.note_text)        # remembers the user's words; adds nothing to the message
    app.add_prompt_extra(caps.prompt_now, dynamic=True)
    caps.start()


def shutdown(app):
    caps = getattr(app, "capabilities", None)
    if caps is not None:
        caps.close()
