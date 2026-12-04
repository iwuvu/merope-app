"""Zero-token replay of learned skills (CLAUDE.md §0.7, §2 O-H-V-A-C, §6 "keep compiled skills zero-token at
runtime"; OpenAdapt's compiled replays with a check before every click).

compile_plan(demo, draft) -> plan | None
    The demo's pruned actions (rea.prune) go through rea.abstract, the REA compiler the Tauri path already uses:
    a click on a named control becomes ax.invoke on a semantic query (role + name + automation id, never pixels),
    typing into a named field becomes ax.set_value with a {{blank}}, hotkeys stay keys. The blanks are renamed to
    the skill's own {placeholders}. Every step gets a Confirm: a fill reads its text back, a press or key needs a
    visible change. Steps with no semantic anchor (bare coordinate clicks, drags, scrolls) stay in the plan as
    "model" steps. A plan is kept only when its first step and most steps (MIN_CONCRETE) are concrete.
    Stored as data/skills/<name>/replay.json; the one it replaces goes to versions/<ts>-replay.json.

replay(plan, params, motor, ...) -> Outcome
    Each step runs through tiers.gate.Gate (the O-H-V-A-C gate) over a MotorPort. PlatMotor is that port on
    merope.plat (UI Automation on Windows, AX on macOS; the same lines on both). Observe = find the control;
    Hypothesize = the step's intent from its label; Verify = it exists, is enabled, is what the step names and not
    a conflicting control (a mic for Send); Act; Confirm = read-back or an ROI diff 150-400 ms later. Before the
    first commit step (send / submit / delete) the user approves once (a question card; a one-use permit,
    merope/permits.py, is spent right before the act). The never-list is checked before every step. The first
    step that fails stops the replay; nothing is retried blindly.

run_op(name, params) is the skill tool's op "run": replay when the skill has a plan for this computer and every
blank is filled, else teach.run_text as before. When a step fails, the model gets the skill from that step on
("steps 1..k-1 are done; continue from step k") — the model is used only from the first failing step.
Tokens saved per run (STEP_TOKENS per replayed step, plus the skill text the model no longer reads) and the run
itself go to merope/skill_hygiene.py.
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
import traceback
from dataclasses import dataclass, field
from pathlib import Path

PLAN = "replay.json"
MIN_CONCRETE = 0.6            # share of concrete steps a plan needs
STEP_TOKENS = 1800            # one model-driven screen step: a screenshot (~1.1k) + reasoning and a tool call (~0.7k)
CONCRETE = ("ax.invoke", "ax.set_value", "motor.key", "motor.type")
COMMIT_KEYS = ("enter", "return", "ctrl+enter", "cmd+enter", "meta+enter")
COMMIT_WORDS = re.compile(r"(?i)\b(send|post|reply|submit|publish|delete|remove|pay|buy|order|book)\b")
PERMIT_TOOL = "skill_replay"
_YES = ("yes", "yeah", "yep", "sure", "ok", "okay", "go", "go ahead", "send", "do it", "نعم", "ايوه")


# ================================================================================================ compile
def _platform_name(p: str | None = None) -> str:
    p = p or sys.platform
    return "macos" if p == "darwin" else ("windows" if p.startswith("win") else "linux")


def _actions(demo: dict):
    from .rea.prune import Action, PruneStats, prune
    from .rea.trace import Event, normalise
    from .teach import own_ui
    evs = demo.get("events") or []
    if evs:
        acts, stats = prune(normalise([Event.from_dict(e) for e in evs]))
    else:
        names = set(Action.__dataclass_fields__)
        acts = [Action(**{k: v for k, v in a.items() if k in names}) for a in demo.get("actions") or []
                if isinstance(a, dict) and a.get("kind")]
        stats = PruneStats(raw_events=len(acts), actions=len(acts))
    return [a for a in acts if not own_ui(a.element)], stats


def blank_names(demo: dict, params) -> dict:
    """{typed value: skill placeholder}: a value the model kept as one of teach's names keeps it; the others take
    the skill's remaining placeholders in order of first use."""
    from .teach import steps_of
    _, values = steps_of(demo)
    want = [str(p) for p in params or []]
    named = {v["name"] for v in values}
    free = [p for p in want if p not in named]
    out = {}
    for v in values:
        if v["value"] in out:
            continue
        if v["name"] in want:
            out[v["value"]] = v["name"]
        elif free:
            out[v["value"]] = free.pop(0)
        else:
            out[v["value"]] = v["name"]
    return out


