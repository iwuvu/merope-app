"""Turn an index entry into a running MCP server and call its tools (Tier 2), through the official `mcp` SDK v2
client. The SDK is async; it runs in one background event-loop thread so the router can use this synchronously.

    al = AutoLoader(data_dir)
    al.enable(entry, approved=True)          # never without the caller's (human's) approval; license recorded
    al.list_tools("github")                  # lazily starts the server, caches the session
    al.call_tool("github", "search_repositories", {"query": "x"})
    al.stop_all()                            # clean shutdown; process trees killed if a server won't exit

Zero cost first: local stdio launches (uvx / npx / docker) are preferred; a remote ☁️ server needs allow_remote=True.
Launch specs: a README-extracted command (install.command/args) as given; npm -> npx -y <pkg>@<ver>; pypi -> uvx <pkg>==<ver>; oci -> docker run -i --rm <image>[:ver];
nuget -> dnx <pkg>@<ver> --yes; a remote streamable-http server -> {url}. Persisted in data_dir/mcp_autoload.json.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import threading
import time
from collections.abc import Callable
from concurrent.futures import Future
from pathlib import Path
from typing import Any

from . import DATA_DIR

FILE_NAME = "mcp_autoload.json"
START_TIMEOUT = 90.0       # npx/uvx may download the package on first start
CALL_TIMEOUT = 120.0
STOP_TIMEOUT = 8.0


class AutoloadError(Exception):
    pass


def safe_name(s: str) -> str:
    s = re.sub(r"^(registry|awesome|servers|public_apis):", "", str(s or ""))
    s = s.split("/")[-1] if "/" in s else s
    return re.sub(r"[^a-z0-9_-]+", "-", s.lower()).strip("-")[:48] or "server"


def _pin(version: str | None) -> str | None:
    v = str(version or "").strip()
    return None if not v or v.lower() == "latest" else v


def launch_spec(entry: dict) -> dict:
    """Index entry -> {name, command, args, env, transport} (stdio) or {name, url, transport, headers} (remote).
    Raises AutoloadError when the entry can't be launched locally or remotely."""
    name = safe_name(entry.get("name") or entry.get("id") or "")
    inst = entry.get("install") or {}
    kind = inst.get("kind")
    pkg = inst.get("package")
    ver = _pin(inst.get("version"))
    extra = [str(a) for a in inst.get("args") or []]
    env = {v["name"]: "" for v in inst.get("env") or [] if isinstance(v, dict) and v.get("name")}
    transport = inst.get("transport") or "stdio"
    if inst.get("command") in ("npx", "uvx", "docker") and inst.get("args"):     # taken from a README
        return {"name": name, "command": inst["command"], "args": [str(a) for a in inst["args"]], "env": env,
                "transport": "stdio"}
    if kind and pkg and transport == "stdio":
        if kind == "npm":
            return {"name": name, "command": "npx", "args": ["-y", f"{pkg}@{ver}" if ver else pkg, *extra],
                    "env": env, "transport": "stdio"}
        if kind == "pypi":
            return {"name": name, "command": "uvx", "args": [f"{pkg}=={ver}" if ver else pkg, *extra],
                    "env": env, "transport": "stdio"}
        if kind == "oci":
            image = pkg if (":" in pkg.split("/")[-1] or "@" in pkg or not ver) else f"{pkg}:{ver}"
            return {"name": name, "command": "docker",
                    "args": ["run", "-i", "--rm", *sum((["-e", k] for k in env), []), image, *extra],
                    "env": env, "transport": "stdio"}
        if kind == "nuget":
            return {"name": name, "command": "dnx", "args": [f"{pkg}@{ver}" if ver else pkg, "--yes", *extra],
                    "env": env, "transport": "stdio"}
    url = entry.get("remote_url")
    if url and (entry.get("remote_type") in (None, "streamable-http", "http")):
        return {"name": name, "url": url, "transport": "streamable-http", "remote": True,
                "headers": {h: "" for h in entry.get("remote_headers") or []}}
    if url:
        raise AutoloadError(f"{name}: remote transport {entry.get('remote_type')} is not supported (streamable-http only)")
    raise AutoloadError(f"{name}: no launchable package (kind={kind or 'none'}) and no remote URL")


# ---------------------------------------------------------------------------------------------- event loop thread
class _LoopThread:
    def __init__(self):
        self.loop = asyncio.new_event_loop()
        self.thread = threading.Thread(target=self._run, name="merope-mcp-autoload", daemon=True)
        self.thread.start()

    def _run(self):
        asyncio.set_event_loop(self.loop)
        self.loop.run_forever()

    def submit(self, coro) -> Future:
        return asyncio.run_coroutine_threadsafe(coro, self.loop)

    def close(self):
        self.loop.call_soon_threadsafe(self.loop.stop)
        self.thread.join(5)


