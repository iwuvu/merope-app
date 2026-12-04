"""Skill checks: what proves a learned skill worked, checked after every replay (findings/12 idea E; Nod's learned
skills carry "what to verify" and go stale after repeated failures, src/server/learned-skills.ts
staleFailureThreshold = 2 — behaviour only, no code copied).

A SKILL.md (teach.py writes it; the user may edit it) has a section:

    ## Check after
    - on screen: {message}           the text shows in the app afterwards (accessibility tree, contains)
    - control: Sent                  a control with this name is there afterwards
    - file: ~/Documents/{name}.pdf   the file exists (and isn't empty)
    - anything else                  a note for the model (not checked without it)

parse(body) -> [{"kind": "screen" | "control" | "file" | "note", "value": str}]
run(checks, params, motor) -> (passed: bool | None, why): None when nothing could be checked without the model.
The replay plan keeps a copy (plan["check"]); the SKILL.md section wins at run time, so an edit takes effect.
After CHECK_FAILS_TO_BENCH failed checks in a row a skill is benched (skill_hygiene.Hygiene.record_check): it is not
replayed or offered automatically any more, and the hygiene card offers a repair; a repair or a passing check
unbenches it.
"""
from __future__ import annotations

import re
from pathlib import Path

CHECK_FAILS_TO_BENCH = 2
HEAD_RE = re.compile(r"(?im)^##\s*check(?:\s+after|\s+it\s+worked|s)?\s*$")
_KINDS = (("screen", r"on screen|screen|shows?|text|see"), ("control", r"control|button|element|label"),
          ("file", r"file|path|saved"))
TEMPLATE = ("## Check after\n- on screen: <text that shows once it worked, with {placeholders}>\n"
            "- control: <a control that is there only once it worked> (optional)\n")


def section(body: str) -> str:
    """The text of the "## Check after" section ("" when there is none)."""
    body = str(body or "")
    m = HEAD_RE.search(body)
    if not m:
        return ""
    rest = body[m.end():]
    nxt = re.search(r"(?m)^##\s", rest)
    return (rest[:nxt.start()] if nxt else rest).strip()


def parse(body: str) -> list[dict]:
    out = []
    for ln in section(body).splitlines():
        ln = ln.strip().lstrip("-*•").strip()
        if not ln or ln.startswith("<"):
            continue
        head, sep, rest = ln.partition(":")
        kind = "note"
        if sep and rest.strip():
            h = head.strip().lower()
            for k, rx in _KINDS:
                if re.fullmatch(rx, h):
                    kind = k
                    break
        value = rest.strip() if kind != "note" else ln
        if value.startswith("<"):         # the template's own hint, never filled in
            continue
        out.append({"kind": kind, "value": value.strip().strip("`'\"")[:200]})
    return out[:6]


def fill(value: str, params: dict) -> str:
    vals = {str(k): str(v) for k, v in (params or {}).items()}
    s = re.sub(r"\{\{\s*([A-Za-z_][A-Za-z0-9_]*)\s*\}\}", lambda m: vals.get(m.group(1), m.group(0)), value)
    return re.sub(r"\{([A-Za-z_][A-Za-z0-9_]*)\}", lambda m: vals.get(m.group(1), m.group(0)), s)


def run(checks, params, motor) -> tuple[bool | None, str]:
    """Run the checks that need no model. (True, "") all passed; (False, why) one failed; (None, "") none runnable."""
    ran = 0
    for c in checks or []:
        kind, value = c.get("kind"), fill(str(c.get("value") or ""), params)
        if kind == "note" or not value or re.search(r"\{[A-Za-z_]", value):
            continue
        ran += 1
        if kind == "file":
            p = Path(value).expanduser()
            try:
                ok = p.is_file() and p.stat().st_size > 0
            except OSError:
                ok = False
            if not ok:
                return False, f"the file {value} isn't there"
            continue
        q = {"name": value} if kind == "control" else {"name": value, "contains": True}
        try:
            found = motor.call("ax.find", {"query": q})
        except Exception as e:  # noqa: BLE001 - a check that can't run is a failed check, never a pass
            return False, f"couldn't look for '{value}' ({type(e).__name__})"
        if not isinstance(found, dict) or found.get("found") is False or not found.get("ref"):
            return False, f"'{value}' isn't on screen afterwards"
    return (True, "") if ran else (None, "")