def _say_step(st: dict) -> str:
    do = st.get("do") or {}
    if not do:
        return "wait for the window"
    m, p = next(iter(do.items()))
    p = p if isinstance(p, dict) else {}
    name = _blank_text(str((p.get("query") or {}).get("name") or "").strip())
    if m == "ax.invoke":
        return f"press '{name}'"
    if m == "ax.set_value":
        return f"fill '{name}' with {_blank_text(p.get('value'))}"
    if m == "motor.key":
        return f"press {p.get('combo')}"
    if m == "motor.type":
        return f"type {_blank_text(p.get('text'))}"
    if m == "motor.click":
        return "click a spot with no named control (" + str(st.get("label") or "click") + ")"
    if m == "motor.scroll":
        return "scroll"
    if m == "motor.drag":
        return "drag"
    return str(st.get("label") or m)


def _blank_text(v) -> str:
    s = str(v or "")
    return re.sub(r"\{\{\s*([A-Za-z_][A-Za-z0-9_]*)\s*\}\}", r"{\1}", s) or "the text"


def compile_plan(demo: dict, draft: dict, now: float | None = None) -> dict | None:
    """A demo + the skill draft (teach.parse_skill) -> a replay plan, or None when the steps aren't concrete."""
    from .rea.abstract import abstract
    from .tiers import skill as sk
    name = str(draft.get("name") or "")
    if not name:
        return None
    try:
        acts, stats = _actions(demo)
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        return None
    if not acts:
        return None
    names = blank_names(demo, draft.get("params") or [])
    hints = {pname: value for value, pname in names.items()}
    plat_name = _platform_name(demo.get("platform"))
    try:
        data = abstract(acts, stats, skill_id=f"learned.{re.sub(r'[^a-z0-9_-]+', '-', name.lower()) or 'skill'}",
                        name=draft.get("title") or name, platform=plat_name, param_hints=hints,
                        goal=demo.get("goal") or name)
    except (sk.SkillError, Exception):  # noqa: BLE001 - REA refused it: no plan, the model path stays
        traceback.print_exc()
        return None
    route = next((r for r in data.get("routes") or [] if r.get("kind") == "ax"), None)
    if not route or not route.get("steps"):
        return None
    secret = sorted(k for k, v in (data.get("params") or {}).items() if v.get("secret"))
    skill_words = f"{name} {draft.get('title', '')} {draft.get('description', '')}"
    raw = list(route["steps"])
    raw = [st for i, st in enumerate(raw)           # REA: a click into a field right before filling it is redundant
           if not (i + 1 < len(raw) and "ax.invoke" in (st.get("do") or {})
                   and "ax.set_value" in (raw[i + 1].get("do") or {})
                   and st["do"]["ax.invoke"].get("query") == raw[i + 1]["do"]["ax.set_value"].get("query"))]
    steps = []
    for st in raw:
        st = json.loads(json.dumps(st))
        do = st.get("do") or {}
        m = next(iter(do), "")
        p = do.get(m) if isinstance(do.get(m), dict) else {}
        q = p.get("query") if isinstance(p.get("query"), dict) else None
        if m == "ax.invoke" and q and q.get("name") in names:   # a click on what was typed (the contact found)
            pname = names[q["name"]]
            q["name"] = "{{" + pname + "}}"
            q.pop("automation_id", None)
            st["label"] = "Press {{" + pname + "}}"
        st["concrete"] = (not do and "wait_ms" in st) or m in CONCRETE
        if m == "ax.set_value" and not st.get("confirm"):
            q = p.get("query") or {}
            expect = "non_empty" if p.get("secret") else {"contains": str(p.get("value") or "")}
            st["confirm"] = {"ax": {"ax.read": {"query": q}, "expect": expect}}
        elif m in ("motor.key", "motor.type") and not st.get("confirm"):
            st["confirm"] = {"roi_diff": {"roi": "active_window", "min_ratio": 0.001, "after_ms": 300}}
        commit = bool(st.get("gate"))
        if m == "motor.key" and str(p.get("combo") or "").lower() in COMMIT_KEYS and COMMIT_WORDS.search(skill_words):
            commit = True
        if m == "ax.invoke" and COMMIT_WORDS.search(str((p.get("query") or {}).get("name") or "")):
            commit = True
        st["commit"] = commit
        st["say"] = _say_step(st)
        steps.append(st)
    concrete = sum(1 for s in steps if s["concrete"])
    if not steps[0]["concrete"] or concrete / len(steps) < MIN_CONCRETE:
        return None
    blanks = sorted(set(re.findall(r"\{\{\s*([A-Za-z_][A-Za-z0-9_]*)\s*\}\}", json.dumps(steps))))
    safety = data.get("safety") or {}
    from . import skill_checks
    return {"version": 1, "skill": name, "platform": plat_name, "blanks": blanks, "secret": secret,
            "steps": steps, "check": skill_checks.parse(draft.get("body") or ""),
            "demo": str(demo.get("_file") or ""), "demo_steps": len(steps),
            "concrete": concrete, "external": bool(safety.get("external")),
            "destructive": bool(safety.get("destructive")), "created": now if now is not None else time.time()}


