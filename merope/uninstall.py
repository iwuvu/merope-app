"""Settings > General > Uninstall Merope.

macOS: asks (Cancel / Keep my chats / Remove everything), then a detached script, once Merope has quit, stops every
Merope process, removes the launch-at-login agent, resets her privacy permissions, deletes
~/Library/Application Support/Merope (or everything but data/, config.json and secrets.bin) and moves Merope.app
to the Trash.
Windows: runs the installer's uninstaller (unins000.exe) when she was installed with it, else opens
Settings > Apps.
"""
from __future__ import annotations

import os
import shlex
import subprocess
import sys
import tempfile
import threading
import traceback
from pathlib import Path

from .config import ROOT

BUNDLE_ID = "com.iwuvu.merope"
AGENT = Path.home() / "Library" / "LaunchAgents" / "com.merope.app.plist"
KEEP = ("data", "config.json", "secrets.bin")


def app_bundle(root: Path = ROOT) -> str | None:
    try:
        p = (root / "data" / "app-path").read_text(encoding="utf-8").strip()
    except OSError:
        return None
    return p if p.endswith(".app") and "/AppTranslocation/" not in p else None


def mac_script(home: str, app_path: str | None, keep_data: bool, agent: str = str(AGENT),
               bundle_id: str = BUNDLE_ID) -> str:
    q = shlex.quote
    lines = ["#!/bin/bash", "sleep 2",
             "pkill -f 'merope\\.(main|fx|restart)' 2>/dev/null; sleep 1",
             f"launchctl bootout gui/$(id -u) {q(agent)} 2>/dev/null",
             f"rm -f {q(agent)}",
             f"tccutil reset All {q(bundle_id)} >/dev/null 2>&1"]
    if keep_data:
        keep = " ".join(f"! -name {q(k)}" for k in KEEP)
        lines.append(f"find {q(home)} -mindepth 1 -maxdepth 1 {keep} -exec rm -rf {{}} +")
    else:
        lines.append(f"rm -rf {q(home)}")
    if app_path:
        lines.append("osascript -e 'on run argv' -e 'tell application \"Finder\" to delete (POSIX file (item 1 of argv) "
                     f"as alias)' -e 'end run' {q(app_path)} >/dev/null 2>&1 || rm -rf {q(app_path)}")
    lines.append('rm -f "$0"')
    return "\n".join(lines) + "\n"


def _ask_mac() -> str:
    script = ('display dialog "Uninstall Merope?\\n\\nThis removes the app, her files, the login item and her '
              'permissions. Keep my chats keeps your chats, memory and settings for a later reinstall." '
              'with title "Merope" buttons {"Cancel", "Keep my chats", "Remove everything"} '
              'default button "Cancel" with icon caution')
    r = subprocess.run(["osascript", "-e", script, "-e", "button returned of result"], capture_output=True, text=True)
    return (r.stdout or "").strip() or "Cancel"


def uninstall(app) -> str:
    if sys.platform == "darwin":
        choice = _ask_mac()
        if choice not in ("Keep my chats", "Remove everything"):
            return "Cancelled"
        fd, path = tempfile.mkstemp(prefix="merope-uninstall-", suffix=".sh")
        with os.fdopen(fd, "w") as f:
            f.write(mac_script(str(ROOT), app_bundle(), choice == "Keep my chats"))
        subprocess.Popen(["/bin/bash", path], start_new_session=True, stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True)
        try:
            from . import restart
            restart.mark_user_quit()
        except Exception:  # noqa: BLE001
            pass
        app.ui(app.quit)
        return "Uninstalling"
    if sys.platform == "win32":
        unins = next(iter(sorted(ROOT.glob("unins*.exe"))), None)
        if unins is not None:
            subprocess.Popen([str(unins)], cwd=str(ROOT))
            return "Opened the uninstaller"
        os.startfile("ms-settings:appsfeatures")  # noqa: S606
        return "Opened Settings > Apps: find Merope there"
    return "Delete Merope's folder to uninstall: " + str(ROOT)


def start(app) -> None:
    def run():
        try:
            msg = uninstall(app)
            if msg != "Uninstalling":
                app.ui(app.bridge.toast, msg, "info")
        except Exception as e:  # noqa: BLE001
            traceback.print_exc()
            app.ui(app.bridge.toast, f"Couldn't uninstall: {e}", "danger")
    threading.Thread(target=run, daemon=True, name="uninstall").start()
