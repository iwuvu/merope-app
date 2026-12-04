"""Checks for merope/drive.py: after every action the drive looks at the screen again and proves the action worked.

Helpers (all safe to call; they never raise):
  focus_info()          UI Automation: what has keyboard focus (name, control type, rectangle, text value)
  clipboard_files()     the file drop list on the clipboard (PowerShell Get-Clipboard -Format FileDropList)
  set_clipboard_files() the direct way to copy a file: Set-Clipboard -LiteralPath <file>
  StepLog               before/after screenshots + a jsonl line per check under data/drive_logs/<drive id>/
  parse_verdict()       the model's {"ok": true|false, "why": "..."} reply
"""
import base64
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

LOG_ROOT = Path(__file__).resolve().parent.parent / "data" / "drive_logs"
KEEP_LOGS = 30
EDIT_TYPES = {50004, 50030, 50003}   # Edit, Document, ComboBox: controls that take typed text
UIA_BOUNDS, UIA_VALUE, UIA_HAS_FOCUS = 30001, 30045, 30008
FIELD_WORDS = ("focus", "caret", "cursor in", "field", "search", "box", "bar", "input", "text area")

VERIFY_SYSTEM = """You check ONE action a Windows computer-use assistant just did. You get a screenshot BEFORE and a screenshot AFTER it, the action, what was expected, and facts read from Windows (focused control, clipboard).
Decide if the expected result really happened: a clicked text field now has focus or a blinking caret / highlighted border, typed text is visible in the field, a menu or dialog opened, an attachment preview appeared, and so on.
If AFTER looks the same as BEFORE and the action should have changed something, it did NOT work. Trust the facts when the picture is unclear.
If you really can't tell from the pictures and the facts, say "unsure" (the step is looked at again, never passed on a guess).
Reply with exactly one JSON object: {"ok":true|false|"unsure","why":"one short sentence"}"""


def _ps(script: str, env: dict | None = None, timeout=15) -> tuple[int, str]:
    e = dict(os.environ)
    e.update(env or {})
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-STA", "-Command", script], capture_output=True, text=True,
                           timeout=timeout, env=e, creationflags=0x08000000)
        return r.returncode, (r.stdout or "").strip() or (r.stderr or "").strip()
    except Exception as ex:  # noqa: BLE001
        return 1, str(ex)


def clipboard_files() -> list[str]:
    if sys.platform == "darwin":
        from . import plat
        return list(plat.get().clipboard_files())
    rc, out = _ps("Get-Clipboard -Format FileDropList | ForEach-Object { $_.FullName }")
    return [l.strip() for l in out.splitlines() if l.strip()] if rc == 0 else []


def set_clipboard_files(path: str) -> bool:
    if sys.platform == "darwin":
        from . import plat
        return bool(plat.get().set_clipboard_files(path)) and _same(path, clipboard_files())
    rc, _ = _ps("Set-Clipboard -LiteralPath $env:MEROPE_CLIP_PATH", {"MEROPE_CLIP_PATH": path})
    return rc == 0 and _same(path, clipboard_files())


def _norm(p) -> str:
    return os.path.normcase(os.path.normpath(str(p).strip().strip('"')))


def _same(path, listing) -> bool:
    return _norm(path) in {_norm(p) for p in listing}


def clipboard_has(path: str) -> bool:
    return _same(path, clipboard_files())


