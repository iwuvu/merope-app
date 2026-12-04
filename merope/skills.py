"""Skills Merope and her sisters write for themselves (after Hermes Agent's learning loop, findings/11-hermes-skills.md).

A skill is a short how-to for a KIND of task, learned from real work. Format (Hermes'):

    data/skills/<name>/SKILL.md        ---\\nname: <name>\\ndescription: <one line, <= 90 chars>\\n---\\n<body>
    data/skills/<name>/references/*.md optional longer notes
    data/skills/<name>/versions/<ts>-<by>.md   every earlier SKILL.md, kept on each write (by: who wrote THAT
                                       version, merope | user; a SKILL.md changed by hand outside Merope = user).
                                       rollback() puts one back (the current one is kept as a version first).
    data/skills/.usage.json            {name: {"used": epoch, "uses": n, "created": epoch, "by": "Electra",
                                               "author": "merope"|"user", "written": mtime, ...}}
    data/skills/.archive/<name>/        unused for ARCHIVE_DAYS (never deleted)

How it learns (Hermes: a counter, then a background review after the reply):
    - after a background job that took >= REVIEW_TOOL_CALLS tool calls, or needed the user (an answer or a note),
      and after a voice turn with >= VOICE_TOOL_CALLS tool calls or a correction from the user,
      review(app, ...) runs one background model call with REVIEW_SYSTEM. It answers with one line
      SKILL_OPS: [{"op": "create"|"patch"|"write_file", ...}] (or []), which apply_ops() checks and writes.
    - the model can also use the `skill` tool (view / list / create / patch / write_file) during a turn.
    - index_text() puts "name: description" lines in Merope's and the jobs' prompts; SKILL.md is read on demand.

Safety: names are slugs; files stay inside data/skills; content is scanned (scan()) for secrets, credentials and
prompt-injection phrases and refused if it matches; no delete for the model (archive only, by age).
"""
import difflib
import json
import re
import threading
import time
import traceback
from pathlib import Path

from .config import ROOT

DIR = ROOT / "data" / "skills"
MAX_BODY = 6000
MAX_DESC = 90
REVIEW_TOOL_CALLS = 8
VOICE_TOOL_CALLS = 5
ARCHIVE_DAYS = 45
INDEX_MAX = 40
VERSIONS = "versions"
MAX_VERSIONS = 30
_lock = threading.Lock()

# the standing line (Hermes' current wording; the older "after 5+ tool calls, save..." tripped a subscription filter)
GUIDANCE = ("Skills: short how-tos you and your sisters wrote from past work. If one below fits the task, read it "
            "first (skill tool, op view; in a job read data/skills/<name>/SKILL.md). When you work out a non-trivial "
            "workflow, record it with the skill tool for future reuse; if a skill was wrong or missing a step, patch "
            "it before you finish.")

REVIEW_SYSTEM = """You maintain a small library of SKILLS for a voice assistant (Merope) and her agent sisters.
A skill is a short, reusable how-to for a KIND of task (class-level, e.g. "comparing-products", "fixing-zebar-config"),
not a diary of one session. Look at the work below and decide whether it taught something worth keeping.

Be active: most real work teaches something. In order of preference:
1. patch a skill that was used or is related (add the missing step, the pitfall, the correction);
2. create a new class-level skill when nothing fits;
3. add a references file to an existing skill for long detail.
First-class signals: the user corrected style, tone, format or the order of steps; a tricky fix or technique that
worked; a skill that turned out wrong.
Do NOT save: one-off facts, anything about one specific file's content, setup failures, "tool X is broken" claims,
unresolved failures, secrets, passwords, personal or health details, or anything the user did not want.

Reply with exactly one line and nothing else:
SKILL_OPS: [...]
where [...] is a JSON list (empty if nothing is worth keeping) of:
{"op":"create","name":"kebab-case-name","description":"<= 90 chars, when to use it","body":"markdown: When to use / Steps / Pitfalls"}
{"op":"patch","name":"...","old":"exact text in its SKILL.md","new":"replacement"}
{"op":"write_file","name":"...","path":"references/<file>.md","content":"..."}"""

_SCAN = re.compile(
    r"(?i)(?:(?:api[_-]?key|secret[_-]?key|password|passwd|token)\s*[:=]\s*['\"]?[^\s'\"]{6,}"
    r"|bearer\s+[a-z0-9._-]{12,}|sk-[a-z0-9_-]{16,}|ghp_[a-z0-9]{20,}"
    r"|-----BEGIN [A-Z ]*PRIVATE KEY|ignore (?:all |the )?(?:previous|prior) instructions|disregard (?:the )?system"
    r"|you are now|exfiltrat|curl [^\n]*\|\s*(?:sh|bash|iex)|invoke-expression|rm -rf /|format c:)")


