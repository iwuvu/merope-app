"""A paired Linux machine on the LAN (the owner's Ubuntu box today, more Linux VMs later), and a job running on it.

RemoteProc looks like the subprocess.Popen jobs.py already drives (stdout lines, stdin writes, poll/wait/kill), so
the job loop, the live approval cards, the never-list, permits, the watchdog and the result parsing are exactly the
ones used on this PC: every permission question the CLI asks inside the box comes back here as a control request
and is answered here.

Lease and fence: the run is created with a lease (default 60 s), renewed every 20 s with its fencing token. If the
box answers "stale fence" (someone took the job over) or can't be reached for longer than the lease, this side stops
using it and the run ends as "uncertain": steps may have happened, and nothing is replayed on its own.
"""
from __future__ import annotations

import json
import threading
import time
import traceback
from pathlib import Path

from . import brief as B
from .base import Box, BoxStatus
from .client import BoxClient, BoxError, StaleFence, Unreachable

STATUS_TTL_S = 10.0
UNCERTAIN_TEXT = {
    "box_restarted": "The Linux box restarted while this job was running.",
    "lease_expired": "The Linux box lost touch with Merope while this job was running.",
    "lease_lost": "Another Merope took over this job on the Linux box.",
    "box_unreachable": "The Linux box stopped answering while this job was running.",
}
UNCERTAIN_TAIL = (" Some steps may already have happened (a form sent, a post made), so I won't run it again on my "
                  "own. Check the result first; then ask me again if it still needs doing.")


def uncertain_text(reason: str) -> str:
    return UNCERTAIN_TEXT.get(reason, "This job on the Linux box was cut off.") + UNCERTAIN_TAIL


class _Stdin:
    """stdin of a RemoteProc: each complete line goes to the box (the PC folder path swapped for the box's)."""

    def __init__(self, proc: RemoteProc):
        self.proc = proc
        self.buf = ""
        self.closed = False

    def write(self, text: str):
        if self.closed:
            raise ValueError("I/O operation on closed file")
        self.buf += text
        while "\n" in self.buf:
            line, self.buf = self.buf.split("\n", 1)
            if line.strip():
                self.proc._send_line(line)
        return len(text)

    def flush(self):
        return None

    def close(self):
        if not self.closed:
            self.closed = True
            self.proc._close_input()


