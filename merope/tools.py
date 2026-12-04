"""Tool registry. The model calls a tool by writing a line:

    TOOL: {"name": "file_read", "args": {"path": "C:/notes.txt"}}

After the reply finishes, Merope runs the calls (asking you first for risky ones), sends the results back,
and the model continues in a new round (up to MAX_ROUNDS), like HeyClicky's BrainToolRunner loop.
"""
import json
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime
from typing import Callable

MAX_ROUNDS = 4
RESULT_CHARS = 2500
# tools whose results are worth more room (file chunks, command output)
RESULT_CHARS_BY_TOOL = {"file_read": 20000, "shell_exec": 8000, "file_list": 8000, "job_status": 6000}
NOT_NOW_S = 30 * 60
# tools whose consent cards offer "Not now (30 min)": a no that also blocks the tool (or the scope) for 30 minutes.
# start_job asks inside its own function (jobs.py); the scope below covers that card too.
NOT_NOW_TOOLS = {"drive", "insert_text", "edit_typed", "start_job"}


@dataclass
class Tool:
    name: str
    description: str            # one line the model reads
    args: str = ""              # compact argument hint, e.g. '{"path": str}'
    risk: str = "safe"          # "safe" runs at once; "ask" needs your OK (unless always-allowed)
    fn: Callable = None         # fn(args: dict, ctx: dict) -> str
    describe: Callable = None   # optional: describe(args) -> text shown on the consent card
    enabled: Callable = field(default=lambda: True)
    max_result: int | None = None  # result cap in characters (default RESULT_CHARS)
    can_later: bool | None = None  # consent card offers "Not now (30 min)" (None: name in NOT_NOW_TOOLS)
    # optional permission classifier (merope/guard.py): guard(args, ctx, guard) -> guard.Verdict. Tools with one
    # follow permissions.mode (auto / ask / full); tools without one keep the plain risk rule above.
    guard: Callable = None


