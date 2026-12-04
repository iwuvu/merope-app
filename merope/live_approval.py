# Copyright 2026 the Suparagent authors; Merope changes 2026 the Merope authors
#
# Licensed under the Apache License, Version 2.0 (the "License"); you may not use this file except in compliance
# with the License. You may obtain a copy of the License at merope/third_party/suparagent/LICENSE or
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software distributed under the License is distributed
# on an "AS IS" BASIS, WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied. See the License for
# the specific language governing permissions and limitations under the License.
#
# Modified from Suparagent backend/app/services/local_claude_runner.py (TOOLS_ARGS stdio flags,
# user_message_line), local_claude_stream.py (StreamNormalizer._control_request), local_approval_broker.py
# (_allow_payload, _deny_payload, MAX_REVIEWABLE_INPUT_CHARS, DENY_* texts) and routine_service.py
# (effective_approval_mode, as jobs_core.stricter_mode). Merope changes: a thread-based broker on Merope's consent
# card, per-sister "always" rules where an "ask" rule wins, the safety floor in front of every automatic allow,
# and phone (Telegram) answers where the first answer wins.
"""Live approval for sister jobs: a sister asks while she works, instead of only before she starts.

A job runs `claude -p --input-format stream-json --permission-prompt-tool stdio` (jobs_core.build_command with
live=True). The prompt goes in on stdin as one stream-json message and stdin stays open. Whenever Claude Code
would ask a person, it writes a control request to stdout and waits:

    {"type": "control_request", "request_id": "r1",
     "request": {"subtype": "can_use_tool", "tool_name": "Bash", "input": {"command": "..."}}}

Broker.decide answers it (jobs.JobManager writes the answer to stdin):
  1. input over MAX_REVIEWABLE_INPUT_CHARS          deny: never approved unseen
  2. a shell command on the safety floor's never-list deny (merope/safety_floor.py via guard.floor)
  3. a read-only tool (Read, Glob, Grep, ...)        allow
  4. an "always" rule for this sister + tool         allow, unless an "ask" rule exists or the command isn't
                                                     clear on the safety floor (unreadable: only a person)
  5. otherwise the consent card (Allow once / Always for this sister+tool / Deny) with the exact tool and input,
     and, when the user is away, a Telegram message "Reply 1 to allow, 2 to deny"; the first answer wins.
     No answer in 10 minutes = deny. A stopped job = deny.
The Allow sent back carries exactly the input that was shown ("updatedInput"), so what was approved is what runs.
Google Docs/Sheets writes (mcp__google__docs_create, ...; merope/mcp_google.py WRITE_TOOLS) never take an "always"
rule: each one gets the card, and an allow issues a one-use permit for exactly that input (merope/permits.py) which
the Google connector spends when it writes.
Any other control request is answered with an error, never ignored.

Rules live in data/jobs/approval_rules.json: [{"sister": key, "tool": name, "rule": "always" | "ask"}].
"""
import json
import threading
import time
import traceback
import uuid
from pathlib import Path

# Verified against Claude Code 2.1.336 (`claude --help`: --input-format stream-json; --permission-prompts "host"
# = the SDK host or --permission-prompt-tool; the stdio value is the SDK's own transport).
STDIO_ARGS = ["--input-format", "stream-json", "--permission-prompt-tool", "stdio"]

READ_ONLY_TOOLS = frozenset({"Read", "Glob", "Grep", "LS", "WebSearch", "NotebookRead", "TodoWrite", "TaskCreate",
                             "TaskUpdate", "TaskList", "TaskGet"})
SHELL_TOOLS = {"Bash": "bash", "PowerShell": "powershell"}

# A call too big to show a person in full is refused, never approved unseen.
MAX_REVIEWABLE_INPUT_CHARS = 50_000
TIMEOUT_S = 10 * 60

DENY_BY_USER = "The user denied this action."
DENY_EXPIRED = "Nobody answered in time, so this action was not allowed."
DENY_CANCELLED = "This action was cancelled."
DENY_TOO_LARGE = "This action is too large to be reviewed, so it was not allowed. Ask for a smaller step."
DENY_NEVER = "This action is never allowed on this computer ({label}). Find another way or ask the user to do it."


# ============================================================================================== stream-json
def user_message_line(prompt: str) -> str:
    """The prompt as the one stream-json message a run starts with."""
    return json.dumps({"type": "user", "message": {"role": "user", "content": prompt}}, ensure_ascii=False)


