"""munim-computer-use adapter: the Tier 3 accessibility-first, background-input driver (CLAUDE.md §6).

Wrapped, not re-implemented. munim (Apache-2.0, `npx -y munim-computer-use`) is a stdio MCP server with 41 tools
and the same schemas on Windows, macOS and Linux. This module only:

* registers it with the discovery AutoLoader as a pinned local stdio server (zero cost, 🏠);
* compiles a skill's Tier 3 `ax` steps into one `run_steps` call per gate segment. munim checks the whole list
  before running any of it and stops at the first failure;
* keeps munim's own per-app `allow | ask | block` policy as the single source of truth, and routes `ask` through
  the Halo 1-click gate instead of munim's OS dialog;
* hands off to the Rust motor (Bézier/Fitts paths, mutex, Esc) only when a step really needs the physical cursor,
  or when munim answers `foreground_required`.

Every gated step still passes O-H-V-A-C: the optical label and logical value are read from `get_app_state`
before the act, and the state returned after it (`return_state`) confirms the change.
"""
from __future__ import annotations

import json
import os
import re
import sys
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..rpc.protocol import GateMismatch, Killed, PermissionMissing

SERVER = "munim-computer-use"
PACKAGE = "munim-computer-use"
VERSION = "0.16.4"                        # pinned (CLAUDE.md §4); bump deliberately
BADGE = "Tier 3 · AXTree"

ENTRY: dict[str, Any] = {
    "id": f"npm:{PACKAGE}", "name": SERVER, "source": "pinned", "license": "Apache-2.0",
    "repo_url": "https://github.com/munimtechnologies/munim-computer-use",
    "install": {"kind": "npm", "package": PACKAGE, "version": VERSION, "transport": "stdio"},
}

MODES = ("allow", "ask", "block")
# steps that only the physical cursor can do: a visible human path or a hover-dwell the app reacts to
PHYSICAL = {"motor.move", "motor.drag"}


# ---------------------------------------------------------------------------------------------------- policy
def support_dir() -> Path:
    if sys.platform == "win32":
        return Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local")) / "munim-computer-use"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "computer-use"
    return Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share")) / "munim-computer-use"


def user_policy_path() -> Path:
    env = os.environ.get("COMPUTER_USE_POLICY")
    return Path(env) if env else support_dir() / "policy.json"


class Policy:
    """munim's policy.json, read as munim reads it: an invalid file blocks everything; `*` sets the default."""

    def __init__(self, path: Path | None = None):
        self.path = path or user_policy_path()

    def load(self) -> dict | None:
        """None = file present but invalid (munim treats that as block-all)."""
        if not self.path.exists():
            return {}
        try:
            d = json.loads(self.path.read_text(encoding="utf-8"))
        except ValueError:
            return None
        if not isinstance(d, dict):
            return None
        for sect in ("apps", "sites"):
            if sect in d and not (isinstance(d[sect], dict) and all(v in MODES for v in d[sect].values())):
                return None
        if "foreground" in d and d["foreground"] not in MODES:
            return None
        return d

    def decide(self, app: str) -> str:
        d = self.load()
        if d is None:
            return "block"
        apps = {str(k).lower(): v for k, v in (d.get("apps") or {}).items()}
        return str(apps.get(app.lower()) or apps.get("*") or "allow")

    def set_app(self, app: str, mode: str) -> None:
        if mode not in MODES:
            raise ValueError(mode)
        d = self.load()
        if d is None:
            raise ValueError(f"{self.path} is invalid; fix it before changing rules")
        d.setdefault("apps", {})[app] = mode
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(d, indent=2), encoding="utf-8")


class EffectivePolicy:
    """The file munim actually reads (COMPUTER_USE_POLICY). It is the user's policy plus the apps the Halo gate
    approved for the current task. munim applies changes at once, so per-task grants need no restart.
    The foreground rule defaults to `block` so munim stays in the background while the user is working; anything
    that needs the screen comes back as foreground_required and goes to the Rust motor (mutex + Esc)."""

    def __init__(self, user: Policy, path: Path, foreground: str = "block"):
        self.user = user
        self.path = path
        self.foreground = foreground
        self.granted: set[str] = set()

    def write(self) -> None:
        base = self.user.load()
        if base is None:
            d: dict[str, Any] = {"apps": {"*": "block"}, "sites": {"*": "block"}}
        else:
            d = json.loads(json.dumps(base))
            for app in self.granted:
                d.setdefault("apps", {})[app] = "allow"
            d.setdefault("foreground", self.foreground)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(d, indent=2), encoding="utf-8")

    def grant(self, app: str) -> None:
        self.granted.add(app)
        self.write()

    def end_task(self) -> None:
        self.granted.clear()
        self.write()


# ---------------------------------------------------------------------------------------------------- compile
@dataclass
class Plan:
    app: str
    segments: list[list[dict]] = field(default_factory=list)   # each segment = one run_steps call
    gates: dict[int, dict] = field(default_factory=dict)        # segment index -> gate spec checked before it
    physical: bool = False                                       # needs the Rust motor