def _children() -> set[int]:
    try:
        import psutil
        return {p.pid for p in psutil.Process().children(recursive=False)}
    except Exception:  # noqa: BLE001
        return set()


def _kill_tree(pids) -> None:
    try:
        import psutil
    except ImportError:
        return
    for pid in pids:
        try:
            root = psutil.Process(pid)
            procs = root.children(recursive=True) + [root]
        except Exception:  # noqa: BLE001 - already gone
            continue
        for p in procs:
            try:
                p.kill()
            except Exception:  # noqa: BLE001
                pass
        psutil.wait_procs(procs, timeout=3)


class _Session:
    """One live connection, held open by a task on the loop until stop()."""

    def __init__(self, name: str, spec: dict, mode: str):
        self.name, self.spec, self.mode = name, spec, mode
        self.client: Any = None
        self.error: BaseException | None = None
        self.ready = asyncio.Event()
        self.stop_ev = asyncio.Event()
        self.task: asyncio.Task | None = None
        self.pids: set[int] = set()

    def _target(self):
        from mcp.client.stdio import StdioServerParameters
        if self.spec.get("transport") == "stdio":
            env = {k: v for k, v in (self.spec.get("env") or {}).items() if v != ""}
            return StdioServerParameters(command=self.spec["command"], args=list(self.spec.get("args") or []),
                                         env=env or None, cwd=self.spec.get("cwd"))
        headers = {k: v for k, v in (self.spec.get("headers") or {}).items() if v}
        if headers:
            import httpx2  # the SDK's HTTP client package
            from mcp.client.streamable_http import streamable_http_client
            client = httpx2.AsyncClient(headers=headers, timeout=30.0)
            return streamable_http_client(self.spec["url"], http_client=client)
        return self.spec["url"]

    async def run(self):
        from mcp import Client
        try:
            async with Client(self._target(), mode=self.mode, read_timeout_seconds=CALL_TIMEOUT) as c:
                self.client = c
                self.ready.set()
                await self.stop_ev.wait()
        except BaseException as e:  # noqa: BLE001 - surfaced to the caller through .error
            self.error = e
            self.ready.set()
            if isinstance(e, asyncio.CancelledError):
                raise
        finally:
            self.client = None


