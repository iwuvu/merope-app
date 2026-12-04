"""First run on a new device: every permission and a model sign-in before anything else, plus on-screen proof.

The welcome tour (merope/ui/onboarding.py) opens with two gate steps built from this module:

* "permissions" (only with config tour.permissions_first; by default every permission is asked when a feature
  first needs it, merope/jit_perms.py): the OS grants Merope needs, each with a Grant button (system prompt) and
  an Open Settings button, rechecked every 1.5 s. macOS: Accessibility, Screen Recording, Input Monitoring, Microphone.
  Windows: Microphone. Screen Recording and Input Monitoring only take effect after a restart, so the step offers
  "Restart Merope" and the tour comes back to the same step (config "onboarding_resume").
* "account": pick Claude (Claude Code CLI) or ChatGPT (Codex CLI). Sign in installs the CLI when it's missing and
  opens the browser login; once signed in, that subscription becomes Merope's model.

`demo_plan(step, mon, mac)` is the "Show me" button on each step: Merope really moves the cursor, shows her click
ripples and draws on the screen instead of only describing it. Demos never click or type into other apps; the
cursor goes back where it was.
"""
from __future__ import annotations

import sys
import threading
import time
import traceback

MAC_PERMS = [
    ("accessibility", "Accessibility", "lets her click, type and read the buttons of other apps"),
    ("screen_recording", "Screen Recording", "lets her see your screen when you ask about it"),
    ("input", "Input Monitoring", "lets your talk key work in every app"),
    ("microphone", "Microphone", "lets her hear you"),
]
WIN_PERMS = [("microphone", "Microphone", "lets her hear you")]
NEEDS_RESTART = {"screen_recording", "input"}     # macOS applies these at the next launch

PROVIDER_FOR = {"claude_cli": "Claude subscription (Claude Code)",
                "codex_cli": "ChatGPT subscription (Codex CLI)"}


# ------------------------------------------------------------------------------------------------ permissions
def mic_status(sys_platform: str = sys.platform) -> bool | None:
    """True / False, or None when the OS can't tell us (then the mic step of the tour checks it for real)."""
    if sys_platform == "darwin":
        try:
            from AVFoundation import AVCaptureDevice, AVMediaTypeAudio
            return int(AVCaptureDevice.authorizationStatusForMediaType_(AVMediaTypeAudio)) == 3
        except Exception:  # noqa: BLE001 - AVFoundation bindings missing
            return None
    if sys_platform == "win32":
        try:
            import winreg
            key = r"Software\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore\microphone"
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as k:
                allow = winreg.QueryValueEx(k, "Value")[0] != "Deny"
            try:
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key + r"\NonPackaged") as k:
                    allow = allow and winreg.QueryValueEx(k, "Value")[0] != "Deny"
            except OSError:
                pass
            return allow
        except OSError:
            return None
    return None


def request_mic(sys_platform: str = sys.platform) -> None:
    """Shows the system microphone prompt (macOS); elsewhere opening a stream is the request."""
    if sys_platform == "darwin":
        try:
            from AVFoundation import AVCaptureDevice, AVMediaTypeAudio
            AVCaptureDevice.requestAccessForMediaType_completionHandler_(AVMediaTypeAudio, lambda ok: None)
            return
        except Exception:  # noqa: BLE001
            pass
    try:
        import sounddevice as sd
        with sd.InputStream(channels=1, samplerate=16000):
            time.sleep(0.2)
    except Exception:  # noqa: BLE001 - denied or no device: the row stays red and Open Settings helps
        pass


def permission_rows(grants: dict, sys_platform: str = sys.platform) -> list[dict]:
    """grants: {"accessibility": bool, ..., "microphone": bool|None} -> rows for the tour (None counts as granted:
    there is nothing to wait for, the mic step tests it)."""
    spec = MAC_PERMS if sys_platform == "darwin" else WIN_PERMS
    rows = []
    for pid, name, why in spec:
        g = grants.get(pid)
        rows.append({"id": pid, "name": name, "why": why, "granted": g is not False, "unknown": g is None,
                     "restart": pid in NEEDS_RESTART})
    return rows


