"""Agent computers: sisters work on their own computer, so a job never takes the user's screen and mouse.

Boxes: `host` (this PC, today's behaviour, the default and the fallback) and any number of paired Linux machines on
the LAN (`linux`: the owner's Ubuntu box now, more Linux VMs later), each running merope/box_agent.

    base.py      the Box interface and HostBox          linux.py     LinuxBox + RemoteProc (a job inside a box)
    client.py    HTTPS to a box, pinned certificate     brief.py     the PC's command line -> a box brief
    pick.py      which box a job wants (router step)    relay.py     the box screen on 127.0.0.1 for the viewer
    registry.py  the paired boxes, pairing, hand-offs   ui.py        Settings > Helpers > Where agents work, tool

How a job gets there (two small hooks in jobs.py): JobManager.run asks `spawn` before starting the CLI. A job that
wants a box (tiers/router.box_step -> pick.wanted) runs there if the box is ready; if it isn't, Merope says so and
asks to run it on this PC instead (never a silent fall back); "no" leaves the job failed with a retry. After the
run, `after_run` copies the output files back and marks a run the box lost as "uncertain" (never replayed).
Desktop-app jobs (WhatsApp, Teams, Office) and Merope's own changes stay on this PC.
"""
from __future__ import annotations

import threading
import traceback
from pathlib import Path

from . import brief as B
from .base import Box, BoxStatus, HostBox  # noqa: F401  (the interface, for callers)
from .linux import LinuxBox, RemoteProc, uncertain_text  # noqa: F401
from .registry import Registry

_reg: Registry | None = None


def get(app=None) -> Registry | None:
    if app is not None:
        r = getattr(app, "boxes", None)
        if isinstance(r, Registry):
            return r
    return _reg


class FailedProc:
    """A run that never started (the box was down and the user kept it off this PC): ends at once, with a reason
    jobs.py shows as the job's error."""
    remote = True
    pid = None

    def __init__(self, why: str, stderr=None):
        self.returncode = 1
        self.stdin = None
        self.stdout = iter(())
        if stderr is not None:
            try:
                stderr.write(why + "\n")
                stderr.flush()
            except (OSError, ValueError):
                pass

    def poll(self):
        return 1

    def wait(self, timeout=None):
        return 1

    def kill(self):
        return None

    terminate = kill


# ------------------------------------------------------------------------------------------- the jobs.py hooks
def spawn(mgr, job: dict, cmd: list, *, folder, live: bool, stderr=None):
    """None = run on this PC as always. Else a RemoteProc on a Linux box, or a FailedProc when the box is down and
    the user said no to running it here."""
    reg = get(getattr(mgr, "app", None))
    if reg is None or not job:
        return None
    jid = job["id"]
    chosen = job.get("box")
    if chosen == "host":
        return None
    from ..tiers.router import box_step
    names = [chosen] if chosen and reg.entry(chosen) else box_step(job, mgr.app.cfg)
    if not names:
        mgr.store.update(jid, box="host", where="pc")
        return None
    down = []
    for name in names:
        box = reg.get(name)
        st = box.status(fresh=True)
        if not st.ready:
            down.append((name, st.detail))
            continue
        try:
            b = B.from_command(cmd, str(folder))
            b.update(title=job.get("title", ""), sister=job.get("agent", ""))
            b["files"] = _files_in(Path(folder))
            p = box.run_job(b, stderr=stderr, host_folder=str(folder), on_event=reg.on_event, host_job=jid,
                            lease_s=reg.lease_s())
        except Exception as e:  # noqa: BLE001
            traceback.print_exc()
            down.append((name, str(e)[:160]))
            continue
        mgr.store.update(jid, box=name, where="linux", box_job=p.job)
        reg.changed()
        return p
    return _ask_this_pc(mgr, job, down, stderr)