class ToolRegistry:
    def __init__(self, app):
        self.app = app
        self.tools: dict[str, Tool] = {}
        self._lock = threading.Lock()
        self.blocked: dict[str, float] = {}   # tool name or scope key -> "Not now" ends (epoch seconds)
        self._tl = threading.local()          # .scope: the tool whose function is running (consent cards in it)
        self.clock = time.time
        self._guard = None

    @property
    def guard(self):
        """The permission guard (merope/guard.py), made on first use."""
        if self._guard is None:
            from .guard import Guard
            self._guard = Guard(self.app)
        return self._guard

    @guard.setter
    def guard(self, g):
        self._guard = g

    def pre_approved(self) -> bool:
        """True while a guarded tool runs that the guard (or the user's card) already approved, so cards inside
        the tool's function (e.g. reading outside the workspace) are not asked a second time."""
        return bool(getattr(self._tl, "approved", False))

    def register(self, tool: Tool):
        with self._lock:
            self.tools[tool.name] = tool

    def active(self):
        return [t for t in self.tools.values() if t.enabled()]

    def prompt_section(self) -> str:
        tools = self.active()
        if not tools:
            return ""
        lines = ["Tools: to use one, write a line TOOL: {\"name\":\"...\",\"args\":{...}} after your SAY lines. "
                 "You get the results in a follow-up message; then continue with SAY lines. Use tools only when needed."]
        for t in sorted(tools, key=lambda t: t.name):
            lines.append(f"- {t.name} {t.args}: {t.description}")
        return "\n".join(lines)

    def allowed_always(self, name: str) -> bool:
        return bool(self.app.cfg.get("tools", {}).get("always_allow", {}).get(name))

    def set_always(self, name: str):
        self.app.cfg.setdefault("tools", {}).setdefault("always_allow", {})[name] = True
        self.app.save_config()

    # ---------------------------------------------------------------- "Not now (30 min)"
    def block(self, key: str, seconds: float = NOT_NOW_S) -> float:
        until = self.clock() + seconds
        with self._lock:
            self.blocked[key] = until
        return until

    def blocked_until(self, key: str) -> float | None:
        with self._lock:
            until = self.blocked.get(key)
            if until is not None and until <= self.clock():
                self.blocked.pop(key, None)
                until = None
        return until

    @staticmethod
    def not_now_text(until: float) -> str:
        return f"error: the user said not now; try again after {datetime.fromtimestamp(until).strftime('%H:%M')}"

    def later_scope(self) -> str | None:
        """The key a consent card asked right now (on this thread) blocks when the user picks Not now."""
        return getattr(self._tl, "scope", None)

    def note_not_now(self, key: str | None = None, until: float | None = None) -> float:
        """A consent card answered "Not now": block its scope (app.consent calls this). until: already blocked."""
        key = key or self.later_scope()
        if until is None:
            until = self.block(key) if key else self.clock() + NOT_NOW_S
        self._tl.not_now = until
        return until

    def _can_later(self, tool: Tool) -> bool:
        return tool.can_later if tool.can_later is not None else tool.name in NOT_NOW_TOOLS

    def run(self, call: dict, ctx: dict) -> str:
        name = str(call.get("name", ""))
        # models write arguments under "args", "arguments" or "input", or flat next to "name": take any of them
        args = call.get("args") or call.get("arguments") or call.get("input") or             {k: v for k, v in call.items() if k not in ("name", "args", "arguments", "input")}
        if isinstance(args, str):
            try:
                args = json.loads(args)
            except ValueError:
                args = {}
        if not isinstance(args, dict):
            args = {}
        tool = self.tools.get(name)
        if not tool or not tool.enabled():
            return f"error: no tool named {name!r}"
        later = self._can_later(tool)
        if later:
            until = self.blocked_until(name)
            if until:
                return self.not_now_text(until)
        self._tl.scope, self._tl.not_now = (name if later else None), None
        if tool.guard is not None:
            try:
                out = self._run_guarded(tool, args, ctx)
            finally:
                self._tl.scope = None
                self._tl.approved = False
            out = "" if out is None else str(out)
            cap = tool.max_result or RESULT_CHARS_BY_TOOL.get(name, RESULT_CHARS)
            return out if len(out) <= cap else out[:cap] + f"\n…[{len(out) - cap} more chars]"
        try:
            if tool.risk == "ask" and not self.allowed_always(name):
                detail = tool.describe(args) if tool.describe else json.dumps(args, indent=2, ensure_ascii=False)
                verdict = self.app.consent(f"Merope wants to use {name}", detail)
                if verdict == "notnow" or self._tl.not_now:
                    return self.not_now_text(self._tl.not_now or self.block(name))
                if verdict not in ("allow", "always"):
                    return "error: the user did not allow this"
                if verdict == "always":
                    self.set_always(name)
            try:
                out = tool.fn(args, ctx)
            except Exception as e:  # noqa: BLE001
                out = f"error: {type(e).__name__}: {e}"
            if self._tl.not_now:  # a card inside the tool (start_job's) got "Not now"
                out = self.not_now_text(self._tl.not_now)
        finally:
            self._tl.scope = None
        out = "" if out is None else str(out)
        cap = tool.max_result or RESULT_CHARS_BY_TOOL.get(name, RESULT_CHARS)
        return out if len(out) <= cap else out[:cap] + f"\n…[{len(out) - cap} more chars]"

    def _run_guarded(self, tool: Tool, args: dict, ctx: dict) -> str:
        """Auto mode: the tool's classifier decides run / ask / refuse (merope/guard.py)."""
        from . import guard as G
        g = self.guard
        name = tool.name
        try:
            verdict = tool.guard(args, ctx or {}, g)
        except Exception as e:  # noqa: BLE001 - a broken classifier asks rather than runs
            verdict = G.ask("commands", f"I couldn't check this action ({type(e).__name__}).", f"Used {name}",
                            can_always=False)
        d = g.decide(tool, verdict, ctx)
        v = d.verdict
        if d.action == "refuse":
            if v.category == "gui_script":  # the right way exists (do_app / drive / browser): point at it
                return f"error: refused: {v.reason}"
            return f"error: refused, Merope never does this: {v.reason} Don't try another way; tell the user."
        if d.action == "ask":
            detail = tool.describe(args) if tool.describe else json.dumps(args, indent=2, ensure_ascii=False)
            if d.via == "ask mode":
                title, body = f"Merope wants to use {name}", detail
                can_always = True
            else:
                title, body = G.card_text(name, v, detail)
                can_always = v.can_always
            verdict_ui = self.app.consent(title, body, can_always=can_always) if not can_always \
                else self.app.consent(title, body)
            if verdict_ui == "notnow" or self._tl.not_now:
                return self.not_now_text(self._tl.not_now or self.block(name))
            if verdict_ui not in ("allow", "always"):
                return "error: the user did not allow this"
            if verdict_ui == "always" and can_always:
                self.set_always(name)
            via = "you"
        else:
            via = d.via
        self._tl.approved = g.mode() != "ask" or d.action == "ask"
        backups = g.prepare(v) if g.mode() != "ask" or v.backups else []
        try:
            out = tool.fn(args, ctx)
        except Exception as e:  # noqa: BLE001
            out = f"error: {type(e).__name__}: {e}"
        if self._tl.not_now:
            out = self.not_now_text(self._tl.not_now)
        ok = not str(out or "").startswith("error")
        if ok:
            g.note_created(v)
            if via in ("auto", "full", "always", "your request", "model check", "your rule"):
                g.audit(name, v, via, backups)
                g.activity(v, via)
        return out
