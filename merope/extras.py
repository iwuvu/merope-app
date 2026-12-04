"""App polish: launch at login, a first-run onboarding tour, and a "General" settings tab.

- Launch at login: HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Run, value "Merope" = "<root>\\Merope.exe"
  when the launcher exists, else "<venv>\\pythonw.exe" -c "<chdir to the project, log to data\\merope.log, run merope.main>" (no console window)
  macOS: a LaunchAgent ~/Library/LaunchAgents/com.merope.app.plist (RunAtLoad, <venv>/bin/python -m merope.main in
  the project folder, output to data/merope.log). It takes effect at the next login; it is never loaded right
  away (that would start a second Merope), and turning it off only deletes the file.
- Welcome tour: when config "onboarding_done" is not true, the onboarding window (merope/ui/onboarding.py) opens
  once at a calm moment after startup. "Replay the welcome tour" (Settings > General, Help) opens it again.
  tour_steps()/run_tour() are the short spoken tours with drawings, kept for Help's "Show me" guides.
- Tour reminder: skipping the tour schedules one gentle spoken reminder later that day (config "tour_reminder"
  {day, due, sent}), said at a quiet moment with a "Take the tour" button (button action "tour").
- General settings page (Settings > General): launch at login, pause, proactive, page reader, shortcuts, display.
"""
import datetime as dt
import plistlib
import sys
import threading
import time
import traceback
from pathlib import Path

try:
    import winreg
except ImportError:  # macOS: launch at login is a LaunchAgent (below)
    winreg = None

from .config import ROOT

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_NAME = "Merope"
TOUR_DELAY_S = 8
REMINDER_DELAY_S = 2 * 3600      # the skipped-tour reminder comes about two hours later...
REMINDER_LATEST = dt.time(20, 30)  # ...but not in the late evening
REMINDER_GIVE_UP = dt.time(22, 0)
REMINDER_LINE = "Whenever you have two minutes, the welcome tour shows you the best ways to use me."


# ================================================================================================ launch at login
def pythonw_path() -> Path:
    for p in (ROOT / ".venv" / "Scripts" / "pythonw.exe", Path(sys.executable).with_name("pythonw.exe")):
        if p.exists():
            return p
    return Path(sys.executable)


def launch_command() -> str:
    exe = ROOT / "Merope.exe"   # the launcher (launcher/build.ps1): no console, skips if Merope is already running
    if exe.exists():
        return f'"{exe}"'
    root = str(ROOT)
    code = (f"import os,sys;os.chdir(r'{root}');sys.path.insert(0,r'{root}');os.makedirs('data',exist_ok=True);"
            "f=open('data/merope.log','a',buffering=1,encoding='utf-8');sys.stdout=sys.stderr=f;"
            "import runpy;runpy.run_module('merope.main',run_name='__main__',alter_sys=True)")
    return f'"{pythonw_path()}" -c "{code}"'


LAUNCH_AGENT_LABEL = "com.merope.app"


def launch_agent_path() -> Path:
    return Path.home() / "Library" / "LaunchAgents" / f"{LAUNCH_AGENT_LABEL}.plist"


def mac_python() -> Path:
    p = ROOT / ".venv" / "bin" / "python"
    return p if p.exists() else Path(sys.executable)


def launch_agent_plist(python: Path | None = None, root: Path | None = None) -> bytes:
    """The LaunchAgent that starts Merope when the user logs in (macOS)."""
    root = Path(root or ROOT)
    app_file = root / "data" / "app-path"   # written by Merope.app's launcher: open the app, so macOS keeps her permissions
    app_path = app_file.read_text(encoding="utf-8").strip() if app_file.exists() else ""
    if "/AppTranslocation/" in app_path:   # a temporary copy macOS deletes: never point login at it
        app_path = ""
    if app_path and python is None:
        return plistlib.dumps({"Label": LAUNCH_AGENT_LABEL, "ProgramArguments": ["/usr/bin/open", "-g", "-a", app_path],
                               "RunAtLoad": True, "LimitLoadToSessionType": "Aqua"})
    log = (root / "data" / "merope.log").as_posix()
    path = ":".join(["/opt/homebrew/bin", "/usr/local/bin", "/usr/bin", "/bin", "/usr/sbin", "/sbin",
                     (Path.home() / ".local" / "bin").as_posix()])
    return plistlib.dumps({
        "Label": LAUNCH_AGENT_LABEL,
        "ProgramArguments": [Path(python or mac_python()).as_posix(), "-m", "merope.main"],
        "WorkingDirectory": root.as_posix(),
        "RunAtLoad": True,
        "KeepAlive": False,
        "ProcessType": "Interactive",
        "LimitLoadToSessionType": "Aqua",
        "StandardOutPath": log,
        "StandardErrorPath": log,
        "EnvironmentVariables": {"PATH": path, "PYTHONUNBUFFERED": "1"},
    })