def all_granted(rows: list[dict]) -> bool:
    return all(r["granted"] for r in rows)


def current_grants(platform=None, sys_platform: str = sys.platform) -> dict:
    out = {}
    if sys_platform == "darwin":
        try:
            if platform is None:
                from . import plat
                platform = plat.get()
            out.update(platform.permissions())
        except Exception:  # noqa: BLE001
            traceback.print_exc()
            out.update({"accessibility": False, "screen_recording": False, "input": False})
    out["microphone"] = mic_status(sys_platform)
    return out


def request(pid: str, platform=None, sys_platform: str = sys.platform) -> None:
    """Grant button: the system prompt for one permission (macOS shows each prompt once; after that, Settings)."""
    if pid == "microphone":
        threading.Thread(target=request_mic, args=(sys_platform,), daemon=True, name="mic-request").start()
        return
    if sys_platform != "darwin":
        return
    try:
        if platform is None:
            from . import plat
            platform = plat.get()
        if pid == "accessibility":
            platform._ax_trusted(True)
        else:
            import Quartz
            (Quartz.CGRequestScreenCaptureAccess if pid == "screen_recording" else Quartz.CGRequestListenEventAccess)()
    except Exception:  # noqa: BLE001
        traceback.print_exc()


def open_pane(pid: str, sys_platform: str = sys.platform) -> None:
    from .ui.doctor import MAC_PANES
    if sys_platform == "darwin":
        import subprocess
        subprocess.Popen(["open", MAC_PANES.get(pid, MAC_PANES["accessibility"])])
    elif sys_platform == "win32":
        import os
        os.startfile("ms-settings:privacy-microphone")  # noqa: S606


# ------------------------------------------------------------------------------------------------ account
def signed_in_kind(statuses: dict) -> str | None:
    """{"claude_cli": status, "codex_cli": status} -> the first signed-in kind (Claude first)."""
    for kind in ("claude_cli", "codex_cli"):
        if (statuses.get(kind) or {}).get("signedIn"):
            return kind
    return None


def use_account(app, kind: str) -> str:
    """Make the signed-in subscription Merope's model (only when it isn't already)."""
    name = PROVIDER_FOR[kind]
    if app.cfg.get("provider") == name:
        return f"Using {name}"
    from .ui.providers_backend import save_provider
    try:
        return save_provider(app, name, {})
    except Exception:  # noqa: BLE001 - fall back to a plain switch
        traceback.print_exc()
        app.cfg["provider"] = name
        app.save_config()
        if hasattr(app, "reload_provider"):
            threading.Thread(target=app.reload_provider, daemon=True, name="reload-provider").start()
        return f"Using {name}"


