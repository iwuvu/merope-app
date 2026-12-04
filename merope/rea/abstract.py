"""Abstraction: pruned actions -> a tiered, parameterised, gated *.skill.yaml.

- Anchor: clicks on elements with a role+name become ax.invoke on a semantic query (not coordinates); typing
  into a named field becomes ax.set_value. Without a semantic anchor, the step keeps coordinates and records
  the keyframe as a visual landmark.
- Shortcuts: menu paths whose item exposes an accelerator (or a well-known command) become one hotkey;
  discovery (MCP registry, unofficial-API catalog) adds Tier 1/2 candidates for promotion.
- Parameters: typed literals become {{params}} (named from the field; email/url/number typed).
- Safety: the final mutating step gets an O-H-V-A-C gate and ROI confirmation; external intents ask the Halo.
"""
from __future__ import annotations

import re
from collections.abc import Callable
from datetime import datetime, timezone
from typing import Any

from ..tiers import skill as sk
from ..tiers.gate import INTENT_WORDS
from .prune import Action, PruneStats, is_interactive

MOD_KEY = {"windows": "ctrl", "macos": "meta", "linux": "ctrl"}
KNOWN_COMMANDS = {"save": "s", "save as": "shift+s", "open": "o", "new": "n", "print": "p", "copy": "c",
                  "paste": "v", "cut": "x", "undo": "z", "redo": "y", "select all": "a", "find": "f",
                  "close": "w", "bold": "b", "italic": "i", "underline": "u"}
EXTERNAL_INTENTS = {"send", "submit"}
DESTRUCTIVE_WORDS = r"\bdelete\b|\bremove\b|\btrash\b|\berase\b|\bformat\b"


def _slug(s: str) -> str:
    s = re.sub(r"^(type|enter|search|write)\s+(a|an|the)?\s*", "", s.strip().lower())
    s = re.sub(r"[^a-z0-9]+", "_", s).strip("_")
    return (s or "value")[:24]


def _ptype(v: str) -> str:
    if re.fullmatch(r"[^@\s]+@[^@\s]+\.[a-z]{2,}", v, re.I):
        return "string"
    if re.fullmatch(r"https?://\S+", v):
        return "url"
    if re.fullmatch(r"-?\d+", v):
        return "integer"
    return "string"


def _query(el: dict) -> dict:
    q: dict[str, Any] = {}
    if el.get("role"):
        q["role"] = el["role"]
    if el.get("automation_id"):
        q["automation_id"] = el["automation_id"]
    if el.get("name"):
        q["name"] = el["name"]
    return q


def _accelerator(el: dict | None, platform: str) -> str | None:
    if not el:
        return None
    acc = el.get("accelerator") or el.get("accelerator_key") or el.get("cmd_char")
    if acc:
        return str(acc).lower().replace("cmd", "meta").replace("control", "ctrl").replace(" ", "")
    role = str(el.get("role") or "").lower()
    name = re.sub(r"[.…]+$", "", str(el.get("name") or "").strip().lower())
    if "menuitem" in role and name in KNOWN_COMMANDS:
        return f"{MOD_KEY.get(platform, 'ctrl')}+{KNOWN_COMMANDS[name]}"
    return None


def collapse_menus(acts: list[Action], platform: str) -> tuple[list[Action], list[str]]:
    """[MenuBarItem 'File'] [MenuItem 'Save'] -> key ctrl+s (when the item has/implies an accelerator)."""
    out: list[Action] = []
    found: list[str] = []
    for a in acts:
        hk = _accelerator(a.element, platform) if a.kind == "click" else None
        if hk:
            while out and out[-1].kind == "click" and "menu" in str((out[-1].element or {}).get("role", "")).lower():
                out.pop()
            out.append(Action(kind="key", t=a.t, combo=hk, element=a.element, window=a.window))
            found.append(hk)
        else:
            out.append(a)
    return out, found


