"""O-H-V-A-C optical-logical truth gate (CLAUDE.md §0.5, §2).

Every GUI step runs   Observe -> Hypothesize -> Verify state -> Act -> Confirm.

- Observe:     resolve the target element and keep a baseline crop of the region of interest (ROI).
- Hypothesize: derive the step's intent ("send", "save", "delete", ...) from its label and target.
- Verify:      the LOGICAL state (e.g. message buffer non-empty) AND the OPTICAL/semantic identity of the target
               (e.g. it really is "Send", not "Voice message") must both hold. Any contradiction halts with
               GateMismatch before anything is clicked.
- Act:         one protocol call (motor.* / ax.*), honouring dry_run (bounding-box preview, no input).
- Confirm:     ROI diff 150-400 ms after the action; no visible change -> DiffUnconfirmed.

The gate only talks to a MotorPort (anything with call(method, params)), so tests use a fake and production
uses rpc.MotorClient.
"""
from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Protocol

from ..rpc.protocol import DiffUnconfirmed, GateMismatch

MUTATING = {"motor.click", "motor.drag", "motor.type", "motor.key", "motor.paste", "ax.invoke", "ax.set_value"}
TARGETED = {"ax.invoke", "ax.set_value", "ax.read"}

# Intent -> element names that must NOT be the target (the "microphone instead of Send" class of mistakes).
INTENT_CONFLICTS: dict[str, str] = {
    "send": r"voice|micro|\bmic\b|record|dictat|attach|emoji|sticker|camera|gif",
    "save": r"don'?t\s*save|discard|cancel|close without",
    "delete": r"\bcancel\b|\bkeep\b|undo",
    "confirm": r"\bcancel\b|\bno\b|dismiss",
    "close": r"\bsave\b(?!.*close)",
    "submit": r"\bcancel\b|\breset\b|\bclear\b",
}
INTENT_WORDS: dict[str, str] = {
    "send": r"\bsend\b|\bpost\b|\breply\b",
    "save": r"\bsave\b",
    "delete": r"\bdelete\b|\bremove\b|\btrash\b",
    "confirm": r"\bconfirm\b|\bok\b|\byes\b|\bapprove\b",
    "close": r"\bclose\b|\bquit\b|\bexit\b",
    "submit": r"\bsubmit\b|\bsign in\b|\blog in\b|\bcontinue\b",
}
DEFAULT_ROI_MARGIN = 2.5          # element rect scaled by this around its centre when no ROI is given


class MotorPort(Protocol):
    def call(self, method: str, params: dict | None = None, **meta: Any) -> Any: ...


@dataclass
class StepResult:
    ok: bool
    step_id: str
    label: str
    method: str | None = None
    verified: bool = False
    diff: dict | None = None
    preview: dict | None = None
    checks: list[dict] = field(default_factory=list)
    error: str | None = None


def _one_call(spec: dict) -> tuple[str, dict]:
    """{'ax.read': {...}, 'expect': ...} -> ('ax.read', {...}). Exactly one dotted key is the call."""
    calls = [(k, v) for k, v in spec.items() if "." in k]
    if len(calls) != 1:
        raise GateMismatch(f"gate spec needs exactly one protocol call, got {list(spec)}")
    method, params = calls[0]
    return method, dict(params or {})


def normalize_element(res: Any) -> dict | None:
    """Motor returns an element, {'element': el}, {'elements': [...]}, or nothing."""
    if not res:
        return None
    if isinstance(res, dict):
        if res.get("found") is False:
            return None
        if "element" in res:
            return normalize_element(res["element"])
        if "elements" in res:
            els = res["elements"] or []
            return dict(els[0]) if els else None
        if "ref" in res or "name" in res or "role" in res:
            return res
    if isinstance(res, list):
        return dict(res[0]) if res else None
    return None


def read_value(res: Any) -> str:
    if res is None:
        return ""
    if isinstance(res, str):
        return res
    if isinstance(res, dict):
        for k in ("value", "text", "name"):
            if res.get(k) not in (None, ""):
                return str(res[k])
        el = normalize_element(res)
        if el and el is not res:
            return read_value(el)
    return ""


