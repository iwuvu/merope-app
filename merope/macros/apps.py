"""app: launch, focus or close an app by name (Start-menu name, AUMID, bundle id, URI or executable).

close is graceful (WM_CLOSE / AppleScript quit: the app may still ask to save) and asks first."""
from __future__ import annotations

import subprocess

from . import failed, finished, macro_consent

NAME = "app"


def _windows(p) -> list:
    tw = getattr(p, "top_windows", None)
    win = getattr(p, "window", None)
    if not tw or not win:
        return []
    out = []
    for h in tw():
        try:
            out.append(win(h))
        except Exception:  # noqa: BLE001
            pass
    return out


def find_window(p, name: str):
    """The top-level window whose app or title best matches name (app name first), or None."""
    n = (name or "").strip().lower()
    if not n:
        return None
    wins = [w for w in _windows(p) if not p.is_own_window(w)]
    for test in (lambda w: w.app.lower().removesuffix(".exe") == n, lambda w: w.title.lower() == n,
                 lambda w: n in w.app.lower(), lambda w: n in w.title.lower()):
        hit = next((w for w in wins if test(w)), None)
        if hit:
            return hit
    return None


def _desc(w) -> str:
    return f"'{w.title}' ({w.app}, pid {w.pid})"


def a_launch(ctx, args):
    name = str(args.get("name") or args.get("app") or "").strip()
    if not name:
        return failed("say which app")
    w = ctx.p.launch_app(name, wait_s=float(args.get("wait_s") or 10))
    if not w:
        return failed(f"couldn't find or start '{name}' (not in the Start menu / Applications?)")
    ev = [f"window {_desc(w)} is open"]
    fg = ctx.p.foreground()
    if fg and getattr(fg, "handle", None) == w.handle:
        ev.append("it is in front")
    if ctx.p.window_elevated(w):
        ev.append("it runs as administrator: Merope can't click or type into it")
    return finished(ev, f"{name} is open")


def a_focus(ctx, args):
    name = str(args.get("name") or args.get("app") or "").strip()
    w = find_window(ctx.p, name)
    if w is None:
        return failed(f"no open window matches '{name}'", route="do_app app.launch to start it")
    ok = ctx.p.focus_window(w)
    fg = ctx.p.foreground()
    if ok or (fg and fg.handle == w.handle):
        return finished([f"{_desc(w)} is the foreground window"], f"{name} is in front")
    return failed(f"Windows didn't let {_desc(w)} come to the front", evidence=[f"foreground is {_desc(fg)}"])


def a_close(ctx, args):
    name = str(args.get("name") or args.get("app") or "").strip()
    p = ctx.p
    w = find_window(p, name)
    if w is None and not ctx.mac:
        return finished([f"no open window matches '{name}'"], f"{name} isn't open")
    target = _desc(w) if w else name
    said = ctx.user_text.lower()
    asked = name.lower() in said and any(v in said for v in ("close", "quit", "exit", "shut"))
    ok, how = macro_consent(ctx, "processes", f"Close {name}?",
                            f"Merope will ask {target} to close. If it has unsaved work it will ask you first.",
                            allow_label="Close it", preapproved="you asked to close it" if asked else "")
    if not ok:
        return failed(f"not closed: {how}", ending="SafetyStop")
    if ctx.mac:
        try:
            subprocess.run(["osascript", "-e", f'tell application "{name}" to quit'], timeout=10,
                           capture_output=True)
        except Exception as e:  # noqa: BLE001
            return failed(f"couldn't ask {name} to quit: {e}")
        return finished([f"asked {name} to quit ({how})"], f"asked {name} to quit")
    closer = getattr(p, "close_window", None)
    if closer is None or not closer(w):
        return failed(f"couldn't send the close request to {target}")
    for _ in range(24):
        if not ctx.wait(0.25):
            break
        alive = [x for x in _windows(p) if x.handle == w.handle]
        if not alive:
            return finished([f"{target} closed ({how})"], f"{name} is closed")
    fg = p.foreground()
    return failed(f"{target} is still open; it may be asking to save",
                  evidence=[f"foreground: {_desc(fg)}" if fg else "no foreground window"], ending="NeedsYou",
                  ask=f"{name} is still open (maybe asking to save). Want to handle it?")


ACTIONS = {"launch": a_launch, "open": a_launch, "focus": a_focus, "close": a_close}


def guard(action, args, ctx, g):
    from .. import guard as G
    if action == "close":   # the card is asked inside a_close, at the commit point
        return G.allow("processes", "", f"app.close {args.get('name')}")
    return G.allow("programs", "", f"app.{action} {args.get('name')}")
