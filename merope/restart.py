"""Clean restarts: one Merope at a time, and jobs that were running survive a self-restart.

  python -m merope.restart     what a job runs to restart Merope: saves the state, stops the old instance with all
                               its helper processes, starts a fresh one (only then is nothing left to ghost).
  claim_instance()             first thing in main(): stops any other Merope (stale or duplicate) and holds a lock.
  save_state(...)              data/restart_state.json: running/queued jobs and the interrupted conversation turn.
  resume(app, jm)              at startup: re-queues the jobs listed there and posts one short note.

Why ghosts happened: the venv's pythonw.exe is a small launcher that starts the real python as its child. Killing
only one of the two (or only the main process) left the overlay process (merope.fx) and its windows behind.
Everything here kills whole process trees.
"""
import json
import os
import subprocess
import sys
import time

from .config import ROOT

DATA = ROOT / "data"
STATE = DATA / "restart_state.json"
USER_QUIT = DATA / "user-quit"     # touched when the user quits (Dock, menu, tray): a pending restart must not relaunch


def mark_user_quit() -> None:
    try:
        DATA.mkdir(parents=True, exist_ok=True)
        USER_QUIT.write_text(str(time.time()), encoding="utf-8")
    except OSError:
        pass


def user_quit_since(t: float) -> bool:
    try:
        return float(USER_QUIT.read_text(encoding="utf-8").strip() or 0) >= t
    except (OSError, ValueError):
        return False
LOCK = DATA / "merope.lock"
MARKERS = ("merope.main", "merope.fx")
MAX_RESUMES = 2          # a job that keeps restarting Merope is not resumed forever
STATE_MAX_AGE_S = 600    # a leftover state file older than this is ignored
_lock_fh = None


def _psutil():
    import psutil
    return psutil


def _is_merope(p) -> bool:
    try:
        cl = " ".join(p.cmdline())
        name = p.name().lower()
        if sys.platform != "win32":   # macOS: python3, python3.11, Python (the framework build)
            from .mac_identity import is_host_process   # or Python inside Merope.app's host (named Merope)
            if is_host_process(p.name(), _exe(p), p.cmdline()):
                return True
            return name.startswith("python") and any(m in cl for m in MARKERS)
        return name in ("python.exe", "pythonw.exe") and any(m in cl for m in MARKERS)
    except Exception:  # noqa: BLE001
        return False


def _exe(p) -> str:
    try:
        return p.exe() or ""
    except Exception:  # noqa: BLE001
        return ""


def other_instances() -> list:
    """Merope processes (main, overlay, and their launcher stubs) that are not this one or part of its own chain."""
    ps = _psutil()
    me = ps.Process()
    mine = {me.pid} | {a.pid for a in me.parents()}
    try:
        mine |= {c.pid for c in me.children(recursive=True)}
    except Exception:  # noqa: BLE001
        pass
    return [p for p in ps.process_iter() if p.pid not in mine and _is_merope(p)]


def kill_tree(procs, wait=5.0):
    ps = _psutil()
    todo = {}
    for p in procs:
        try:
            for c in p.children(recursive=True):
                todo[c.pid] = c
            todo[p.pid] = p
        except Exception:  # noqa: BLE001
            pass
    for p in todo.values():
        try:
            p.kill()
        except Exception:  # noqa: BLE001
            pass
    ps.wait_procs(list(todo.values()), timeout=wait)
    return len(todo)


def claim_instance():
    """Take over from any older Merope: kill it (whole trees), then hold data/merope.lock for our lifetime."""
    global _lock_fh
    n = kill_tree(other_instances())
    if n:
        print(f"[restart] stopped {n} stale Merope process(es)", flush=True)
    DATA.mkdir(parents=True, exist_ok=True)
    if sys.platform == "win32":
        import msvcrt

        def lock(fh):
            msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
    else:   # macOS: an advisory flock, released by the OS when the process ends
        import fcntl

        def lock(fh):
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    for _ in range(20):
        fh = open(LOCK, "a+")
        try:
            lock(fh)
            fh.seek(0)
            fh.truncate()
            fh.write(str(os.getpid()))
            fh.flush()
            _lock_fh = fh
            return True
        except OSError:
            fh.close()
            time.sleep(0.5)
            kill_tree(other_instances())
    print("[restart] another Merope holds the lock; exiting", flush=True)
    sys.exit(0)