def intent_of(step: dict) -> str | None:
    text = " ".join(str(x) for x in (step.get("label") or "", _target_name_hint(step.get("do") or {})))
    for intent, rx in INTENT_WORDS.items():
        if re.search(rx, text, re.I):
            return intent
    return None


def _target_name_hint(do: dict) -> str:
    for params in do.values():
        if isinstance(params, dict):
            q = params.get("query") or {}
            return str(q.get("name") or q.get("name_re") or "")
    return ""


def semantic_conflict(intent: str | None, element: dict | None, reject_re: str | None = None) -> str | None:
    """Return a reason if the element's optical/semantic identity contradicts the intent."""
    if not element:
        return None
    name = " ".join(str(element.get(k) or "") for k in ("name", "description", "help", "automation_id"))
    if reject_re and re.search(reject_re, name, re.I):
        return f"target '{element.get('name')}' matches rejected pattern /{reject_re}/"
    if (intent and intent in INTENT_CONFLICTS and re.search(INTENT_CONFLICTS[intent], name, re.I)
            and not re.search(INTENT_WORDS[intent], name, re.I)):
        return f"intent '{intent}' but target is '{element.get('name')}'"
    return None


def check_expect(value: str, expect: Any, element: dict | None = None) -> bool:
    if expect in (None, "exists"):
        return element is not None or bool(value)
    if expect == "non_empty":
        return bool(value.strip())
    if expect == "empty":
        return not value.strip()
    if expect == "enabled":
        return bool(element and element.get("enabled", True))
    if isinstance(expect, dict):
        if "equals" in expect:
            return value == str(expect["equals"])
        if "contains" in expect:
            return str(expect["contains"]) in value
        if "matches" in expect:
            return re.search(str(expect["matches"]), value) is not None
    return False


def _roi_around(rect: dict, margin: float = DEFAULT_ROI_MARGIN) -> dict:
    cx, cy = rect["x"] + rect["w"] / 2, rect["y"] + rect["h"] / 2
    w, h = max(rect["w"] * margin, 64), max(rect["h"] * margin, 64)
    return {"x": max(0, int(cx - w / 2)), "y": max(0, int(cy - h / 2)), "w": int(w), "h": int(h)}


def _rect(r: Any) -> dict | None:
    if isinstance(r, dict) and {"x", "y", "w", "h"} <= set(r):
        return {k: r[k] for k in ("x", "y", "w", "h")}
    if isinstance(r, (list, tuple)) and len(r) == 4:
        return {"x": r[0], "y": r[1], "w": r[2], "h": r[3]}
    return None


