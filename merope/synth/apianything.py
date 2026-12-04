"""Adapter for goodnight000/api-anything (MIT, npm "api-anything" v0.6.0, Node >= 22.13): the preferred Tier-1
engine for websites (ADR-001). Verified against its v0.6.0 source (src/cli.ts) and docs/QUICKSTART.md:

  * MCP stdio server:  npx -y api-anything@0.6.0 mcp [--allow-writes] [--sites a,b] [--wait 25s] [--no-learn]
  * `--local-only` is a flag of `setup` only; `mcp` rejects unknown flags. For the server (and every other
    command) the shared catalog is switched off per environment with API_ANYTHING_LOCAL_ONLY=1, which we always set.
  * learn:  api-anything learn '<url with {param}>' --args k=v --args2 k=v --args3 k=v [--site s] [--op o]
  * writes are served only with --allow-writes (call_write_operation); we leave them off by default.
"""
from __future__ import annotations

import re
import shutil
import subprocess

PACKAGE = "api-anything"
VERSION = "0.6.0"
MIN_NODE = (22, 13, 0)
LOCAL_ONLY_ENV = {"API_ANYTHING_LOCAL_ONLY": "1"}


def node_version(runner=subprocess.run) -> tuple[int, int, int] | None:
    node = shutil.which("node")
    if not node:
        return None
    try:
        out = runner([node, "--version"], capture_output=True, text=True, timeout=15).stdout
    except Exception:  # noqa: BLE001
        return None
    m = re.match(r"v?(\d+)\.(\d+)\.(\d+)", (out or "").strip())
    return (int(m.group(1)), int(m.group(2)), int(m.group(3))) if m else None


def available(runner=subprocess.run) -> bool:
    """Node >= 22.13 and npx on PATH (the package itself is fetched by npx on first start)."""
    v = node_version(runner)
    return bool(v and v >= MIN_NODE and shutil.which("npx"))


def launch_spec(*, allow_writes: bool = False, sites: list[str] | None = None, wait: str | None = None,
                no_learn: bool = False) -> dict:
    """AutoLoader-compatible stdio spec for the pinned api-anything MCP server, shared catalog off."""
    args = ["-y", f"{PACKAGE}@{VERSION}", "mcp"]
    if allow_writes:
        args.append("--allow-writes")
    if sites:
        args += ["--sites", ",".join(sites)]
    if wait:
        args += ["--wait", wait]
    if no_learn:
        args.append("--no-learn")
    return {"name": "api-anything", "command": "npx", "args": args, "env": dict(LOCAL_ONLY_ENV),
            "transport": "stdio", "license": "MIT", "version": VERSION}


def _kv(d: dict) -> list[str]:
    return [f"{k}={v}" for k, v in d.items()]


def learn_command(url_template: str, args: dict, args2: dict, args3: dict | None = None, *,
                  site: str | None = None, op: str | None = None) -> list[str]:
    """argv for `api-anything learn` (run with env LOCAL_ONLY_ENV)."""
    cmd = ["npx", "-y", f"{PACKAGE}@{VERSION}", "learn", url_template]
    for flag, d in (("--args", args), ("--args2", args2), ("--args3", args3 or {})):
        for kv in _kv(d):
            cmd += [flag, kv]
    if site:
        cmd += ["--site", site]
    if op:
        cmd += ["--op", op]
    return cmd


def as_index_entry() -> dict:
    """api-anything as an MCP index entry, so the router can treat it like any other Tier-2 server."""
    return {"id": "builtin:api-anything", "name": "goodnight000/api-anything", "title": "API Anything",
            "description": "Learn a website's own XHR/fetch traffic into deterministic operations; MCP stdio server.",
            "source": "builtin", "repo_url": "https://github.com/goodnight000/api-anything",
            "install": {"kind": "npm", "package": PACKAGE, "version": VERSION, "transport": "stdio", "args": ["mcp"]},
            "remote_url": None, "license": "MIT", "updated_at": None, "tags": ["synth", "tier1"]}