def focus_info() -> dict:
    """{name, control_type, rect (l,t,r,b), value, ok}. ok False when UI Automation couldn't tell."""
    if sys.platform == "darwin":   # the AX focused element, with UIA control type ids (plat.mac.element_info)
        try:
            from . import plat
            from .plat import mac
            p = plat.get()
            info = mac.element_info(p, p.ax_focused())
            info.pop("is_password", None)
            info["name"] = info.get("name", "")[:100]
            return info
        except Exception:  # noqa: BLE001
            return {"ok": False}
    try:
        from .snap import _uia
        el = _uia().GetFocusedElement()
        g = el.GetCurrentPropertyValue
        info = {"ok": True, "name": str(g(30005) or "")[:100], "control_type": int(g(30003) or 0)}
        try:
            b = list(g(UIA_BOUNDS))
            info["rect"] = (b[0], b[1], b[0] + b[2], b[1] + b[3])
        except Exception:  # noqa: BLE001
            pass
        try:
            info["value"] = str(g(UIA_VALUE) or "")
        except Exception:  # noqa: BLE001
            pass
        return info
    except Exception:  # noqa: BLE001
        return {"ok": False}


def focus_in_field(info: dict, point=None) -> bool | None:
    """True/False: focus is on a text-taking control (containing point when given). None: can't tell."""
    if not info.get("ok") or not info.get("control_type"):
        return None
    if info["control_type"] not in EDIT_TYPES:
        return False
    r = info.get("rect")
    if point is not None and r:
        pad = 12
        return r[0] - pad <= point[0] <= r[2] + pad and r[1] - pad <= point[1] <= r[3] + pad
    return True


def expects_field(a: dict) -> bool:
    """Should this click leave a text field focused? fill always; click when expect/summary talks about a field."""
    if a["action"] == "fill":
        return True
    if a["action"] != "click":
        return False
    t = f"{a.get('expect', '')} {a.get('summary', '')}".lower()
    return any(w in t for w in FIELD_WORDS)


def describe_focus(info: dict, point=None) -> str:
    if not info.get("ok"):
        return "Focused control: unknown (UI Automation gave nothing)."
    s = f"Focused control: type {info.get('control_type')} \"{info.get('name', '')}\""
    f = focus_in_field(info, point)
    if f is not None:
        s += " - it takes typed text" if f else " - NOT a text field, or not where the click was"
    return s + "."


def parse_verdict(reply: str) -> tuple[bool | None, str]:
    """{"ok": true|false|"unsure", "why": ...} -> (True | False | None, why). None = the checker can't tell.
    Raises ValueError when the reply has no readable verdict."""
    s = reply or ""
    i, j = s.find("{"), s.rfind("}")
    try:
        o = json.loads(s[i:j + 1])
    except Exception:  # noqa: BLE001
        raise ValueError(f"unreadable verdict: {s[:80]!r}") from None
    if not isinstance(o, dict) or "ok" not in o:
        raise ValueError(f"verdict without ok: {s[:80]!r}")
    v, why = o.get("ok"), str(o.get("why") or "")[:200]
    if isinstance(v, bool):
        return v, why
    if isinstance(v, str) and v.strip().lower() in ("true", "yes"):
        return True, why
    if isinstance(v, str) and v.strip().lower() in ("false", "no"):
        return False, why
    return None, why or "the checker couldn't tell"


class StepLog:
    def __init__(self, drive_id: str, root: Path | None = None):
        self.dir = Path(root or LOG_ROOT) / drive_id
        try:
            self.dir.mkdir(parents=True, exist_ok=True)
            kids = sorted((p for p in self.dir.parent.iterdir() if p.is_dir()), key=lambda p: p.stat().st_mtime)
            for old in kids[:-KEEP_LOGS]:
                shutil.rmtree(old, ignore_errors=True)
        except Exception:  # noqa: BLE001
            pass

    def shot(self, shot, name: str):
        try:
            if shot is not None and shot.images:
                (self.dir / f"{name}.jpg").write_bytes(base64.b64decode(shot.images[0][0]))
        except Exception:  # noqa: BLE001
            pass

    def line(self, **kw):
        try:
            kw["t"] = time.strftime("%H:%M:%S")
            with open(self.dir / "steps.jsonl", "a", encoding="utf-8") as f:
                f.write(json.dumps(kw, ensure_ascii=False, default=str) + "\n")
        except Exception:  # noqa: BLE001
            pass
