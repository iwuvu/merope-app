"""Watch me and learn (CLAUDE.md §0.7 Record -> Prune -> Abstract; Grok Bot's "learn from demonstration").

1. watch_me (the user says "watch me", "let me show you", "learn this"): a watch-only input hook
   (takeover.Lead.watching: Windows low-level hooks, macOS listen-only CGEventTap) records the user's real clicks,
   typing and hotkeys with the control under each (UI Automation / AX). The halo says "Watching and learning — say
   done or press Esc"; a question card with a Done button stays open. Recording stops on "done" (spoken, typed or
   the button), Esc, or after MAX_S (10 min). The demo goes to data/demos/<goal>-<ts>.json (source "watch").
2. learn(): demo -> SKILL.md through one model call (app.complete, the path skills.review uses). Before the call,
   rea.prune drops wandering clicks and Merope's own windows; typed values are offered as {placeholders}; the routes
   capabilities.py knows for that app are listed so the skill prefers API/MCP over clicks (§0.3).
3. offer(): "I learned 'send a WhatsApp text' — save it?" (askuser). Yes -> skills.put (an older SKILL.md of the
   same name is kept in versions/). Durable hand-off: data/pending/learn/<id>.json is written before the model call
   and removed only once the user answered; leftovers are retried at the next start (at most MAX_TRIES times).
4. learn_demo: the same for take-over demos already in data/demos (the newest not learned yet, or one by name).
5. Replay: a later request that matches a taught skill gets a context line naming it; skill op "run" replays the
   compiled plan with no model (skill_replay.py, O-H-V-A-C per step) and hands the model only the steps from the
   first one that fails; with no plan it fills the {placeholders} (run_text) and hands the steps to the model.
6. Upkeep: per-skill runs and a weekly suggest-only tidy (skill_hygiene.py); after a take-over she offers once to
   learn the recording (learn_offer.py).

Windows and macOS share every line here; only the hook and the element lookup differ (takeover.py). With no hook
(no permission) watch_me says so and records nothing.
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
import traceback
from pathlib import Path

from . import skills
from .config import ROOT

DATA = ROOT / "data"
WATCH_LABEL = "Watching and learning — say done or press Esc"
WATCH_QUESTION = "I'm watching. Do the task, then say done or press Esc."
DONE = "Done"
MAX_S = 600.0                 # 10 minutes, like Grok Bot
OUTBOX_DELAY_S = 40.0         # after start: let the app settle before asking about a leftover
MAX_TRIES = 4
PARAM_RE = re.compile(r"\{([a-z][a-z0-9_]{0,30})\}")
START_RE = re.compile(r"(?i)\b(?:watch me|watch how i|let me show you|i'?ll show you how|learn (?:this|how|from me)|"
                      r"teach you (?:how|this|to))\b")
_YES = ("save", "yes", "yeah", "yep", "sure", "ok", "okay", "keep", "update", "نعم", "ايوه", "احفظ")

LEARN_SYSTEM = """You turn a recorded demonstration (the user did a task on their computer while the voice assistant Merope watched) into ONE reusable skill: a SKILL.md Merope follows to do the task again later.
Rules:
- Prune: drop wasted, repeated, undone or mistaken steps (typos fixed with Backspace, clicks that led nowhere). Keep the shortest path that does the task.
- Abstract: values the user typed or picked that change next time (a contact, a message, a file name, a date) become {placeholders} in snake_case, e.g. {contact}, {message}. Fixed labels (button names, menu items) stay as they are. Never copy the typed values themselves into the skill.
- Route: if "Faster routes" lists an API or MCP tool that does this task, make it the preferred way (use_api with server/tool/args, placeholders in the args) and keep the screen steps as the fallback. Otherwise the steps name the app's controls (UI Automation / Accessibility names), keyboard shortcuts before mouse.
- Name the KIND of task, not this one instance ("send-whatsapp-text", not "text-ahmed-hello").
- Never write passwords, codes or secrets; a secret becomes {password} and is asked for each time.
- Check after: say what proves it worked, seen in the app once the task is done (the sent text in the chat, a "Saved" label, a file that exists). Merope checks it after every run and stops using a skill whose check keeps failing.
Reply with the SKILL.md only, exactly in this shape:
---
name: kebab-case-name
description: <= 90 chars: what it does, when to use it
title: <the task in a few plain words, e.g. send a WhatsApp text>
---

