"""Chain-of-Command router (CLAUDE.md §0.3).

Routes of a skill are tried from the most deterministic tier to the least:
    Tier 1  http (synthesized/unofficial API), cli, url_scheme
    Tier 2  mcp (prebuilt or synthesized server)
    Tier 3  apppage first (an Electron / WebView2 app's own page over a local debug port, merope/apppage.py;
            opt-in, read + click/type/press only), then browser (web tasks in Merope's own browser window,
            merope/own_browser.py, or the user's browser through the tab-group extension; the never-list and
            one-use permits gate purchases, posts and sends), then ax / dom steps through the O-H-V-A-C gate
    Tier 4  vision (the drive loop / local grounding VLM)

A route is skipped when its `when` precondition fails, and a failing route escalates to the next tier with a
`tier.escalated` event. Successful Tier 3/4 runs are reported to the promotion tracker (§0.4).
Safety: external/destructive skills need a one-click Halo gate; an idempotency ledger refuses duplicates;
the input-control mutex wraps every GUI route and a user takeover pauses the run (§5).
Box step (before any tier, for sister jobs): box_step(job, cfg) names the paired Linux boxes a job would
run on (merope/boxes), so web and research jobs never take the user's screen; [] keeps it on this PC.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import urllib.parse
import uuid
import webbrowser
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from ..rpc.protocol import DiffUnconfirmed, GateMismatch, Killed, MutexPreempted, RpcError
from . import skill as sk
from .gate import Gate, MotorPort, StepResult

PLATFORM = "windows" if sys.platform == "win32" else ("macos" if sys.platform == "darwin" else "linux")
TIER_NAMES = {1: "API", 2: "MCP", 3: "Accessibility", 4: "Vision"}


class McpPort(Protocol):
    def has(self, name: str) -> bool: ...
    def call_tool(self, name: str, tool: str, args: dict) -> dict: ...


HttpFn = Callable[..., dict]          # synth.api.call_route(route, params, *, dry_run, confirm) -> dict
VisionFn = Callable[..., dict]        # vision(goal, *, max_steps, dry_run) -> {"ok": bool, ...}
ConfirmFn = Callable[[str, dict], bool]
EmitFn = Callable[[str, dict], None]


@dataclass
class RunResult:
    ok: bool
    skill_id: str
    tier: int | None = None
    route_index: int | None = None
    kind: str | None = None
    data: Any = None
    steps: list[StepResult] = field(default_factory=list)
    escalations: list[dict] = field(default_factory=list)
    paused: bool = False
    error: str | None = None
    dry_run: bool = False


class Idempotency:
    """Refuse the same external/destructive action twice inside a window (default 10 min)."""

    def __init__(self, path: Path | None, ttl_s: float = 600.0):
        self.path, self.ttl = path, ttl_s
        self._mem: dict[str, float] = {}
        self._lock = threading.Lock()
        if path and path.exists():
            try:
                self._mem = {k: float(v) for k, v in json.loads(path.read_text("utf-8")).items()}
            except (ValueError, OSError):
                self._mem = {}

    @staticmethod
    def key_for(skill_id: str, template: str | None, params: dict) -> str:
        raw = sk.render(template, params) if template else json.dumps(params, sort_keys=True, default=str)
        return hashlib.sha256(f"{skill_id}|{raw}".encode()).hexdigest()[:24]

    def seen(self, key: str) -> bool:
        now = time.time()
        with self._lock:
            self._mem = {k: t for k, t in self._mem.items() if now - t < self.ttl}
            return key in self._mem

    def mark(self, key: str) -> None:
        with self._lock:
            self._mem[key] = time.time()
            if self.path:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                self.path.write_text(json.dumps(self._mem), encoding="utf-8")


class Router:
    def __init__(self, motor: MotorPort | None = None, *, emit: EmitFn | None = None,
                 mcp: McpPort | None = None, http: HttpFn | None = None, vision: VisionFn | None = None,
                 confirm: ConfirmFn | None = None, promotion: Any = None, data_dir: str | Path | None = None,
                 app_running: Callable[[dict], bool] | None = None, platform: str = PLATFORM,
                 mutex_ttl_ms: int = 120_000, ax_driver: Any = None, apppage: Any = None, browser: Any = None):
        self.motor = motor
        self.ax_driver = ax_driver      # adapters.munim.MunimDriver: Tier 3 first, Rust motor on NeedsMotor
        self.apppage = apppage          # apppage.RouterPort: has(app), run(app, steps, dry_run) (None = off)
        self.browser = browser          # own_browser.RouterPort: has(), run(url, steps, ...) (None = off)
        self.emit = emit if emit is not None else (lambda m, p: None)
        self.mcp = mcp
        self.http = http
        self.vision = vision
        self.confirm = confirm or (lambda text, detail: False)   # no Halo attached -> refuse risky actions
        self.promotion = promotion
        self.app_running = app_running
        self.platform = platform
        self.mutex_ttl_ms = mutex_ttl_ms
        dd = Path(data_dir) if data_dir else None
        self.idem = Idempotency(dd / "router_idempotency.json" if dd else None)
        self._abort = threading.Event()
        if ax_driver is not None:
            ax_driver.abort = self._abort   # Esc reaches munim between run_steps calls
        self._skill: sk.Skill | None = None

    # -- control -----------------------------------------------------------------------------------------
    def abort(self) -> None:
        """Esc / Stop in the Halo pill."""
        self._abort.set()

    # -- preconditions -----------------------------------------------------------------------------------
    def _when_ok(self, route: dict, params: dict, skill: sk.Skill) -> tuple[bool, str]:
        w = route.get("when") or {}
        if "platform" in w and w["platform"] != self.platform:
            return False, f"only on {w['platform']}"
        if "mcp_available" in w and not (self.mcp and self.mcp.has(w["mcp_available"])):
            return False, f"MCP server '{w['mcp_available']}' not installed"
        if "env" in w and not os.environ.get(w["env"]):
            return False, f"env {w['env']} not set"
        if "param_set" in w and params.get(w["param_set"]) in (None, ""):
            return False, f"parameter {w['param_set']} not set"
        if ("app_running" in w and self.app_running is not None
                and bool(self.app_running(skill.data.get("target") or {})) != bool(w["app_running"])):
            return False, "app state does not match"
        kind = route.get("kind")
        if kind == "mcp" and not self.mcp:
            return False, "no MCP client"
        if kind == "http" and not self.http:
            return False, "no API engine"
        if kind == "apppage" and not (self.apppage and self.apppage.has(str(route.get("app") or ""))):
            return False, "app page off or not available for this app"
        if kind == "browser" and not (self.browser and self.browser.has()):
            return False, "Merope's browser is off or no Chrome / Edge is installed"
        if kind in ("ax", "dom") and not self.motor and not (kind == "ax" and self._driver_ok()):
            return False, "motor daemon not connected"
        if kind == "vision" and not self.vision:
            return False, "no vision engine"
        if kind == "cli":
            argv = route.get("argv") or []
            if not argv or not shutil.which(str(sk.render(argv[0], params))):
                return False, "command not installed"
        return True, ""

    def _driver_ok(self) -> bool:
        return bool(self.ax_driver is not None and self.ax_driver.available())

    def _app_name(self) -> str:
        app = ((self._skill.data.get("target") or {}).get("app") or {}) if self._skill else {}
        key = {"windows": "win", "macos": "mac"}.get(self.platform, self.platform)
        return str(app.get(key) or app.get(self.platform) or "frontmost").removesuffix(".exe")

    # -- main entry --------------------------------------------------------------------------------------
    def run(self, skill: sk.Skill, params: dict | None = None, *, dry_run: bool = False,
            max_tier: int = 4, trace: dict | None = None) -> RunResult:
        self._abort.clear()
        self._skill = skill
        params = sk.check_params(skill, params or {})
        secrets = {k: params[k] for k in skill.secret_params() if k in params}
        res = RunResult(ok=False, skill_id=skill.id, dry_run=dry_run)
        safety = skill.safety
        risky = bool(safety.get("external") or safety.get("destructive"))

        idem_key = None
        if risky and not dry_run:
            idem_key = Idempotency.key_for(skill.id, safety.get("idempotency_key"), params)
            if self.idem.seen(idem_key):
                res.error = "already done a moment ago (duplicate refused)"
                return res
            text = self._plain_action(skill, params, secrets)
            risk = "destructive" if safety.get("destructive") else "external"
            if safety.get("confirm") == "halo_gate" and not self.confirm(text, {"skill": skill.id, "risk": risk,
                                                                            "params": sk.mask(params, secrets)}):
                res.error = "not confirmed"
                return res

        # inside Tier 3: the app's own page (DOM over its debug port), then Merope's browser, then the accessibility tree
        order = {"apppage": 0, "browser": 1}
        routes = sorted(enumerate(skill.routes), key=lambda ir: (int(ir[1]["tier"]), order.get(ir[1].get("kind"), 2)))
        prev_tier: int | None = None
        for idx, route in routes:
            tier = int(route["tier"])
            if tier > max_tier:
                continue
            ok, why = self._when_ok(route, params, skill)
            if not ok:
                res.escalations.append({"tier": tier, "kind": route.get("kind"), "skipped": why})
                continue
            if prev_tier is not None:
                self.emit("tier.escalated", {"from": prev_tier, "to": tier,
                                             "reason": res.escalations[-1].get("error", "previous route failed")
                                             if res.escalations else "previous route failed"})
            prev_tier = tier
            try:
                data, steps = self._exec(route, params, secrets, tier, dry_run)
            except MutexPreempted as e:
                res.paused, res.error, res.tier = True, f"paused: {e.message}", tier
                return res
            except Killed as e:
                res.error, res.tier = f"stopped: {e.message}", tier
                return res
            except (GateMismatch, DiffUnconfirmed, RpcError, sk.SkillError, OSError,
                    subprocess.SubprocessError, RuntimeError) as e:
                msg = getattr(e, "message", None) or str(e)
                res.escalations.append({"tier": tier, "kind": route.get("kind"), "error": str(msg),
                                        "code": getattr(e, "code", None)})
                continue
            if self._abort.is_set():
                res.error = "stopped"
                return res
            res.ok, res.tier, res.route_index, res.kind, res.data, res.steps = True, tier, idx, route["kind"], data, steps
            break
        if not res.ok and not res.error:
            res.error = (res.escalations[-1].get("error") or res.escalations[-1].get("skipped")
                         if res.escalations else "no route")
        if res.ok and not dry_run:
            if idem_key:
                self.idem.mark(idem_key)
            if res.tier in (3, 4) and self.promotion is not None:
                try:
                    self.promotion.record(skill, res.tier, {**(trace or {}), "params": sk.mask(params, secrets)})
                except Exception as e:  # promotion must never break a successful run
                    res.escalations.append({"promotion_error": str(e)})
        return res

    @staticmethod
    def _plain_action(skill: sk.Skill, params: dict, secrets: dict) -> str:
        verb = (skill.data.get("palette") or {}).get("verb") or skill.data.get("name")
        shown = {k: v for k, v in sk.mask(params, secrets).items() if not isinstance(v, (dict, list))}
        detail = ", ".join(f"{k}: {str(v)[:40]}" for k, v in shown.items())
        return f"{verb} — {detail}" if detail else str(verb)

    # -- executors ---------------------------------------------------------------------------------------
    def _step_event(self, tier: int, step: int, of: int, label: str) -> None:
        self.emit("tier.step", {"tier": tier, "step": step, "of": of, "label": label[:80]})

    def _exec(self, route: dict, params: dict, secrets: dict, tier: int,
              dry_run: bool) -> tuple[Any, list[StepResult]]:
        kind = route["kind"]
        if kind == "http":
            assert self.http is not None
            self._step_event(tier, 1, 1, "Calling the app's API")
            out = self.http(route, params, dry_run=dry_run, confirm=self.confirm)
            if not out.get("ok"):
                raise RuntimeError(out.get("error") or f"API call failed ({out.get('status')})")
            return out, []
        if kind == "cli":
            argv = [str(a) for a in sk.render(route["argv"], params)]
            self._step_event(tier, 1, 1, f"Running {Path(argv[0]).name}")
            if dry_run:
                return {"argv": sk.mask(argv, secrets)}, []
            cp = subprocess.run(argv, capture_output=True, text=True, timeout=120,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            if cp.returncode != 0:
                raise RuntimeError((cp.stderr or cp.stdout or f"exit {cp.returncode}").strip()[:300])
            return {"stdout": cp.stdout[-4000:]}, []
        if kind == "url_scheme":
            quoted = {k: urllib.parse.quote(str(v), safe="") for k, v in params.items()}
            url = str(sk.render(route["url"], quoted))
            self._step_event(tier, 1, 1, "Opening the app link")
            if dry_run:
                return {"url": sk.mask(url, secrets)}, []
            if sys.platform == "win32":
                os.startfile(url)  # type: ignore[attr-defined]  # noqa: S606 - user-approved skill route
            elif not webbrowser.open(url):
                raise RuntimeError("could not open url")
            return {"url": sk.mask(url, secrets)}, []
        if kind == "mcp":
            assert self.mcp is not None
            args = sk.render(route.get("args") or {}, params)
            self._step_event(tier, 1, 1, f"Asking {route['server']}")
            if dry_run:
                return {"server": route["server"], "tool": route["tool"], "args": sk.mask(args, secrets)}, []
            out = self.mcp.call_tool(route["server"], route["tool"], args)
            if isinstance(out, dict) and (out.get("isError") or out.get("is_error")):
                raise RuntimeError(str(out.get("content") or out)[:300])
            return out, []
        if kind == "apppage":
            assert self.apppage is not None
            steps = [sk.render(st, params) for st in route.get("page_steps") or []]
            self._step_event(tier, 1, 1, f"Working in {route['app']}'s own page")
            try:
                out = self.apppage.run(str(route["app"]), steps, dry_run=dry_run)
            except Exception as e:  # noqa: BLE001 - apppage.AppPageError / CDPError: escalate to the next route
                raise RuntimeError(getattr(e, "message", None) or str(e)) from e
            if not (out or {}).get("ok"):
                raise RuntimeError((out or {}).get("error") or "app page route failed")
            return out, []
        if kind == "browser":
            assert self.browser is not None
            from ..own_browser import Stop
            steps = [sk.render(st, params) for st in route.get("page_steps") or []]
            url = str(sk.render(route.get("url") or "", params))
            try:
                out = self.browser.run(url, steps, dry_run=dry_run, confirm=self.confirm,
                                       step_event=lambda i, n, label: self._step_event(
                                           tier, i, n, str(sk.mask(label, secrets))))
            except Stop as e:   # a no, the never-list or a spent permit: stop here, never retry it on vision
                raise Killed(str(e)) from e
            except Exception as e:  # noqa: BLE001 - CDPError / ExtError: escalate to the next route
                raise RuntimeError(getattr(e, "message", None) or str(e)) from e
            if not (out or {}).get("ok"):
                raise RuntimeError((out or {}).get("error") or "browser route failed")
            return out, []
        if kind == "ax" and self._driver_ok():
            from ..adapters.munim import NeedsMotor
            steps = [sk.render(st, params) for st in self._flatten(list(route.get("steps") or []), params)]
            try:
                return {"driver": "munim", "segments": self.ax_driver.run(route, steps, app=self._app_name(),
                                                                          dry_run=dry_run, tier=tier)}, []
            except NeedsMotor as e:
                if not self.motor:
                    raise RuntimeError(f"{e}; motor daemon not connected") from e
                self.emit("tier.step", {"tier": tier, "step": 0, "of": 0, "label": "Switching to the cursor"})
        if kind in ("ax", "dom"):
            return None, self._run_steps(route, params, secrets, tier, dry_run)
        if kind == "vision":
            assert self.vision is not None
            goal = str(sk.render(route["goal"], params))
            self._step_event(tier, 1, 1, "Looking at the screen")
            out = self.vision(goal, max_steps=int(route.get("max_steps", 12)), dry_run=dry_run)
            if not out.get("ok"):
                raise RuntimeError(out.get("error") or "vision route failed")
            return out, []
        raise RuntimeError(f"unknown route kind {kind}")

    def _flatten(self, steps: list[dict], params: dict) -> list[dict]:
        """Resolve stacked branches (if/then/else) against params before running."""
        out: list[dict] = []
        for st in steps:
            if "branch" in st:
                br = st["branch"]
                cond = br.get("if") or {}
                take = self._eval_cond(cond, params)
                out.extend(self._flatten(br.get("then" if take else "else") or [], params))
            else:
                out.append(st)
        return out

    def _eval_cond(self, cond: dict, params: dict) -> bool:
        if "param_set" in cond:
            return params.get(cond["param_set"]) not in (None, "")
        if "param_equals" in cond:
            pe = cond["param_equals"]
            return all(str(params.get(k)) == str(v) for k, v in pe.items())
        if "platform" in cond:
            return bool(cond["platform"] == self.platform)
        if any("." in k for k in cond):          # a live probe, e.g. {ax.find: {...}}
            assert self.motor is not None
            m = next(k for k in cond if "." in k)
            try:
                return bool(self.motor.call(m, sk.render(cond[m], params)))
            except RpcError:
                return False
        return False

    def _run_steps(self, route: dict, params: dict, secrets: dict, tier: int,
                   dry_run: bool) -> list[StepResult]:
        assert self.motor is not None
        task_id = uuid.uuid4().hex[:12]
        steps = self._flatten(list(route.get("steps") or []), params)
        gate = Gate(self.motor, dry_run=dry_run, emit=self.emit)
        results: list[StepResult] = []
        held = False
        if not dry_run:
            self.motor.call("mutex.acquire", {"task_id": task_id, "mode": route.get("mutex", "yield"),
                                              "ttl_ms": self.mutex_ttl_ms})
            held = True
        try:
            for i, st in enumerate(steps, 1):
                if self._abort.is_set():
                    raise Killed("stopped by the user")
                st = sk.render(st, params)
                label = str(st.get("label") or _describe(st))
                self._step_event(tier, i, len(steps), str(sk.mask(label, secrets)))
                if "wait_ms" in st and not st.get("do"):
                    if not dry_run:
                        time.sleep(min(10.0, int(st["wait_ms"]) / 1000))
                    results.append(StepResult(ok=True, step_id=f"s{i}", label=label, verified=True))
                    continue
                r = gate.run(st, step_id=str(st.get("id") or f"s{i}"))
                results.append(r)
        finally:
            if held:
                try:
                    self.motor.call("mutex.release", {"task_id": task_id})
                except RpcError:
                    pass
        return results


def _describe(step: dict) -> str:
    do = step.get("do") or {}
    if not do:
        return "Waiting"
    m, p = next(iter(do.items()))
    q = (p or {}).get("query") if isinstance(p, dict) else None
    what = (q or {}).get("name") or (q or {}).get("name_re") or ""
    verbs = {"ax.invoke": "Pressing", "ax.set_value": "Filling", "motor.type": "Typing", "motor.key": "Pressing key",
             "motor.click": "Clicking", "motor.paste": "Pasting", "motor.scroll": "Scrolling", "motor.drag": "Dragging"}
    return f"{verbs.get(m, m)} {what}".strip()


# ----------------------------------------------------------------------------------------------- box step
def box_step(job: dict, cfg: dict | None) -> list[str]:
    """Where a sister's job runs, before any tier is tried: the names of the paired Linux boxes that would take it
    (merope/boxes/pick.py), or [] for this PC. Web, research and writing go to a box when the user lets them;
    desktop apps (WhatsApp, Teams, Office), this PC's files and Merope's own changes stay here. Whether the box is
    up is checked when the job starts (merope/boxes.spawn), and a down box is never skipped silently."""
    from ..boxes import pick
    return pick.wanted(job, cfg)