def _ask_this_pc(mgr, job, down, stderr):
    """The box it wanted is down: say so, and run here only if the user says yes."""
    name, why = down[0] if down else ("the Linux box", "it isn't paired")
    title = job.get("title") or "this job"
    line = f"The Linux box {name} isn't ready ({why})."
    try:
        mgr.app.log("sys", f"{line} Asking before running '{title}' on this PC.")
    except Exception:  # noqa: BLE001
        pass
    verdict = "deny"
    try:
        verdict = mgr.app.consent(f"Run '{title}' on this PC instead?",
                                  f"{line}\nI can run it on this PC instead. It may use your screen and browser "
                                  "while it works.\nOr say no, and retry it from Jobs once the box is back.",
                                  allow_label="Run on this PC", can_always=False)
    except Exception:  # noqa: BLE001
        traceback.print_exc()
    if verdict in ("allow", "always"):
        mgr.store.update(job["id"], box="host", where="pc")
        return None
    return FailedProc(f"{line} It stayed off this PC as you asked; retry it from Jobs when the box is back.",
                      stderr)


def _files_in(folder: Path, limit: int = 20 * 1024 * 1024) -> list:
    """Files the job was given in its input/ folder go with it (small ones only)."""
    import base64
    src = folder / "input"
    out, total = [], 0
    for p in sorted(src.iterdir()) if src.is_dir() else []:
        if p.is_file():
            total += p.stat().st_size
            if total > limit:
                break
            out.append({"name": p.name, "b64": base64.b64encode(p.read_bytes()).decode("ascii")})
    return out


def after_run(mgr, jid: str, p) -> None:
    """After jobs.py finished a run: output files come home; a run the box lost becomes "uncertain"."""
    if not isinstance(p, RemoteProc):
        return
    reg = get(getattr(mgr, "app", None))
    job = mgr.store.get(jid) or {}
    try:
        got = p.fetch_files(Path(job.get("folder", ".")) / "output") if not p.uncertain else []
        if got:
            mgr.store.update(jid, box_files=got[:50])
    except Exception:  # noqa: BLE001
        traceback.print_exc()
    if p.uncertain:
        text = uncertain_text(p.uncertain)
        mgr.store.update(jid, state="Failed", stop_reason="uncertain", retryable=False, error=text,
                         detail="Uncertain: check before running it again")
        try:
            mgr.app.log("sys", f"Job '{job.get('title', jid)}': {text}")
            mgr.changed(mgr.store.get(jid))
        except Exception:  # noqa: BLE001
            traceback.print_exc()
    if reg is not None:
        box = reg.get(job.get("box") or "")
        if isinstance(box, LinuxBox):
            box.forget(jid)
        reg.changed()


# ------------------------------------------------------------------------------------------- the doctor
def doctor_checks(app) -> list:
    """One doctor row per paired box: (id, title, subtitle, fn(app) -> row dict)."""
    reg = get(app)
    names = reg.names() if reg is not None else [b.get("name") for b in ((getattr(app, "cfg", {}) or {})
                                                                         .get("boxes") or {}).get("list") or []]
    if not names:
        return []
    rows = []
    for n in names:
        def check(app, n=n):
            r = get(app)
            if r is None:
                return {"state": "skip", "detail": "Agent computers are off"}
            b = r.get(n)
            st = b.status(fresh=True)
            e = r.entry(n) or {}
            if st.ready:
                return {"state": "ok" if e.get("use", True) else "warn",
                        "detail": st.detail + ("" if e.get("use", True) else " (agents are off here)")}
            return {"state": "fail", "detail": st.detail, "fix": "open_boxes", "fixLabel": "Open settings"}
        rows.append((f"box_{n}", f"Agent computer: {n}", "A Linux box where sisters work without your screen",
                     check))
    return rows


# ------------------------------------------------------------------------------------------- plugin
def setup(app):
    global _reg

    def opener(name: str) -> bool:
        try:
            from .. import web_shell
            return web_shell.take(app, "box")
        except Exception:  # noqa: BLE001
            return False

    reg = _reg = Registry(app, open_viewer=opener)
    app.boxes = reg
    reg.cfg["status"] = reg.status_text() if not reg.names() else "Checking…"
    from . import ui
    ui.register(app, reg)
    if reg.names():
        threading.Thread(target=reg.changed, daemon=True, name="boxes-first-look").start()


def shutdown(app):
    r = get(app)
    if r is not None:
        r.shutdown()
