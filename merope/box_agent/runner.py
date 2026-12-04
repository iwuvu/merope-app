"""Jobs on the box: one Claude Code CLI run each, under a lease with a fencing token.

    create(brief)            -> a job + its fence (a number that only grows, across restarts too)
    lines(id, since, wait)   -> the CLI's stream-json lines from `since` (long poll)
    input(id, fence, line)   -> one line to the CLI's stdin (the prompt, answers to permission questions)
    renew / take             -> keep the lease / take it over after Merope restarted (a new, higher fence)
    stop / takeover / handoff_end

Every call that changes a job carries the fence it was given; an older fence is refused (FenceError), so a Merope
that lost the lease can never write into a job someone else now holds.

Interrupted -> uncertain (never replay): when the lease runs out while the CLI runs (Merope went away), or the box
agent restarts with a job still running, the job is ended and marked "uncertain". Steps may already have happened
(a form sent, a post made), so nobody runs it again on their own; Merope tells the user to check first.

The command line is built here from a checked brief (only known flags and plain values), never taken from the
caller as is. The box adds its own MCP servers: `browser` (Playwright MCP on the box's Chrome over CDP) and `box`
(handoff_mcp.py: "please sign in here, then say done").
"""
from __future__ import annotations

import json
import os
import re
import secrets
import signal
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path

RUNNING = ("running", "paused")
ENDED = ("exited", "stopped", "uncertain", "failed")
PERMISSION_MODES = ("acceptEdits", "auto", "bypassPermissions")
TOOL_RE = re.compile(r"^(default|[A-Za-z][A-Za-z0-9_]{0,40}(\([^()\n]{0,200}\))?)$")
MODEL_RE = re.compile(r"^[A-Za-z0-9._\-\[\]]{1,60}$")
ID_RE = re.compile(r"^[A-Za-z0-9._\-]{1,80}$")
JOB_DIR_MARK = "{BOX_JOB_DIR}"
MAX_LINES_KEPT = 20000
MAX_FILE_BYTES = 50 * 1024 * 1024
KEEPALIVE_S = 20.0
BOX_TOOLS = ["mcp__browser", "mcp__box"]
BOX_PREAPPROVED = ["mcp__box__handoff"]     # asking the user to step in is never a risk

BOX_NOTE = """
You are working on Merope's Linux box (Ubuntu), a separate computer on the user's network, not on their PC.
- The browser tools (mcp__browser__*) drive the box's own Chrome; its sign-ins stay on the box. The user can watch this screen live.
- If a sign-in, a code, a captcha or anything only a person can do blocks you, call mcp__box__handoff with one short plain instruction (for example "Sign in to your airline account"). It waits until the user has done it on the box screen and says done; then look at the page again and carry on. Never type passwords yourself.
- Never repeat an action whose outcome you are unsure of (a send, a post, a payment): check its result first.
- Save files for the user in output/ (they are copied back to their PC)."""


class FenceError(Exception):
    """A call with an old fencing token, or for a job this holder no longer leases."""


class BusyError(Exception):
    pass


class BriefError(ValueError):
    pass


