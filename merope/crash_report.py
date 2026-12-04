"""Crash summaries: one line to the owner's phone after Merope crashed.

data/crash.log (main(), since v1.5.18) gets "=== start <time> ===" at every start, and faulthandler writes every
thread's stack there on a hard crash. At the next start the session before this one is read; if it holds a real crash
(not the harmless "Windows fatal exception: code 0x8001..." lines COM prints), Merope's own Telegram link sends ONE
line:

    Merope crashed · v1.6.2 (beta) · MER-E0901 access violation · merope/audio.py:212 in _callback

Only the version, channel, error code, crash kind and the top frame inside the merope package. Never a path outside
the package, a user name, the screen, chats or memory. Off with config telegram.crash_reports false (default on when
Telegram is set up). Each crash is reported once (data/crash_reported.json keeps the session's start line).
"""
import json
import re
from pathlib import Path

START = re.compile(r"^=== start (.+?) ===\s*$", re.M)
# a session counts as a crash only with one of these; "Windows fatal exception: code 0x80010108" (COM, caught) does not
REAL = re.compile(r"Fatal Python error|access violation|stack overflow|Segmentation fault|Bus error|Aborted|"
                  r"illegal instruction|Floating point exception|in-page error|divide by zero", re.I)
KIND = re.compile(r"^(?:Windows fatal exception|Fatal Python error): (.+)$|^(Segmentation fault|Bus error|Aborted)",
                  re.M)
FRAME = re.compile(r'^\s*File "(.+?)", line (\d+) in (\S+)', re.M)
_PKG = re.compile(r"[\\/]merope[\\/]merope[\\/](.+\.py)$", re.I)
_SAFE = re.compile(r"[^A-Za-z0-9 _.:()+\-x]")


def sessions(text: str) -> list[tuple[str, str]]:
    """[(start line, body)] in order."""
    marks = list(START.finditer(text))
    out = []
    for i, m in enumerate(marks):
        end = marks[i + 1].start() if i + 1 < len(marks) else len(text)
        out.append((m.group(0).strip(), text[m.end():end]))
    return out


def frame_label(path: str, line: str, func: str, pkg_dir: str = "") -> str:
    """'merope/audio.py:212 in _cb' for a frame in the merope package; else only the module file's name."""
    p = path.replace("\\", "/")
    rel = None
    if pkg_dir:
        d = pkg_dir.replace("\\", "/").rstrip("/") + "/"
        if p.lower().startswith(d.lower()):
            rel = p[len(d):]
    if rel is None:
        m = _PKG.search(path)
        rel = m.group(1).replace("\\", "/") if m else None
    func = _SAFE.sub("", func)[:60]
    if rel is not None:
        return f"merope/{rel}:{line} in {func}"
    name = _SAFE.sub("", p.rsplit("/", 1)[-1])[:40]
    return f"outside merope ({name}:{line} in {func})"


def summarize(body: str, pkg_dir: str = "") -> dict | None:
    """{"code", "kind", "frame"} for a crashed session's text, or None when it holds no real crash."""
    if not REAL.search(body or ""):
        return None
    km = None
    for m in KIND.finditer(body):
        k = (m.group(1) or m.group(2) or "").strip()
        if REAL.search(k):
            km = k
            break
    kind = km or REAL.search(body).group(0)
    kind = _SAFE.sub("", re.sub(r"[A-Za-z]:\\\S+|/\S+", "", kind)).strip()[:60]
    code = "MER-E0902" if re.search(r"Fatal Python error", body) and not re.search(
        r"access violation|stack overflow|Segmentation fault|Bus error|illegal instruction|in-page error", body,
        re.I) else "MER-E0901"
    # the crashing thread's stack: "Current thread ..." (most recent call first); else the first stack
    cur = re.search(r"^Current thread[^\n]*\n((?:[ \t]+[^\n]*\n?)+)", body, re.M)
    frames = FRAME.findall(cur.group(1) if cur else body)
    frame = "no Python frame"
    if frames:
        ours = [f for f in frames if frame_label(*f, pkg_dir=pkg_dir).startswith("merope/")]
        frame = frame_label(*(ours[0] if ours else frames[0]), pkg_dir=pkg_dir)
    return {"code": code, "kind": kind or "crash", "frame": frame}


def one_line(summary: dict, version: str, channel: str) -> str:
    v = _SAFE.sub("", version or "?")[:20] or "?"
    ch = channel if channel in ("stable", "beta") else "stable"
    return f"Merope crashed · {v} ({ch}) · {summary['code']} {summary['kind']} · {summary['frame']}"


def pending_crash(log_path: Path, sent_path: Path, pkg_dir: str = "") -> tuple[str, dict] | None:
    """(start line, summary) of the session before this one if it crashed and was not reported yet."""
    try:
        text = Path(log_path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    ss = sessions(text)
    if len(ss) < 2:
        return None
    key, body = ss[-2]
    try:
        done = json.loads(Path(sent_path).read_text(encoding="utf-8")).get("last", "")
    except (OSError, ValueError, AttributeError):
        done = ""
    if key == done:
        return None
    s = summarize(body, pkg_dir)
    return (key, s) if s else None


def mark_done(sent_path: Path, key: str):
    try:
        Path(sent_path).parent.mkdir(parents=True, exist_ok=True)
        Path(sent_path).write_text(json.dumps({"last": key}), encoding="utf-8")
    except OSError:
        pass


def wants_reports(tcfg: dict) -> bool:
    """telegram.crash_reports: default on once Telegram is set up (a bot and an owner)."""
    return bool(tcfg.get("crash_reports", True)) and bool(tcfg.get("owner"))


def report(app, link, root: Path | None = None) -> str:
    """At start: the line sent (or logged), or "" when there was no new crash."""
    from . import errors, updater
    from .config import ROOT
    root = root or ROOT
    pend = pending_crash(root / "data" / "crash.log", root / "data" / "crash_reported.json",
                         str(Path(__file__).resolve().parent))
    if not pend:
        return ""
    key, s = pend
    line = one_line(s, updater.current_version(root), updater.settings(getattr(app, "cfg", {}))["channel"])
    errors.log(s["code"], line, prefix="[crash]")
    mark_done(root / "data" / "crash_reported.json", key)
    tcfg = link.cfg if link is not None else {}
    if link is not None and getattr(link, "bot", None) and wants_reports(tcfg):
        try:
            link.notify(line, only_owner=True)
        except Exception as e:  # noqa: BLE001
            print(f"[crash] couldn't send the crash line: {e}", flush=True)
    return line