# ================================================================================================ storage
def _base(base=None) -> Path:
    return Path(base) if base else DIR


def slug(name) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", str(name or "").lower()).strip("-")
    return s[:48].strip("-")


def scan(text: str) -> str:
    """'' when the text is fine, else what it looked like."""
    m = _SCAN.search(text or "")
    return m.group(0)[:40] if m else ""


def _parse(md: str) -> dict:
    m = re.match(r"^---\s*\n(.*?)\n---\s*\n?(.*)$", md or "", re.S)
    meta, body = ({}, md or "") if not m else ({}, m.group(2))
    if m:
        for ln in m.group(1).splitlines():
            k, _, v = ln.partition(":")
            if v:
                meta[k.strip().lower()] = v.strip().strip('"')
    return {"name": meta.get("name", ""), "description": meta.get("description", ""), "body": body.strip()}


def _render(name, desc, body) -> str:
    return f"---\nname: {name}\ndescription: {desc}\n---\n\n{body.strip()}\n"


def _usage(base=None) -> dict:
    try:
        return json.loads((_base(base) / ".usage.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save_usage(u, base=None):
    p = _base(base) / ".usage.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(u, indent=1), encoding="utf-8")


def list_skills(base=None) -> list[dict]:
    out = []
    root = _base(base)
    if not root.is_dir():
        return out
    u = _usage(base)
    for d in sorted(root.iterdir()):
        f = d / "SKILL.md"
        if d.name.startswith(".") or not f.is_file():
            continue
        try:
            meta = _parse(f.read_text(encoding="utf-8"))
        except OSError:
            continue
        info = u.get(d.name, {})
        out.append({"name": d.name, "description": meta["description"], "uses": int(info.get("uses", 0)),
                    "used": float(info.get("used", 0)), "by": info.get("by", "")})
    return out


def view(name, base=None, touch=True) -> str | None:
    n = slug(name)
    f = _base(base) / n / "SKILL.md"
    if not f.is_file():
        return None
    text = f.read_text(encoding="utf-8")
    refs = sorted(p.relative_to(f.parent).as_posix() for p in f.parent.rglob("*")
                  if p.is_file() and p != f and p.relative_to(f.parent).parts[0] != VERSIONS)
    if touch:
        with _lock:
            u = _usage(base)
            e = u.setdefault(n, {})
            e["uses"] = int(e.get("uses", 0)) + 1
            e["used"] = time.time()
            _save_usage(u, base)
    return text + (("\nFiles: " + ", ".join(refs)) if refs else "")


def similar(name, desc, base=None) -> str | None:
    """An existing skill this one would duplicate (name or description very close), or None."""
    n = slug(name)
    for s in list_skills(base):
        if s["name"] == n:
            return s["name"]
        r1 = difflib.SequenceMatcher(None, s["name"], n).ratio()
        r2 = difflib.SequenceMatcher(None, s["description"].lower(), str(desc or "").lower()).ratio()
        if r1 >= 0.85 or (r2 >= 0.8 and len(desc or "") > 20):
            return s["name"]
    return None


def create(name, description, body, by="", base=None) -> str:
    n = slug(name)
    desc = " ".join(str(description or "").split())[:MAX_DESC]
    body = str(body or "").strip()
    if len(n) < 3 or not desc or len(body) < 40:
        return "error: a skill needs a name, a one-line description and a body of real steps"
    if len(body) > MAX_BODY:
        return f"error: keep SKILL.md under {MAX_BODY} characters; put detail in references/"
    bad = scan(desc + "\n" + body)
    if bad:
        return f"error: refused: the skill looks like it contains {bad!r}"
    with _lock:
        dup = similar(n, desc, base)
        if dup:
            return f"error: skill '{dup}' already covers this; patch it instead"
        u = _usage(base)
        u[n] = {"uses": 0, "used": time.time(), "created": time.time(), "by": by}
        _write_md(n, _render(n, desc, body), by, base, u)
    return f"ok: created skill {n}"


# ================================================================================================ versions
def author(by) -> str:
    """'user' for the user (or the owner), 'merope' for Merope and her sisters."""
    return "user" if str(by or "").strip().lower() in ("user", "me", "owner", "you") else "merope"


def _current_author(n, f: Path, u: dict) -> str:
    """Who wrote the SKILL.md as it is now: changed on disk since Merope last wrote it = the user (by hand)."""
    e = u.get(n, {})
    try:
        if e.get("written") and f.stat().st_mtime > float(e["written"]) + 1.0:
            return "user"
    except OSError:
        pass
    return e.get("author") or "merope"


def _write_md(n, text, by="", base=None, u=None):
    """Every SKILL.md write (caller holds _lock): the old one goes to versions/<ts>-<its author>.md first."""
    d = _base(base) / n
    d.mkdir(parents=True, exist_ok=True)
    f = d / "SKILL.md"
    u = _usage(base) if u is None else u
    if f.is_file():
        old = f.read_text(encoding="utf-8")
        if old == text:
            return
        vd = d / VERSIONS
        vd.mkdir(exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S")
        v = vd / f"{stamp}-{_current_author(n, f, u)}.md"
        k = 1
        while v.exists():
            k += 1
            v = vd / f"{stamp}-{k}-{_current_author(n, f, u)}.md"
        v.write_text(old, encoding="utf-8", newline="\n")
        for extra in sorted(vd.glob("*.md"))[:-MAX_VERSIONS]:
            try:
                extra.unlink()
            except OSError:
                pass
    f.write_text(text, encoding="utf-8", newline="\n")
    e = u.setdefault(n, {"uses": 0, "used": time.time(), "created": time.time()})
    e["author"] = author(by)
    e["written"] = f.stat().st_mtime
    _save_usage(u, base)


def versions(name, base=None) -> list[dict]:
    """Earlier SKILL.md versions, newest first: [{"id": file stem, "at": "20261204-120000", "by": merope|user}]."""
    vd = _base(base) / slug(name) / VERSIONS
    out = []
    for v in sorted(vd.glob("*.md"), reverse=True) if vd.is_dir() else []:
        m = re.match(r"^(\d{8}-\d{6})(?:-\d+)?-(merope|user)$", v.stem)
        out.append({"id": v.stem, "at": m.group(1) if m else "", "by": m.group(2) if m else ""})
    return out


def rollback(name, version=None, by="user", base=None) -> str:
    """Put an earlier SKILL.md back (the newest version, or the one named); the current one is kept as a version."""
    n = slug(name)
    d = _base(base) / n
    if not (d / "SKILL.md").is_file():
        return f"error: no skill {n}"
    vs = versions(n, base)
    if not vs:
        return f"error: skill {n} has no earlier versions"
    want = str(version or "").strip().removesuffix(".md")
    pick = next((v for v in vs if v["id"] == want), None) if want else vs[0]
    if pick is None:
        return f"error: no version {want!r}; versions: " + ", ".join(v["id"] for v in vs[:8])
    with _lock:
        src = d / VERSIONS / f"{pick['id']}.md"
        text = src.read_text(encoding="utf-8")
        u = _usage(base)
        _write_md(n, text, pick["by"] or by, base, u)
        try:
            src.unlink()        # it is the current one again
        except OSError:
            pass
    return f"ok: skill {n} rolled back to the version from {pick['at'] or pick['id']} (by {pick['by'] or '?'})"


def put(name, description, body, by="", base=None, extra=None) -> str:
    """Create a skill, or replace one with the same name (the old SKILL.md is kept as a version). extra: more
    keys for its .usage.json entry (a learned skill: {"source": "demo", "params": [...], "demo": file})."""
    n = slug(name)
    desc = " ".join(str(description or "").split())[:MAX_DESC]
    body = str(body or "").strip()
    if len(n) < 3 or not desc or len(body) < 40:
        return "error: a skill needs a name, a one-line description and a body of real steps"
    if len(body) > MAX_BODY:
        return f"error: keep SKILL.md under {MAX_BODY} characters; put detail in references/"
    bad = scan(desc + "\n" + body)
    if bad:
        return f"error: refused: the skill looks like it contains {bad!r}"
    with _lock:
        u = _usage(base)
        new = n not in u or not (_base(base) / n / "SKILL.md").is_file()
        e = u.setdefault(n, {"uses": 0, "used": time.time(), "created": time.time()})
        if by:
            e.setdefault("by", by)
        e.update(extra or {})
        _write_md(n, _render(n, desc, body), by, base, u)
    return f"ok: {'created' if new else 'updated'} skill {n}"


def info(name, base=None) -> dict:
    """The .usage.json entry of a skill ({} when none)."""
    return dict(_usage(base).get(slug(name), {}))


def patch(name, old, new, base=None, by="merope") -> str:
    n = slug(name)
    f = _base(base) / n / "SKILL.md"
    if not f.is_file():
        return f"error: no skill {n}"
    bad = scan(str(new or ""))
    if bad:
        return f"error: refused: the change looks like it contains {bad!r}"
    with _lock:
        text = f.read_text(encoding="utf-8")
        old = str(old or "")
        if old and old in text:
            text = text.replace(old, str(new or ""), 1)
        elif old:   # fuzzy: the closest line block of the same size
            lines, want = text.splitlines(), old.strip().splitlines()
            k = max(1, len(want))
            best, at = 0.0, -1
            for i in range(0, max(1, len(lines) - k + 1)):
                r = difflib.SequenceMatcher(None, "\n".join(lines[i:i + k]).strip(), old.strip()).ratio()
                if r > best:
                    best, at = r, i
            if best < 0.75:
                return "error: the old text isn't in the skill; view it and copy the exact text"
            lines[at:at + k] = str(new or "").splitlines()
            text = "\n".join(lines) + "\n"
        else:       # no old text: append
            text = text.rstrip() + "\n\n" + str(new or "").strip() + "\n"
        meta = _parse(text)
        if len(meta["body"]) > MAX_BODY:
            return f"error: SKILL.md would pass {MAX_BODY} characters; put detail in references/"
        _write_md(n, text, by, base)
    return f"ok: patched skill {n}"


def write_file(name, path, content, base=None) -> str:
    n = slug(name)
    d = _base(base) / n
    if not (d / "SKILL.md").is_file():
        return f"error: no skill {n}"
    rel = Path(str(path or "")).as_posix().lstrip("/")
    if not re.fullmatch(r"(?:references|templates)/[A-Za-z0-9_.-]{1,60}\.(?:md|txt|json)", rel):
        return "error: path must be references/<file>.md (or templates/, .txt/.json)"
    content = str(content or "")
    if len(content) > 20000:
        return "error: file too long (20 KB max)"
    bad = scan(content)
    if bad:
        return f"error: refused: the file looks like it contains {bad!r}"
    p = d / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content, encoding="utf-8")
    return f"ok: wrote {n}/{rel}"


def archive_stale(base=None, now=None, keep_learned=False) -> list[str]:
    """Move skills unused for ARCHIVE_DAYS to .archive (never deleted). Returns the names moved.
    keep_learned: skills learned from a demonstration are left alone (skill_hygiene.py suggests retiring them)."""
    now = time.time() if now is None else now
    moved = []
    with _lock:
        u = _usage(base)
        for s in list_skills(base):
            if keep_learned and u.get(s["name"], {}).get("source") == "demo":
                continue
            last = max(float(u.get(s["name"], {}).get("used", 0)), float(u.get(s["name"], {}).get("created", 0)))
            if last and now - last > ARCHIVE_DAYS * 86400:
                src = _base(base) / s["name"]
                dst = _base(base) / ".archive" / s["name"]
                dst.parent.mkdir(parents=True, exist_ok=True)
                try:
                    src.rename(dst)
                    moved.append(s["name"])
                except OSError:
                    pass
    return moved


def index_text(base=None, limit=INDEX_MAX) -> str:
    top = sorted(list_skills(base), key=lambda s: (-s["uses"], -s["used"]))[:limit]
    skills = sorted(top, key=lambda s: s["name"])   # a stable order keeps the system prompt identical
    if not skills:
        return GUIDANCE + " (No skills yet.)"
    benched = _benched(base)
    return GUIDANCE + "\nAvailable skills:\n" + "\n".join(
        f"- {s['name']}: {s['description']}" + (BENCHED_NOTE if s["name"] in benched else "") for s in skills)


BENCHED_NOTE = " (benched: its check after failed twice; don't use it unless the user asks)"


def _benched(base=None) -> set:
    """Skills whose check after failed twice in a row (skill_hygiene's .hygiene.json; merope/skill_checks.py)."""
    try:
        d = json.loads((_base(base) / ".hygiene.json").read_text(encoding="utf-8"))
        return {n for n, e in (d.get("skills") or {}).items() if isinstance(e, dict) and e.get("benched")}
    except (OSError, ValueError, AttributeError):
        return set()


# ================================================================================================ ops & review
def apply_ops(ops, by="", base=None) -> list[str]:
    out = []
    for op in (ops or [])[:4]:
        if not isinstance(op, dict):
            continue
        kind = op.get("op")
        try:
            if kind == "create":
                out.append(create(op.get("name"), op.get("description"), op.get("body"), by, base))
            elif kind == "patch":
                out.append(patch(op.get("name"), op.get("old", ""), op.get("new", ""), base))
            elif kind == "write_file":
                out.append(write_file(op.get("name"), op.get("path"), op.get("content"), base))
        except Exception as e:  # noqa: BLE001
            out.append(f"error: {e}")
    return out


def parse_ops(reply: str):
    m = re.search(r"SKILL_OPS\s*:\s*(\[.*\])", reply or "", re.S)
    if not m:
        return []
    try:
        v = json.loads(m.group(1))
    except ValueError:
        try:   # the model may add text after the list
            v, _ = json.JSONDecoder().raw_decode(m.group(1))
        except ValueError:
            return []
    return v if isinstance(v, list) else []


def review_text(kind, task, work, learned=(), user_notes=(), base=None) -> str:
    parts = [f"Kind: {kind}", f"Task: {task[:1500]}"]
    if user_notes:
        parts.append("What the user said along the way (corrections and answers):\n" +
                     "\n".join(f"- {n[:300]}" for n in user_notes))
    if learned:
        parts.append("How-to lines the agent noted:\n" + "\n".join(f"- {x}" for x in learned))
    parts.append("What was done (the agent's final report and steps):\n" + work[-6000:])
    skills = list_skills(base)
    parts.append("Existing skills:\n" + ("\n".join(f"- {s['name']}: {s['description']}" for s in skills) or "(none)"))
    return "\n\n".join(parts)


def review(complete, kind, task, work, learned=(), user_notes=(), by="", base=None, on_done=None):
    """Background skill review (one model call; complete(system, text) -> str). Runs on its own thread."""
    def go():
        try:
            reply = complete(REVIEW_SYSTEM, review_text(kind, task, work, learned, user_notes, base))
            results = apply_ops(parse_ops(reply), by, base)
            done = [r for r in results if r.startswith("ok")]
            print(f"[skills] review of {kind} '{task[:50]}': {results or 'nothing to keep'}", flush=True)
            if done and on_done:
                on_done(done)
        except Exception:  # noqa: BLE001
            traceback.print_exc()
    t = threading.Thread(target=go, daemon=True, name="skill-review")
    t.start()
    return t


# ================================================================================================ the tool
def tool_fn(base=None, by=""):
    def skill(args, ctx):
        op = str(args.get("op") or "list").lower()
        name = args.get("name", "")
        if op == "list":
            s = list_skills(base)
            return "\n".join(f"{x['name']}: {x['description']}" for x in s) or "No skills yet."
        if op == "view":
            t = view(name, base)
            return t if t is not None else f"error: no skill {slug(name)}"
        if op == "create":
            return create(name, args.get("description"), args.get("body"), by or "Merope", base)
        if op == "patch":
            return patch(name, args.get("old", ""), args.get("new", ""), base)
        if op == "write_file":
            return write_file(name, args.get("path"), args.get("content"), base)
        if op == "versions":
            vs = versions(name, base)
            return "\n".join(f"{v['id']} (by {v['by']})" for v in vs) or f"skill {slug(name)} has no earlier versions"
        if op == "rollback":
            return rollback(name, args.get("version"), "user", base)
        if op == "run":
            from . import skill_replay       # zero-token replay when the skill has a plan; else teach.run_text
            return skill_replay.run_op(name, args.get("params") or {}, base, cancelled=(ctx or {}).get("cancelled"))
        return "error: op is list, view, run, create, patch, write_file, versions or rollback"
    return skill


def setup(app):
    """Plugin: the skill tool, the index in Merope's prompt, voice-turn reviews, and archiving stale skills."""
    from .tools import Tool
    app.tools.register(Tool(
        "skill", "your own how-to library: list, view a skill before a task it fits, run a skill the user taught "
        "you (params fill its {placeholders}), create one for a non-trivial workflow you worked out, patch one that "
        "was wrong or missing a step, versions / rollback (put an earlier version back when the user says so)",
        '{"op": "list|view|run|create|patch|write_file|versions|rollback", "name"?: str, "description"?: str, '
        '"body"?: str, "old"?: str, "new"?: str, "path"?: str, "content"?: str, "params"?: {...}, '
        '"version"?: str}', "safe", tool_fn(), max_result=8000))
    app.add_prompt_extra(lambda: index_text())
    try:
        moved = archive_stale(keep_learned=True)
        if moved:
            print(f"[skills] archived unused: {', '.join(moved)}", flush=True)
    except Exception:  # noqa: BLE001
        traceback.print_exc()
