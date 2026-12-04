"""The skill ladder: task skills the voice app runs, noted, tiered, and graduating or demoting by explicit rules.

CLAUDE.md §0.3 (the waterfall: 1 API/CLI -> 2 MCP -> 3 accessibility tree -> 4 vision) and §0.4 (promotion after
two GUI runs) for the voice app's own task paths: do_app recipes (skill "app.action", Tier 3) and drive runs
(skill = a slug of the goal, Tier 4). The Tauri path keeps using promotion.py through router.py; this ladder reuses
promotion's candidate finders, it does not replace them.

State per skill in data/skill_tiers.json:
    {tier, runs, ok, fails_in_row, success_rate, last_fail, routes, pending, asked, log, app}
`tier` is the top route in use. `routes` maps a tier ("1".."4") to the route saved for it.

Rules (plain words in merope/docs/self/skill-tiers.md):
  4 -> 3  after 2 OK vision runs of the same skill whose traces name the UIA/AX elements clicked, those names are
          saved as an accessibility route.
  -> 2    an MCP tool for the app exists (mcp_available(app_name); a bridge or connector registers a hook).
  -> 1    a URL scheme, CLI or captured HTTP route (promotion.py candidates) passes a dry run.
  Each graduation asks once: askuser.ask(app, "I can do '<skill>' a faster way now (<tier name>). Use it from now
  on?", ["Yes", "Not now"]). Without an app (or a test hook) it is recorded as pending.
  Demotion: 2 failures in a row on the top route drop the skill one tier; the reason is logged.
"""
from __future__ import annotations

import json
import re
import shutil
import threading
import time
from collections.abc import Callable
from pathlib import Path

TIER_NAMES = {1: "direct API or command line", 2: "app connector (MCP)", 3: "accessibility controls",
              4: "vision (screen and mouse)"}
PROMOTE_AFTER = 2      # OK vision runs with element names before 4 -> 3
DEMOTE_AFTER = 2       # failures in a row on the top route before it drops one tier
FAST_RECHECK_S = 24 * 3600   # look for Tier 1/2 routes at most once a day per skill
LOG_KEEP = 20

_MCP_HOOKS: list[Callable[[str], object]] = []


def register_mcp_hook(fn: Callable[[str], object]) -> None:
    """A bridge or connector says it serves an app: fn(app_name) -> server name (truthy) or None."""
    if fn not in _MCP_HOOKS:
        _MCP_HOOKS.append(fn)


def mcp_available(app_name: str):
    """Stub: the MCP server / bridge that can do tasks in app_name, or None. Bridges (WhatsApp, connectors) register
    a hook with register_mcp_hook; with none registered there is nothing to graduate to Tier 2."""
    for fn in list(_MCP_HOOKS):
        try:
            got = fn(str(app_name or ""))
        except Exception:  # noqa: BLE001 - a broken hook never breaks a task
            got = None
        if got:
            return got
    return None


def slug(text: str, words: int = 6) -> str:
    """A drive goal -> a skill name ("Open Settings and turn on dark mode" -> "open-settings-and-turn-on-dark")."""
    ws = re.findall(r"[a-z0-9؀-ۿ]+", str(text or "").lower())
    return "-".join(ws[:words]) or "task"


class _SkillView:
    """The few fields promotion.PromotionTracker's candidate finders read, for a ladder skill."""

    def __init__(self, name: str, app_name: str):
        self.id = name
        self.target_name = app_name or name.split(".", 1)[0]
        self.data = {"name": name, "palette": {"verb": name.replace(".", " ").replace("_", " ")}}
        self.params_spec: dict = {}


def _promotion_candidates(name: str, app_name: str, traces: list[dict]) -> list[dict]:
    """Tier 1 candidates from promotion.py: unofficial URL schemes (discovery, offline) and HAR traffic diff."""
    try:
        from .promotion import PromotionTracker
        from ..discovery.discover import discover
    except Exception:  # noqa: BLE001
        return []
    tr = PromotionTracker(Path("."), None, discover=lambda t: discover(t, offline=True, write=False))
    view = _SkillView(name, app_name)
    try:
        cands = tr._from_discovery(view) + tr._from_traffic(view, traces)
    except Exception:  # noqa: BLE001
        return []
    return [c for c in cands if int(c["route"].get("tier", 9)) == 1]