def control_request(line) -> dict | None:
    """A control request line -> {"request_id", "tool", "input", "tool_use_id"} for can_use_tool, or
    {"request_id", "unsupported": subtype} for anything else; None when the line isn't a control request."""
    try:
        ev = json.loads(line) if isinstance(line, str) else line
    except (TypeError, ValueError):
        return None
    if not isinstance(ev, dict) or ev.get("type") != "control_request":
        return None
    req, rid = ev.get("request"), ev.get("request_id")
    if not isinstance(req, dict) or not isinstance(rid, str):
        return None
    if req.get("subtype") != "can_use_tool":
        return {"request_id": rid, "unsupported": str(req.get("subtype") or "?")}
    name, inp = req.get("tool_name"), req.get("input")
    return {"request_id": rid, "tool": name if isinstance(name, str) else "unknown",
            "input": inp if isinstance(inp, dict) else {},
            "tool_use_id": req.get("tool_use_id") if isinstance(req.get("tool_use_id"), str) else None}


def allow_payload(request_id: str, tool_input: dict) -> dict:
    return {"type": "control_response", "response": {"subtype": "success", "request_id": request_id,
                                                     "response": {"behavior": "allow", "updatedInput": tool_input}}}


def deny_payload(request_id: str, message: str) -> dict:
    return {"type": "control_response", "response": {"subtype": "success", "request_id": request_id,
                                                     "response": {"behavior": "deny", "message": message}}}


def error_payload(request_id: str, message: str = "Not supported by Merope.") -> dict:
    return {"type": "control_response", "response": {"subtype": "error", "request_id": request_id,
                                                     "error": message}}


def shown_input(tool: str, inp: dict) -> str:
    """The exact text a person approves: a shell tool's command as is, any other tool's whole input as JSON."""
    if tool in SHELL_TOOLS and isinstance(inp.get("command"), str) and set(inp) <= {"command", "description",
                                                                                     "timeout"}:
        return inp["command"]
    return json.dumps(inp, ensure_ascii=False, indent=1, sort_keys=True)


def floor_of(tool: str, inp: dict):
    """The safety floor's reading of a shell tool's command, or None for other tools."""
    shell = SHELL_TOOLS.get(tool)
    if not shell:
        return None
    from . import guard
    return guard.floor(str(inp.get("command") or ""), shell)


def permit_gated(tool: str) -> bool:
    """A tool whose every call needs its own approval and a one-use permit (Google Docs/Sheets writes)."""
    try:
        from .mcp_google import gated
        return bool(str(tool).startswith("mcp__") and gated(tool))
    except Exception:  # noqa: BLE001
        return False


def issue_permit(tool: str, inp: dict):
    try:
        from .mcp_google import issue_permit as issue
        issue(tool, inp)
    except Exception:  # noqa: BLE001
        traceback.print_exc()


