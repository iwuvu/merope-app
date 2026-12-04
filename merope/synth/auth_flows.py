"""Authenticated flows, the Notte pattern implemented natively (Notte itself is SSPL, ADR-001: pattern only).

An AuthFlow names a site's login page, a persistent browser profile and a success predicate. ensure_session():
  1. opens the login page in Merope's persistent-profile browser (browser_cdp.Browser, or Playwright MCP with
     --user-data-dir: playwright_mcp_spec()),
  2. if the predicate already holds (still signed in) -> export cookies to the jar and return,
  3. otherwise asks the human to sign in (notify callback -> Halo) and waits for the predicate,
  4. exports the site's cookies into the jar (secrets store). Credentials are typed by the human and never stored.
compile_flow_to_tools() turns learned operations into MCP tool specs (typed endpoints).
"""
from __future__ import annotations

import json
import re
import time
import urllib.parse
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import cookies as jars
from .operation import Operation

PLAYWRIGHT_MCP = "@playwright/mcp@0.0.86"


@dataclass
class AuthFlow:
    site: str
    login_url: str
    success: dict = field(default_factory=dict)     # {url_re | selector | cookie_name}
    jar_ref: str = ""
    profile_dir: str | None = None
    timeout: float = 300.0

    def __post_init__(self):
        if not self.jar_ref:
            self.jar_ref = f"synth:{self.site}"
        if not any(self.success.get(k) for k in ("url_re", "selector", "cookie_name")):
            raise ValueError("AuthFlow.success needs url_re, selector or cookie_name")

    @property
    def origin(self) -> str:
        u = urllib.parse.urlsplit(self.login_url)
        return f"{u.scheme}://{u.netloc}"


def playwright_mcp_spec(flow: AuthFlow) -> dict:
    """Stdio launch spec for Playwright MCP on the flow's persistent profile (accessibility snapshots, no vision)."""
    prof = flow.profile_dir or str(Path("data") / "browser-profile")
    return {"name": f"playwright-{flow.site}", "command": "npx", "args": ["-y", PLAYWRIGHT_MCP, "--user-data-dir", prof],
            "env": {}, "transport": "stdio", "license": "Apache-2.0"}


def _cookies(browser, tab, origin: str) -> dict:
    res = browser.call("Network.getCookies", {"urls": [origin + "/"]}, tab)
    return {c["name"]: c.get("value", "") for c in res.get("cookies") or [] if c.get("name")}


def _url(browser, tab) -> str:
    res = browser.call("Runtime.evaluate", {"expression": "location.href", "returnByValue": True}, tab)
    return str((res.get("result") or {}).get("value") or "")


def logged_in(browser, tab, flow: AuthFlow) -> bool:
    s = flow.success
    if s.get("cookie_name") and s["cookie_name"] not in _cookies(browser, tab, flow.origin):
        return False
    if s.get("url_re") and not re.search(s["url_re"], _url(browser, tab)):
        return False
    if s.get("selector"):
        res = browser.call("Runtime.evaluate", {"expression": f"!!document.querySelector({json.dumps(s['selector'])})",
                                                "returnByValue": True}, tab)
        if not (res.get("result") or {}).get("value"):
            return False
    return True


def ensure_session(flow: AuthFlow, *, browser: Any = None, notify: Callable[[str], None] | None = None,
                   poll: float = 1.5, sleep: Callable[[float], None] = time.sleep,
                   now: Callable[[], float] = time.monotonic) -> dict:
    """-> {ok, already, cookies (count), jar_ref, error}."""
    if browser is None:
        from ..browser_cdp import Browser
        browser = Browser(profile_dir=Path(flow.profile_dir) if flow.profile_dir else None)
    try:
        browser.connect()
        tab = browser.open(flow.login_url, new=True)
        sleep(min(poll, 2.0))
        already = logged_in(browser, tab, flow)
        if not already:
            if notify:
                notify(f"Please sign in to {flow.site} in the Merope browser window. I'll continue when you're in.")
            deadline = now() + flow.timeout
            while not logged_in(browser, tab, flow):
                if now() >= deadline:
                    return {"ok": False, "already": False, "cookies": 0, "jar_ref": flow.jar_ref,
                            "error": f"sign-in to {flow.site} not finished within {int(flow.timeout)}s"}
                sleep(poll)
        ck = _cookies(browser, tab, flow.origin)
        jars.update_jar(flow.jar_ref, ck)
        return {"ok": True, "already": already, "cookies": len(ck), "jar_ref": flow.jar_ref, "error": None}
    except Exception as e:  # noqa: BLE001 - no browser, CDP error: a readable failure, never a crash
        return {"ok": False, "already": False, "cookies": 0, "jar_ref": flow.jar_ref, "error": f"{type(e).__name__}: {e}"}


def tool_name(op: Operation) -> str:
    return re.sub(r"[^A-Za-z0-9_-]+", "_", f"{op.site}__{op.id}")[:64]


def compile_flow_to_tools(ops: list[Operation]) -> list[dict]:
    """Operations -> MCP tool specs {name, description, inputSchema, annotations}."""
    tools = []
    for op in ops:
        schema = op.input_schema()
        schema["properties"]["dry_run"] = {"type": "boolean", "description": "show the request, don't send it"}
        if op.write:
            schema["properties"]["confirmed"] = {"type": "boolean",
                                                 "description": "true only after the user approved this exact write"}
        tools.append({
            "name": tool_name(op),
            "description": (op.description or f"{op.method} {op.url_template}") +
                           (" [WRITE: needs confirmed=true]" if op.write else " [read-only]"),
            "inputSchema": schema,
            "annotations": {"readOnlyHint": not op.write, "destructiveHint": op.write,
                            "idempotentHint": not op.write, "openWorldHint": True},
        })
    return tools