# ----------------------------------------------------------------------------------------------- state
def _jobs_on_disk() -> list[dict]:
    try:
        jobs = json.loads((DATA / "jobs" / "jobs.json").read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return []
    return [j for j in jobs if j.get("state") in ("Working", "Queued") and not j.get("archived")]


def _last_turn() -> dict:
    """The newest chat's last message from the user and whether Merope had answered it."""
    try:
        files = sorted((DATA / "chats").glob("*.json"), key=lambda f: f.stat().st_mtime)
        chat = json.loads(files[-1].read_text(encoding="utf-8"))
        msgs = chat.get("messages", [])
        idx = max(i for i, m in enumerate(msgs) if m.get("role") == "user")
        answered = any(m.get("role") in ("assistant", "merope") and m.get("text") for m in msgs[idx + 1:])
        return {"chat": files[-1].stem, "user": msgs[idx].get("text", "")[:500], "answered": answered}
    except Exception:  # noqa: BLE001
        return {}


def save_state(reason="restart", jobs=None) -> dict:
    jobs = _jobs_on_disk() if jobs is None else jobs
    st = {"time": time.time(), "reason": reason, "turn": _last_turn(),
          "jobs": [{"id": j["id"], "title": j.get("title", ""), "state": j.get("state"),
                    "detail": j.get("detail", ""), "session_id": j.get("session_id"),
                    "resumed": int(j.get("resumed", 0))} for j in jobs]}
    DATA.mkdir(parents=True, exist_ok=True)
    tmp = STATE.with_suffix(".tmp")
    tmp.write_text(json.dumps(st, indent=1), encoding="utf-8")
    os.replace(tmp, STATE)
    return st


def load_state() -> dict | None:
    """Read and remove the state file (None if absent, unreadable or stale)."""
    try:
        st = json.loads(STATE.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return None
    try:
        STATE.unlink()
    except OSError:
        pass
    return st if time.time() - float(st.get("time", 0)) < STATE_MAX_AGE_S else None


def resume(app, jm, st: dict | None = None) -> list[str]:
    """Re-queue the jobs that were cut off by a restart (JobManager already marked them Stopped) and post a note."""
    st = st or load_state()
    if not st:
        return []
    titles = []
    for rec in st.get("jobs", []):
        job = jm.store.get(rec["id"])
        if not job or job.get("state") not in ("Stopped", "Working", "Queued"):
            continue
        n = int(job.get("resumed", 0))
        if n >= MAX_RESUMES:
            continue
        jm.store.update(job["id"], resumed=n + 1)
        if jm.retry(job["id"]).startswith("ok"):
            titles.append(job.get("title") or job["id"])
    turn = st.get("turn") or {}
    if titles:
        note = "Merope restarted and picked up " + ", ".join(f"'{t}'" for t in titles) + " where it left off."
    else:
        note = "Merope restarted."
    if turn.get("user") and not turn.get("answered"):
        note += f" Your last request was cut off: \"{turn['user'][:80]}\"."
    try:
        app.log("sys", note)
    except Exception:  # noqa: BLE001
        pass
    return titles


# ----------------------------------------------------------------------------------------------- CLI
DETACHED = 0x08000000 | 0x00000008 | 0x00000200   # no window, detached, own process group
# POSIX Popen refuses creationflags: the helper gets its own session instead
_DETACH = {"creationflags": DETACHED} if sys.platform == "win32" else {"start_new_session": True}


def _mac_app_path() -> str:
    """The Merope.app the launcher recorded (macOS only; never a translocated copy, never a missing app)."""
    if sys.platform != "darwin":
        return ""
    try:
        p = (DATA / "app-path").read_text(encoding="utf-8").strip()
    except OSError:
        return ""
    return p if p and "/AppTranslocation/" not in p and os.path.isdir(p) else ""


def restart_now():
    """Save the state and hand over to a detached helper (this may run inside a Merope job, which dies with Merope)."""
    st = save_state("self-restart")
    from .mac_identity import python_cmd   # Mac: through Merope.app's host, keeping her identity
    subprocess.Popen(python_cmd() + ["-m", "merope.restart", "--finish"], cwd=ROOT, **_DETACH,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True)
    print(f"restarting Merope; {len(st['jobs'])} job(s) saved for resume")


def finish():
    """The detached helper: once its caller is gone, stop every Merope process tree and start a fresh Merope."""
    ps = _psutil()
    started = time.time() - 5.0   # a quit just before the hand-over counts too
    time.sleep(1.5)
    from . import pending
    pending.wait_until_quiet()   # never cut the user off mid-sentence
    me = ps.Process().pid
    kill_tree([p for p in ps.process_iter() if p.pid != me and _is_merope(p)])
    if user_quit_since(started):  # the user quit while a restart (an update) was pending: stay closed
        return
    app_path = _mac_app_path()
    if app_path:   # macOS: start through Merope.app, so she keeps her permissions and her Dock identity
        subprocess.Popen(["/usr/bin/open", "-g", "-a", app_path], **_DETACH, stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True)
        return
    exe = ROOT / ".venv" / "Scripts" / "pythonw.exe"
    if sys.platform != "win32":
        exe = ROOT / ".venv" / "bin" / "python"
        exe = exe if exe.exists() else sys.executable
    code = ("import os,sys;os.chdir(r'%s');sys.path.insert(0,r'%s');os.makedirs('data',exist_ok=True);"
            "f=open('data/merope.log','a',buffering=1,encoding='utf-8');sys.stdout=sys.stderr=f;"
            "import runpy;runpy.run_module('merope.main',run_name='__main__',alter_sys=True)" % (ROOT, ROOT))
    subprocess.Popen([str(exe), "-c", code], cwd=ROOT, **_DETACH,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True)


if __name__ == "__main__":
    finish() if "--finish" in sys.argv else restart_now()
