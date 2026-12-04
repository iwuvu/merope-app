"""Free connectors: Merope finds local MCP servers and free public APIs herself and, with your OK, keeps them.

* A background refresh keeps the local index current: awesome-mcp-servers, the official MCP registry and
  public-apis, raw sources only, 24 h TTL (CLAUDE.md §1). Searching is local and takes milliseconds.
* `find_connector` (safe) searches the index for an app or task.
* `add_connector` (asks first, on the PC or the phone) adds a 🏠 local server as a job connection, so every later
  job can use it. Only local stdio servers with a known npx/uvx/docker command are added; hosted servers never are.
* The prompt tells her to look for a connector before driving an app's screen.
"""
from __future__ import annotations

import re
import shutil
import sys
import threading
import traceback

from .tools import Tool

FIRST_DELAY_S = 90            # let the app settle first
CHECK_EVERY_S = 6 * 3600      # the 24 h TTL decides whether anything is fetched
REGISTRY_PAGES_PER_RUN = 40   # the official registry resumes where the last run stopped
LAUNCHERS = ("npx", "uvx", "docker")

_last: list[dict] = []        # results of the last find_connector, for "add number 2"
_lock = threading.Lock()


# ------------------------------------------------------------------------------------------------ index refresh
def refresh_once(sync_all=None) -> dict:
    if sync_all is None:
        from .discovery.sync import sync_all
    return sync_all(options={"registry": {"max_pages": REGISTRY_PAGES_PER_RUN}})


def _refresher(stop: threading.Event) -> None:
    if stop.wait(FIRST_DELAY_S):
        return
    while True:
        try:
            rep = refresh_once()
            print("[connectors] index " + ", ".join(f"{k}={v.get('status')}" for k, v in rep.items()), flush=True)
        except Exception:  # noqa: BLE001 - offline or a source down: try again later
            traceback.print_exc()
        if stop.wait(CHECK_EVERY_S):
            return


# ------------------------------------------------------------------------------------------------ helpers
def connections(app) -> list:
    return app.cfg.setdefault("jobs", {}).setdefault("connections", [])


def conn_name(name: str) -> str:
    base = name.rsplit("/", 1)[-1]
    return re.sub(r"[^a-z0-9_-]+", "-", base.lower()).strip("-")[:40] or "connector"


def is_added(app, r: dict) -> bool:
    return any(c.get("discovered_id") == r.get("id") for c in connections(app))


def unique_name(app, r: dict) -> str:
    """'telegram-mcp' from two owners must not collide: the second one gets its owner in front."""
    name = conn_name(r.get("name", ""))
    taken = {c.get("name") for c in connections(app)}
    if name not in taken:
        return name
    owner = r.get("name", "").rsplit("/", 1)[0].rsplit("/", 1)[-1]
    return conn_name(f"{owner}-{name}") if owner and owner != r.get("name") else f"{name}-2"


def launch_parts(launch: str) -> list[str] | None:
    parts = str(launch or "").split()
    if not parts or parts[0] not in LAUNCHERS:
        return None
    return parts


def to_connection(r: dict) -> dict:
    parts = launch_parts(r.get("launch", ""))
    if not parts:
        raise ValueError("no install command")
    cmd, args = parts[0], parts[1:]
    if sys.platform == "win32" and cmd == "npx":        # .cmd launchers need cmd /c (same as integrations.py)
        cmd, args = "cmd", ["/c", "npx", *args]
    return {"name": conn_name(r["name"]), "enabled": True, "type": "stdio", "command": cmd, "args": args, "env": {},
            "discovered_id": r.get("id"), "repo_url": r.get("repo_url"), "added_by": "merope"}