# ----------------------------------------------------------------------------------------------- the brief
def check_brief(brief: dict) -> dict:
    """Only known fields with plain values; raises BriefError."""
    if not isinstance(brief, dict):
        raise BriefError("brief must be an object")
    b = {}
    prompt = brief.get("prompt")
    if prompt is not None and not isinstance(prompt, str):
        raise BriefError("prompt must be text")
    b["prompt"] = prompt or None
    b["live"] = bool(brief.get("live"))
    if not b["live"] and not b["prompt"]:
        raise BriefError("a run that isn't live needs its prompt")
    model = str(brief.get("model") or "sonnet")
    if not MODEL_RE.match(model):
        raise BriefError("bad model name")
    b["model"] = model
    pm = str(brief.get("permission_mode") or "acceptEdits")
    if pm not in PERMISSION_MODES:
        raise BriefError("bad permission mode")
    b["permission_mode"] = pm
    for key in ("tools", "allowed"):
        vals = brief.get(key) or []
        if not isinstance(vals, list) or not all(isinstance(t, str) and TOOL_RE.match(t) for t in vals):
            raise BriefError(f"bad {key}")
        b[key] = [t for t in vals if not t.startswith("mcp__")]
    if not b["tools"]:
        b["tools"] = ["Read", "Write", "Edit", "Glob", "Grep", "WebSearch", "WebFetch"]
    b["system"] = str(brief.get("system") or "")[:200_000]
    settings = brief.get("settings")
    if settings:
        try:
            s = json.loads(settings) if isinstance(settings, str) else settings
        except ValueError as e:
            raise BriefError("settings must be JSON") from e
        if not isinstance(s, dict) or set(s) - {"permissions"}:
            raise BriefError("settings may only hold permissions")
        b["settings"] = json.dumps(s, separators=(",", ":"))
    else:
        b["settings"] = None
    for key in ("resume", "host_job"):
        v = brief.get(key)
        if v is not None and (not isinstance(v, str) or not ID_RE.match(v)):
            raise BriefError(f"bad {key}")
        b[key] = v or None
    b["title"] = str(brief.get("title") or "")[:120]
    b["sister"] = str(brief.get("sister") or "")[:40]
    files = brief.get("files") or []
    if not isinstance(files, list):
        raise BriefError("files must be a list")
    b["files"] = files
    return b


def build_command(cfg: dict, b: dict, job_dir: Path, mcp_path: Path) -> list[str]:
    tools = list(dict.fromkeys(b["tools"]))
    allowed = list(dict.fromkeys(b["allowed"] + BOX_PREAPPROVED))
    prompt = (b["prompt"] or "").replace(JOB_DIR_MARK, str(job_dir))
    head = list(cfg["claude"]) + (["-p"] if b["live"] else ["-p", prompt])
    builtin = ",".join(["default"] if "default" in tools else tools)
    cmd = [*head, "--output-format", "stream-json", "--verbose", "--model", b["model"],
           "--permission-mode", b["permission_mode"], "--add-dir", str(job_dir), "--tools", builtin]
    if b["permission_mode"] != "bypassPermissions":
        cmd += ["--allowedTools", ",".join(allowed)]
    cmd += ["--append-system-prompt", b["system"] + BOX_NOTE, "--setting-sources", "local"]
    if b["live"]:
        cmd += ["--input-format", "stream-json", "--permission-prompt-tool", "stdio"]
        if b["settings"] and b["permission_mode"] != "bypassPermissions":
            cmd += ["--settings", b["settings"]]
    if b["resume"]:
        cmd += ["--resume", b["resume"]]
    cmd += ["--mcp-config", str(mcp_path), "--strict-mcp-config"]
    return cmd


def mcp_config(cfg: dict, job: Job) -> dict:
    here = Path(__file__).resolve().parent
    servers = {"box": {"command": cfg.get("python") or sys.executable, "args": ["-m", "box_agent.handoff_mcp"],
                       "env": {"PYTHONPATH": str(here.parent), "MEROPE_BOX_INTERNAL":
                               f"http://127.0.0.1:{cfg['internal_port']}", "MEROPE_BOX_JOB": job.id,
                               "MEROPE_BOX_SECRET": job.secret}}}
    if not cfg.get("test"):
        servers["browser"] = {"command": "npx", "args": ["-y", "@playwright/mcp@latest", "--cdp-endpoint",
                                                         f"http://127.0.0.1:{cfg['cdp_port']}"]}
    return {"mcpServers": servers}


def safe_name(name: str) -> str:
    n = re.sub(r"[^A-Za-z0-9._ \-]", "_", str(name or ""))[:120].strip(". ")
    return n or "file"


