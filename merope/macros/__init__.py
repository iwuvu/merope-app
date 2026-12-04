"""App macros: deterministic recipes for everyday deliveries, exposed to the model as one tool

    TOOL: {"name": "do_app", "args": {"app": "whatsapp", "action": "send_file", "args": {"chat": "...", "name": "..."}}}

Why: the drive (screen steps) guesses; a macro reads the app's accessibility tree through merope.plat, acts on named
controls and proves every step (header shows the chat, clipboard holds the file, the attachment preview is there, a
new message bubble appeared). This is HeyClicky's order: connected app > recipe > shell > browser > screen.

Every action returns a result dict (see result()):
    {"ok": bool, "ending": ENDING, "evidence": [str, ...], "detail": str, "ask"?: str, "route"?: str}
ENDING is one of HeyClicky's typed endings: Finished, UserTookOver, SafetyStop, CouldNotSee, OutOfAgentMessages,
Failed, plus NeedsYou when the macro needs an answer (several files match, the chat is ambiguous) and never guesses.

A module per app (whatsapp.py, files.py, apps.py, mail.py) has NAME, ACTIONS {action: fn(ctx, args) -> result} and
optionally DESCRIBE {action: one line}, guard(action, args, ctx, g) -> guard.Verdict and setup(app).
Consent works like the drive: the registry guard judges the call; sends ask again at the commit point with the
verified details (macro_consent), unless the user's own request named the target and the thing to send ("their
request is the approval"), the target is a trusted chat, or the permission mode is full. A "no" is remembered for
the rest of the turn (declined / note_declined, shared with the drive).
"""
from __future__ import annotations

import json
import sys
import time
import traceback

from ..tools import Tool

ENDINGS = ("Finished", "UserTookOver", "SafetyStop", "CouldNotSee", "OutOfAgentMessages", "Failed", "NeedsYou")
REGISTRY: dict = {}  # app name -> module


def result(ok: bool, ending: str, evidence=None, detail: str = "", **kw) -> dict:
    assert ending in ENDINGS, ending
    r = {"ok": bool(ok), "ending": ending, "evidence": [str(e) for e in (evidence or []) if str(e).strip()],
         "detail": str(detail or "")}
    r.update({k: v for k, v in kw.items() if v not in (None, "")})
    return r


def finished(evidence, detail="", **kw):
    return result(True, "Finished", evidence, detail, **kw)


def failed(detail, evidence=None, ending="Failed", **kw):
    return result(False, ending, evidence, detail, **kw)


def needs_you(question, evidence=None, detail="", **kw):
    return result(False, "NeedsYou", evidence, detail or question, ask=question, **kw)


# ------------------------------------------------------------------------------------------- turn-wide "no"
def _turn(app):
    return getattr(app, "turn_id", None)


def declined(app, category: str) -> bool:
    """True when the user said no to this kind of step earlier in this turn (drive and macros share it)."""
    t, cats = getattr(app, "_merope_declined", (None, set()))
    return t == _turn(app) and category in cats


def note_declined(app, category: str):
    t, cats = getattr(app, "_merope_declined", (None, set()))
    if t != _turn(app):
        cats = set()
    cats.add(category)
    try:
        app._merope_declined = (_turn(app), cats)
    except Exception:  # noqa: BLE001
        pass


# ------------------------------------------------------------------------------------------- context
class Ctx:
    """What a macro action gets. p is the merope.plat backend (tests pass a fake). wait() sleeps in small steps
    and returns False once the turn is cancelled."""

    def __init__(self, app, user_text: str = "", cancelled=None, p=None, sleep=None, dry_run: bool = False):
        self.app = app
        self.user_text = user_text or ""
        self.cancelled = cancelled or (lambda: False)
        self._p = p
        self.sleep = sleep or time.sleep
        self.dry_run = bool(dry_run)
        self.steps: list[str] = []
        self.talk = None          # takeover.CursorTalk while the recipe runs with the overlay (run())
        self.halo_rect = None

    @property
    def p(self):
        if self._p is None:
            from .. import plat
            self._p = plat.get()
        return self._p

    @property
    def mac(self) -> bool:
        return getattr(self.p, "name", "") == "mac" or sys.platform == "darwin"

    def key(self, combo: str) -> str:
        """ctrl+v on Windows, cmd+v on the Mac."""
        return combo.replace("ctrl+", "cmd+") if self.mac else combo

    def wait(self, s: float) -> bool:
        end = time.monotonic() + s
        while True:
            if self.cancelled():
                return False
            left = end - time.monotonic()
            if left <= 0:
                return True
            self.sleep(min(0.05, left))
            if self.sleep is not time.sleep:   # a fake sleep: don't spin on the real clock
                return not self.cancelled()

    def cfg(self, *keys, default=None):
        c = getattr(self.app, "cfg", None) or {}
        for k in keys:
            if not isinstance(c, dict):
                return default
            c = c.get(k)
            if c is None:
                return default
        return c

    def step(self, line: str):
        self.steps.append(line)
        print(f"[do_app] {line}", flush=True)
        if self.talk is not None:     # a short label beside the cursor, the step count on the halo
            from .. import takeover as T
            self.talk.say(line)
            T.halo(self.talk.fx, True, self.halo_rect, "", len(self.steps))

    def guard(self):
        reg = getattr(self.app, "tools", None)
        if reg is not None and hasattr(reg, "guard"):
            return reg.guard
        from .. import guard as G
        return G.Guard(self.app)