class Gate:
    def __init__(self, motor: MotorPort, *, dry_run: bool = False,
                 emit: Callable[[str, dict], None] | None = None,
                 roi_resolver: Callable[[str], dict | None] | None = None,
                 confirm_retries: int = 1):
        self.motor = motor
        self.dry_run = dry_run
        self.emit = emit if emit is not None else (lambda m, p: None)
        self.roi_resolver = roi_resolver
        self.confirm_retries = confirm_retries

    # -- Observe -------------------------------------------------------------------------------------------
    def _find(self, query: dict) -> dict | None:
        return normalize_element(self.motor.call("ax.find", {"query": query}))

    def _resolve_roi(self, roi: Any, element: dict | None) -> dict | None:
        r = _rect(roi)
        if r:
            return r
        if isinstance(roi, str) and self.roi_resolver:
            return self.roi_resolver(roi)
        if isinstance(roi, str) and roi in ("active_window", "window"):
            snap = self.motor.call("ax.snapshot", {"depth": 1})
            return _rect((snap or {}).get("rect")) if isinstance(snap, dict) else None
        if element and _rect(element.get("rect")):
            return _roi_around(_rect(element["rect"]) or {})
        return None

    # -- the whole loop ------------------------------------------------------------------------------------
    def run(self, step: dict, step_id: str = "") -> StepResult:
        label = str(step.get("label") or "")
        do = step.get("do") or {}
        res = StepResult(ok=False, step_id=step_id or str(step.get("id") or ""), label=label)
        if "wait_ms" in step and not do:
            res.ok = res.verified = True
            return res
        if len(do) != 1:
            res.error = "step.do must hold exactly one call"
            return res
        method, params = next(iter(do.items()))
        params = dict(params or {})
        res.method = method
        mutating = method in MUTATING

        # Observe
        element = None
        if method in TARGETED and "query" in params:
            element = self._find(params["query"])
            if element is None:
                raise GateMismatch(f"target not found: {params['query']}", {"step": res.step_id})
            if element.get("ref") and "ref" not in params:
                params = {**{k: v for k, v in params.items() if k != "query"}, "ref": element["ref"]}

        # Hypothesize
        intent = intent_of(step)

        # Verify (logical + optical must agree)
        gate = step.get("gate") or {}
        if gate.get("logical"):
            m, p = _one_call(gate["logical"])
            r = self.motor.call(m, p)
            val = read_value(r)
            ok = check_expect(val, gate["logical"].get("expect", "non_empty"), normalize_element(r))
            res.checks.append({"kind": "logical", "call": m, "ok": ok})
            if not ok:
                raise GateMismatch(f"logical state failed: {m} expected {gate['logical'].get('expect', 'non_empty')}",
                                   {"step": res.step_id})
        reject_re = None
        if gate.get("optical"):
            m, p = _one_call(gate["optical"])
            reject_re = gate["optical"].get("reject_name_re")
            el = normalize_element(self.motor.call(m, p))
            res.checks.append({"kind": "optical", "call": m, "ok": el is not None})
            if el is None:
                raise GateMismatch("optical check: target not visible", {"step": res.step_id})
            if element and el.get("ref") and element.get("ref") and el["ref"] != element["ref"]:
                raise GateMismatch(f"optical target '{el.get('name')}' is not the logical target "
                                   f"'{element.get('name')}'", {"step": res.step_id})
            element = element or el
        if mutating and element is not None:
            if not element.get("enabled", True):
                raise GateMismatch(f"target '{element.get('name')}' is disabled", {"step": res.step_id})
            why = semantic_conflict(intent, element, reject_re)
            if why:
                raise GateMismatch(why, {"step": res.step_id, "intent": intent})

        # Observe baseline for Confirm
        confirm = step.get("confirm") or {}
        roi_spec = (confirm.get("roi_diff") or {})
        want_diff = mutating and not self.dry_run and (bool(roi_spec) or element is not None)
        roi = self._resolve_roi(roi_spec.get("roi"), element) if want_diff else None
        baseline_id = None
        if roi:
            cap = self.motor.call("screen.capture", {"roi": roi, "baseline": True, "max_side": 512})
            baseline_id = (cap or {}).get("baseline_id") if isinstance(cap, dict) else None

        # Act
        if self.dry_run and method.split(".")[0] in ("motor", "ax") and method not in ("ax.read", "ax.find",
                                                                                        "ax.snapshot"):
            params = {**params, "dry_run": True}
        out = self.motor.call(method, params)
        if self.dry_run:
            res.preview = out if isinstance(out, dict) else {"result": out}
            res.ok = True
            return res

        # Confirm
        if baseline_id and roi:
            after = int(roi_spec.get("after_ms", 250))
            min_ratio = float(roi_spec.get("min_ratio", 0.005))
            diff: dict = {}
            for _ in range(self.confirm_retries + 1):
                diff = self.motor.call("screen.roi_diff", {"roi": roi, "baseline_id": baseline_id,
                                                           "after_ms": max(150, min(400, after)),
                                                           "min_ratio": min_ratio}) or {}
                if diff.get("changed") or float(diff.get("ratio", 0)) >= min_ratio:
                    break
            res.diff = diff
            if not (diff.get("changed") or float(diff.get("ratio", 0)) >= min_ratio):
                raise DiffUnconfirmed(f"no visible change after {method}", {"step": res.step_id, "diff": diff})
        if confirm.get("ax"):
            m, p = _one_call(confirm["ax"])
            r = self.motor.call(m, p)
            if not check_expect(read_value(r), confirm["ax"].get("expect", "exists"), normalize_element(r)):
                raise DiffUnconfirmed(f"post-condition failed: {m}", {"step": res.step_id})
        res.ok = res.verified = True
        return res