# ----------------------------------------------------------------------------------------------- a job
class Job:
    def __init__(self, jid: str, host_job: str, work: Path, brief: dict):
        self.id = jid
        self.host_job = host_job
        self.dir = work
        self.brief = brief
        self.state = "running"
        self.reason = ""
        self.fence = 0
        self.lease_until = 0.0
        self.created = time.time()
        self.ended = 0.0
        self.exit_code: int | None = None
        self.lines: list[str] = []
        self.base = 0                  # seq of lines[0] (old lines are dropped past MAX_LINES_KEPT)
        self.proc = None
        self.secret = secrets.token_urlsafe(18)
        self.handoff: dict | None = None
        self.handoff_done = threading.Event()
        self.handoff_note = ""
        self.paused = False
        self.stdin_lock = threading.Lock()

    @property
    def next_seq(self) -> int:
        return self.base + len(self.lines)

    def info(self) -> dict:
        return {"id": self.id, "host_job": self.host_job, "state": self.state, "reason": self.reason,
                "fence": self.fence, "exit_code": self.exit_code, "lines": self.next_seq,
                "handoff": self.handoff, "paused": self.paused, "title": self.brief.get("title", ""),
                "sister": self.brief.get("sister", ""), "created": self.created, "ended": self.ended}

    def record(self) -> dict:
        d = self.info()
        d.pop("handoff", None)
        d["dir"] = str(self.dir)
        return d