def macro_consent(ctx: Ctx, category: str, title: str, detail: str, allow_label: str = "Go ahead",
                  preapproved: str = "") -> tuple[bool, str]:
    """The commit-point card (sends, closing apps). preapproved: why no card is needed ("" = ask unless the mode
    says otherwise). Returns (allowed, how)."""
    if declined(ctx.app, category):
        return False, "you said no to this earlier in this turn"
    try:
        mode = ctx.guard().mode()
    except Exception:  # noqa: BLE001
        mode = "auto"
    if mode == "full":
        return True, "full permission mode"
    if preapproved:
        return True, preapproved
    if mode == "ask":
        return True, "you approved this do_app call"
    try:
        verdict = ctx.app.consent(title, detail, allow_label=allow_label, can_always=False)
    except TypeError:
        verdict = ctx.app.consent(title, detail)
    if verdict in ("allow", "always"):
        return True, "you said yes"
    note_declined(ctx.app, category)
    return False, "you didn't allow it"


# ------------------------------------------------------------------------------------------- the tool
def _load():
    if REGISTRY:
        return REGISTRY
    from . import apps, files, mail, whatsapp
    for m in (whatsapp, files, apps, mail):
        REGISTRY[m.NAME] = m
    return REGISTRY


def _split(args: dict) -> tuple[str, str, dict]:
    app = str(args.get("app") or "").strip().lower().replace(" ", "")
    action = str(args.get("action") or "").strip().lower().replace("-", "_").replace(" ", "_")
    inner = args.get("args")
    if isinstance(inner, str):
        try:
            inner = json.loads(inner)
        except ValueError:
            inner = {}
    if not isinstance(inner, dict):
        inner = {k: v for k, v in args.items() if k not in ("app", "action", "args")}
    if "." in action and not app:
        app, action = action.split(".", 1)
    app = {"files": "files", "file": "files", "explorer": "files", "finder": "files", "apps": "app",
           "application": "app", "email": "mail", "gmail": "mail", "wa": "whatsapp"}.get(app, app)
    return app, action, inner


def _fx_act(fx, on):
    try:
        if fx is not None and hasattr(fx, "act"):
            fx.act(on=on)
    except Exception:  # noqa: BLE001
        pass


def run(app_obj, args: dict, ctx_extra: dict | None = None, p=None, sleep=None) -> dict:
    """Run one macro and return its result dict (tests call this directly)."""
    reg = _load()
    name, action, inner = _split(args or {})
    mod = reg.get(name)
    if mod is None:
        return failed(f"no macros for {name!r}; apps: {', '.join(sorted(reg))}")
    fn = mod.ACTIONS.get(action)
    if fn is None:
        return failed(f"{name} has no action {action!r}; actions: {', '.join(sorted(mod.ACTIONS))}")
    extra = ctx_extra or {}
    ctx = Ctx(app_obj, extra.get("text") or "", extra.get("cancelled"), p=p, sleep=sleep,
              dry_run=bool(inner.get("dry_run")))
    t0 = time.monotonic()
    fx = getattr(app_obj, "fx", None) if not ctx.dry_run else None
    _fx_act(fx, True)   # the buddy turns into an arrow while the recipe runs (merope/fx_cursor.py)
    if fx is not None:
        from .. import takeover as T
        ctx.talk = T.CursorTalk(fx)
        try:
            fg = ctx.p.foreground()
            if fg and not ctx.p.is_own_window(fg):
                ctx.halo_rect = getattr(fg, "rect", None)
        except Exception:  # noqa: BLE001
            pass
        T.halo(fx, True, ctx.halo_rect, "", 0)
    try:
        r = fn(ctx, inner)
    except Exception as e:  # noqa: BLE001 - a broken recipe reports, it never crashes the turn
        traceback.print_exc()
        r = failed(f"{name}.{action} broke: {type(e).__name__}: {e}")
    finally:
        _fx_act(fx, False)
        if fx is not None:
            from .. import takeover as T
            T.halo(fx, False)
    if ctx.cancelled() and r.get("ending") not in ("Finished",):
        r = dict(r, ok=False, ending="UserTookOver", detail="stopped by the user. " + r.get("detail", ""))
    r["seconds"] = round(time.monotonic() - t0, 2)
    r["steps"] = ctx.steps[-12:]
    return r