class AutoLoader:
    def __init__(self, data_dir: str | Path | None = None, *, mode: str = "legacy",
                 secrets_get: Callable[[str], str] | None = None):
        self.data_dir = Path(data_dir or DATA_DIR)
        self.path = self.data_dir / FILE_NAME
        self.mode = mode                      # "legacy" = initialize handshake, the widest server support
        self.secrets_get = secrets_get        # name -> value for env/header placeholders ("mcp.<server>.<VAR>")
        self._lock = threading.RLock()
        self._start_lock = threading.Lock()
        self._loop: _LoopThread | None = None
        self._sessions: dict[str, _Session] = {}

    # ------------------------------------------------------------------ registry of enabled servers
    def _read(self) -> dict:
        try:
            return json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def _write(self, data: dict):
        self.data_dir.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, self.path)

    def enable(self, entry: dict, *, approved: bool = False, spec: dict | None = None,
               allow_remote: bool = False) -> dict:
        """Persist an approved server. approved=True is the caller's statement that a human said yes.
        Zero cost first (CLAUDE.md §1): a local stdio launch is used whenever one exists; a ☁️ remote server (which
        may be a paid gateway) is enabled only with allow_remote=True, i.e. the user approved that remote too."""
        if approved is not True:
            raise PermissionError("enabling an MCP server needs the user's approval (approved=True)")
        spec = dict(spec or launch_spec(entry))
        if spec.get("transport") != "stdio" and allow_remote is not True:
            raise PermissionError(f"{spec.get('name')} is a remote (hosted) server; enabling it needs the user's "
                                  "explicit approval (allow_remote=True)")
        rec = {"spec": spec, "entry_id": entry.get("id"), "source": entry.get("source"),
               "license": entry.get("license"), "repo_url": entry.get("repo_url"),
               "version": (entry.get("install") or {}).get("version") or entry.get("version"),
               "enabled_at": time.time()}
        with self._lock:
            data = self._read()
            data[spec["name"]] = rec
            self._write(data)
        return rec

    def disable(self, name: str) -> bool:
        self.stop(name)
        with self._lock:
            data = self._read()
            found = data.pop(name, None) is not None
            self._write(data)
        return found

    def has(self, name: str) -> bool:
        return name in self._read()

    def servers(self) -> list[dict]:
        return [{"name": k, **v, "running": k in self._sessions} for k, v in self._read().items()]

    # ------------------------------------------------------------------ live sessions
    def _ensure_loop(self) -> _LoopThread:
        with self._lock:
            if self._loop is None:
                self._loop = _LoopThread()
            return self._loop

    def _fill_secrets(self, name: str, spec: dict) -> dict:
        spec = json.loads(json.dumps(spec))
        if self.secrets_get:
            for bag in ("env", "headers"):
                for k, v in (spec.get(bag) or {}).items():
                    if not v:
                        spec[bag][k] = self.secrets_get(f"mcp.{name}.{k}") or ""
        return spec

    def _session(self, name: str) -> _Session:
        with self._lock:
            s = self._sessions.get(name)
            if s is not None and s.client is not None:
                return s
        rec = self._read().get(name)
        if not rec:
            raise AutoloadError(f"{name} is not enabled")
        loop = self._ensure_loop()
        with self._start_lock:                # one start at a time, so new child pids belong to this server
            before = _children()

            async def start() -> _Session:
                sess = _Session(name, self._fill_secrets(name, rec["spec"]), self.mode)
                sess.task = asyncio.ensure_future(sess.run())
                await asyncio.wait_for(sess.ready.wait(), START_TIMEOUT)
                return sess

            try:
                sess = loop.submit(start()).result(START_TIMEOUT + 5)
            except Exception as e:  # noqa: BLE001
                _kill_tree(_children() - before)
                raise AutoloadError(f"{name} didn't start: {type(e).__name__}: {e}") from e
            sess.pids = _children() - before
        if sess.error is not None or sess.client is None:
            _kill_tree(sess.pids)
            raise AutoloadError(f"{name} didn't start: {type(sess.error).__name__}: {sess.error}")
        with self._lock:
            self._sessions[name] = sess
        return sess

    def _run(self, coro, timeout: float):
        return self._ensure_loop().submit(coro).result(timeout)

    def list_tools(self, name: str, timeout: float = CALL_TIMEOUT) -> list[dict]:
        sess = self._session(name)

        async def go():
            res = await sess.client.list_tools()
            return [{"name": t.name, "description": t.description or "", "inputSchema": t.input_schema or {}}
                    for t in res.tools]

        try:
            return self._run(go(), timeout)
        except Exception:
            self.stop(name)                   # a broken session is dropped; next call restarts it
            raise

    def health(self, name: str) -> bool:
        try:
            self.list_tools(name, timeout=30)
            return True
        except Exception:  # noqa: BLE001
            return False

    def call_tool(self, name: str, tool: str, args: dict | None = None, timeout: float = CALL_TIMEOUT) -> dict:
        """{"ok", "is_error", "text", "content", "structured", "error"}."""
        try:
            sess = self._session(name)
        except AutoloadError as e:
            return {"ok": False, "is_error": True, "text": "", "content": [], "structured": None, "error": str(e)}

        async def go():
            return await sess.client.call_tool(tool, args or {})

        try:
            res = self._run(go(), timeout)
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "is_error": True, "text": "", "content": [], "structured": None,
                    "error": f"{type(e).__name__}: {e}"}
        content = [c.model_dump(mode="json", by_alias=True, exclude_none=True) for c in res.content or []]
        text = "\n".join(c.get("text", "") for c in content if c.get("type") == "text")
        is_err = bool(res.is_error)
        return {"ok": not is_err, "is_error": is_err, "text": text, "content": content,
                "structured": res.structured_content, "error": text[:500] if is_err else None}

    def stop(self, name: str, timeout: float = STOP_TIMEOUT) -> None:
        with self._lock:
            sess = self._sessions.pop(name, None)
        if sess is None or self._loop is None:
            return

        async def shut():
            sess.stop_ev.set()
            if sess.task is not None:
                try:
                    await asyncio.wait_for(asyncio.shield(sess.task), timeout)
                except asyncio.TimeoutError:
                    sess.task.cancel()
                except BaseException:  # noqa: BLE001
                    pass

        try:
            self._run(shut(), timeout + 3)
        except Exception:  # noqa: BLE001
            pass
        alive = [p for p in sess.pids if _alive(p)]
        if alive:
            _kill_tree(alive)

    def stop_all(self, timeout: float = STOP_TIMEOUT) -> None:
        for name in list(self._sessions):
            self.stop(name, timeout)
        with self._lock:
            loop, self._loop = self._loop, None
        if loop is not None:
            loop.close()


def _alive(pid: int) -> bool:
    try:
        import psutil
        return psutil.pid_exists(pid) and psutil.Process(pid).status() != "zombie"
    except Exception:  # noqa: BLE001
        return False
