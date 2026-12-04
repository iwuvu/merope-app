"""Pure helpers for merope.jobs (no Tk, no processes): job store, Claude Code command line, stream-json and
final-reply parsing, routine due times, and the --mcp-config file. Kept separate so they can be unit-tested."""
import json
import os
import re
import threading
import time
import uuid
from datetime import datetime, timedelta
from pathlib import Path

from . import proof as _proof

# "Check" = "Needs a look": the sister says she's finished, but Merope couldn't confirm it (merope/proof.py)
STATES = ("Queued", "Working", "NeedsYou", "Done", "Check", "Failed", "Stopped")
FINISHED = ("Done", "Check", "Failed", "Stopped")
ACTIVE = ("Queued", "Working", "NeedsYou")
BASE_TOOLS = ["Read", "Write", "Edit", "Glob", "Grep", "WebSearch", "WebFetch"]
MAX_FAILURES = 3

SYSTEM_CONTRACT = """You are a background job for Merope, a voice assistant on the user's Windows PC. Nobody is watching; work on your own.
- The current directory is this job's folder. Save every file you make for the user in output/. Don't change files outside this folder unless the task names them.
- Don't sign in, run OAuth, or send/post/buy anything for the user unless the task clearly says to; prefer drafts.
- If you can't go on without the user, stop and ask in your final message. Their reply comes as your next message.
""" + _proof.DONE_WHEN_RULE + "\n- " + _proof.NOD_RULES + """
- End with a final message made of these lines:
SUMMARY: one or two plain sentences on what you did or found (read aloud).
ANSWER: (optional) the short answer, if the task asked a question.
""" + _proof.EVIDENCE_RULE + """
ASK: (optional) one question for the user, only if you need them to continue.
ROUTINE: (optional, only if the user asked for a repeat) {"title": "...", "task": "...", "every_minutes": 60} or {"title": "...", "task": "...", "at": "HH:MM"}
LEARNED: (optional) one reusable how-to line for future jobs."""

# A "task" is Merope herself doing a change the user asked for by voice ("remove the date from my bar", "fix
# this script"): full Claude Code tools, the user's home folder, plan -> do -> verify. Shown live on the task rail.
TASK_CONTRACT = """You are Merope's hands: the user just asked Merope, their voice assistant on this Windows PC, to make a change, and you carry it out now with your full Claude Code tools. They watch your steps on a small panel at the side of the screen.
- Do the change for real; the user already asked for it. Work in the folders the task names (their home folder is allowed). The current directory is only your scratch folder.
- Start with a short plan using your task/todo tool (2-6 steps in plain words, like "Find the bar's config", "Remove the date", "Reload the bar"), and keep it updated as you go.
- Before you edit a config or settings file, copy it next to itself as <name>.merope-bak (once).
- Make the change take effect: reload or restart the app when that's needed, then check the result (read the file back, run it, look at the process or the screen).
- To restart Merope itself, never kill its processes by hand (that leaves ghost windows). In Merope's folder run `.venv\\Scripts\\python.exe -m merope.restart`: it saves the running jobs, restarts everything cleanly, and this job is resumed afterwards, so continue by checking the result.
- Never delete the user's documents, sign in, buy, send or post anything unless the task clearly says so. If something is risky or unclear, stop and ask.
- This is Windows: use PowerShell for commands when Bash isn't a good fit.
""" + _proof.DONE_WHEN_RULE + "\n- " + _proof.NOD_RULES + """
- End with a final message made of these lines:
SUMMARY: one or two plain sentences on what you changed and how you checked it (read aloud, so no long paths).
EVIDENCE: the proof, one line each: files changed (path), commands or tests run with their result (exit code / passed), what you saw on screen. Write EVIDENCE: none if you could not check it, and say so in SUMMARY.
ASK: (optional) one question for the user, only if you need them to continue.
LEARNED: (optional) one reusable how-to line for future tasks."""


def now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def new_id() -> str:
    return datetime.now().strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:4]