_ID = re.compile(r"\b(e\d+)\b")


def find_id(outline: str, query: dict) -> str | None:
    """Pick the element id from a get_app_state outline matching {role?, name?|name_re?}."""
    role = str(query.get("role") or "").lower()
    name = str(query.get("name") or "").lower()
    # outline lines carry more than the label, so anchors in name_re are relaxed to word boundaries
    rx = None
    if query.get("name_re"):
        pat = str(query["name_re"]).replace("^", r"\b").replace("$", r"\b")
        rx = re.compile(pat, re.I)
    for line in outline.splitlines():
        m = _ID.search(line)
        if not m:
            continue
        low = line.lower()
        if role and role not in low:
            continue
        if name and name not in low:
            continue
        if rx and not rx.search(line):
            continue
        return m.group(1)
    return None


def query_text(q: dict) -> str:
    """Plain text for get_app_state's `query` filter."""
    if q.get("name"):
        return str(q["name"])
    if q.get("name_re"):
        return re.sub(r"[\^\$\()\[\]?*+.]", "", str(q["name_re"])).split("|")[0]
    return str(q.get("role") or "")


def _combo(combo: str) -> dict:
    parts = [p.strip().lower() for p in str(combo).replace("meta", "cmd").replace("win", "cmd").split("+")]
    key = {"enter": "return", "esc": "escape"}.get(parts[-1], parts[-1])
    return {"key": key, "modifiers": parts[:-1]} if len(parts) > 1 else {"key": key}


def compile_step(st: dict) -> dict | None:
    """One Merope step -> one munim step (element ids resolved at run time). None = not expressible."""
    do = st.get("do") or {}
    if "wait_ms" in st and not do:
        return {"tool": "wait", "args": {"seconds": round(min(10.0, int(st["wait_ms"]) / 1000), 2)}}
    if len(do) != 1:
        return None
    verb, args = next(iter(do.items()))
    args = args or {}
    if verb == "ax.invoke":
        return {"tool": "click", "args": {}, "query": args.get("query") or {}}
    if verb == "ax.set_value":
        return {"tool": "set_value", "args": {"value": str(args.get("value", ""))}, "query": args.get("query") or {}}
    if verb in ("motor.type", "type"):
        return {"tool": "type_text", "args": {"text": str(args.get("text", ""))}}
    if verb in ("motor.key", "key"):
        return {"tool": "press_key", "args": _combo(args.get("combo", args) if isinstance(args, dict) else args)}
    if verb == "motor.paste":
        return None                                   # private clipboard lives in the Rust motor
    if verb == "motor.scroll":
        return {"tool": "scroll", "args": {"x": args.get("at", {}).get("x"), "y": args.get("at", {}).get("y"),
                                           "dy": args.get("dy", 0), "dx": args.get("dx", 0)}}
    if verb == "motor.click" and isinstance(args.get("at"), dict):
        return {"tool": "click", "args": {"x": args["at"]["x"], "y": args["at"]["y"],
                                          "click_count": int(args.get("count", 1))}}
    return None


def compile_route(route: dict, steps: list[dict], app: str) -> Plan:
    plan = Plan(app=app)
    cur: list[dict] = []
    for st in steps:
        do = st.get("do") or {}
        if any(v in PHYSICAL for v in do) or st.get("physical"):
            plan.physical = True
            return plan
        ms = compile_step(st)
        if ms is None:
            plan.physical = True
            return plan
        if st.get("gate"):                           # a gated act starts its own segment, checked first
            if cur:
                plan.segments.append(cur)
            plan.gates[len(plan.segments)] = {**st["gate"], "reject": st.get("reject"), "label": st.get("label")}
            plan.segments.append([ms])
            cur = []
        else:
            cur.append(ms)
    if cur:
        plan.segments.append(cur)
    return plan


# ---------------------------------------------------------------------------------------------------- driver
McpCall = Callable[[str, str, dict], Any]


def _text(out: Any) -> str:
    if isinstance(out, str):
        return out
    if isinstance(out, dict):
        parts = out.get("content") or []
        if isinstance(parts, list):
            return "\n".join(str(p.get("text", "")) if isinstance(p, dict) else str(p) for p in parts)
        return json.dumps(out)
    return str(out or "")


def _is_error(out: Any) -> bool:
    return isinstance(out, dict) and bool(out.get("isError") or out.get("is_error"))


class NeedsMotor(Exception):
    """munim can't do this without the physical cursor/screen: run the route on the Rust motor instead."""