# ================================================================================================ store
def _dir(name, base=None) -> Path:
    from . import skills
    return skills._base(base) / skills.slug(name)


def load_plan(name, base=None) -> dict | None:
    try:
        d = json.loads((_dir(name, base) / PLAN).read_text(encoding="utf-8"))
        return d if isinstance(d, dict) and d.get("steps") else None
    except (OSError, ValueError):
        return None


def save_plan(name, plan: dict, base=None) -> Path:
    from . import skills
    d = _dir(name, base)
    d.mkdir(parents=True, exist_ok=True)
    f = d / PLAN
    if f.is_file():
        vd = d / skills.VERSIONS
        vd.mkdir(exist_ok=True)
        v = vd / f"{time.strftime('%Y%m%d-%H%M%S')}-replay.json"
        k = 1
        while v.exists():
            k += 1
            v = vd / f"{time.strftime('%Y%m%d-%H%M%S')}-{k}-replay.json"
        v.write_text(f.read_text(encoding="utf-8"), encoding="utf-8", newline="\n")
    tmp = f.with_suffix(".tmp")
    tmp.write_text(json.dumps(plan, ensure_ascii=False, indent=1), encoding="utf-8", newline="\n")
    os.replace(tmp, f)
    return f


def compile_for(name, demo_path, draft: dict, base=None) -> dict | None:
    """After a learned skill is saved (teach.offer): compile its demo and keep the plan. Never raises."""
    try:
        demo = json.loads(Path(str(demo_path)).read_text(encoding="utf-8"))
        demo["_file"] = Path(str(demo_path)).name
        plan = compile_plan(demo, {**draft, "name": name})
        if plan is None:
            print(f"[replay] {name}: steps not concrete enough; the model runs it", flush=True)
            return None
        save_plan(name, plan, base)
        try:
            from . import skill_hygiene
            skill_hygiene.get(base).note_learned(name, len(plan["steps"]))
        except Exception:  # noqa: BLE001
            traceback.print_exc()
        print(f"[replay] {name}: {plan['concrete']}/{len(plan['steps'])} steps replay without the model", flush=True)
        return plan
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        return None


def splice(plan: dict, step: int, new_steps: list[dict]) -> dict:
    """Step `step` (1-based) replaced by new_steps (a repair from a demo of just that step)."""
    out = dict(plan)
    steps = list(plan.get("steps") or [])
    i = max(1, min(int(step), len(steps))) - 1
    out["steps"] = steps[:i] + list(new_steps) + steps[i + 1:]
    out["concrete"] = sum(1 for s in out["steps"] if s.get("concrete"))
    out["blanks"] = sorted(set(re.findall(r"\{\{\s*([A-Za-z_][A-Za-z0-9_]*)\s*\}\}", json.dumps(out["steps"]))))
    out["repaired"] = int(plan.get("repaired", 0)) + 1
    return out