def refresh_launch_agent(agent: Path | None = None, root: Path | None = None) -> bool:
    """macOS, launch at login on: rewrite the LaunchAgent when it no longer matches data/app-path (the app was moved,
    or an old plist points at a translocated copy). Returns True when it rewrote the file."""
    p = Path(agent or launch_agent_path())
    if not p.exists():
        return False
    want = launch_agent_plist(root=root)
    try:
        have = plistlib.loads(p.read_bytes())
    except Exception:  # noqa: BLE001 - unreadable: replace it
        have = None
    if have == plistlib.loads(want):
        return False
    p.write_bytes(want)
    return True


def get_run_value(name: str = RUN_NAME) -> str | None:
    if sys.platform == "darwin":
        p = launch_agent_path()
        return str(p) if p.exists() else None
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_READ) as k:
            return winreg.QueryValueEx(k, name)[0]
    except OSError:
        return None


def launch_enabled() -> bool:
    return get_run_value() is not None


def set_launch(enabled: bool):
    if sys.platform == "darwin":
        p = launch_agent_path()
        if enabled:
            p.parent.mkdir(parents=True, exist_ok=True)
            (ROOT / "data").mkdir(exist_ok=True)
            p.write_bytes(launch_agent_plist())
        else:
            p.unlink(missing_ok=True)
        return
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
        if enabled:
            winreg.SetValueEx(k, RUN_NAME, 0, winreg.REG_SZ, launch_command())
        else:
            try:
                winreg.DeleteValue(k, RUN_NAME)
            except FileNotFoundError:
                pass


# ================================================================================================ onboarding tour
def _hotkey(app, name):
    try:
        return app.hotkey(name)
    except KeyError:
        return None


def _key_name(combo):
    from .ui.onboarding import pretty_key
    return pretty_key(combo) if combo else combo


def tour_steps(app) -> list[tuple[str, list]]:
    """A short spoken tour with drawings: (line, marks) pairs, using the live hotkey names."""
    ptt = _key_name(_hotkey(app, "push_to_talk") or "right ctrl")
    stop = _key_name(_hotkey(app, "stop") or "esc")
    dictation = _key_name(_hotkey(app, "dictation"))
    plugins = getattr(app, "plugins", {})
    steps = [
        ("Hi, I'm Merope. I live up here, in the notch at the top of your screen.",
         [{"type": "arrow", "x1": 500, "y1": 230, "x2": 500, "y2": 45}]),
        (f"Hold {ptt}, ask me anything, then let go. I can see your screen and point at things.",
         [{"type": "text", "x": 400, "y": 300, "text": f"hold {ptt} and talk"}]),
        ("Click the notch any time for the chat, models and settings.",
         [{"type": "ring", "x": 500, "y": 16, "r": 45}]),
    ]
    if "highlighter" in plugins:
        steps.append((f"To show me something, keep holding {ptt} and move the cursor over it while you talk.",
                      [{"type": "highlight", "x": 380, "y": 430, "w": 240, "h": 50}]))
    if dictation and "dictation" in plugins:
        steps.append((f"Hold {dictation} to dictate text into any app.",
                      [{"type": "text", "x": 400, "y": 520, "text": f"{dictation}: dictate"}]))
    steps.append((f"And press {stop} to stop me talking and clear my drawings. That's the tour.",
                  [{"type": "text", "x": 400, "y": 600, "text": f"{stop} = stop"}]))
    return steps


def run_tour(app):
    """Speak the short tour (Help's "Show me"). The first-run tour is the onboarding window: open_welcome()."""
    for text, marks in tour_steps(app):
        app.speak(text, marks=marks)


def open_welcome(app) -> bool:
    """Open the welcome tour window (any thread). False when the window isn't there yet."""
    shell = getattr(app, "shell", None)
    if shell is None or not hasattr(shell, "open_onboarding"):
        return False
    start = app.cfg.pop("onboarding_resume", None)   # back after a permissions restart
    if start:
        app.save_config()
    app.ui(shell.open_onboarding, start)
    return True