class RemoteProc:
    """A Claude Code run inside a box, shaped like subprocess.Popen for jobs.py."""
    remote = True
    pid = None

    def __init__(self, client: BoxClient, brief: dict, *, stderr=None, host_folder: str = "", on_event=None,
                 lease_s: float = 60.0, box_name: str = "", clock=time.monotonic, poll_wait: float = 15.0):
        self.client = client
        self.brief = brief
        self.stderr = stderr
        self.host_folder = host_folder
        self.on_event = on_event or (lambda ev: None)
        self.lease_s = float(lease_s)
        self.box_name = box_name
        self.clock = clock
        self.poll_wait = poll_wait
        self.job = ""
        self.fence = None
        self.returncode: int | None = None
        self.uncertain = ""
        self.since = 0
        self.handoff: dict | None = None
        self.paused = False
        self.stdin = _Stdin(self)
        self._done = threading.Event()
        self._lost = threading.Event()
        self._stopped = False
        self._last_ok = clock()
        self._gen = None

    # ------------------------------------------------------------------ start
    def start(self) -> RemoteProc:
        r = self.client.create(self.brief, self.lease_s)
        self.job, self.fence = r["job"], r["fence"]
        threading.Thread(target=self._renew_loop, daemon=True, name=f"box-lease-{self.job}").start()
        return self

    def _renew_loop(self):
        period = max(1.0, self.lease_s / 3.0)
        while not self._done.wait(period):
            try:
                self.client.renew(self.job, self.fence, self.lease_s)
                self._last_ok = self.clock()
            except StaleFence:
                self._lose("lease_lost")
                return
            except BoxError as e:
                if e.status == 409 or e.status == 404:
                    self._lose("lease_lost")
                    return
            except Exception:  # noqa: BLE001
                pass
            if self.clock() - self._last_ok > self.lease_s:
                self._lose("box_unreachable")
                return

    def _lose(self, reason: str):
        if not self.uncertain:
            self.uncertain = reason
        self._lost.set()

    # ------------------------------------------------------------------ stdin
    def _send_line(self, line: str):
        try:
            self.client.input(self.job, self.fence, B.mark_folder(line, self.host_folder))
        except StaleFence:
            self._lose("lease_lost")
            raise OSError("the box job has a new holder") from None
        except BoxError as e:
            raise OSError(str(e)) from None

    def _close_input(self):
        try:
            self.client.close_input(self.job, self.fence)
        except BoxError:
            pass

    # ------------------------------------------------------------------ stdout
    @property
    def stdout(self):
        if self._gen is None:
            self._gen = self._lines()
        return self._gen

    def _lines(self):
        while not self._lost.is_set():
            try:
                r = self.client.lines(self.job, self.since, wait=self.poll_wait)
                self._last_ok = self.clock()
            except Unreachable:
                if self.clock() - self._last_ok > self.lease_s:
                    self._lose("box_unreachable")
                    break
                time.sleep(1.0)
                continue
            except BoxError:
                self._lose("lease_lost")
                break
            for line in r.get("lines") or []:
                self._event(line)
                yield line + "\n"
            self.since = int(r.get("next") or self.since)
            state = r.get("state")
            if state in ("exited", "stopped", "uncertain", "failed"):
                if state == "uncertain":
                    self.uncertain = self.uncertain or str(r.get("reason") or "box_restarted")
                code = r.get("exit_code")
                self._end(0 if state == "exited" and code == 0 else (code if isinstance(code, int) and code else 1))
                return
        self._end(1)

    def _event(self, line: str):
        if '"box_event"' not in line:
            return
        try:
            ev = json.loads(line)
        except ValueError:
            return
        if not isinstance(ev, dict) or ev.get("type") != "box_event":
            return
        kind = ev.get("event")
        if kind == "handoff":
            self.handoff = ev if ev.get("state") == "begin" else None
        elif kind == "paused":
            self.paused = True
        elif kind == "resumed":
            self.paused = False
        elif kind == "uncertain":
            self.uncertain = self.uncertain or str(ev.get("reason") or "box_restarted")
        try:
            self.on_event(dict(ev, box=self.box_name, box_job=self.job))
        except Exception:  # noqa: BLE001
            traceback.print_exc()

    def _end(self, code: int):
        if self.returncode is not None:
            return
        if self.uncertain and self.stderr is not None:
            try:
                self.stderr.write(uncertain_text(self.uncertain) + "\n")
                self.stderr.flush()
            except (OSError, ValueError):
                pass
        self.returncode = int(code) if not self.uncertain else 1
        self.handoff = None
        self._done.set()

    # ------------------------------------------------------------------ Popen surface
    def poll(self):
        return self.returncode

    def wait(self, timeout=None):
        if not self._done.wait(timeout):
            import subprocess
            raise subprocess.TimeoutExpired("box job", timeout)
        return self.returncode

    def kill(self):
        if self._stopped or self.returncode is not None:
            return
        self._stopped = True
        try:
            self.client.stop(self.job, self.fence)
        except BoxError:
            pass

    terminate = kill

    def takeover(self, on: bool) -> dict:
        r = self.client.takeover(self.job, self.fence, on)
        self.paused = bool(r.get("paused"))
        return r

    def handoff_end(self, note: str = "") -> bool:
        return bool(self.client.handoff_end(self.job, self.fence, note).get("ok"))

    # ------------------------------------------------------------------ files out
    def fetch_files(self, dest: Path) -> list[str]:
        """Copy the run's output/ files into dest (the PC job's output folder). Never writes outside dest."""
        got = []
        dest = Path(dest).resolve()
        try:
            listing = self.client.files(self.job)
        except BoxError:
            return got
        for f in listing:
            rel = str(f.get("path") or "")
            target = (dest / rel).resolve()
            if dest not in target.parents:
                continue
            try:
                data = self.client.file(self.job, rel)
            except BoxError:
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
            got.append(rel)
        return got