def dry_run(route: dict) -> bool:
    """Does a Tier 1 route work without side effects? cli: the command is installed; url_scheme: well formed;
    http: a learned operation id is present (the synth engine replays it with dry_run itself)."""
    kind = route.get("kind")
    if kind == "cli":
        argv = route.get("argv") or []
        return bool(argv) and shutil.which(str(argv[0])) is not None
    if kind == "url_scheme":
        url = str(route.get("url") or "")
        return "://" in url and not url.startswith(("http://", "https://"))
    if kind == "http":
        return bool(route.get("synth_op"))
    return False


class Ladder:
    def __init__(self, path: str | Path | None = None, *, app=None, ask=None, mcp_check=None, fast_candidates=None,
                 dry_run_fn=None, now=None):
        if path is None:
            from ..config import ROOT
            path = ROOT / "data" / "skill_tiers.json"
        self.path = Path(path)
        self.app = app
        self._ask = ask                     # tests: fn(question, options) -> answer
        self.mcp_check = mcp_check or mcp_available
        self.fast_candidates = fast_candidates or _promotion_candidates
        self.dry_run = dry_run_fn or dry_run
        self.now = now or time.time
        self.lock = threading.RLock()

    # ---- persistence ----------------------------------------------------------------------------------------
    def load(self) -> dict:
        try:
            d = json.loads(self.path.read_text("utf-8"))
            return d if isinstance(d, dict) else {}
        except (OSError, ValueError):
            return {}

    def _save(self, state: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(state, indent=1, ensure_ascii=False), encoding="utf-8")
        tmp.replace(self.path)

    def get(self, skill: str) -> dict | None:
        return self.load().get(skill)

    # ---- the one entry the task paths call -------------------------------------------------------------------
    def note_run(self, skill: str, tier: int, ok: bool, trace: dict | None = None, *, app_name: str = "",
                 cancelled=None) -> dict:
        """Record one run. Returns {"skill", "tier", "events": [...]} (events: graduated / pending / declined /
        demoted)."""
        skill = str(skill or "").strip()[:120]
        tier = max(1, min(4, int(tier)))
        trace = dict(trace or {})
        events: list[dict] = []
        if not skill:
            return {"skill": skill, "tier": tier, "events": events}
        with self.lock:
            state = self.load()
            s = state.get(skill) or {"tier": tier, "runs": 0, "ok": 0, "fails_in_row": 0, "success_rate": 0.0,
                                     "last_fail": None, "routes": {}, "pending": [], "asked": [], "log": [],
                                     "app": app_name or skill.split(".", 1)[0]}
            s.setdefault("routes", {}).setdefault(str(tier), {"kind": _kind(tier)})
            if app_name:
                s["app"] = app_name
            s["runs"] = int(s.get("runs", 0)) + 1
            s["ok"] = int(s.get("ok", 0)) + (1 if ok else 0)
            s["success_rate"] = round(s["ok"] / s["runs"], 3)
            top = int(s.get("tier", tier))
            on_top = tier == top
            if ok:
                if on_top:
                    s["fails_in_row"] = 0
                if tier == 4:
                    els = [str(e) for e in trace.get("elements") or [] if str(e).strip()]
                    r4 = s["routes"].setdefault("4", {"kind": "vision"})
                    if els:
                        r4["named_ok"] = int(r4.get("named_ok", 0)) + 1
                        r4["elements"] = els[:20]
                traces = s.setdefault("traces", [])
                traces[:] = (traces + [{k: v for k, v in trace.items() if k in ("har", "inputs", "elements")}])[-4:]
            else:
                s["last_fail"] = {"t": self.now(), "tier": tier, "why": str(trace.get("why") or "")[:200]}
                if on_top:
                    s["fails_in_row"] = int(s.get("fails_in_row", 0)) + 1
                    if s["fails_in_row"] >= DEMOTE_AFTER and top < 4:
                        ev = self._demote(s, top, f"{DEMOTE_AFTER} failures in a row on the "
                                                  f"{TIER_NAMES[top]} route" +
                                          (f" ({s['last_fail']['why']})" if s["last_fail"]["why"] else ""))
                        events.append(ev)
            state[skill] = s
            self._save(state)
        if ok:
            cand = self._candidate(skill, s)
            if cand is not None:
                events.append(self._offer(skill, cand, cancelled))
        out = self.get(skill) or s
        return {"skill": skill, "tier": int(out.get("tier", tier)), "events": events}

    def confirm(self, skill: str, ok: bool = True, why: str = "") -> None:
        """A finished/solved signal from merope/progress.py (the user said it worked): counted, never a run."""
        with self.lock:
            state = self.load()
            s = state.get(skill)
            if not s:
                return
            key = "confirmed" if ok else "slipped"
            s[key] = int(s.get(key, 0)) + 1
            self._log(s, f"{'confirmed' if ok else 'slipped'} by the user" + (f": {why}" if why else ""))
            self._save(state)

    # ---- rules -------------------------------------------------------------------------------------------------
    def _candidate(self, skill: str, s: dict) -> dict | None:
        """The fastest graduation the rules allow right now (one tier above the current at least), or None."""
        top = int(s.get("tier", 4))
        asked = set(int(t) for t in s.get("asked") or [])
        waiting = {int(p["tier"]) for p in s.get("pending") or []}
        app_name = s.get("app") or skill.split(".", 1)[0]
        found: list[dict] = []
        if top > 1 and 1 not in asked | waiting:
            last = float(s.get("fast_checked") or 0)
            if self.now() - last >= FAST_RECHECK_S or s.get("traces_new"):
                with self.lock:
                    state = self.load()
                    if skill in state:
                        state[skill]["fast_checked"] = self.now()
                        self._save(state)
                try:
                    for c in self.fast_candidates(skill, app_name, list(s.get("traces") or [])) or []:
                        if int(c["route"].get("tier", 9)) == 1 and self.dry_run(c["route"]):
                            found.append({"tier": 1, "route": c["route"], "why": c.get("why", "dry run passed")})
                            break
                except Exception:  # noqa: BLE001
                    pass
        if not found and top > 2 and 2 not in asked | waiting:
            server = None
            try:
                server = self.mcp_check(app_name)
            except Exception:  # noqa: BLE001
                server = None
            if server:
                found.append({"tier": 2, "route": {"tier": 2, "kind": "mcp", "server": str(server)},
                              "why": f"an MCP tool for {app_name} is available ({server})"})
        if not found and top == 4 and 3 not in asked | waiting:
            r4 = (s.get("routes") or {}).get("4") or {}
            if int(r4.get("named_ok", 0)) >= PROMOTE_AFTER and r4.get("elements"):
                found.append({"tier": 3, "route": {"tier": 3, "kind": "ax", "api": ax_api(),
                                                   "elements": list(r4["elements"])},
                              "why": f"{PROMOTE_AFTER} OK vision runs named the controls they clicked"})
        return found[0] if found else None

    def _offer(self, skill: str, cand: dict, cancelled=None) -> dict:
        tier = int(cand["tier"])
        q = f"I can do '{skill}' a faster way now ({TIER_NAMES[tier]}). Use it from now on?"
        asker = self._ask
        if asker is None and self.app is not None:
            def asker(question, options, _c=cancelled):
                from .. import askuser
                return askuser.ask(self.app, question, options, _c)
        with self.lock:
            state = self.load()
            s = state[skill]
            s.setdefault("asked", [])
            if asker is None:
                s.setdefault("pending", []).append({"tier": tier, "route": cand["route"], "why": cand["why"],
                                                    "t": self.now()})
                self._log(s, f"Tier {tier} route found ({cand['why']}); waiting for your OK")
                self._save(state)
                return {"event": "pending", "tier": tier, "why": cand["why"]}
            s["asked"].append(tier)
            self._save(state)
        try:
            ans = asker(q, ["Yes", "Not now"])
        except Exception:  # noqa: BLE001
            ans = None
        yes = str(ans or "").strip().lower() in ("yes", "y", "ok", "okay", "sure", "نعم")
        with self.lock:
            state = self.load()
            s = state[skill]
            if yes:
                self._graduate(s, tier, cand)
                ev = {"event": "graduated", "tier": tier, "why": cand["why"]}
            else:
                s.setdefault("declined", []).append({"tier": tier, "t": self.now()})
                self._log(s, f"Tier {tier} declined ({'no answer' if ans is None else ans})")
                ev = {"event": "declined", "tier": tier, "why": cand["why"]}
            self._save(state)
        return ev

    def resolve_pending(self, skill: str, tier: int, yes: bool) -> bool:
        """Settings answers a pending graduation."""
        with self.lock:
            state = self.load()
            s = state.get(skill)
            if not s:
                return False
            p = next((p for p in s.get("pending") or [] if int(p["tier"]) == int(tier)), None)
            if p is None:
                return False
            s["pending"] = [q for q in s["pending"] if q is not p]
            s.setdefault("asked", []).append(int(tier))
            if yes:
                self._graduate(s, int(tier), p)
            else:
                s.setdefault("declined", []).append({"tier": int(tier), "t": self.now()})
                self._log(s, f"Tier {tier} declined in Settings")
            self._save(state)
            return True

    def register_route(self, skill: str, tier: int, route: dict, why: str, app_name: str = "") -> None:
        """A route the user already asked for (a build job from progress.py's offer) goes on the ladder as planned:
        pending until the job reports it works, then active (graduate). Creates the skill entry when missing."""
        with self.lock:
            state = self.load()
            s = state.get(skill) or {"tier": 4, "runs": 0, "ok": 0, "fails_in_row": 0, "success_rate": 0.0,
                                     "last_fail": None, "routes": {}, "pending": [], "asked": [], "log": [],
                                     "app": app_name or skill.split(".", 1)[0]}
            s.setdefault("routes", {})
            cand = {"tier": int(tier), "route": dict(route, tier=int(tier)), "why": why}
            if route.get("status") == "building":
                s.setdefault("pending", []).append(dict(cand, t=self.now()))
                s.setdefault("asked", []).append(int(tier))
                self._log(s, f"building a Tier {tier} route: {why}")
            else:
                self._graduate(s, int(tier), cand)
            state[skill] = s
            self._save(state)

    def _graduate(self, s: dict, tier: int, cand: dict) -> None:
        old = int(s.get("tier", 4))
        s["routes"][str(tier)] = dict(cand["route"], since=self.now())
        s["tier"] = min(old, tier)
        s["fails_in_row"] = 0
        self._log(s, f"graduated Tier {old} -> {tier}: {cand['why']}")

    def _demote(self, s: dict, top: int, why: str) -> dict:
        new = top + 1
        s["routes"].setdefault(str(new), {"kind": _kind(new)})
        r = s["routes"].get(str(top)) or {}
        r["demoted"] = {"t": self.now(), "why": why}
        s["routes"][str(top)] = r
        s["tier"] = new
        s["fails_in_row"] = 0
        self._log(s, f"demoted Tier {top} -> {new}: {why}")
        print(f"[ladder] demoted Tier {top} -> {new}: {why}", flush=True)
        return {"event": "demoted", "tier": new, "from": top, "why": why}

    def _log(self, s: dict, line: str) -> None:
        s["log"] = ((s.get("log") or []) + [{"t": self.now(), "line": line}])[-LOG_KEEP:]

    # ---- for Settings and the prompt -----------------------------------------------------------------------------
    def summary(self) -> list[dict]:
        """One row per skill for Settings: name, tier and its plain name, runs, success, pending, last change."""
        rows = []
        for name, s in sorted(self.load().items(), key=lambda kv: -float((kv[1].get("log") or [{}])[-1].get("t", 0)
                                                                          if kv[1].get("log") else 0)):
            t = int(s.get("tier", 4))
            rows.append({"skill": name, "tier": t, "tier_name": TIER_NAMES[t], "runs": int(s.get("runs", 0)),
                         "success_rate": float(s.get("success_rate", 0.0)), "fails_in_row": int(s.get("fails_in_row", 0)),
                         "pending": [{"tier": int(p["tier"]), "why": p.get("why", "")} for p in s.get("pending") or []],
                         "last": ((s.get("log") or [{}])[-1]).get("line", "")})
        return rows

    def route_for(self, skill: str) -> dict | None:
        s = self.get(skill)
        if not s:
            return None
        return (s.get("routes") or {}).get(str(int(s.get("tier", 4))))

    def prompt_line(self) -> str:
        """Graduated skills the model should run the faster way (empty when there are none)."""
        bits = []
        for name, s in self.load().items():
            t = int(s.get("tier", 4))
            r = (s.get("routes") or {}).get(str(t)) or {}
            if t == 1 and r.get("kind") == "url_scheme":
                bits.append(f"{name}: open {r.get('url')}")
            elif t == 1 and r.get("kind") == "cli":
                bits.append(f"{name}: run {' '.join(map(str, r.get('argv') or []))}")
            elif t == 2 and r.get("server"):
                bits.append(f"{name}: use the {r['server']} tools")
            elif t == 3 and r.get("kind") == "ax" and r.get("elements"):
                bits.append(f"{name}: click_element on " + ", ".join(f'"{e}"' for e in r["elements"][:6]))
        if not bits:
            return ""
        return "Learned faster ways (the user approved them; use them first): " + "; ".join(bits[:8])