class Runner:
    def __init__(self, cfg: dict, launch=None, clock=time.time):
        self.cfg = cfg
        self.clock = clock
        self.launch = launch or _launch
        self.root = Path(cfg["state_dir"])
        self.jobs_dir = self.root / "jobs"
        self.work = self.root / "work"
        self.jobs_dir.mkdir(parents=True, exist_ok=True)
        self.work.mkdir(parents=True, exist_ok=True)
        self.jobs: dict[str, Job] = {}
        self.lock = threading.RLock()
        self.cond = threading.Condition(self.lock)
        self.on_change = lambda: None   # the desktop/status side listens (who is working, hand-offs)
        self._stop = threading.Event()
        self.recovered = self.recover()

    # ------------------------------------------------------------------ fences
    def _next_fence(self) -> int:
        f = self.root / "fence.json"
        try:
            n = int(json.loads(f.read_text(encoding="utf-8")).get("n", 0))
        except (OSError, ValueError, AttributeError):
            n = 0
        n += 1
        tmp = f.with_suffix(".tmp")
        tmp.write_text(json.dumps({"n": n}), encoding="utf-8")
        os.replace(tmp, f)
        return n

    def _check(self, jid: str, fence) -> Job:
        job = self.jobs.get(jid)
        if job is None:
            raise KeyError(jid)
        try:
            f = int(fence)
        except (TypeError, ValueError):
            raise FenceError("no fence") from None
        if f != job.fence:
            raise FenceError(f"stale fence {f} (now {job.fence})")
        return job

    # ------------------------------------------------------------------ persistence
    def _save(self, job: Job):
        try:
            p = self.jobs_dir / f"{job.id}.json"
            tmp = p.with_suffix(".tmp")
            tmp.write_text(json.dumps(job.record()), encoding="utf-8")
            os.replace(tmp, p)
        except OSError:
            pass

    def recover(self) -> list[str]:
        """At start: a job still marked running was cut off by a box restart -> uncertain (never run again)."""
        cut = []
        for p in sorted(self.jobs_dir.glob("*.json")):
            try:
                rec = json.loads(p.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            job = Job(rec["id"], rec.get("host_job") or rec["id"], Path(rec.get("dir") or self.work / rec["id"]),
                      {"title": rec.get("title", ""), "sister": rec.get("sister", "")})
            job.state, job.reason, job.fence = rec.get("state", "exited"), rec.get("reason", ""), rec.get("fence", 0)
            job.exit_code, job.created, job.ended = rec.get("exit_code"), rec.get("created", 0), rec.get("ended", 0)
            if job.state in RUNNING:
                job.state, job.reason, job.ended = "uncertain", "box_restarted", self.clock()
                job.lines.append(_event("uncertain", reason="box_restarted"))
                job.base = int(rec.get("lines") or 0)
                cut.append(job.id)
                self._save(job)
            else:
                job.base = int(rec.get("lines") or 0)
            self.jobs[job.id] = job
        return cut

    # ------------------------------------------------------------------ create
    def running(self) -> list[Job]:
        with self.lock:
            return [j for j in self.jobs.values() if j.state in RUNNING]

    def create(self, brief: dict, lease_s: float | None = None) -> Job:
        b = check_brief(brief)
        with self.lock:
            if len(self.running()) >= int(self.cfg.get("max_jobs", 2)):
                raise BusyError("the box is busy with other jobs")
            jid = time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6]
            host_job = b["host_job"] or jid
            work = self.work / host_job          # a resumed run reuses its folder (same Claude Code session)
            (work / "output").mkdir(parents=True, exist_ok=True)
            (work / ".box").mkdir(exist_ok=True)
            self._files_in(work, b["files"])
            job = Job(jid, host_job, work, b)
            job.fence = self._next_fence()
            job.lease_until = self.clock() + float(lease_s or self.cfg.get("lease_s", 60))
            mcp_path = work / ".box" / f"mcp-{jid}.json"
            mcp_path.write_text(json.dumps(mcp_config(self.cfg, job)), encoding="utf-8")
            cmd = build_command(self.cfg, b, work, mcp_path)
            err = open(work / ".box" / f"stderr-{jid}.txt", "w", encoding="utf-8", errors="replace")  # noqa: SIM115 - closed by _read
            env = _env(self.cfg, job)
            job.proc = self.launch(cmd, cwd=str(work), env=env, stderr=err)
            self.jobs[jid] = job
            self._save(job)
        threading.Thread(target=self._read, args=(job, err), daemon=True, name=f"box-job-{jid}").start()
        self.on_change()
        return job

    def _files_in(self, work: Path, files: list):
        import base64
        for f in files[:50]:
            if not isinstance(f, dict):
                continue
            data = base64.b64decode(str(f.get("b64") or ""), validate=False)
            if len(data) > MAX_FILE_BYTES:
                raise BriefError("an input file is too big")
            dest = work / "input"
            dest.mkdir(exist_ok=True)
            (dest / safe_name(f.get("name"))).write_bytes(data)

    def _read(self, job: Job, err):
        p = job.proc
        log = open(job.dir / ".box" / f"stream-{job.id}.jsonl", "a", encoding="utf-8", errors="replace")  # noqa: SIM115 - closed in finally
        try:
            for line in p.stdout:
                log.write(line)
                self._append(job, line.rstrip("\n"))
            code = p.wait()
        except Exception:  # noqa: BLE001
            code = p.poll()
        finally:
            log.close()
            for f in (err, p.stdout, p.stdin):
                try:
                    with job.stdin_lock:
                        if f is not None:
                            f.close()
                except Exception:  # noqa: BLE001
                    pass
        with self.lock:
            job.exit_code = code
            if job.state in RUNNING:
                job.state = "exited"
                job.ended = self.clock()
            job.handoff = None
            job.handoff_done.set()
            self._save(job)
            self.cond.notify_all()
        self.on_change()

    def _append(self, job: Job, line: str):
        with self.lock:
            job.lines.append(line)
            if len(job.lines) > MAX_LINES_KEPT:
                drop = len(job.lines) - MAX_LINES_KEPT
                del job.lines[:drop]
                job.base += drop
            self.cond.notify_all()

    # ------------------------------------------------------------------ reading
    def get(self, jid: str) -> Job:
        job = self.jobs.get(jid)
        if job is None:
            raise KeyError(jid)
        return job

    def lines(self, jid: str, since: int, wait: float = 0.0) -> dict:
        job = self.get(jid)
        end = time.monotonic() + max(0.0, min(float(wait), 30.0))
        with self.cond:
            while job.next_seq <= since and job.state in RUNNING:
                left = end - time.monotonic()
                if left <= 0:
                    break
                self.cond.wait(left)
            start = max(since, job.base)
            out = job.lines[start - job.base:]
            return {"lines": out, "next": job.next_seq, "state": job.state, "reason": job.reason,
                    "exit_code": job.exit_code, "handoff": job.handoff, "paused": job.paused,
                    "skipped": max(0, job.base - since)}

    # ------------------------------------------------------------------ writing (fenced)
    def input(self, jid: str, fence, line: str) -> bool:
        with self.lock:
            job = self._check(jid, fence)
            if job.state not in RUNNING or job.proc is None or job.proc.stdin is None:
                return False
        text = str(line).replace(JOB_DIR_MARK, json.dumps(str(job.dir))[1:-1]).rstrip("\n") + "\n"
        with job.stdin_lock:
            try:
                job.proc.stdin.write(text)
                job.proc.stdin.flush()
                return True
            except (OSError, ValueError):
                return False

    def close_input(self, jid: str, fence) -> None:
        with self.lock:
            job = self._check(jid, fence)
        with job.stdin_lock:
            try:
                if job.proc and job.proc.stdin and not job.proc.stdin.closed:
                    job.proc.stdin.close()
            except (OSError, ValueError):
                pass

    def renew(self, jid: str, fence, lease_s: float | None = None) -> dict:
        with self.lock:
            job = self._check(jid, fence)
            if job.state in RUNNING:
                job.lease_until = self.clock() + float(lease_s or self.cfg.get("lease_s", 60))
            return {"fence": job.fence, "lease_until": job.lease_until, "state": job.state}

    def take(self, jid: str, lease_s: float | None = None) -> dict:
        """A new holder (Merope after a restart): a higher fence; the old one can no longer write."""
        with self.lock:
            job = self.get(jid)
            job.fence = self._next_fence()
            if job.state in RUNNING:
                job.lease_until = self.clock() + float(lease_s or self.cfg.get("lease_s", 60))
            self._save(job)
            return {"fence": job.fence, "state": job.state, "lines": job.next_seq}

    def stop(self, jid: str, fence) -> dict:
        with self.lock:
            job = self._check(jid, fence)
            if job.state in RUNNING:
                job.state, job.reason, job.ended = "stopped", "stopped_by_merope", self.clock()
                if job.paused:
                    _signal(job.proc, getattr(signal, "SIGCONT", None))
                    job.paused = False
                _kill(job.proc)
                job.handoff_done.set()
                self._save(job)
            self.cond.notify_all()
        self.on_change()
        return {"state": job.state}

    def takeover(self, jid: str, fence, on: bool) -> dict:
        """The user takes the box's mouse and keyboard: the job's CLI (and its tools) pause until Done."""
        with self.lock:
            job = self._check(jid, fence)
            if job.state not in RUNNING:
                return {"state": job.state, "paused": False}
            if on and not job.paused:
                _signal(job.proc, getattr(signal, "SIGSTOP", None))
                job.paused, job.state = True, "paused"
                self._append(job, _event("paused", by="user"))
            elif not on and job.paused:
                _signal(job.proc, getattr(signal, "SIGCONT", None))
                job.paused, job.state = False, "running"
                self._append(job, _event("resumed", by="user"))
            self._save(job)
        self.on_change()
        return {"state": job.state, "paused": job.paused}

    # ------------------------------------------------------------------ hand-off (agent asks the user)
    def handoff_begin(self, jid: str, secret: str, reason: str) -> str:
        """Called by handoff_mcp inside the job. Blocks until the user says done (or it times out)."""
        import hmac as _h
        with self.lock:
            job = self.get(jid)
            if not _h.compare_digest(str(secret), job.secret) or job.state not in RUNNING:
                raise PermissionError("not this job")
            job.handoff = {"id": uuid.uuid4().hex[:8], "reason": str(reason or "Please take over")[:300],
                           "since": self.clock()}
            job.handoff_done.clear()
            job.handoff_note = ""
            self._append(job, _event("handoff", state="begin", **job.handoff))
        self.on_change()
        limit = float(self.cfg.get("handoff_timeout_s", 1800))
        t0 = time.monotonic()
        while not job.handoff_done.wait(KEEPALIVE_S):
            if time.monotonic() - t0 > limit:
                break
            self._append(job, _event("keepalive", why="handoff"))    # the PC's watchdog sees the job alive
        with self.lock:
            done = job.handoff_done.is_set() and job.state in RUNNING
            note = job.handoff_note
            hid = (job.handoff or {}).get("id", "")
            job.handoff = None
            self._append(job, _event("handoff", state="end", id=hid, done=done))
        self.on_change()
        if not done:
            return "The user did not finish in time. Stop here and ask them in your final message."
        return "The user says they are done" + (f" ({note})" if note else "") + \
            ". Look at the screen again and carry on."

    def handoff_end(self, jid: str, fence, note: str = "") -> bool:
        with self.lock:
            job = self._check(jid, fence)
            if job.handoff is None:
                return False
            job.handoff_note = str(note or "")[:300]
            job.handoff_done.set()
        return True

    # ------------------------------------------------------------------ files out
    def files(self, jid: str) -> list[dict]:
        job = self.get(jid)
        out = job.dir / "output"
        res = []
        for p in sorted(out.rglob("*")) if out.exists() else []:
            if p.is_file() and not p.is_symlink():
                res.append({"path": p.relative_to(out).as_posix(), "size": p.stat().st_size})
        return res[:500]

    def read_file(self, jid: str, rel: str) -> bytes:
        job = self.get(jid)
        out = (job.dir / "output").resolve()
        p = (out / rel).resolve()
        if out not in p.parents or not p.is_file() or p.is_symlink():
            raise FileNotFoundError(rel)
        if p.stat().st_size > MAX_FILE_BYTES:
            raise ValueError("file too big")
        return p.read_bytes()

    # ------------------------------------------------------------------ leases
    def sweep(self) -> list[str]:
        """A running job whose lease ran out (Merope gone): end it, mark it uncertain, never run it again."""
        now = self.clock()
        cut = []
        with self.lock:
            for job in self.jobs.values():
                if job.state in RUNNING and job.lease_until and now > job.lease_until:
                    job.state, job.reason, job.ended = "uncertain", "lease_expired", now
                    if job.paused:
                        _signal(job.proc, getattr(signal, "SIGCONT", None))
                        job.paused = False
                    _kill(job.proc)
                    job.handoff_done.set()
                    job.lines.append(_event("uncertain", reason="lease_expired"))
                    self._save(job)
                    cut.append(job.id)
            if cut:
                self.cond.notify_all()
        if cut:
            self.on_change()
        return cut

    def start_sweeper(self, period: float = 5.0):
        def loop():
            while not self._stop.wait(period):
                try:
                    self.sweep()
                except Exception:  # noqa: BLE001
                    pass
        threading.Thread(target=loop, daemon=True, name="box-lease-sweeper").start()

    def shutdown(self):
        self._stop.set()
        for job in self.running():
            _kill(job.proc)

    def status(self) -> dict:
        with self.lock:
            run = [j.info() for j in self.jobs.values() if j.state in RUNNING]
        return {"running": run, "max_jobs": int(self.cfg.get("max_jobs", 2))}