# ------------------------------------------------------------------------------------------------ show me
def demo_plan(step: str, mon: dict, mac: bool, cursor: tuple[int, int] | None = None) -> list[tuple]:
    """The on-screen proof for a tour step. mon: {"left","top","width","height"} in pixels.

    Actions: ("move", x, y, glide_s) real cursor in pixels · ("act", on) drive look on/off · ("click",) ripple
    only, no real click · ("type", dur) typing caret · ("draw", mark) 0-1000 coords · ("sleep", s) · ("clear",).
    """
    L, T, W, H = mon["left"], mon["top"], mon["width"], mon["height"]

    def px(x, y):
        return int(L + x * W / 1000), int(T + y * H / 1000)

    clock = (955, 18) if mac else (960, 980)
    menu = (22, 12) if mac else (20, 980)          # Apple menu / Start button
    home = cursor or px(500, 500)
    if step in ("welcome", "say_hi"):
        return [("draw", {"type": "write", "x": 420, "y": 380, "text": "hi!", "size": 52}), ("sleep", 0.9),
                ("draw", {"type": "ring", "x": clock[0], "y": clock[1], "r": 34}),
                ("draw", {"type": "label", "for": [clock[0] - 40, clock[1] - 15, 80, 30],
                          "text": "I can point at anything, like your clock"}),
                ("sleep", 3.2), ("clear",)]
    if step == "show_me":
        return [("move", *px(300, 300), 0.5), ("move", *px(700, 300), 0.7), ("move", *px(700, 600), 0.5),
                ("draw", {"type": "box", "x": 300, "y": 300, "w": 400, "h": 300}),
                ("draw", {"type": "note", "x": 300, "y": 640, "text": "Hold the key and trace like this"}),
                ("sleep", 2.6), ("move", *home, 0.6), ("clear",)]
    if step == "drive":
        return [("act", True), ("move", *px(*menu), 0.9), ("click",), ("sleep", 0.5),
                ("draw", {"type": "ring", "x": menu[0], "y": menu[1], "r": 30}),
                ("move", *px(500, 420), 0.9), ("click",), ("type", 1.4),
                ("draw", {"type": "text", "x": 430, "y": 430, "text": "Shopping list"}), ("sleep", 1.4),
                ("move", *px(*clock), 0.9), ("click",),
                ("draw", {"type": "arrow", "x1": 600, "y1": 520, "x2": clock[0] - 30, "y2": clock[1] + (40 if mac else -40)}),
                ("draw", {"type": "note", "x": 380, "y": 520, "text": "She asks first, then clicks and types like this"}),
                ("sleep", 2.8), ("move", *home, 0.8), ("act", False), ("clear",)]
    if step == "type":
        return [("act", True), ("move", *px(500, 500), 0.6), ("type", 1.6),
                ("draw", {"type": "text", "x": 420, "y": 470, "text": "What's on my screen?"}),
                ("sleep", 2.2), ("move", *home, 0.6), ("act", False), ("clear",)]
    if step == "dictation":
        return [("move", *px(500, 500), 0.6), ("click",),
                ("draw", {"type": "note", "x": 420, "y": 520, "text": "Your words land where the cursor is"}),
                ("sleep", 2.6), ("move", *home, 0.6), ("clear",)]
    return []


DEMO_STEPS = ("welcome", "say_hi", "show_me", "drive", "type", "dictation")


def run_demo(app, step: str, stop: threading.Event | None = None, sleep=time.sleep) -> bool:
    """Plays demo_plan on the main display. Any thread. Esc (app.stop event) or `stop` ends it early."""
    try:
        import mss
        with (mss.MSS() if hasattr(mss, "MSS") else mss.mss()) as sct:
            m = sct.monitors[1]
        mon = {"left": m["left"], "top": m["top"], "width": m["width"], "height": m["height"]}
        from . import plat
        p = plat.get()
        try:
            home = tuple(int(v) for v in p.cursor_pos())
        except Exception:  # noqa: BLE001
            home = None
        plan = demo_plan(step, mon, sys.platform == "darwin", home)
        if not plan:
            return False
        fx = app.fx
        fx.set_monitor(mon["left"], mon["top"], mon["width"], mon["height"])
        acting = False
        try:
            for a in plan:
                if stop is not None and stop.is_set():
                    break
                kind = a[0]
                if kind == "move":
                    p.move_to(a[1], a[2], glide_s=a[3])
                elif kind == "act":
                    acting = bool(a[1])
                    fx.act(on=acting)
                elif kind == "click":
                    fx.act(kind="click")
                elif kind == "type":
                    fx.act(kind="type", dur=a[1])
                elif kind == "draw":
                    fx.draw(a[1])
                elif kind == "sleep":
                    sleep(a[1])
                elif kind == "clear":
                    fx.clear()
        finally:
            if acting:
                fx.act(on=False)
            if home is not None and stop is not None and stop.is_set():
                p.move_to(*home)
        return True
    except Exception:  # noqa: BLE001 - a demo that fails just doesn't show
        traceback.print_exc()
        return False