def _tour_when_ready(app, delay_s=TOUR_DELAY_S, sleep=time.sleep, tries=600):
    """First run: wait for a calm moment (idle, no fullscreen app, no call), then open the welcome tour."""
    from .proactive import quiet_reason
    sleep(delay_s)
    for _ in range(tries):  # wait up to ~10 min for a calm moment
        if app.cfg.get("onboarding_done"):
            return False
        try:
            if not quiet_reason(app, meeting=True) and open_welcome(app):
                print("[extras] welcome tour", flush=True)
                return True
        except Exception:  # noqa: BLE001
            traceback.print_exc()
        sleep(1)
    return False


# ================================================================================================ tour reminder
def plan_reminder(now: dt.datetime) -> dt.datetime | None:
    """When to remind about a skipped tour: ~2 h later, at the latest 20:30, never less than 15 min from now.
    None when the day is too far gone."""
    latest = now.replace(hour=REMINDER_LATEST.hour, minute=REMINDER_LATEST.minute, second=0, microsecond=0)
    due = min(now + dt.timedelta(seconds=REMINDER_DELAY_S), latest)
    if due < now + dt.timedelta(minutes=15):
        return None
    return due


def reminder_marks() -> list[dict]:
    return [{"type": "button", "x": 500, "y": 150, "text": "Take the tour", "action": "tour", "value": "welcome"}]


def schedule_tour_reminder(app, now: dt.datetime | None = None, start: bool = True):
    """Remember one reminder for later today (survives a restart that day) and start its waiting thread."""
    now = now or dt.datetime.now()
    due = plan_reminder(now)
    if due is None:
        return None
    app.cfg["tour_reminder"] = {"day": now.date().isoformat(), "due": due.timestamp(), "sent": False}
    try:
        app.save_config()
    except Exception:  # noqa: BLE001
        traceback.print_exc()
    if start:
        threading.Thread(target=remind_when_due, args=(app,), daemon=True, name="tour-reminder").start()
    return due


def cancel_tour_reminder(app):
    if app.cfg.pop("tour_reminder", None) is not None:
        try:
            app.save_config()
        except Exception:  # noqa: BLE001
            pass


def reminder_pending(app, now: dt.datetime | None = None) -> bool:
    r = app.cfg.get("tour_reminder")
    now = now or dt.datetime.now()
    return bool(isinstance(r, dict) and not r.get("sent") and r.get("day") == now.date().isoformat())


def remind_when_due(app, sleep=time.sleep, clock=dt.datetime.now, max_loops=100000) -> bool:
    """Wait until the reminder is due and Merope may speak (proactive.quiet_reason), say it once. False when it was
    cancelled, already sent, or the day ran out."""
    from .proactive import quiet_reason
    for _ in range(max_loops):
        now = clock()
        if not reminder_pending(app, now):
            return False
        wait = app.cfg["tour_reminder"]["due"] - now.timestamp()
        if wait > 0:
            sleep(min(60.0, wait))
            continue
        if now.time() >= REMINDER_GIVE_UP:
            return False
        try:
            quiet = quiet_reason(app)
        except Exception:  # noqa: BLE001
            quiet = None
        if quiet:
            sleep(30.0)
            continue
        app.cfg["tour_reminder"]["sent"] = True
        try:
            app.save_config()
        except Exception:  # noqa: BLE001
            pass
        print("[extras] tour reminder", flush=True)
        app.speak(REMINDER_LINE, marks=reminder_marks())
        return True
    return False


def handle_button(app, ev: dict):
    """The reminder's "Take the tour" button."""
    if ev.get("event") == "button" and ev.get("action") == "tour":
        cancel_tour_reminder(app)
        open_welcome(app)


