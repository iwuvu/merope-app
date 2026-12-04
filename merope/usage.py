"""Claude plan usage awareness. The Claude Code CLI streams `rate_limit_event`s with the 5-hour and 7-day windows
({utilization 0..1, resetsAt epoch}); voice turns (providers.ClaudeCodeCLI) and jobs (jobs_core.StreamState) pass
them to record(). The family knows the numbers (prompt line), Celaeno says it out loud when a threshold is crossed,
and the soul's own background calls pause when the 5-hour window is nearly used up.

data/usage.json = {"windows": {"five_hour": {...}, "seven_day": {...}}, "at": epoch, "told": {"five_hour:<reset>": 0.75}}
"""
import datetime as dt
import json
import threading
import time

from .config import ROOT

PATH = ROOT / "data" / "usage.json"
THRESHOLDS = {"five_hour": (0.5, 0.75, 0.9, 1.0), "seven_day": (0.75, 0.9, 1.0)}
LABEL = {"five_hour": "5-hour", "seven_day": "weekly"}
_lock = threading.Lock()
_state = None
listeners: list = []     # fn(window, threshold, info) when a threshold is crossed


def _load():
    global _state
    if _state is None:
        try:
            _state = json.loads(PATH.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            _state = {"windows": {}, "at": 0, "told": {}}
    return _state


def _save():
    try:
        PATH.parent.mkdir(parents=True, exist_ok=True)
        PATH.write_text(json.dumps(_state, indent=1), encoding="utf-8")
    except OSError:
        pass


def record(info: dict, now: float | None = None) -> list:
    """A rate_limit_info dict from the CLI. Returns the thresholds newly crossed [(window, threshold, win)]."""
    if not isinstance(info, dict):
        return []
    now = time.time() if now is None else now
    crossed = []
    with _lock:
        st = _load()
        wins = info.get("unifiedWindows") or {}
        if not wins and info.get("rateLimitType"):
            wins = {info["rateLimitType"]: {"utilization": info.get("utilization"), "resetsAt": info.get("resetsAt"),
                                            "status": info.get("status")}}
        for name, w in wins.items():
            if not isinstance(w, dict) or w.get("utilization") is None:
                continue
            u = float(w["utilization"])
            st["windows"][name] = {"utilization": u, "resetsAt": w.get("resetsAt"), "status": w.get("status")}
            tag = f"{name}:{w.get('resetsAt')}"
            told = float(st["told"].get(tag, 0))
            for th in THRESHOLDS.get(name, ()):
                if u >= th > told:
                    crossed.append((name, th, st["windows"][name]))
                    told = th
            st["told"][tag] = told
        st["told"] = dict(list(st["told"].items())[-12:])
        st["at"] = now
        _save()
    for name, th, w in crossed:
        for fn in list(listeners):
            try:
                fn(name, th, w)
            except Exception:  # noqa: BLE001
                pass
    return crossed


def windows() -> dict:
    with _lock:
        return dict(_load().get("windows") or {})


def _reset_text(epoch) -> str:
    try:
        t = dt.datetime.fromtimestamp(float(epoch))
    except (TypeError, ValueError):
        return ""
    return t.strftime("%H:%M") if t.date() == dt.date.today() else t.strftime("%a %H:%M")


def summary() -> str:
    w = windows()
    parts = []
    for name in ("five_hour", "seven_day"):
        if name in w:
            parts.append(f"{LABEL[name]} window {round(100 * w[name]['utilization'])}% used"
                         + (f" (resets {_reset_text(w[name].get('resetsAt'))})" if w[name].get("resetsAt") else ""))
    return "; ".join(parts)


def high(limit=0.85) -> bool:
    w = windows().get("five_hour")
    return bool(w and float(w.get("utilization") or 0) >= limit and float(w.get("resetsAt") or 0) > time.time())


def spoken_line(name, th, w) -> str:
    pct = round(100 * float(w.get("utilization") or th))
    when = _reset_text(w.get("resetsAt"))
    if th >= 1.0:
        return f"You've hit the {LABEL[name]} Claude limit. It resets at {when}."
    return f"Heads up: {pct} percent of your {LABEL[name]} Claude usage is gone. It resets at {when}."