def ax_api(platform: str | None = None) -> str:
    """The accessibility API an element-name route replays through: UI Automation on Windows, AX on the Mac."""
    import sys
    p = platform or sys.platform
    return "uia" if p == "win32" else "ax" if p == "darwin" else "atspi"


def _kind(tier: int) -> str:
    return {1: "api", 2: "mcp", 3: "ax", 4: "vision"}[int(tier)]


_LADDER: Ladder | None = None


def get(app=None) -> Ladder:
    """The app's ladder (data/skill_tiers.json)."""
    global _LADDER
    if app is not None and getattr(app, "ladder", None) is not None:
        return app.ladder
    if _LADDER is None:
        _LADDER = Ladder(app=app)
    elif app is not None and _LADDER.app is None:
        _LADDER.app = app
    if app is not None:
        try:
            app.ladder = _LADDER
        except Exception:  # noqa: BLE001
            pass
    return _LADDER


def note_task(app, skill: str, tier: int, ok: bool, ending: str = "", trace: dict | None = None, *,
              app_name: str = "", cancelled=None, user_text: str = "") -> dict | None:
    """Called from do_app (Tier 3) and drive (Tier 4) when a run ends: counts it on the ladder, tells
    merope/progress.py the task's end state (and whether the task was new), and feeds merope/knowhow.py. Never
    raises."""
    out = None
    lad = None
    try:
        lad = get(app)
        new = lad.get(skill) is None
        out = lad.note_run(skill, tier, ok, trace, app_name=app_name, cancelled=cancelled)
        out["new"] = new
    except Exception as e:  # noqa: BLE001
        print(f"[ladder] {type(e).__name__}: {e}", flush=True)
    try:
        prog = getattr(app, "progress", None)
        if prog is not None:
            prog.task_ended(skill, ok, ending, tier=tier, new=bool(out and out.get("new")), app_name=app_name,
                            text=user_text)
    except Exception as e:  # noqa: BLE001
        print(f"[progress] {type(e).__name__}: {e}", flush=True)
    try:
        kh = getattr(app, "knowhow", None)
        if kh is not None:
            kh.learn_async(kind="do_app" if tier == 3 else "drive", task=user_text or skill, ok=ok, ending=ending,
                           trace=trace or {}, app_name=app_name)
    except Exception as e:  # noqa: BLE001
        print(f"[knowhow] {type(e).__name__}: {e}", flush=True)
    return out