# ================================================================================================ General settings
def general_schema(app) -> list:
    """Interim General settings page (builder B owns the final Settings pages)."""
    return [
        {"title": "Startup", "rows": [
            {"type": "toggle", "icon": "power", "title": "Launch at login", "subtitle": "Start Merope when you sign in to " + ("your Mac" if sys.platform == "darwin" else "Windows"),
             "get": "launchEnabled", "set": "setLaunch"},
            {"type": "toggle", "icon": "pause", "title": "Pause listening", "subtitle": "Ignore the talk key until you turn this off",
             "get": "paused", "set": "setPaused"},
            {"type": "button", "icon": "play", "title": "Replay the welcome tour",
             "subtitle": "A few short steps: your colour, mic, speakers, talking, typing and dictation",
             "label": "Replay", "action": "replayTour"},
        ]},
        {"title": "Proactive", "rows": [
            {"type": "toggle", "key": "proactive.morning", "default": True, "icon": "bolt", "title": "Morning greeting",
             "subtitle": "Once a day, on your first moment at the PC"},
            {"type": "toggle", "key": "chat.next_steps", "default": False, "icon": "chat", "title": "Suggest next steps",
             "subtitle": "A few follow-up questions after each answer, as pills you can click"},
            {"type": "text", "key": "proactive.ics_url", "icon": "calendar", "title": "Calendar feed",
             "subtitle": "A private iCal link. Merope speaks 2 minutes before each meeting",
             "placeholder": "https://…/calendar.ics"},
            {"type": "number", "key": "proactive.checkin_minutes", "default": 0, "min": 0, "max": 600,
             "suffix": "min", "icon": "clock", "title": "Idle check-in", "subtitle": "After this many idle minutes; 0 turns it off"},
        ]},
        {"title": "Display", "rows": [
            {"type": "toggle", "key": "ui.capturable", "default": True, "icon": "eye", "title": "Show in screen recordings",
             "subtitle": "Merope's windows are hidden from screenshots and recordings unless this is on (on by default so you can screenshot me)"},
            {"type": "toggle", "key": "ui.show_in_taskbar", "default": True, "icon": "open", "title": "Show in taskbar",
             "subtitle": "A taskbar button while the Merope window is open"},
            {"type": "toggle", "key": "ui.reduce_motion", "default": False, "icon": "restore", "title": "Reduce motion",
             "subtitle": "Fades instead of springs and flights"},
        ]},
        {"title": "About", "rows": [
            {"type": "button", "icon": "about", "title": "Merope " + _version(),
             "subtitle": "She updates herself; opening a newer Merope.app also updates her",
             "label": "What's new", "action": "page:help"},
            {"type": "button", "icon": "delete", "title": "Uninstall Merope",
             "subtitle": "Removes the app, her files, the login item and her permissions (asks first)",
             "label": "Uninstall", "action": "uninstall"},
        ]},
    ]


def _version() -> str:
    try:
        return "v" + (ROOT / "VERSION").read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def _general_backend(app):
    from PySide6.QtCore import QObject, Slot

    class GeneralBackend(QObject):
        @Slot()
        def uninstall(self):
            from . import uninstall as un
            un.start(app)

        @Slot(result=bool)
        def launchEnabled(self):  # noqa: N802
            return launch_enabled()

        @Slot(bool)
        def setLaunch(self, on):  # noqa: N802
            try:
                set_launch(bool(on))
                app.bridge.toast("Merope will start when you sign in." if launch_enabled()
                                 else "Merope won't start at sign-in.", "info")
            except OSError as e:
                app.bridge.toast(f"Couldn't change the startup entry: {e}", "danger")
            app.config_bridge.notify("ui.launch")

        @Slot(result=bool)
        def paused(self):
            return bool(getattr(app, "paused", False))

        @Slot(bool)
        def setPaused(self, on):  # noqa: N802
            threading.Thread(target=app.set_paused, args=(bool(on),), daemon=True).start()
            app.config_bridge.notify("ui.paused")

    return GeneralBackend()


def register_ui(app):
    app.add_settings_page("general", "General", "Startup, proactive help and display",
                          schema=general_schema(app), backend=_general_backend, icon="settings")

    def refetch(key):
        from . import proactive
        if getattr(proactive, "_runner", None):
            proactive._runner.refetch()
    app.config_bridge.add_hook("proactive.ics_url", refetch)


# ================================================================================================ plugin
def setup(app):
    register_ui(app)
    if sys.platform == "darwin":
        try:
            if refresh_launch_agent():
                print("[login] launch-at-login now opens " + (ROOT / "data" / "app-path").read_text().strip(), flush=True)
        except Exception:  # noqa: BLE001
            traceback.print_exc()
    try:
        app.on_fx_event(lambda ev: handle_button(app, ev))
    except Exception:  # noqa: BLE001
        traceback.print_exc()
    if not app.cfg.get("onboarding_done") and getattr(app, "need_mic", True):
        threading.Thread(target=_tour_when_ready, args=(app,), daemon=True, name="onboarding").start()
    elif reminder_pending(app):
        threading.Thread(target=remind_when_due, args=(app,), daemon=True, name="tour-reminder").start()