## When to use
<one line: the requests this fits>

## Fill in
- {placeholder}: what it is

## Preferred route
<the use_api call, or: Screen steps below (no API known)>

## Steps
1. ...

## Check after
- on screen: <text that shows once it worked, with {placeholders}>
- control: <a control that is there only once it worked> (optional)

## Pitfalls
- ..."""


# ================================================================================================ paths
def _paths(data=None):
    d = Path(data) if data else DATA
    return d / "demos", d / "pending" / "learn", d / "skills"


def _write_json(path: Path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding="utf-8", newline="\n")
    os.replace(tmp, path)


def _read_json(path: Path, default=None):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


# ================================================================================================ 1. watch
class Watcher:
    """One "watch me" recording on a takeover.Lead: Esc (the user's real key) stops it; nothing is ever blocked."""

    def __init__(self, lead):
        self.lead = lead
        self.stop_ev = threading.Event()
        self.why = ""
        b = lead.blocker
        if b is not None:
            feed = lead.watch.feed

            def on_user(**kw):
                if kw.get("key") == "Escape" and kw.get("kind") == "key_down" and not kw.get("injected"):
                    self.stop("esc")
                    return False
                return feed(**kw)
            b.on_user = on_user

    def stop(self, why: str):
        if not self.stop_ev.is_set():
            self.why = why
            self.stop_ev.set()


def own_ui(el) -> bool:
    """A control in Merope's own windows (her notch, island, question card): never part of a lesson."""
    el = el or {}
    aid = str(el.get("automation_id") or "")
    name = str(el.get("name") or "").strip().lower()
    return aid.startswith(("QApplication.", "QGuiApplication.")) or name in ("pythonw", "python", "merope")


def _default_lead(goal):
    from . import takeover as T
    try:
        from . import plat
        p = plat.get()
    except Exception:  # noqa: BLE001
        p = None
    return T.Lead.watching(p, goal, max_s=MAX_S + 60)


def record(app, goal: str = "", cancelled=None, *, lead_factory=None, ask_fn=None, clock=time.monotonic,
           max_s: float = MAX_S, data=None):
    """Watch the user until done / Esc / max_s. Returns (demo path or None, a line for the model)."""
    from . import takeover as T
    cancelled = cancelled or (lambda: False)
    ask_fn = ask_fn or (lambda q, o, c: _ask(app, q, o, c))
    demos, _, _ = _paths(data)
    fx = getattr(app, "fx", None)
    try:
        lead = (lead_factory or _default_lead)(goal)
    except Exception:  # noqa: BLE001 - no hook (macOS: Accessibility / Input Monitoring not granted)
        traceback.print_exc()
        return None, ("I couldn't watch the mouse and keyboard on this computer (the input permission is missing), "
                      "so nothing was recorded. Tell the user, and that they can grant it in Settings.")
    w = Watcher(lead)
    t0 = clock()
    T.halo(fx, True, None, WATCH_LABEL)
    try:
        ans = ask_fn(WATCH_QUESTION, [DONE],
                     lambda: w.stop_ev.is_set() or cancelled() or clock() - t0 >= max_s)
        if ans is not None:
            w.stop("done")
        elif not w.why:
            w.stop("time" if clock() - t0 >= max_s else "cancelled")
        evs = lead.watch.finish() if lead.watch is not None else []
    finally:
        T.halo(fx, False)
        try:
            lead.close()
        except Exception:  # noqa: BLE001
            pass
    evs = [e for e in evs if not own_ui(e.get("element"))]
    if not any(e.get("kind") in ("mouse_down", "key_down", "wheel") for e in evs):
        return None, "You watched, but the user didn't do anything you could record. Ask whether to try again."
    path = T.save_demo(goal or "watched-task", evs, demos, source="watch")
    print(f"[teach] watched ({w.why}): {path}", flush=True)
    return path, ""


# ================================================================================================ 2. learn
def _actions(demo: dict) -> list[dict]:
    evs = demo.get("events") or []
    if evs:
        try:
            from .rea.prune import prune
            from .rea.trace import Event, normalise
            acts, _ = prune(normalise([Event.from_dict(e) for e in evs]))
            return [a.to_dict() for a in acts]
        except Exception:  # noqa: BLE001
            traceback.print_exc()
    return [a for a in (demo.get("actions") or []) if isinstance(a, dict)]


def _pname(el: dict, used: set) -> str:
    base = re.sub(r"[^a-z0-9]+", "_", str((el or {}).get("name") or "").lower()).strip("_")[:20].strip("_")
    base = re.sub(r"^(type|enter|search|write|message)_(a|an|the)_", "", base) or "value"
    if base[0].isdigit():
        base = "v_" + base
    n, k = base, 1
    while n in used:
        k += 1
        n = f"{base}_{k}"
    used.add(n)
    return n


def steps_of(demo: dict) -> tuple[list[str], list[dict]]:
    """The demo's actions as numbered lines for the model, and the typed values (candidate placeholders)."""
    lines, values, used = [], [], set()
    for a in _actions(demo):
        el = a.get("element") or {}
        if own_ui(el):
            continue
        name = " ".join(str(el.get("name") or "").split())[:60]
        where = f"'{name}' ({el.get('role') or 'control'})" if name and name != "(focused)" else \
            f"the {str(el.get('role') or 'focused control').lower()}"
        k = a.get("kind")
        if k in ("click", "double_click"):
            verb = "double-click" if k == "double_click" else ("right-click" if a.get("button") == "right" else "click")
            lines.append(f"{verb} {where}")
        elif k == "text":
            if a.get("secret"):
                lines.append(f"type a secret into {where} (never stored)")
            elif str(a.get("text") or "").strip():
                p = _pname(el, used)
                values.append({"name": p, "value": str(a["text"]), "field": name})
                lines.append(f"type {{{p}}} into {where}  [the user typed: {str(a['text'])[:80]!r}]")
        elif k == "key":
            lines.append(f"press {a.get('combo') or a.get('key') or '?'}" + (f" in {where}" if name else ""))
        elif k == "scroll":
            lines.append(f"scroll {'down' if float(a.get('dy') or 0) < 0 else 'up'} over {where}")
        elif k == "drag":
            lines.append(f"drag from {where}")
    return [f"{i}. {ln}" for i, ln in enumerate(lines, 1)], values


def routes_for(app, text: str) -> list[str]:
    caps = getattr(app, "capabilities", None) if app is not None else None
    if caps is None:
        return []
    try:
        return [caps.line_for(e) for e in caps.match(text, limit=4)]
    except Exception:  # noqa: BLE001
        return []


def learn_text(demo: dict, routes=()) -> str:
    lines, _ = steps_of(demo)
    parts = [f"Task (as the user named it): {demo.get('goal') or '(not named)'}",
             f"Computer: {'macOS' if demo.get('platform') == 'darwin' else 'Windows'}",
             "What the user did, in order (Merope's own windows already removed):\n" + ("\n".join(lines) or "(none)")]
    parts.append("Faster routes Merope can call for this app:\n" + ("\n".join(f"- {r}" for r in routes) or
                                                                     "(none known)"))
    return "\n\n".join(parts)


def parse_skill(reply: str, values=()) -> dict | None:
    """The model's SKILL.md -> {name, description, title, body, params}; None when it isn't one."""
    t = re.sub(r"^```[a-z]*\s*\n|\n```\s*$", "", str(reply or "").strip())
    m = re.search(r"---\s*\n(.*?)\n---\s*\n(.*)$", t, re.S)
    if not m:
        return None
    meta = {}
    for ln in m.group(1).splitlines():
        k, _, v = ln.partition(":")
        if v.strip():
            meta[k.strip().lower()] = v.strip().strip('"')
    name = skills.slug(meta.get("name", ""))
    desc = " ".join(meta.get("description", "").split())[:skills.MAX_DESC]
    body = m.group(2).strip()
    if len(name) < 3 or not desc or len(body) < 40:
        return None
    for v in sorted(values or (), key=lambda v: -len(v["value"])):   # a typed value the model kept: a placeholder
        lit = v["value"].strip()
        if len(lit) >= 3 and lit in body:
            body = body.replace(lit, "{" + v["name"] + "}")
    if "when to use" not in body.lower():
        body = f"## When to use\n{desc}\n\n{body}"
    title = " ".join(meta.get("title", "").split())[:60] or name.replace("-", " ")
    return {"name": name, "description": desc, "title": title, "body": body,
            "params": sorted(set(PARAM_RE.findall(body)))}


def learn(complete, demo: dict, routes=()) -> dict | None:
    """One model call: the demo -> a skill draft (None when the reply wasn't a usable SKILL.md)."""
    _, values = steps_of(demo)
    reply = complete(LEARN_SYSTEM, learn_text(demo, routes))
    return parse_skill(reply, values)


# ================================================================================================ 3. ask + outbox
def _ask(app, question, options, cancelled=None):
    from . import askuser
    return askuser.ask(app, question, options, cancelled)


def _learned(data=None) -> dict:
    demos, _, _ = _paths(data)
    return _read_json(demos / ".learned.json", {}) or {}


def _mark(demo_path, how: str, data=None):
    demos, _, _ = _paths(data)
    d = _learned(data)
    d[Path(str(demo_path)).name] = how
    _write_json(demos / ".learned.json", d)


def queue(demo_path, data=None) -> Path:
    """The durable hand-off: data/pending/learn/<id>.json, written before anything can fail."""
    _, outbox, _ = _paths(data)
    p = outbox / f"{time.strftime('%Y%m%d-%H%M%S')}-{Path(str(demo_path)).stem[:40]}.json"
    k = 1
    while p.exists():
        k += 1
        p = p.with_name(f"{p.stem}-{k}.json")
    _write_json(p, {"demo": str(demo_path), "state": "learn", "draft": None, "tries": 0, "t": time.time()})
    return p


def offer(app, draft: dict, demo_path="", *, ask_fn=None, cancelled=None, data=None) -> str | None:
    """Ask once before saving. None when the question was cancelled (stays in the outbox)."""
    ask_fn = ask_fn or (lambda q, o, c: _ask(app, q, o, c))
    _, _, sk = _paths(data)
    name, title = draft["name"], draft.get("title") or draft["name"].replace("-", " ")
    exists = (sk / name / "SKILL.md").is_file()
    q = f"I learned '{title}' — update the skill I have for it?" if exists else f"I learned '{title}' — save it?"
    ans = ask_fn(q, ["Save", "No"], cancelled)
    if ans is None:
        return None
    a = " ".join(str(ans).lower().split())
    if not any(a == y or a.startswith(y + " ") or a.startswith(y + ",") for y in _YES):
        if demo_path:
            _mark(demo_path, "declined", data)
        return f"The user didn't want '{title}' saved; nothing was kept."
    res = skills.put(name, draft["description"], draft["body"], "merope", sk,
                     extra={"source": "demo", "params": draft.get("params") or [], "title": title,
                            "demo": Path(str(demo_path)).name if demo_path else ""})
    if res.startswith("ok") and demo_path:
        _mark(demo_path, "saved:" + name, data)
        from . import skill_replay          # concrete steps -> a zero-token replay plan (skill_replay.py)
        skill_replay.compile_for(name, demo_path, draft, sk)
    return res


def process(app, entry: Path, *, complete=None, ask_fn=None, data=None, cancelled=None) -> str:
    """Take one outbox entry as far as it goes: learn (if not yet), ask, save. The entry goes once answered."""
    e = _read_json(entry)
    if not e:
        _rm(entry)
        return "error: unreadable hand-off"
    demo_path = e.get("demo", "")
    if e.get("draft") is None:
        demo = _read_json(demo_path)
        if not demo:
            _rm(entry)
            return f"error: the demo {Path(str(demo_path)).name} is gone"
        complete = complete or (lambda s, t: app.complete(s, t, max_chars=8000))
        try:
            draft = learn(complete, demo, routes_for(app, f"{demo.get('goal', '')} {demo.get('summary', '')}"))
        except Exception as ex:  # noqa: BLE001 - no model now: kept for the next start
            traceback.print_exc()
            return f"error: couldn't learn it now ({ex}); I'll try again later"
        if draft is None:
            e["tries"] = int(e.get("tries", 0)) + 1
            if e["tries"] >= MAX_TRIES:
                _rm(entry)
            else:
                _write_json(entry, e)
            return "error: the model's skill wasn't usable"
        e.update(draft=draft, state="ask")
        _write_json(entry, e)
    res = offer(app, e["draft"], demo_path, ask_fn=ask_fn, cancelled=cancelled, data=data)
    if res is None:
        return "The question was closed without an answer; I'll ask again next time."
    _rm(entry)
    print(f"[teach] {res}", flush=True)
    if res.startswith("ok"):
        _say(app, f"Saved. Next time just ask me to {e['draft'].get('title') or e['draft']['name']}.")
    return res


def _rm(p):
    try:
        Path(p).unlink()
    except OSError:
        pass


def _say(app, text):
    try:
        if hasattr(app, "speak"):
            app.speak(text)
    except Exception:  # noqa: BLE001
        pass


def retry_outbox(app, data=None, **kw) -> list[str]:
    """Leftover hand-offs (the app closed mid-way): each gets one more go, at most MAX_TRIES starts."""
    _, outbox, _ = _paths(data)
    out = []
    for f in sorted(outbox.glob("*.json")) if outbox.is_dir() else []:
        e = _read_json(f)
        if not e:
            _rm(f)
            continue
        e["tries"] = int(e.get("tries", 0)) + 1
        if e["tries"] > MAX_TRIES:
            _rm(f)
            continue
        _write_json(f, e)
        out.append(process(app, f, data=data, **kw))
    return out


def _background(app, entry, data=None):
    t = threading.Thread(target=lambda: process(app, entry, data=data), daemon=True, name="merope-learn")
    t.start()
    return t


# ================================================================================================ 4. demos on disk
def unlearned(data=None, limit: int = 8) -> list[Path]:
    demos, _, _ = _paths(data)
    done = _learned(data)
    fs = sorted(demos.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True) if demos.is_dir() else []
    return [f for f in fs if f.name not in done and not f.name.startswith(".")][:limit]


def pick_demo(which: str = "", data=None) -> Path | None:
    demos, _, _ = _paths(data)
    w = str(which or "").strip()
    if not w or w.lower() == "latest":
        fs = unlearned(data, 1)
        return fs[0] if fs else None
    p = demos / Path(w).name
    if p.suffix != ".json":
        p = p.with_suffix(".json")
    if p.is_file():
        return p
    hits = [f for f in unlearned(data, 50) if w.lower() in f.name.lower()]
    return hits[0] if hits else None


# ================================================================================================ 5. replay
def taught(base=None) -> list[dict]:
    """Skills learned from a demonstration: [{name, description, title, params}]."""
    u = skills._usage(base)
    out = []
    for s in skills.list_skills(base):
        e = u.get(s["name"], {})
        if e.get("source") == "demo":
            out.append({**s, "title": e.get("title", ""), "params": list(e.get("params") or [])})
    return out


def matching(text: str, base=None) -> dict | None:
    """The taught skill a request fits best (local words only, no model call), or None."""
    from .capabilities import tokens
    q = tokens(text)
    best, top = None, 0
    try:      # a benched skill (its check after failed twice, merope/skill_checks.py) is not offered by itself
        from .skill_hygiene import get as _hy
        hy = _hy(base)
    except Exception:  # noqa: BLE001
        hy = None
    for s in taught(base):
        if hy is not None and hy.benched(s["name"]):
            continue
        st = tokens(f"{s['name']} {s['title']} {s['description']}")
        core = tokens(f"{s['name']} {s['title']}")
        hit = len(q & st)
        if hit >= 2 and len(q & core) >= min(2, len(core)) and hit > top:
            best, top = s, hit
    return best


def run_text(name, params=None, base=None) -> str:
    """skill op run: the skill with its {placeholders} filled, and how to run it."""
    md = skills.view(name, base)
    if md is None:
        return f"error: no skill {skills.slug(name)}"
    body = skills._parse(md)["body"]
    vals = {str(k): str(v) for k, v in (params or {}).items() if str(v).strip()}
    body = re.sub(r"(?m)^(\s*[-*]\s*)\{([a-z][a-z0-9_]{0,30})\}(?=\s*:)",   # the Fill in list: name = value
                  lambda m: f"{m.group(1)}{m.group(2)} = {vals[m.group(2)]}" if m.group(2) in vals else m.group(0),
                  body)
    filled = PARAM_RE.sub(lambda m: vals.get(m.group(1), m.group(0)), body)
    missing = sorted(set(PARAM_RE.findall(filled)))
    head = (f"Do the skill '{skills.slug(name)}' now, step by step. Use the preferred route first (use_api / "
            "do_app); fall back to the screen steps only if it fails. Ask before sending or changing anything, "
            "as always.")
    if missing:
        head += " Still missing: " + ", ".join("{" + m + "}" for m in missing) + " — ask_user for them first, " \
                "don't guess."
    return head + "\n\n" + filled


def context_line(text: str, base=None) -> str | None:
    if START_RE.search(str(text or "")):
        return ("The user wants to teach you a task by showing it: call watch_me now (goal: the task in a few words) "
                "instead of doing it yourself.")
    s = matching(text, base)
    if s:
        ps = ", ".join(s["params"]) or "none"
        return (f"The user taught you this task: skill '{s['name']}' ({s['description']}). Run it with the skill "
                f"tool: op run, name {s['name']}, params from their words ({ps}).")
    return None


# ================================================================================================ tools + plugin
def watch_tool(app, data=None, background=True):
    def fn(args, ctx):
        goal = " ".join(str((args or {}).get("goal") or "").split())[:80]
        path, line = record(app, goal, (ctx or {}).get("cancelled"), data=data)
        if path is None:
            return line
        try:                                # a recording for an approved skill repair (skill_hygiene.py)
            from . import skill_hygiene
            fixed = skill_hygiene.get(Path(data) / "skills" if data else None).take_repair_demo(path, goal)
        except Exception:  # noqa: BLE001
            traceback.print_exc()
            fixed = None
        if fixed:
            _mark(path, "repair", data)
            return fixed
        entry = queue(path, data)
        if background:
            _background(app, entry, data)
        demo = _read_json(path, {}) or {}
        return (f"You watched the user ({demo.get('summary') or 'their steps'}). You're turning it into a skill now "
                "and will ask them before saving it: just say you've got it, briefly; don't redo the task.")
    return fn


def learn_demo_tool(app, data=None, background=True):
    def fn(args, ctx):
        which = str((args or {}).get("demo") or "latest")
        if which.lower() == "list":
            fs = unlearned(data)
            if not fs:
                return "No saved demonstrations waiting to be learned."
            return "\n".join(f"{f.name}: {(_read_json(f, {}) or {}).get('summary', '')[:120]}" for f in fs)
        p = pick_demo(which, data)
        if p is None:
            return "No saved demonstration like that (they come from take-overs and watch_me)."
        entry = queue(p, data)
        if background:
            _background(app, entry, data)
        return f"Learning from {p.name} now; you'll ask the user before saving the skill."
    return fn


def _startup(app, data=None, delay=OUTBOX_DELAY_S):
    def go():
        time.sleep(delay)
        t0 = time.time()
        while hasattr(app, "is_idle") and not app.is_idle() and time.time() - t0 < 600:
            time.sleep(2)
        try:
            for r in retry_outbox(app, data):
                print(f"[teach] leftover: {r}", flush=True)
        except Exception:  # noqa: BLE001
            traceback.print_exc()
    _, outbox, _ = _paths(data)
    if outbox.is_dir() and any(outbox.glob("*.json")):
        threading.Thread(target=go, daemon=True, name="merope-learn-outbox").start()


def setup(app):
    from .tools import Tool
    app.tools.register(Tool(
        "watch_me", "the user wants to SHOW you a task ('watch me', 'let me show you', 'learn this'): watch their "
        "real mouse and keys until they say done or press Esc (10 min max), then write a skill from it (asks "
        "before saving). goal: the task in a few words",
        '{"goal"?: str}', "safe", watch_tool(app)))
    app.tools.register(Tool(
        "learn_demo", "turn a saved demonstration (from a take-over or 'I'll show you') into a skill; asks before "
        "saving. demo: 'latest' (default), a file name from 'list', or 'list'",
        '{"demo"?: "latest|list|<file>"}', "safe", learn_demo_tool(app)))
    if hasattr(app, "add_context"):
        app.add_context(lambda text, shot=None: context_line(text))
    _startup(app)
    from . import learn_offer, skill_hygiene, skill_replay
    for mod in (skill_replay, skill_hygiene, learn_offer):   # zero-token replay, weekly tidy, learn after take-over
        try:
            mod.setup(app)
        except Exception:  # noqa: BLE001
            traceback.print_exc()