def repair_with_demo(name, step: int, demo_path, base=None) -> str:
    """learn_demo on the failing step, zero tokens: the demo of that one step (REA prune + abstract) replaces it."""
    plan = load_plan(name, base)
    if plan is None:
        return f"error: '{name}' has no replay plan to repair"
    try:
        demo = json.loads(Path(str(demo_path)).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return "error: the recording of that step is gone"
    part = compile_plan(demo, {"name": name, "params": plan.get("blanks") or []})
    if part is None or not part.get("steps"):
        return "error: that recording had no step I can replay by myself"
    save_plan(name, splice(plan, step, part["steps"]), base)
    return f"ok: step {step} of '{name}' now does what you showed ({len(part['steps'])} step(s))"


# ================================================================================================ replay
@dataclass
class Outcome:
    ok: bool
    done: int = 0                 # steps finished and confirmed
    total: int = 0
    failed_at: int | None = None  # 1-based step that failed
    phase: str = ""               # before (nothing done) | act | after (done, unconfirmed) | model | declined |
    why: str = ""                 # cancelled | user | blanks | blocked
    tokens_saved: int = 0
    labels: list = field(default_factory=list)
    check: str = ""               # the skill's "check after" (merope/skill_checks.py): passed | failed | "" (none)


def missing_blanks(plan: dict, params: dict | None) -> list[str]:
    have = {k for k, v in (params or {}).items() if str(v).strip()}
    return [b for b in plan.get("blanks") or [] if b not in have]


def _yes(ans) -> bool:
    a = " ".join(str(ans or "").lower().split())
    return any(a == y or a.startswith(y + " ") or a.startswith(y + ",") for y in _YES)


def _core(st: dict) -> dict:
    return {k: v for k, v in st.items() if k in ("do", "label", "gate", "confirm", "wait_ms", "id")}


def replay(plan: dict, params: dict | None, motor, *, ask=None, cancelled=None, user_leads=None, never=None,
           on_step=None, permit_dir=None, sleep=time.sleep, check=None) -> Outcome:
    """Run the plan step by step through the O-H-V-A-C gate; stop at the first step that fails. Then the skill's
    "check after" (check, else plan["check"]; merope/skill_checks.py): every step ran but the check failed = a
    failed run (phase "check")."""
    from . import permits
    from .rpc.protocol import DiffUnconfirmed, GateMismatch, RpcError
    from .tiers import skill as sk
    from .tiers.gate import Gate
    cancelled = cancelled or (lambda: False)
    steps = list(plan.get("steps") or [])
    vals = {str(k): str(v) for k, v in (params or {}).items() if str(v).strip()}
    secret = {k: vals[k] for k in plan.get("secret") or [] if k in vals}
    out = Outcome(ok=False, total=len(steps))
    miss = missing_blanks(plan, vals)
    if miss:
        out.failed_at, out.phase, out.why = 1, "blanks", "missing " + ", ".join("{" + m + "}" for m in miss)
        return out
    gate = Gate(motor)
    approved = False
    permit_args = {"skill": plan.get("skill"), "params": {k: v for k, v in sorted(vals.items()) if k not in secret}}

    def fail(i, phase, why):
        out.failed_at, out.phase, out.why = i, phase, str(why)[:240]
        return out

    for i, st in enumerate(steps, 1):
        label = str(sk.mask(st.get("say") or st.get("label") or "", secret))
        if cancelled():
            return fail(i, "cancelled", "stopped")
        if user_leads is not None and user_leads():
            return fail(i, "user", "you took over")
        if not st.get("concrete"):
            return fail(i, "model", f"step {i} has no named control to check ({label})")
        if never is not None:
            why = never()
            if why:
                return fail(i, "blocked", why)
        if st.get("commit") and not approved:
            q = f"Go ahead and {label}?"
            ans = ask(q, ["Yes", "No"]) if ask is not None else None
            if not _yes(ans):
                return fail(i, "declined", "you said no" if ans is not None else "no one approved it")
            approved = True
            permits.issue(PERMIT_TOOL, permit_args, permit_dir)
        if st.get("commit") and not permits.consume(PERMIT_TOOL, permit_args, permit_dir):
            return fail(i, "declined", "the approval was already used")
        if on_step is not None:
            try:
                on_step(i, len(steps), label)
            except Exception:  # noqa: BLE001
                pass
        try:
            step = sk.render(_core(st), vals)
            if "wait_ms" in step and not step.get("do"):
                sleep(min(5.0, int(step["wait_ms"]) / 1000))
            else:
                gate.run(step, step_id=f"s{i}")
        except DiffUnconfirmed as e:
            return fail(i, "after", f"I did '{label}' but couldn't see it change anything ({e})")
        except GateMismatch as e:
            return fail(i, "before", f"'{label}': {e}")
        except RpcError as e:
            return fail(i, "act", f"'{label}' didn't work ({e})")
        except Exception as e:  # noqa: BLE001 - a broken step hands over, it never crashes the turn
            return fail(i, "act", f"'{label}' broke: {type(e).__name__}: {e}")
        out.done = i
        out.labels.append(label)
        out.tokens_saved += STEP_TOKENS
    from . import skill_checks
    passed, why = skill_checks.run(check if check is not None else plan.get("check"), vals, motor)
    if passed is False:
        out.check = "failed"
        out.failed_at, out.phase, out.why = len(steps), "check", f"the check after failed: {why}"[:240]
        return out
    out.check = "passed" if passed else ""
    out.ok = True
    return out


# ================================================================================================ the plat motor
def _key(el) -> str:
    return "|".join(str(x) for x in (el.role, el.name, getattr(el, "rect", "")))


class PlatMotor:
    """tiers.gate's MotorPort on merope.plat: Windows UI Automation and macOS AX through one interface."""

    def __init__(self, p, grab=None, sleep=time.sleep):
        self.p = p
        self.grab = grab or self._grab
        self.sleep = sleep
        self._live: dict = {}
        self._shots: dict = {}
        self._n = 0

    # -- helpers
    def _el(self, el) -> dict:
        k = _key(el)
        self._live[k] = el
        x, y, w, h = (list(el.rect) + [0, 0, 0, 0])[:4]
        return {"ref": k, "name": el.name, "role": el.role, "enabled": bool(el.enabled), "value": el.value or "",
                "rect": {"x": x, "y": y, "w": w, "h": h}}

    def _find(self, q: dict):
        q = q or {}
        if q.get("contains"):         # a "check after" text: part of a control's name is enough
            try:
                found = list(self.p.ax_find(name=q.get("name") or None, role=q.get("role") or None,
                                            contains=True) or [])
            except TypeError:
                found = list(self.p.ax_find(name=q.get("name") or None, role=q.get("role") or None) or [])
        else:
            found = list(self.p.ax_find(name=q.get("name") or None, role=q.get("role") or None) or [])
        aid = q.get("automation_id")
        if aid:
            same = [e for e in found if str(getattr(e, "automation_id", "") or "") == aid]
            found = same or found
        found = [e for e in found if tuple(getattr(e, "rect", (0, 0, 0, 0)))[2:] != (0, 0)] or found
        found.sort(key=lambda e: not getattr(e, "enabled", True))
        return found[0] if found else None

    def _ref(self, params: dict):
        if params.get("ref") in self._live:
            return self._live[params["ref"]]
        if params.get("query"):
            return self._find(params["query"])
        return None

    def _grab(self, roi: dict):  # pragma: no cover - needs a screen
        import mss
        import numpy as np
        x, y, w, h = (int(roi[k]) for k in ("x", "y", "w", "h"))
        if sys.platform == "darwin" and hasattr(self.p, "to_points"):
            (x, y), (x2, y2) = self.p.to_points(x, y), self.p.to_points(x + w, y + h)
            x, y, w, h = int(x), int(y), max(1, int(x2 - x)), max(1, int(y2 - y))
        with mss.mss() as s:
            img = np.asarray(s.grab({"left": x, "top": y, "width": max(1, w), "height": max(1, h)}))
        g = img[..., :3].mean(axis=2)
        step = max(1, int(max(g.shape) / 256))
        return g[::step, ::step]

    @staticmethod
    def ratio(a, b) -> float:
        try:
            import numpy as np
            a, b = np.asarray(a, dtype=float), np.asarray(b, dtype=float)
            if a.shape != b.shape:
                return 1.0
            return float((np.abs(a - b) > 16).mean())
        except Exception:  # noqa: BLE001
            return 0.0 if a == b else 1.0

    def _combo(self, combo: str) -> str:
        c = str(combo or "").lower()
        if sys.platform == "darwin":
            return c.replace("meta", "cmd")
        return c.replace("meta", "ctrl")

    # -- the protocol
    def call(self, method: str, params: dict | None = None, **meta):
        from .rpc.protocol import RpcError
        params = dict(params or {})
        if method == "ax.find":
            el = self._find(params.get("query") or {})
            return self._el(el) if el is not None else {"found": False}
        if method == "ax.read":
            el = self._ref(params)
            if el is None:
                return {"found": False}
            d = self._el(el)
            try:
                d["value"] = self.p.ax_text(el) or d["value"]
            except Exception:  # noqa: BLE001
                pass
            return d
        if method == "ax.snapshot":
            fg = self.p.foreground()
            return {"rect": list(getattr(fg, "rect", (0, 0, 0, 0)))} if fg else {}
        if method == "screen.capture":
            self._n += 1
            sid = f"b{self._n}"
            self._shots[sid] = self.grab(params["roi"])
            return {"baseline_id": sid}
        if method == "screen.roi_diff":
            self.sleep(max(150, min(400, int(params.get("after_ms", 250)))) / 1000)
            before = self._shots.get(params.get("baseline_id"))
            if before is None:
                return {"changed": False, "ratio": 0.0}
            r = self.ratio(before, self.grab(params["roi"]))
            return {"changed": r >= float(params.get("min_ratio", 0.005)), "ratio": round(r, 4)}
        if method == "ax.invoke":
            el = self._ref(params)
            how = self.p.ax_invoke(el) if el is not None else ""
            if not how:
                raise RpcError("the control didn't respond")
            return {"method": how}
        if method == "ax.set_value":
            el = self._ref(params)
            if el is None or not self.p.ax_set_value(el, str(params.get("value") or "")):
                raise RpcError("the field didn't take the text")
            return {"ok": True}
        if method == "motor.key":
            if not self.p.press_combo(self._combo(params.get("combo"))):
                raise RpcError(f"couldn't press {params.get('combo')}")
            return {"ok": True}
        if method == "motor.type":
            text = str(params.get("text") or "")
            if text and not self.p.type_text(text):
                raise RpcError("couldn't type the text")
            return {"ok": True}
        raise RpcError(f"{method} isn't replayed without the model")


# ================================================================================================ skill op run
_APP = None


def _plat():
    from . import plat
    return plat.get()


def handoff_text(name, plan, out: Outcome, params, base=None) -> str:
    from . import teach
    rest = [f"{i}. {s.get('say')}" for i, s in enumerate(plan.get("steps") or [], 1) if i >= (out.failed_at or 1)]
    k = out.failed_at or 1
    head = (f"I replayed steps 1-{k - 1} of '{name}' by myself, each checked on screen; don't redo them. "
            if k > 1 else "")
    if out.phase == "check":
        return (f"I replayed all {out.total} steps of '{name}' by myself, but {out.why}. Look at the screen first: "
                "if it did work, tell the user; if not, say what you see. Don't redo a send or a payment without "
                "asking.\n\n" + teach.run_text(name, params, base))
    if out.phase == "after":
        head += f"Step {k}: {out.why}. Look at the screen first; if it did work, go on with the step after it. "
    else:
        head += f"Step {k} needs you: {out.why}. "
    head += "Continue from there, using the skill below. Recorded steps left:\n" + "\n".join(rest)
    return head + "\n\n" + teach.run_text(name, params, base)


def run_op(name, params=None, base=None, *, app=None, motor=None, ask=None, cancelled=None, user_leads=None,
           never=None, permit_dir=None, hygiene=None) -> str:
    """The skill tool's op run: zero-token replay first, the model from the first failing step."""
    from . import skills, teach
    n = skills.slug(name)
    params = {str(k): v for k, v in (params or {}).items()}
    plan = load_plan(n, base)
    app = app if app is not None else _APP
    cfg = (getattr(app, "cfg", None) or {}).get("skills", {}) if app is not None else {}
    from . import skill_checks, skill_hygiene
    hy = hygiene or skill_hygiene.get(base)
    if hy.benched(n):                    # its check failed twice in a row: never replayed on its own
        return (f"The skill '{n}' is benched: its check after failed {skill_checks.CHECK_FAILS_TO_BENCH} times in a "
                "row, so I don't run it by myself until it is repaired (skill_review). Follow it carefully and "
                "check the result on screen.\n\n" + teach.run_text(n, params, base))
    if plan is None or cfg.get("replay", True) is False or plan.get("platform") != _platform_name() \
            or missing_blanks(plan, params):
        return teach.run_text(n, params, base)
    md = skills.view(n, base)            # counts the use (last used) like any run
    checks = skill_checks.parse(skills._parse(md)["body"]) if md else []
    checks = checks or plan.get("check") or []
    if motor is None:
        try:
            p = _plat()
            motor = PlatMotor(p)
            if never is None:
                never = _never_check(p)
        except Exception:  # noqa: BLE001 - no accessibility here: the model path
            traceback.print_exc()
            return teach.run_text(n, params, base)
    if ask is None and app is not None:
        def ask(q, o):
            from . import askuser
            return askuser.ask(app, q, o, cancelled)
    lead, fx = None, getattr(app, "fx", None)
    if user_leads is None and app is not None and fx is not None:
        lead = _watch(n)
        user_leads = (lambda: lead.leading) if lead is not None else None
    talk = None
    if fx is not None:
        from . import takeover as T
        talk = T.CursorTalk(fx)

    def on_step(i, of, label):
        if fx is not None:
            from . import takeover as T
            T.halo(fx, True, None, f"Replaying: {label}"[:80], i)
            talk.say(label)
    try:
        out = replay(plan, params, motor, ask=ask, cancelled=cancelled, user_leads=user_leads, never=never,
                     on_step=on_step, permit_dir=permit_dir, check=checks)
    finally:
        if fx is not None:
            from . import takeover as T
            T.halo(fx, False)
        demo = None
        if lead is not None:
            try:
                if lead.leading or (lead.watch is not None and lead.watch.events):
                    lead.finish()
                demo = lead.demos[-1] if lead.demos else None
                lead.close()
            except Exception:  # noqa: BLE001
                traceback.print_exc()
    if out.ok:
        out.tokens_saved += len(md or "") // 4
    try:
        hy.record_run(n, out.ok, via="replay", steps=out.total if out.ok else out.done,
                      failed_step=out.failed_at if not out.ok else None, why=out.why,
                      tokens_saved=out.tokens_saved, demo=str(demo) if demo else None,
                      counted=out.phase not in ("declined", "cancelled", "user"))
        if out.check:
            hy.record_check(n, out.check == "passed", why=out.why, step=out.total)
    except Exception:  # noqa: BLE001
        traceback.print_exc()
    if out.ok:
        return (f"Done: '{n}' ran by itself, {out.total} steps, each checked on screen; no model needed "
                f"(about {out.tokens_saved} tokens saved). Tell the user in a few words.")
    if out.phase == "declined":
        return f"Stopped before '{out.labels[-1] if out.labels else n}': {out.why}. Nothing was sent. Tell the user."
    if out.phase == "cancelled":
        return f"Stopped at step {out.failed_at} of '{n}' (the user stopped it)."
    if out.phase == "user":
        return (f"The user took over at step {out.failed_at} of '{n}'. Ask whether they finished it; don't redo "
                "what they did.")
    return handoff_text(n, plan, out, params, base)


def _never_check(p):
    from . import never_list as NL

    def check():
        try:
            blk = NL.check(NL.identity(p.foreground(), p))
        except Exception:  # noqa: BLE001
            return None
        return f"{blk.app} is on the never-list ({blk.why})" if blk else None
    return check


def _watch(goal):
    try:
        from . import takeover as T
        return T.Lead.watching(_plat(), goal)
    except Exception as e:  # noqa: BLE001 - no hook: the replay still runs, Esc / cancel still stop it
        print(f"[replay] can't watch for take-over: {e}", flush=True)
        return None


def setup(app):
    global _APP
    _APP = app