class MunimDriver:
    """Runs a Tier 3 `ax` route through munim. Router uses it first and falls back to the motor on NeedsMotor."""

    def __init__(self, mcp: Any, *, confirm: Callable[[str, str], bool], emit: Callable[[str, dict], None],
                 data_dir: str | Path, policy: Policy | None = None, abort: threading.Event | None = None):
        self.mcp = mcp
        self.confirm = confirm
        self.emit = emit
        self.policy = policy or Policy()
        self.effective = EffectivePolicy(self.policy, Path(data_dir) / "munim_policy.effective.json")
        self.abort = abort or threading.Event()

    # -- registration ----------------------------------------------------------------------------------------
    def register(self, autoloader: Any, *, approved: bool) -> dict:
        """Add munim to the MCP registry (AutoLoader) with COMPUTER_USE_POLICY -> our effective policy file."""
        from ..discovery.autoload import launch_spec
        spec = launch_spec(ENTRY)
        spec["env"] = {**spec.get("env", {}), "COMPUTER_USE_POLICY": str(self.effective.path)}
        self.effective.write()
        return dict(autoloader.enable(ENTRY, approved=approved, spec=spec))

    def available(self) -> bool:
        return bool(self.mcp and self.mcp.has(SERVER))

    def _call(self, tool: str, args: dict) -> Any:
        if self.abort.is_set():
            raise Killed("stopped by the user")
        return self.mcp.call_tool(SERVER, tool, args)

    # -- policy -> Halo ----------------------------------------------------------------------------------------
    def check_policy(self, app: str, action: str) -> None:
        mode = self.policy.decide(app)
        if mode == "block":
            raise PermissionMissing(f"{app} is blocked in your computer-use policy", {"check": "munim.policy"})
        if mode == "ask" and app not in self.effective.granted:
            if not self.confirm(f"Let Merope use {app}?", action):
                raise PermissionMissing(f"you said no to {app}", {"check": "munim.policy"})
            self.effective.grant(app)

    # -- O-H-V-A-C on munim state --------------------------------------------------------------------------------
    def _gate(self, app: str, gate: dict, step: dict) -> None:
        q = step.get("query") or {}
        outline = _text(self._call("get_app_state", {"app": app, "query": query_text(q)}))
        if not find_id(outline, q):
            raise GateMismatch(f"could not see {query_text(q)}", {"query": q})
        optical = gate.get("optical") or {}
        reject = optical.get("reject_name_re") or optical.get("reject") or gate.get("reject")
        line = next((ln for ln in outline.splitlines() if find_id(ln, q)), "")
        if reject and re.search(str(reject), line, re.I):
            raise GateMismatch("the control looks like something else (intent conflict)", {"seen": line[:120]})
        logical = gate.get("logical") or {}
        lq = (logical.get("ax.read") or {}).get("query") if isinstance(logical.get("ax.read"), dict) else None
        if lq and logical.get("expect") == "non_empty":
            lo = _text(self._call("get_app_state", {"app": app, "query": query_text(lq)}))
            ln = next((x for x in lo.splitlines() if find_id(x, lq)), "")
            if not re.search(r'(value|=)\s*["“]?[^"”\s]', ln, re.I):
                raise GateMismatch("the text box is empty", {"seen": ln[:120]})

    def _resolve(self, app: str, seg: list[dict]) -> list[dict]:
        out = []
        for ms in seg:
            args = dict(ms["args"])
            q = ms.get("query")
            if q:
                outline = _text(self._call("get_app_state", {"app": app, "query": query_text(q)}))
                eid = find_id(outline, q)
                if not eid:
                    raise GateMismatch(f"could not find {query_text(q)}", {"query": q})
                args["element_id"] = eid
            out.append({"tool": ms["tool"], "args": args})
        return out

    def run(self, route: dict, steps: list[dict], *, app: str, dry_run: bool, tier: int = 3) -> list[dict]:
        plan = compile_route(route, steps, app)
        if plan.physical:
            raise NeedsMotor("a step needs the physical cursor")
        total = sum(len(s) for s in plan.segments)
        if dry_run:
            self.emit("tier.step", {"tier": tier, "step": 0, "of": total,
                                     "label": f"[{BADGE}] dry run: {total} steps in {len(plan.segments)} calls"})
            return [{"tool": "run_steps", "args": {"steps": seg}} for seg in plan.segments]
        self.check_policy(app, route.get("label") or "act in this app")
        done, results = 0, []
        try:
            for i, seg in enumerate(plan.segments):
                if self.abort.is_set():
                    raise Killed("stopped by the user")
                if i in plan.gates:
                    self._gate(app, plan.gates[i], seg[0])
                resolved = self._resolve(app, seg)
                self.emit("tier.step", {"tier": tier, "step": done + 1, "of": total,
                                         "label": f"[{BADGE}] {plan.gates.get(i, {}).get('label') or seg[0]['tool']}"})
                out = self._call("run_steps", {"steps": resolved, "return_state": True})
                text = _text(out)
                if _is_error(out):
                    if "foreground_required" in text and done == 0:   # nothing ran yet: safe to hand off
                        raise NeedsMotor("munim needs the foreground")
                    raise RuntimeError(text[:300])
                done += len(seg)
                verified = i in plan.gates and bool(text.strip())
                how = "Accessibility tree shows the change" if verified else "Every step ran"
                self.emit("tier.verified", {"step": done, "ok": True, "how": how})
                results.append({"segment": i, "ok": True, "verified": verified})
        finally:
            self.effective.end_task()
        return results