# ============================================================================================== rules
class Rules:
    """Per-sister, per-tool standing answers. An "ask" rule always beats an "always" rule."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self.lock = threading.Lock()

    def load(self) -> list:
        try:
            d = json.loads(self.path.read_text(encoding="utf-8"))
            return [r for r in d if isinstance(r, dict)] if isinstance(d, list) else []
        except (OSError, ValueError):
            return []

    def get(self, sister: str, tool: str) -> str | None:
        found = {r.get("rule") for r in self.load() if r.get("sister") in (sister, "*") and r.get("tool") == tool}
        return "ask" if "ask" in found else "always" if "always" in found else None

    def add(self, sister: str, tool: str, rule: str = "always"):
        with self.lock:
            rows = [r for r in self.load() if not (r.get("sister") == sister and r.get("tool") == tool
                                                   and r.get("rule") == rule)]
            rows.append({"sister": sister, "tool": tool, "rule": rule, "added": time.strftime("%Y-%m-%d %H:%M")})
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with open(self.path, "w", encoding="utf-8", newline="\n") as f:
                json.dump(rows, f, indent=1, ensure_ascii=False)


# ============================================================================================== broker
class Pending:
    """One open question. resolve() is first-answer-wins: the desktop card, the phone, the timeout or a stop."""

    def __init__(self, job_id, sister, name, tool, inp, text, can_always, request_id):
        self.id = uuid.uuid4().hex[:8]
        self.job_id, self.sister, self.name = job_id, sister, name
        self.tool, self.input, self.text = tool, inp, text
        self.can_always, self.request_id = can_always, request_id
        self.event = threading.Event()
        self.verdict, self.via = None, None
        self._lock = threading.Lock()

    def resolve(self, verdict: str, via: str) -> bool:
        with self._lock:
            if self.verdict is not None:
                return False
            self.verdict, self.via = verdict, via
        self.event.set()
        return True


class Broker:
    def __init__(self, app, rules: Rules, timeout_s: float = TIMEOUT_S, clock=time.monotonic):
        self.app = app
        self.rules = rules
        self.timeout_s = timeout_s
        self.clock = clock
        self.open: dict[str, Pending] = {}
        self.phones: list = []           # objects with offer(pending) and closed(pending) (telegram.Link)
        self.lock = threading.Lock()

    def decide(self, job: dict, persona: dict, req: dict, cancelled=None) -> tuple[dict, str]:
        """(control_response payload, outcome) for one can_use_tool request. Blocks while a person decides."""
        rid, tool, inp = req["request_id"], req.get("tool") or "unknown", req.get("input") or {}
        if len(json.dumps(inp, ensure_ascii=False)) > MAX_REVIEWABLE_INPUT_CHARS:
            return deny_payload(rid, DENY_TOO_LARGE), "too large"
        fl = floor_of(tool, inp)
        if fl is not None and fl.verdict:
            return deny_payload(rid, DENY_NEVER.format(label=fl.verdict.label)), "never"
        if tool in READ_ONLY_TOOLS:
            return allow_payload(rid, inp), "read-only"
        sister = str(persona.get("key") or job.get("agent") or "sister")
        once = permit_gated(tool)
        rule = None if once else self.rules.get(sister, tool)
        clear = fl is None or fl.clear
        if rule == "always" and clear:
            return allow_payload(rid, inp), "always rule"
        text = shown_input(tool, inp)
        p = Pending(job.get("id"), sister, persona.get("name") or "A sister", tool, inp, text,
                    can_always=clear and rule != "ask" and not once, request_id=rid)
        verdict = self.ask(p, fl, cancelled)
        if verdict == "always" and p.can_always:
            self.rules.add(sister, tool, "always")
        if verdict in ("allow", "always"):
            if once:
                issue_permit(tool, p.input)
            return allow_payload(rid, p.input), f"allowed ({p.via})"
        msg = {"expired": DENY_EXPIRED, "cancelled": DENY_CANCELLED}.get(verdict, DENY_BY_USER)
        return deny_payload(rid, msg), f"{verdict or 'deny'} ({p.via})"

    # ------------------------------------------------------------------ the card and the phone
    def card(self, p: Pending, fl) -> tuple[str, str]:
        title = (f"{p.name} wants to run a command" if p.tool in SHELL_TOOLS else
                 f"{p.name} wants to use {p.tool}")
        why = "\n\nI can't read this command to the end, so only you can allow it." if fl is not None and \
            not fl.clear else ""
        job = p.job_id or ""
        return title, f"Tool: {p.tool}\n\n{p.text}{why}\n\n(Job {job}. No answer in 10 minutes = no.)"

    def ask(self, p: Pending, fl=None, cancelled=None) -> str:
        cancelled = cancelled or (lambda: False)
        title, detail = self.card(p, fl)
        with self.lock:
            self.open[p.id] = p
        cq = getattr(self.app, "consents", None)
        card_id = None
        try:
            if cq is not None and hasattr(cq, "request_async"):
                card_id, done, box = cq.request_async(title, detail, "Allow once", p.can_always, live=p.id)

                def watch():
                    done.wait()
                    p.resolve(box.get("r") or "deny", "desktop")
                threading.Thread(target=watch, daemon=True, name=f"live-card-{p.id}").start()
            else:      # an app without the non-blocking card (preview, tests): the blocking card in a thread
                def blocking():
                    try:
                        v = self.app.consent(title, detail, allow_label="Allow once", can_always=p.can_always)
                    except Exception:  # noqa: BLE001
                        traceback.print_exc()
                        v = "deny"
                    p.resolve(v, "desktop")
                threading.Thread(target=blocking, daemon=True, name=f"live-card-{p.id}").start()
            try:
                self.app.earcon("agent-needs-you")
            except Exception:  # noqa: BLE001
                pass
            for ph in list(self.phones):
                try:
                    ph.offer(p)
                except Exception:  # noqa: BLE001
                    traceback.print_exc()
            end = self.clock() + self.timeout_s
            while not p.event.wait(0.1):
                if cancelled():
                    p.resolve("cancelled", "stopped")
                elif self.clock() >= end:
                    p.resolve("expired", "timeout")
        finally:
            with self.lock:
                self.open.pop(p.id, None)
            if card_id is not None and p.via != "desktop":
                try:
                    cq.close_card(card_id, "deny")      # the card goes away; the first answer already stands
                except Exception:  # noqa: BLE001
                    traceback.print_exc()
            for ph in list(self.phones):
                try:
                    ph.closed(p)
                except Exception:  # noqa: BLE001
                    traceback.print_exc()
        print(f"[live-approval] {p.name} {p.tool}: {p.verdict} via {p.via}", flush=True)
        return p.verdict

    def answer(self, pid: str, verdict: str, via: str = "phone") -> bool:
        """An answer from outside the card (the phone). False when it's gone or someone answered first."""
        with self.lock:
            p = self.open.get(pid)
        return bool(p) and p.resolve(verdict if verdict in ("allow", "deny") else "deny", via)


def get(app, data_dir: Path | None = None) -> Broker:
    """The app's broker (made on first use; telegram.py and jobs.py both reach it)."""
    b = app.__dict__.get("live_approvals") if hasattr(app, "__dict__") else None
    if b is None:
        if data_dir is None:
            from .config import ROOT
            data_dir = ROOT / "data" / "jobs"
        b = Broker(app, Rules(Path(data_dir) / "approval_rules.json"))
        try:
            app.live_approvals = b
        except AttributeError:
            pass
    return b