def format_results(app, res: dict) -> str:
    rows = res.get("results") or []
    if not rows:
        return f"No free connector or public API found for '{res.get('query')}'. Use the screen (drive) instead."
    out = [f"Free connectors and APIs for '{res.get('query')}' (local index, {res.get('ms')} ms):"]
    for i, r in enumerate(rows, 1):
        if r.get("kind") == "api":
            out.append(f"{i}. [API · {r.get('auth') or 'auth?'}] {r['name']}: {r.get('description', '')[:90]}"
                       f" ({r.get('url', '')})")
            continue
        tag = "added" if is_added(app, r) else ("ready to add" if launch_parts(r.get("launch", "")) else
                                                 "no install command, repo only")
        out.append(f"{i}. [{r.get('group_label', 'MCP')} · {tag}] {r['name']}: {r.get('description', '')[:90]}")
    out.append("To use one: add_connector with its number (asks the user). An API: call it with a job or shell.")
    return "\n".join(out)


# ------------------------------------------------------------------------------------------------ tools
def find_connector(args: dict, ctx: dict | None = None, *, app=None, search=None) -> str:
    q = str(args.get("query") or args.get("app") or "").strip()
    if not q:
        return "FAILED: say which app or task"
    if search is None:
        from .discovery.registry_harvester import quick_search as search
    res = search(q, limit=8)
    with _lock:
        _last[:] = list(res.get("results") or [])
    return format_results(app, res)


def _pick(args: dict) -> dict | None:
    key = str(args.get("number") or args.get("name") or "").strip()
    with _lock:
        rows = list(_last)
    if key.isdigit() and 1 <= int(key) <= len(rows):
        return rows[int(key) - 1]
    return next((r for r in rows if key and key.lower() in r.get("name", "").lower()), None)


def add_describe(args: dict) -> str:
    r = _pick(args)
    if not r:
        return "Add a free connector"
    return f"Add the free local connector {r['name']}?\nIt runs on this computer: {r.get('launch')}\n{r.get('repo_url') or ''}"


def add_connector(args: dict, ctx: dict | None = None, *, app=None) -> str:
    r = _pick(args)
    if not r:
        return "FAILED: run find_connector first, then give the result number"
    if r.get("kind") != "mcp":
        return f"{r['name']} is a web API, not a connector: call it from a job ({r.get('url')})."
    if not str(r.get("group_label", "")).startswith("🏠"):
        return f"FAILED: {r['name']} is hosted (not local); Merope only adds free local connectors by herself."
    if is_added(app, r):
        name = next(c.get("name") for c in connections(app) if c.get("discovered_id") == r.get("id"))
        return f"{r['name']} is already added as '{name}'."
    try:
        conn = to_connection(r)
        conn["name"] = unique_name(app, r)
    except ValueError:
        return f"FAILED: {r['name']} has no install command; its page: {r.get('repo_url')}"
    if not shutil.which(launch_parts(r["launch"])[0]):
        return f"FAILED: {launch_parts(r['launch'])[0]} is not installed on this computer"
    connections(app).append(conn)
    app.save_config()
    mgr = getattr(app, "jobs", None)
    if mgr is not None and hasattr(mgr, "changed"):
        try:
            mgr.changed()
        except Exception:  # noqa: BLE001
            traceback.print_exc()
    return (f"OK: added '{conn['name']}'. Every job can use it from now on (start_job). If it needs a key or "
            f"sign-in, its page says how: {r.get('repo_url') or ''}")


PROMPT = ("For any task, first use what is already connected: call use_api with a tool from 'Tools you can call "
          "directly' (the user never has to name it). Only when nothing there fits, and before driving an app's "
          "screen, call find_connector with the app's name: a free local connector or public API is faster and "
          "surer than clicking. If one is 'ready to add', offer it with add_connector (the user approves), then "
          "call it with use_api.")


def setup(app):
    r = app.tools.register
    r(Tool("find_connector", "search the local index of free MCP connectors and public APIs for an app or task",
           '{"query": str}', "safe", lambda a, c: find_connector(a, c, app=app)))
    r(Tool("add_connector", "add a free local connector from the last find_connector results (asks the user)",
           '{"number": int}', "ask", lambda a, c: add_connector(a, c, app=app), add_describe))
    app.add_prompt_extra(lambda: PROMPT)
    stop = threading.Event()
    app.connectors_stop = stop
    threading.Thread(target=_refresher, args=(stop,), daemon=True, name="connectors-refresh").start()