# ----------------------------------------------------------------------------------------------- helpers
def _event(event: str, **kw) -> str:
    return json.dumps({"type": "box_event", "event": event, **kw}, separators=(",", ":"))


def _env(cfg: dict, job: Job) -> dict:
    env = {k: v for k, v in os.environ.items()
           if k not in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT")}
    env["DISPLAY"] = cfg.get("display", ":77")
    env["MEROPE_BOX_JOB"] = job.id
    return env


def _launch(cmd, cwd, env, stderr):
    kw = {"start_new_session": True} if sys.platform != "win32" else {}
    return subprocess.Popen(cmd, cwd=cwd, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=stderr,
                            text=True, encoding="utf-8", errors="replace", **kw)


def _signal(p, sig):
    if p is None or sig is None or p.poll() is not None:
        return
    try:
        os.killpg(os.getpgid(p.pid), sig)
    except (AttributeError, OSError, ProcessLookupError):
        try:
            p.send_signal(sig)
        except (OSError, ValueError):
            pass


def _kill(p):
    if p is None or p.poll() is not None:
        return
    _signal(p, getattr(signal, "SIGTERM", None))
    try:
        p.wait(timeout=5)
    except Exception:  # noqa: BLE001
        try:
            p.kill()
        except OSError:
            pass