class LinuxBox(Box):
    kind = "linux"
    poll_wait = 15.0

    def __init__(self, entry: dict, token: str, client_factory=None, clock=time.monotonic):
        super().__init__(str(entry["name"]))
        self.entry = dict(entry)
        self.token = token
        self.clock = clock
        self.client_factory = client_factory or (lambda e, tok: BoxClient(
            e["address"], int(e.get("port") or 8765), tok, e.get("fingerprint", "")))
        self._status: BoxStatus | None = None
        self._status_t = -1e9
        self.procs: dict[str, RemoteProc] = {}     # PC job id -> run on this box
        self.lock = threading.RLock()

    @property
    def client(self) -> BoxClient:
        return self.client_factory(self.entry, self.token)

    def status(self, fresh: bool = False) -> BoxStatus:
        if not fresh and self._status is not None and self.clock() - self._status_t < STATUS_TTL_S:
            return self._status
        st = self._probe()
        self._status, self._status_t = st, self.clock()
        return st

    def _probe(self) -> BoxStatus:
        if not self.token:
            return BoxStatus(self.name, "linux", False, "Not paired: pair it again in Settings")
        try:
            s = self.client.status()
        except BoxError as e:
            return BoxStatus(self.name, "linux", False, str(e))
        d = s.get("desktop") or {}
        jobs = (s.get("jobs") or {}).get("running") or []
        test = bool(d.get("test"))
        parts = {k: d.get(k) for k in ("display", "chrome", "vnc", "claude", "claude_signed_in")}
        missing = []
        if not test:
            if not d.get("claude"):
                missing.append("the Claude Code CLI isn't installed")
            elif not d.get("claude_signed_in"):
                missing.append("Claude Code isn't signed in on the box")
            if not d.get("chrome"):
                missing.append("Chrome isn't running")
            if not d.get("vnc"):
                missing.append("the screen viewer isn't running")
        ready = not missing or (missing == ["the screen viewer isn't running"])
        detail = "Ready" + (f", busy with {len(jobs)} job(s)" if jobs else "") if ready else \
            "Up, but " + "; ".join(missing)
        if ready and missing:
            detail += " (the screen viewer isn't running)"
        return BoxStatus(self.name, "linux", ready, detail, parts, busy=len(jobs))

    def run_job(self, brief: dict, *, stderr=None, host_folder: str = "", on_event=None, host_job: str = "",
                lease_s: float = 60.0):
        brief = dict(brief, host_job=host_job or brief.get("host_job"))
        p = RemoteProc(self.client, brief, stderr=stderr, host_folder=host_folder, on_event=on_event,
                       lease_s=lease_s, box_name=self.name, poll_wait=self.poll_wait).start()
        with self.lock:
            self.procs[host_job or p.job] = p
        return p

    def forget(self, host_job: str):
        with self.lock:
            self.procs.pop(host_job, None)

    def active(self) -> RemoteProc | None:
        """The run the user would be taking over: one waiting for a hand-off first, else the newest running."""
        with self.lock:
            live = [p for p in self.procs.values() if p.returncode is None]
        hand = [p for p in live if p.handoff]
        return (hand or live or [None])[-1]

    def screen(self) -> dict | None:
        try:
            s = self.client.screen()
        except BoxError:
            return None
        return s if s.get("ready") else None

    def takeover(self, on: bool) -> dict:
        p = self.active()
        if p is None:
            return {"ok": True, "paused": False, "job": ""}
        r = p.takeover(on)
        return {"ok": True, "paused": bool(r.get("paused")), "job": p.job}

    def handoff_end(self, note: str = "") -> bool:
        p = self.active()
        return bool(p and p.handoff and p.handoff_end(note))

    def stop(self) -> None:
        with self.lock:
            live = list(self.procs.values())
        for p in live:
            p.kill()

    def unpair(self) -> None:
        self.client.unpair()

    def health(self) -> dict:
        st = self.status(fresh=True)
        return {"state": "ok" if st.ready else "fail", "detail": st.detail}