def format_result(name: str, action: str, r: dict) -> str:
    if r.get("ending") == "NeedsYou":
        head = f"NEEDS YOU ({name}.{action}): {r.get('ask') or r.get('detail')}"
    elif r.get("ok"):
        head = f"OK ({name}.{action}, Finished): {r.get('detail') or 'done'}"
    else:
        head = f"FAILED ({name}.{action}, {r.get('ending')}): {r.get('detail')}"
    lines = [head]
    if r.get("evidence"):
        lines.append("evidence:\n" + "\n".join(f"- {e}" for e in r["evidence"]))
    if r.get("route"):
        lines.append("next: " + r["route"])
    if not r.get("ok") and r.get("ending") != "NeedsYou":
        lines.append("Tell the user it isn't done; don't claim it worked.")
    return "\n".join(lines)


def do_app(args, ctx):
    app = (ctx or {}).get("app")
    name, action, _ = _split(args or {})
    r = run(app, args, ctx)
    print(f"[do_app] {name}.{action} -> {r.get('ending')} in {r.get('seconds')} s", flush=True)
    _ladder_note(app, name, action, r, ctx)
    out = format_result(name, action, r)
    if not r.get("ok") and app is not None:   # a head start for the retry (merope/knowhow.py)
        try:
            from .. import knowhow
            hint = knowhow.head_start(app, f"{name} {action} {(ctx or {}).get('text') or ''}")
            if hint:
                out += "\n" + hint
        except Exception:  # noqa: BLE001
            traceback.print_exc()
    return out


def _ladder_note(app, name, action, r, ctx):
    """Count the run on the skill ladder (merope/tiers/ladder.py, Tier 3) and feed the know-how store. Never raises."""
    if app is None or r.get("ending") == "NeedsYou":
        return
    try:
        from ..tiers import ladder
        ladder.note_task(app, f"{name}.{action}", 3, bool(r.get("ok")), r.get("ending", ""),
                         {"why": r.get("detail", ""), "steps": r.get("steps") or [], "evidence": r.get("evidence") or []},
                         app_name=name, cancelled=(ctx or {}).get("cancelled"), user_text=(ctx or {}).get("text") or "")
    except Exception:  # noqa: BLE001
        traceback.print_exc()


def describe(args) -> str:
    name, action, inner = _split(args or {})
    bits = ", ".join(f"{k}: {str(v)[:120]}" for k, v in inner.items())
    return f"Merope will run the {name} recipe '{action}'.\n\n{bits}"


def guard_do_app(args, ctx, g):
    from .. import guard as G
    name, action, inner = _split(args or {})
    mod = _load().get(name)
    if mod is not None and hasattr(mod, "guard"):
        v = mod.guard(action, inner, ctx or {}, g)
        if v is not None:
            return v
    return G.allow("programs", "", f"{name}.{action}")


def tool_line() -> str:
    reg = _load()
    acts = "; ".join(f"{n}: {', '.join(m.ACTIONS)}" for n, m in reg.items())
    return acts


def hint_keys(text: str) -> list:
    """Backup keyboard shortcuts an app's recipe knows, for the drive's retries (no app names in drive.py)."""
    out = []
    for m in _load().values():
        f = getattr(m, "hint_keys", None)
        if f:
            try:
                out += [k for k in f(text) if k not in out]
            except Exception:  # noqa: BLE001
                pass
    return out


def setup(app):
    for m in _load().values():
        f = getattr(m, "setup", None)
        if f:
            try:
                f(app)
            except Exception:  # noqa: BLE001
                traceback.print_exc()
    app.tools.register(Tool(
        "do_app", "app recipes that act on named controls and prove each step (" + tool_line() + "). "
        "whatsapp send_file {chat, path|name}, send_text {chat, text}, open_chat {chat}; files find {name}, "
        "reveal/open/copy_to_clipboard {path}; app launch/focus/close {name}; mail send_with_attachment {to, subject, "
        "body, path, send?}. dry_run:true stops before sending. Prefer this over drive",
        '{"app": str, "action": str, "args": {...}}', "ask", do_app, describe, guard=guard_do_app,
        max_result=3000))