def abstract(acts: list[Action], stats: PruneStats, *, skill_id: str, name: str, platform: str = "windows",
             param_hints: dict[str, str] | None = None, discover: Callable[[str], dict] | None = None,
             goal: str | None = None) -> dict:
    acts, hotkeys = collapse_menus(acts, platform)
    hints = {str(v): k for k, v in (param_hints or {}).items()}
    params: dict[str, dict] = {}
    steps: list[dict] = []
    landmarks: list[str] = []
    app_proc = ""
    for a in acts:
        app_proc = app_proc or str(a.window.get("process") or "")
        el = a.element or {}
        if a.kind in ("click", "double_click"):
            if el and is_interactive(el) and (el.get("name") or el.get("automation_id")):
                pat = "invoke"
                if a.kind == "double_click":
                    steps.append({"do": {"motor.click": {"at": {"x": a.x, "y": a.y}, "count": 2}},
                                  "label": f"Open {el.get('name', '')}".strip()})
                    continue
                if a.button == "right":
                    steps.append({"do": {"motor.click": {"at": {"x": a.x, "y": a.y}, "button": "right"}},
                                  "label": f"Right-click {el.get('name', '')}"})
                    continue
                steps.append({"do": {"ax.invoke": {"query": _query(el), "pattern": pat}},
                              "label": f"Press {el.get('name') or el.get('automation_id')}"})
            else:
                if a.keyframe:
                    landmarks.append(a.keyframe)
                steps.append({"do": {"motor.click": {"at": {"x": a.x, "y": a.y},
                                                     "count": 2 if a.kind == "double_click" else 1,
                                                     **({"mods": a.mods} if a.mods else {})}},
                              "label": "Click" + (f" (landmark {a.keyframe})" if a.keyframe else "")})
        elif a.kind == "drag":
            steps.append({"do": {"motor.drag": {"from": {"x": a.x, "y": a.y}, "to": {"x": a.x2, "y": a.y2}}},
                          "label": "Drag"})
        elif a.kind == "scroll":
            steps.append({"do": {"motor.scroll": {"at": {"x": a.x, "y": a.y}, "dy": a.dy, "dx": a.dx}},
                          "label": "Scroll"})
        elif a.kind == "key":
            steps.append({"do": {"motor.key": {"combo": a.combo}}, "label": f"Press {a.combo}"})
        elif a.kind == "settle":
            steps.append({"wait_ms": 400, "label": "Wait for the window"})
        elif a.kind == "text":
            field_name = str(el.get("name") or "")
            pname = hints.get(a.text) or _slug(field_name) or "text"
            base, n = pname, 2
            while pname in params and params[pname].get("_value") != a.text:
                pname, n = f"{base}_{n}", n + 1
            params[pname] = {"type": _ptype(a.text), "required": True, "_value": a.text,
                             **({"secret": True} if a.secret else {})}
            val = "{{" + pname + "}}"
            if el and field_name and str(el.get("role", "")).lower() in ("edit", "axtextfield", "axtextarea",
                                                                         "combobox", "axsearchfield", "document"):
                steps.append({"do": {"ax.set_value": {"query": _query(el), "value": val,
                                                      **({"secret": True} if a.secret else {})}},
                              "label": f"Fill {field_name}"})
            else:
                steps.append({"do": {"motor.type": {"text": val, **({"secret": True} if a.secret else {})}},
                              "label": f"Type {pname}"})

    # O-H-V-A-C gate on the last mutating, intent-bearing step
    intent = None
    for st in reversed(steps):
        do = st.get("do") or {}
        if "ax.invoke" in do:
            label = st.get("label", "")
            intent = next((i for i, rx in INTENT_WORDS.items() if re.search(rx, label, re.I)), None)
            if intent:
                q = do["ax.invoke"]["query"]
                gate: dict[str, Any] = {"optical": {"ax.find": {"query": q}}}
                last_fill = next((s for s in reversed(steps[:steps.index(st)]) if "ax.set_value" in (s.get("do") or {})),
                                 None)
                if last_fill:
                    gate["logical"] = {"ax.read": {"query": last_fill["do"]["ax.set_value"]["query"]},
                                       "expect": "non_empty"}
                st["gate"] = gate
                st["confirm"] = {"roi_diff": {"roi": "active_window", "min_ratio": 0.005, "after_ms": 250}}
            break

    clean_params = {k: {kk: vv for kk, vv in v.items() if not kk.startswith("_")} for k, v in params.items()}
    all_labels = " ".join(st.get("label", "") for st in steps)
    destructive = bool(re.search(DESTRUCTIVE_WORDS, all_labels, re.I))
    external = intent in EXTERNAL_INTENTS
    routes: list[dict] = []
    if steps:
        routes.append({"tier": 3, "kind": "ax", "steps": steps})
    routes.append({"tier": 4, "kind": "vision", "goal": goal or name, "max_steps": max(6, len(steps) + 4)})
    data: dict[str, Any] = {
        "schema_version": 1, "id": skill_id, "version": 1, "name": name,
        "summary": (goal or name)[:240], "platforms": [platform],
        "params": clean_params,
        "safety": {"mutating": any(k in (st.get("do") or {}) for st in steps
                                   for k in ("ax.invoke", "ax.set_value", "motor.click", "motor.type", "motor.key")),
                   "external": external, "destructive": destructive,
                   "confirm": "halo_gate" if (external or destructive) else "none"},
        "routes": routes,
        "promotion": {"runs_t34": 0, "promote_after": 2, "candidates": []},
        "provenance": {"source": "recorded", "recorded_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                       "rea": {"raw_events": stats.raw_events, "pruned_steps": len(steps), "hotkeys_found": hotkeys}},
        "palette": {"verb": name[:40], "shortcut": None},
    }
    if app_proc:
        key = "win" if platform == "windows" else "mac"
        data["target"] = {"app": {key: app_proc}}
    if landmarks:
        data["provenance"]["rea"]["hotkeys_found"] = hotkeys
    if discover and app_proc:
        try:
            found = discover(re.sub(r"\.exe$", "", app_proc, flags=re.I)) or {}
            for m in (found.get("mcp") or [])[:3]:
                data["promotion"]["candidates"].append({"route": {"tier": 2, "kind": "mcp", "server": m.get("name"),
                                                                  "tool": "?", "args": {}},
                                                        "why": "MCP server exists for this app", "score": 0})
        except Exception:
            pass
    errs = sk.validate(data)
    if errs:
        raise sk.SkillError("REA produced an invalid skill: " + "; ".join(errs[:5]))
    return data


def from_recording(path: str, *, skill_id: str, name: str, platform: str = "windows",
                   param_hints: dict[str, str] | None = None, discover: Callable[[str], dict] | None = None,
                   goal: str | None = None) -> tuple[dict, PruneStats]:
    """Recorder directory/events.jsonl -> (skill dict, stats). The caller shows the diff and saves on approval."""
    from .prune import prune
    from .trace import load
    acts, stats = prune(load(path))
    return abstract(acts, stats, skill_id=skill_id, name=name, platform=platform, param_hints=param_hints,
                    discover=discover, goal=goal), stats
