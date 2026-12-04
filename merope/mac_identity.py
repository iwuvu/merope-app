"""Merope.app's identity on macOS: who macOS thinks is asking for Screen Recording, the microphone and the rest.

Merope.app's main executable is a small native host (packaging/mac/Host.swift). It runs Python *inside itself*
(`Merope -m merope.main`), so the process macOS asks about is Merope.app's own signed binary and every privacy list
shows "Merope", never "Python 3.12" (findings/16-mac-native.md §1). Child processes keep that identity only when they
are started through the host too, so:

  python_cmd()        the command that starts another Merope Python (overlay, restart helper, a sister's helper)
  mode()              "embedded" (Python inside the host), "child" (the host's child, no libpython found),
                      "python" (a bare Python: no Merope identity; the doctor says so), "" off macOS
  is_host_process()   restart.py's test for "a Merope process" now that her process is called Merope, not python
  quit_and_reopen()   the "Quit & Reopen" button: a detached helper waits until she has quit, then `open -n` the app
                      (Screen Recording and Input Monitoring only apply to a fresh start)

Everything here takes its inputs as arguments (env, executable, platform, popen) so the tests run on Windows.
"""
from __future__ import annotations

import os
import shlex
import subprocess
import sys

HOST_TAIL = "/Contents/MacOS/Merope"     # the host inside Merope.app
APP_SUFFIX = ".app" + HOST_TAIL
MARKERS = ("merope.main", "merope.fx")   # as restart.MARKERS: a restart helper is never killed as "a Merope"


def host_path(env=None, executable: str | None = None, exists=os.path.isfile) -> str:
    """Merope.app's host executable, or "" when this process wasn't started through Merope.app."""
    env = os.environ if env is None else env
    exe = sys.executable if executable is None else executable
    for cand in (env.get("MEROPE_HOST", ""), exe or ""):
        if cand and cand.endswith(APP_SUFFIX) and exists(cand):
            return cand
    return ""


def app_path(env=None, executable: str | None = None, exists=os.path.isfile) -> str:
    """The Merope.app bundle this process runs from ("" without the host)."""
    host = host_path(env, executable, exists)
    if host:
        return host[: -len(HOST_TAIL)]
    env = os.environ if env is None else env
    return env.get("MEROPE_APP", "") if str(env.get("MEROPE_APP", "")).endswith(".app") else ""


def mode(env=None, executable: str | None = None, sys_platform: str = sys.platform, exists=os.path.isfile) -> str:
    if sys_platform != "darwin":
        return ""
    env = os.environ if env is None else env
    if not host_path(env, executable, exists):
        return "python"
    m = env.get("MEROPE_HOST_MODE", "")
    return m if m in ("embedded", "child") else "embedded"


def python_cmd(env=None, executable: str | None = None, sys_platform: str = sys.platform,
               exists=os.path.isfile) -> list[str]:
    """How to start another Python of Merope's: through the host on a Mac (same identity for macOS privacy),
    sys.executable everywhere else."""
    exe = sys.executable if executable is None else executable
    if sys_platform == "darwin":
        host = host_path(env, exe, exists)
        if host:
            return [host]
    return [exe]


def embedded_args(args: list[str]) -> list[str]:
    """The interpreter options the host passes to its embedded Python (mirror of Host.swift embeddedArgs): -E is
    dropped and -I becomes -s -P, because the embedded interpreter needs PYTHONHOME / PYTHONPATH."""
    out, i = [], 0
    while i < len(args):
        s = args[i]
        if s in ("-m", "-c", "-", "--") or not s.startswith("-") or len(s) < 2:
            return out + args[i:]
        if s.startswith("--"):
            out.append(s)
            if s == "--check-hash-based-pycs" and i + 1 < len(args):
                out.append(args[i + 1])
                i += 1
            i += 1
            continue
        if s[1] in "cmWX":
            if s[1] in "cm":
                return out + args[i:]
            out.append(s)
            if len(s) == 2 and i + 1 < len(args):
                out.append(args[i + 1])
                i += 1
            i += 1
            continue
        flags = "".join("sP" if ch == "I" else ch for ch in s[1:] if ch != "E")
        if flags:
            out.append("-" + flags)
        i += 1
    return out


def is_host_process(name: str, exe: str, cmdline: list[str]) -> bool:
    """A Merope Python running inside Merope.app's host (`.../Merope.app/Contents/MacOS/Merope -m merope.main`)."""
    first = cmdline[0] if cmdline else ""
    if not ((exe or "").endswith(APP_SUFFIX) or first.endswith(APP_SUFFIX) or name == "Merope"):
        return False
    line = " ".join(cmdline)
    return any(m in line for m in MARKERS)


# ------------------------------------------------------------------------------------------------ quit & reopen
def relaunch_script(app: str, pids: list[int], wait_s: float = 20.0) -> str:
    """sh script: wait until every pid has gone (at most wait_s), then open a NEW instance of the app. `open -n`
    because a Merope that is still on its way out would otherwise only be brought to the front."""
    steps = max(1, int(wait_s / 0.25))
    alive = " || ".join(f"kill -0 {int(p)} 2>/dev/null" for p in pids) or "false"
    return (f"i=0; while {{ {alive}; }} && [ $i -lt {steps} ]; do sleep 0.25; i=$((i+1)); done; "
            f"sleep 0.5; /usr/bin/open -n {shlex.quote(app)}")


def quit_and_reopen(app_obj=None, app: str | None = None, pids: list[int] | None = None, popen=subprocess.Popen,
                    quit_fn=None) -> bool:
    """Start the detached relaunch helper, then quit Merope (app_obj.quit on the GUI thread). False (and no quit)
    when there is no Merope.app to reopen."""
    app = app if app is not None else app_path()
    if not app:
        return False
    if pids is None:
        pids = [os.getpid()]
        if os.environ.get("MEROPE_HOST_MODE") == "child":
            pids.append(os.getppid())   # the host waits for us; it must be gone too
    popen(["/bin/sh", "-c", relaunch_script(app, pids)], start_new_session=True, stdin=subprocess.DEVNULL,
          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True)
    if quit_fn is None and app_obj is not None:
        def quit_fn():
            app_obj.ui(app_obj.quit) if hasattr(app_obj, "ui") else app_obj.quit()
    if quit_fn is not None:
        quit_fn()
    return True