# ----------------------------------------------------------------------------------------------- job store
class JobStore:
    """jobs.json: a list of job dicts. Thread-safe; written atomically."""

    FIELDS = ("id", "title", "task", "state", "created", "updated", "session_id", "summary", "answer", "ask",
              "error", "detail", "folder", "routine_id", "archived", "runs",
              "agent", "agent_source", "keep_going", "retryable", "stop_reason", "add_dirs", "kind", "evidence", "user_notes",
              "done_when", "proof_kind", "done_when_by", "check_reason", "proof", "alarm", "effects_ask")

    def __init__(self, path: Path):
        self.path = Path(path)
        self.lock = threading.RLock()
        self.jobs: dict[str, dict] = {}
        self.load()

    def load(self):
        with self.lock:
            self.jobs = {}
            try:
                data = json.loads(self.path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                data = []
            for j in data if isinstance(data, list) else []:
                if isinstance(j, dict) and j.get("id"):
                    self.jobs[j["id"]] = j

    def save(self):
        with self.lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(list(self.jobs.values()), indent=1, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, self.path)

    def create(self, task: str, title: str, folder: Path, routine_id: str | None = None) -> dict:
        with self.lock:
            jid = new_id()
            while jid in self.jobs:
                jid = new_id()
            t = now_iso()
            job = {"id": jid, "title": title, "task": task, "state": "Queued", "created": t, "updated": t,
                   "session_id": None, "summary": "", "answer": "", "ask": "", "error": "", "detail": "Queued",
                   "folder": str(Path(folder) / jid), "routine_id": routine_id, "archived": False, "runs": 0}
            self.jobs[jid] = job
            self.save()
            return dict(job)

    def get(self, jid: str) -> dict | None:
        with self.lock:
            j = self.jobs.get(jid)
            return dict(j) if j else None

    def update(self, jid: str, **kw) -> dict | None:
        with self.lock:
            j = self.jobs.get(jid)
            if not j:
                return None
            j.update(kw)
            j["updated"] = now_iso()
            self.save()
            return dict(j)

    def list(self, include_archived=False) -> list[dict]:
        with self.lock:
            out = [dict(j) for j in self.jobs.values() if include_archived or not j.get("archived")]
        return sorted(out, key=lambda j: j.get("created", ""))

    def recover(self):
        """After a restart nothing is running: Working/Queued jobs become Stopped (NeedsYou stays)."""
        with self.lock:
            changed = False
            for j in self.jobs.values():
                if j.get("state") in ("Working", "Queued"):
                    j.update(state="Stopped", detail="Merope closed while this was running", updated=now_iso())
                    changed = True
            if changed:
                self.save()


# ----------------------------------------------------------------------------------------------- watchdog
IDLE_MINUTES = 20
IDLE_ERROR = "Stopped after {n} without progress"
KEEP_GOING_PROMPT = ("Keep going: continue the task from where you stopped and finish it. End with the usual "
                     "SUMMARY line.")
RETRY_PROMPT = ("The last run was interrupted. Continue the task from where you stopped and finish it. End with "
                "the usual SUMMARY line.")
CHECK_PROMPT = ("Merope couldn't confirm the task is done: {reason}. Check the real result first (open the file, look "
                "at the sent folder or the screen); finish only what is missing, never redo what already went out. "
                "Then end with SUMMARY and EVIDENCE lines that prove DONE_WHEN.")


def minutes_word(n: float) -> str:
    n = float(n)
    if n >= 60 and n % 60 == 0:
        h = int(n // 60)
        return f"{h} hour" + ("s" if h != 1 else "")
    return f"{n:g} minute" + ("s" if n != 1 else "")


class Watchdog:
    """Why a run should be stopped now: "idle" (no output event for idle_s) or "limit" (running longer than
    limit_s), else None. beat() on every output event. clock: a monotonic seconds function (fake in tests)."""

    def __init__(self, idle_s: float, limit_s: float, clock=time.monotonic):
        self.idle_s, self.limit_s, self.clock = float(idle_s), float(limit_s), clock
        self.started = self.last = clock()

    def beat(self):
        self.last = self.clock()

    def hold(self, seconds: float):
        """Time spent waiting for a person (a live approval card) doesn't count towards the run's limit."""
        self.started += max(0.0, float(seconds))
        self.beat()

    def check(self) -> str | None:
        now = self.clock()
        if self.idle_s > 0 and now - self.last >= self.idle_s:
            return "idle"
        if self.limit_s > 0 and now - self.started >= self.limit_s:
            return "limit"
        return None


# ----------------------------------------------------------------------------------------------- command line
def safe_name(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]", "_", str(name or "").strip())[:40] or "server"


def token_env(name: str) -> str:
    return "MEROPE_MCP_TOKEN_" + safe_name(name).upper().replace("-", "_")


def allowed_tools(allow_commands: bool, servers: list[str]) -> list[str]:
    tools = list(BASE_TOOLS) + (["Bash"] if allow_commands else [])
    return tools + [f"mcp__{s}" for s in servers]


PERMISSION_MODES = ("acceptEdits", "auto", "bypassPermissions")
# pre-approved in auto mode: read-only tools only. Write/Edit/Bash/WebFetch/MCP go through Claude Code's
# auto-mode classifier (an allow rule would skip it); edits inside the job folder never need it anyway.
AUTO_PREAPPROVED = ("Read", "Glob", "Grep", "WebSearch")


def job_permission_mode(merope_mode: str, jobs_bypass: bool = False) -> str:
    """Merope's permissions.mode -> the Claude Code --permission-mode for a background job.
    auto -> auto (Claude's classifier); ask -> acceptEdits + the allowedTools list (the old behaviour);
    full -> bypassPermissions only when the user also turned on permissions.jobs_bypass, else auto."""
    m = str(merope_mode or "auto").lower()
    if m == "ask":
        return "acceptEdits"
    if m == "full" and jobs_bypass:
        return "bypassPermissions"
    return "auto"


MODE_STRICTNESS = ("ask", "auto", "full")      # strictest first (Suparagent routine_service._STRICTNESS)


def stricter_mode(*modes) -> str:
    """The strictest of Merope permission modes (ask < auto < full); unknown values are ignored."""
    known = [str(m).lower() for m in modes if str(m or "").lower() in MODE_STRICTNESS]
    return min(known, key=MODE_STRICTNESS.index) if known else "auto"


def permission_args(mode: str, tools: list[str], live: bool = False) -> list[str]:
    """tools may hold "default": every built-in Claude Code tool (tasks), plus any mcp__ names. live: the run
    asks Merope over stdin (merope/live_approval.py), so ask mode pre-approves only the read-only tools and the
    rest come to the user's card one call at a time."""
    builtin = [t for t in tools if not t.startswith("mcp__")]
    if "default" in builtin:
        builtin = ["default"]
    if mode == "auto":
        pre = [t for t in tools if t in AUTO_PREAPPROVED]
        return ["--permission-mode", "auto", "--tools", ",".join(builtin)] + \
            (["--allowedTools", ",".join(pre)] if pre else [])
    if mode == "bypassPermissions":
        return ["--permission-mode", "bypassPermissions", "--tools", ",".join(builtin)]
    allowed = [t for t in tools if t in AUTO_PREAPPROVED] if live else tools
    return ["--permission-mode", "acceptEdits", "--tools", ",".join(builtin)] +         (["--allowedTools", ",".join(allowed)] if allowed else [])


def _system_args(system: str, folder: str) -> list[str]:
    """--append-system-prompt, or from a file in the job folder when it is long: a Windows command line is capped at
    32,767 characters (WinError 206)."""
    if len(system) < 8000 or not folder:
        return ["--append-system-prompt", system]
    import hashlib
    f = Path(folder) / (".merope-system-" + hashlib.sha256(system.encode("utf-8")).hexdigest()[:12] + ".md")
    try:
        if not f.exists():
            f.write_text(system, encoding="utf-8")
        return ["--append-system-prompt-file", str(f)]
    except OSError:
        return ["--append-system-prompt", system]


def build_command(exe: str, prompt: str, *, model: str, folder: str, tools: list[str], system: str,
                  mcp_config: str | None = None, resume: str | None = None, permission_mode: str = "acceptEdits",
                  add_dirs: list[str] | None = None, live: bool = False) -> list[str]:
    """claude -p headless, stream-json, only the listed tools available. permission_mode: acceptEdits (edits
    auto-accepted, listed tools allowed), auto (Claude Code's auto-mode classifier) or bypassPermissions.
    add_dirs: extra folders the job may work in (one --add-dir each, after the job folder).
    live: live approval (merope/live_approval.py): the prompt is NOT on the command line; it goes in on stdin as
    one stream-json message, stdin stays open, and every permission question comes back as a can_use_tool
    control request that Merope answers on stdin."""
    if permission_mode not in PERMISSION_MODES:
        permission_mode = "acceptEdits"
    dirs = ["--add-dir", folder]
    for d in add_dirs or []:
        if d and str(d) != str(folder):
            dirs += ["--add-dir", str(d)]
    perm = permission_args(permission_mode, tools, live)
    head = [exe, "-p"] if live else [exe, "-p", prompt]
    cmd = [*head, "--output-format", "stream-json", "--verbose", "--model", model or "sonnet",
           *perm[:2], *dirs, *perm[2:], *_system_args(system, folder), "--setting-sources", "local"]
    if live:
        from .live_approval import STDIO_ARGS
        cmd += STDIO_ARGS
        if permission_mode != "bypassPermissions":   # Google Docs/Sheets writes always come to the card (a permit)
            from .mcp_google import ask_rules
            cmd += ["--settings", json.dumps({"permissions": {"ask": ask_rules()}}, separators=(",", ":"))]
    if resume:
        cmd += ["--resume", resume]
    cmd += ["--mcp-config", mcp_config, "--strict-mcp-config"] if mcp_config else ["--strict-mcp-config"]
    return cmd


def clean_env(extra: dict | None = None) -> dict:
    """The user's environment without API credentials, so the CLI uses the Claude subscription login."""
    env = {k: v for k, v in os.environ.items()
           if k not in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT")}
    env.update(extra or {})
    return env


# ----------------------------------------------------------------------------------------------- MCP config
BROWSER_DEFAULT = {"name": "browser", "enabled": False, "type": "stdio", "command": "cmd",
                   "args": ["/c", "npx", "-y", "@playwright/mcp@latest"], "env": {},
                   "note": "Playwright browser control (downloads the package on first use)"}


def mcp_servers(connections: list[dict], get_token=lambda name: "", has_exe=lambda cmd: True):
    """Enabled connections -> ({"mcpServers": {...}}, {env var: token}, [skipped reasons]).
    Tokens never go into the file: headers/env reference ${MEROPE_MCP_TOKEN_<NAME>}, set in the child env."""
    servers, env, skipped = {}, {}, []
    for c in connections or []:
        if not isinstance(c, dict) or not c.get("enabled"):
            continue
        name = safe_name(c.get("name"))
        token = get_token(name) or ""
        var = token_env(name)
        kind = c.get("type", "stdio")
        if kind == "http":
            url = str(c.get("url", "")).strip()
            if not url:
                skipped.append(f"{name}: no url")
                continue
            headers = dict(c.get("headers") or {})
            if token:
                headers[c.get("auth_header") or "Authorization"] = (c.get("auth_prefix", "Bearer ") or "") + "${" + var + "}"
                env[var] = token
            servers[name] = {"type": "http", "url": url, **({"headers": headers} if headers else {})}
        else:
            command = str(c.get("command", "")).strip()
            args = [str(a) for a in c.get("args") or []]
            if not command:
                skipped.append(f"{name}: no command")
                continue
            probe = args[1] if command.lower() in ("cmd", "cmd.exe") and len(args) > 1 and args[0].lower() == "/c" else command
            if not has_exe(probe):
                skipped.append(f"{name}: {probe} not found")
                continue
            senv = {str(k): str(v) for k, v in (c.get("env") or {}).items()}
            if token:
                senv[c.get("token_env") or "API_TOKEN"] = "${" + var + "}"
                env[var] = token
            servers[name] = {"type": "stdio", "command": command, "args": args, "env": senv}
    return {"mcpServers": servers}, env, skipped


def write_mcp_config(path: Path, config: dict) -> str | None:
    if not config.get("mcpServers"):
        return None
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(config, indent=2), encoding="utf-8")
    return str(path)


# ----------------------------------------------------------------------------------------------- stream-json
class StreamState:
    """Feed it the CLI's stream-json lines; it keeps session id, progress text and the final result."""

    def __init__(self):
        self.session_id = None
        self.progress = ""
        self.texts: list[str] = []
        self.result = None       # final text from the result event
        self.is_error = False
        self.error = ""
        self.done = False
        self.tool_calls = 0      # every tool_use (merope/skills.py reviews jobs that took many)
        self.cost = None
        self.mcp_status: list = []
        self.permission_mode = None  # what the CLI really runs in (auto falls back to manual if unavailable)
        # live steps for the task rail: one row per tool call, ticked when its result comes back
        self.steps: list[dict] = []    # {id, label, state: run|done|fail}
        self.plan: list[dict] = []     # the agent's own todo list {id, text, state: todo|run|done}
        self.line = ""                 # the agent's latest commentary line
        self.dirty = False             # steps/plan/line changed since the caller last looked
        self._tid = 0
        self.done_when = ""            # the sister's own DONE_WHEN line (merope/proof.py)
        self.new_calls: list[dict] = []    # tool_use seen since the caller last drained them {id, name, input}
        self.new_results: list[dict] = []  # tool_result seen since then {id, is_error, text}

    def feed(self, line: str) -> str | None:
        """Returns a new progress line when there is one."""
        line = (line or "").strip()
        if not line:
            return None
        try:
            ev = json.loads(line)
        except ValueError:
            return None
        if not isinstance(ev, dict):
            return None
        if ev.get("session_id"):
            self.session_id = ev["session_id"]
        kind = ev.get("type")
        if kind == "rate_limit_event":     # plan usage (merope/usage.py)
            try:
                from . import usage
                usage.record(ev.get("rate_limit_info") or {})
            except Exception:  # noqa: BLE001
                pass
            return None
        if kind == "system" and ev.get("subtype") == "init":
            self.mcp_status = ev.get("mcp_servers") or []
            self.permission_mode = ev.get("permissionMode") or self.permission_mode
            return self._set("Started")
        if kind == "assistant":
            msg = None
            for block in (ev.get("message") or {}).get("content") or []:
                if block.get("type") == "text" and block.get("text", "").strip():
                    self.texts.append(block["text"])
                    if not self.done_when:
                        m = _DONE_WHEN.search(block["text"])
                        if m and m.group(1).strip():
                            self.done_when = m.group(1).strip()[:300]
                    msg = _first_line(block["text"])
                    if not _KEY_LINE.match(msg):
                        self.line, self.dirty = msg[:140], True
                elif block.get("type") == "tool_use":
                    self.tool_calls += 1
                    name, inp = block.get("name", ""), block.get("input") or {}
                    self.new_calls.append({"id": block.get("id") or "", "name": name,
                                           "input": inp if isinstance(inp, dict) else {}})
                    if self._plan_tool(name, inp):
                        continue
                    msg = describe_tool(name, inp)
                    self.steps.append({"id": block.get("id") or f"s{len(self.steps)}", "label": msg[:90],
                                       "state": "run"})
                    self.steps = self.steps[-MAX_STEPS:]
                    self.dirty = True
            return self._set(msg) if msg else None
        if kind == "user":
            for block in (ev.get("message") or {}).get("content") or []:
                if isinstance(block, dict) and block.get("type") == "tool_result":
                    tid = block.get("tool_use_id")
                    self.new_results.append({"id": tid or "", "is_error": bool(block.get("is_error")),
                                             "text": _result_text(block.get("content"))[:300]})
                    for st in self.steps:
                        if st["id"] == tid and st["state"] == "run":
                            st["state"] = "fail" if block.get("is_error") else "done"
                            self.dirty = True
            return None
        if kind == "result":
            self.done = True
            self.result = ev.get("result") or ""
            self.cost = ev.get("total_cost_usd")
            sub = ev.get("subtype", "success")
            self.is_error = bool(ev.get("is_error")) or sub != "success"
            if self.is_error:
                errs = ev.get("errors") or []
                self.error = (self.result or "; ".join(map(str, errs)) or sub)[:500]
            return None
        return None

    def _plan_tool(self, name: str, inp: dict) -> bool:
        """TodoWrite (whole list) or TaskCreate / TaskUpdate (one item) -> self.plan. True if it was one."""
        conv = {"pending": "todo", "in_progress": "run", "completed": "done"}
        if name == "TodoWrite" and isinstance(inp.get("todos"), list):
            self.plan = [{"id": str(i + 1), "state": conv.get(t.get("status"), "todo"),
                          "text": str((t.get("activeForm") if t.get("status") == "in_progress" else None)
                                      or t.get("content") or "")[:80]}
                         for i, t in enumerate(inp["todos"]) if isinstance(t, dict)][:MAX_PLAN]
            self.dirty = True
            return True
        if name == "TaskCreate":
            self._tid += 1
            self.plan.append({"id": str(self._tid), "state": "todo",
                              "text": str(inp.get("subject") or inp.get("description") or "")[:80]})
            self.plan = self.plan[:MAX_PLAN]
            self.dirty = True
            return True
        if name == "TaskUpdate":
            tid, status = str(inp.get("taskId") or inp.get("id") or ""), inp.get("status")
            for it in self.plan:
                if it["id"] == tid and status in conv:
                    it["state"] = conv[status]
                    if status == "in_progress" and inp.get("activeForm"):
                        it["text"] = str(inp["activeForm"])[:80]
                    self.dirty = True
            return True
        return name in ("TaskList", "TaskGet")

    def finish_steps(self, ok: bool):
        """The run ended: rows still spinning become done (ok) or failed; on success open plan items tick too."""
        for st in self.steps:
            if st["state"] == "run":
                st["state"] = "done" if ok else "fail"
        if ok:
            for it in self.plan:
                if it["state"] != "done":
                    it["state"] = "done"
        self.dirty = True

    def snapshot(self) -> dict:
        self.dirty = False
        return {"steps": [dict(x) for x in self.steps], "plan": [dict(x) for x in self.plan], "line": self.line}

    def final_text(self) -> str:
        return self.result if self.result else (self.texts[-1] if self.texts else "")

    def _set(self, msg):
        msg = msg[:120]
        if msg == self.progress:
            return None
        self.progress = msg
        return msg


MAX_STEPS, MAX_PLAN = 12, 8
_KEY_LINE = re.compile(r"^\s*\**(SUMMARY|ANSWER|ASK|ROUTINE|LEARNED|WAIT_FOR|EVIDENCE|IMPRESSION|DONE_WHEN)\**\s*:",
                       re.I)
_DONE_WHEN = re.compile(r"(?im)^\s*(?:[*_#>\-]+\s*)?(?:\*\*)?DONE_WHEN(?:\*\*)?\s*:\s*(.+)$")


def _result_text(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return " ".join(str(c.get("text") or "") for c in content if isinstance(c, dict))
    return ""


def _first_line(text: str) -> str:
    for ln in text.strip().splitlines():
        if ln.strip():
            return ln.strip()
    return ""


def describe_tool(name: str, inp: dict) -> str:
    """A helper's tool call -> the step label the dock, island and Jobs show: human words, never a raw tool name
    (merope/step_words.py: "Reading notes.md", "Looking around", "Clicking around", "Waiting for you")."""
    from .step_words import tool_step
    return tool_step(name, inp)


# ----------------------------------------------------------------------------------------------- final reply
_KEYS = ("SUMMARY", "ANSWER", "ASK", "WAIT_FOR", "ROUTINE", "LEARNED", "EVIDENCE", "IMPRESSION", "DONE_WHEN")
_LINE = re.compile(r"^\s*(?:[*_#>\-]+\s*)?(?:\*\*)?(" + "|".join(_KEYS) + r")(?:\*\*)?\s*:\s*(.*)$", re.I)
_TAG = re.compile(r"<\s*(" + "|".join(_KEYS) + r")\s*>(.*?)<\s*/\s*\1\s*>", re.I | re.S)


def parse_final(text: str) -> dict:
    """Final reply contract -> {summary, answer, ask, routine (dict|None), learned [..], body}.
    Accepts `KEY: value` lines (continuations join the previous key) and <KEY>...</KEY> tags."""
    out = {"summary": "", "answer": "", "ask": "", "routine": None, "learned": [], "body": "", "evidence": "",
           "impression": "", "done_when": "", "evidence_none": False}
    text = text or ""
    found: list[tuple[str, str]] = [(k.upper(), v.strip()) for k, v in _TAG.findall(text)]
    rest = _TAG.sub("", text)
    cur, body = None, []
    for ln in rest.splitlines():
        m = _LINE.match(ln)
        if m:
            cur = [m.group(1).upper(), m.group(2).strip()]
            found.append(cur)  # type: ignore[arg-type]
        elif cur is not None and ln.strip():
            cur[1] = (cur[1] + "\n" + ln.strip()).strip()
        elif cur is not None:
            cur = None if cur[0] != "ROUTINE" or _balanced(cur[1]) else cur
        else:
            body.append(ln)
    for key, val in found:
        val = val.strip().strip("*").strip()
        if key == "SUMMARY":
            out["summary"] = out["summary"] or val
        elif key == "ANSWER":
            out["answer"] = (out["answer"] + "\n" + val).strip()
        elif key in ("ASK", "WAIT_FOR"):
            if val and val.lower() not in ("none", "n/a", "-"):
                out["ask"] = out["ask"] or val
        elif key == "ROUTINE":
            out["routine"] = out["routine"] or _routine_json(val)
        elif key == "EVIDENCE":
            if val and val.lower().strip(".") not in ("none", "n/a", "-"):
                out["evidence"] = (out["evidence"] + "\n" + val).strip()[:1500]
            elif val:
                out["evidence_none"] = True
        elif key == "DONE_WHEN":
            out["done_when"] = out["done_when"] or val[:300]
        elif key == "IMPRESSION":
            if val and val.lower().strip(".") not in ("none", "n/a", "-", "nothing"):
                out["impression"] = out["impression"] or val[:280]
        elif key == "LEARNED" and val and val.lower() not in ("none", "n/a"):
            out["learned"].append(val[:300])
    out["body"] = "\n".join(body).strip()
    if not out["summary"]:
        src = out["body"] or text
        out["summary"] = re.sub(r"\s+", " ", src).strip()[:240]
    return out


def _balanced(s: str) -> bool:
    return s.count("{") <= s.count("}")


def _routine_json(val: str):
    val = val.strip().strip("`")
    if val.lower().startswith("json"):
        val = val[4:]
    i, j = val.find("{"), val.rfind("}")
    if i < 0 or j < i:
        return None
    try:
        r = json.loads(val[i:j + 1])
    except ValueError:
        return None
    return r if isinstance(r, dict) else None


# ----------------------------------------------------------------------------------------------- routines
def valid_at(at) -> bool:
    return bool(isinstance(at, str) and re.fullmatch(r"([01]?\d|2[0-3]):[0-5]\d", at.strip()))


def normalize_routine(r: dict) -> dict:
    """Validate a routine request (tool args or a ROUTINE block). Raises ValueError.
    When: every_minutes, at (daily), days + at ("weekdays at 8"), cron, a one-shot (in_minutes / on), a plain-words
    "when" ("Mon/Wed 18:00"), or a watch (merope/watch.py: runs only when the watched thing changes). tz: an IANA
    zone for at / days / cron (default: this computer's clock)."""
    from . import routine_schedule as rs
    title = str(r.get("title") or "").strip()[:80]
    task = str(r.get("task") or "").strip()
    if not task:
        raise ValueError("a routine needs a task")
    r = dict(r)
    if str(r.get("when") or "").strip() and not any(r.get(k) not in (None, "", []) for k in
                                                     ("every_minutes", "at", "days", "cron", "in_minutes", "on")):
        r.update(rs.parse_when(r["when"]))
    every, at = r.get("every_minutes"), r.get("at")
    out = {"id": "r-" + uuid.uuid4().hex[:8], "title": title or task[:40], "task": task, "enabled": True,
           "failures": 0, "approved": False, "created": time.time(), "last_run": None}
    if r.get("agent"):
        out["agent"] = str(r["agent"])[:24]
    if str(r.get("mode") or "").lower() in ("auto", "ask", "full"):
        out["mode"] = str(r["mode"]).lower()      # the routine's own permission mode (the stricter one wins)
    if r.get("tz") not in (None, "", "local"):
        rs.zone(r["tz"])                          # InvalidSchedule (a ValueError) for an unknown zone
        out["tz"] = str(r["tz"]).strip()
    if r.get("watch"):
        from . import watch
        out["watch"] = watch.normalize(r["watch"])
        return out
    once = once_time(r)
    if once is not None:              # a one-shot: "in 30 minutes" / "on 2026-12-01 09:00"
        if once < time.time() - 60:
            raise ValueError("that time has already passed")
        out["once_at"] = once
        return out
    if r.get("cron") not in (None, ""):
        expr = " ".join(str(r["cron"]).split())
        rs.parse_cron(expr)
        out["cron"] = expr
        return out
    if r.get("days") not in (None, "", []) and at in (None, ""):
        raise ValueError("give a time for those days, like 08:00")
    if at not in (None, ""):
        if not valid_at(at):
            t = rs.parse_time(str(at))
            if t is None:
                raise ValueError('"at" must be HH:MM (24 h)')
            at = t
        h, m = at.strip().split(":")
        out["at"] = f"{int(h):02d}:{m}"
        if r.get("days") not in (None, "", []):
            days = rs.parse_days(r["days"])
            if days != rs.EVERY_DAY:
                out["days"] = days
    elif every not in (None, ""):
        try:
            every = float(every)
        except (TypeError, ValueError):
            raise ValueError("every_minutes must be a number") from None
        if every < 5:
            raise ValueError("every_minutes must be at least 5")
        out["every_minutes"] = int(every) if every == int(every) else every
    else:
        raise ValueError("say when: every_minutes, at HH:MM, days + at, cron, or a watch")
    return out


def once_time(r: dict):
    """Epoch for a one-shot request: in_minutes, or "on" as "YYYY-MM-DD HH:MM" / "HH:MM" (today, else tomorrow)."""
    if r.get("once_at"):
        return float(r["once_at"])
    if r.get("in_minutes") not in (None, ""):
        try:
            m = float(r["in_minutes"])
        except (TypeError, ValueError):
            raise ValueError("in_minutes must be a number") from None
        if m < 1:
            raise ValueError("in_minutes must be at least 1")
        return time.time() + m * 60
    on = str(r.get("on") or "").strip()
    if not on:
        return None
    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.strptime(on, fmt).timestamp()
        except ValueError:
            pass
    if valid_at(on):
        h, m = map(int, on.split(":"))
        now = datetime.now()
        cand = now.replace(hour=h, minute=m, second=0, microsecond=0)
        if cand <= now:
            cand += timedelta(days=1)
        return cand.timestamp()
    raise ValueError('"on" must be "YYYY-MM-DD HH:MM" or "HH:MM"')


def next_due(r: dict, now: datetime | None = None) -> datetime | None:
    """When the routine next fires (naive local time; may be in the past = due, and then it runs once however many
    slots were missed). None if disabled/unapproved/invalid, or for a watch routine (merope/watch.py fires those)."""
    if not r.get("enabled") or not r.get("approved") or r.get("watch"):
        return None
    now = now or datetime.now()
    if r.get("once_at"):
        return None if r.get("last_run") else datetime.fromtimestamp(float(r["once_at"]))
    last = r.get("last_run")
    base = datetime.fromtimestamp(last if last else r.get("created", now.timestamp()))
    from . import routine_schedule as rs
    if rs.has_calendar(r):            # weekdays / cron / a time in another zone
        try:
            nxt = rs.next_after(r, base)
        except ValueError:
            return None
        return None if nxt is None else nxt.astimezone().replace(tzinfo=None)
    if r.get("at"):
        if not valid_at(r["at"]):
            return None
        h, m = map(int, r["at"].split(":"))
        cand = base.replace(hour=h, minute=m, second=0, microsecond=0)
        if cand <= base:
            cand += timedelta(days=1)
        return cand
    if r.get("every_minutes"):
        try:
            return base + timedelta(minutes=float(r["every_minutes"]))
        except (TypeError, ValueError):
            return None
    return None


def missed_runs(r: dict, now: datetime | None = None) -> int:
    """How many runs of a due routine were passed over (the computer slept, Merope was closed). They are not
    replayed: the routine runs once now (Suparagent routine_service: missed runs recorded once, never one by one)."""
    now = now or datetime.now()
    due = next_due(r, now)
    if due is None or due > now:
        return 0
    from . import routine_schedule as rs
    if rs.has_calendar(r):
        try:
            return rs.latest_due(r, due, now)[1]
        except ValueError:
            return 0
    if r.get("at"):
        return max(0, int((now - due).total_seconds() // 86400))
    try:
        step = float(r.get("every_minutes") or 0) * 60
    except (TypeError, ValueError):
        return 0
    return max(0, int((now - due).total_seconds() // step)) if step > 0 else 0


def is_due(r: dict, now: datetime | None = None) -> bool:
    now = now or datetime.now()
    d = next_due(r, now)
    return d is not None and d <= now


def record_outcome(r: dict, ok: bool) -> bool:
    """Update failures; returns True when this outcome paused the routine."""
    if ok:
        r["failures"] = 0
        return False
    r["failures"] = int(r.get("failures") or 0) + 1
    if r["failures"] >= MAX_FAILURES and r.get("enabled"):
        r["enabled"] = False
        r["paused_reason"] = f"paused after {MAX_FAILURES} failed runs in a row"
        return True
    return False


def describe_routine(r: dict) -> str:
    if r.get("once_at"):
        return "once, " + datetime.fromtimestamp(float(r["once_at"])).strftime("%a %d %b %H:%M")
    if r.get("watch"):
        from . import watch
        return watch.describe(r["watch"])
    from . import routine_schedule as rs
    if rs.has_calendar(r) or r.get("days"):
        return rs.summary(r)
    when = f"daily at {r['at']}" if r.get("at") else f"every {r.get('every_minutes')} min"
    return when
