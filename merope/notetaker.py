"""Study notes with a sister: "note this revision session with me". Like HeyClicky's live note (findings/3 §1.1: a
job's note.md that the agent keeps with note/note_add/note_tick tools, shown as paper on the dock), but it follows the
live conversation instead of a background job.

While a session is on, every turn (the user's question + Merope's answer) goes to a quick background model call that
picks out what is worth keeping, and the note grows by itself:
  Questions          what was asked (and the answer in a line)
  Where you slipped  what the user got wrong or hesitated on
  Remember           the point to keep, with a trick (mnemonic, rule of thumb) when there is one
The user can also say "note that", "screenshot this question" or "I got this one wrong": Merope then calls note_add /
note_screenshot. stop_notes finishes and opens the note.

Files: data/notes/<date>-<topic>/note.md (rendered), notes.json (entries), q<N>.jpg (screenshots).
One sister keeps the note (default Asterope, or whoever the user names); she says one line when she starts and ends.
"""
import base64
import json
import re
import threading
import time
from pathlib import Path

from .config import ROOT
from .tools import Tool

NOTES = ROOT / "data" / "notes"
DEFAULT_WHO = "Asterope"
MAX_ENTRIES = 300

EXTRACT = """You keep revision notes for a student while they study with an assistant. From ONE exchange, return ONLY a JSON object:
{"question": "<the question studied, short; empty if this exchange was not a study question>",
 "answer": "<the correct answer in one short line, or empty>",
 "slip": "<what the student got wrong, mixed up or wasn't sure about; empty if nothing>",
 "remember": "<the one point to remember, short; empty if none>",
 "trick": "<a memory trick, mnemonic or rule of thumb for it if there is a good one; empty otherwise>",
 "screenshot": <true if the question is on screen and worth keeping as a picture, else false>}
Small talk, settings and commands are not study: return {"question": ""}. Keep each field under 25 words."""


def _slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", str(s or "").lower()).strip("-")[:40] or "session"


def save_paper(title: str, markdown: str, root: Path | None = None) -> Path:
    """A paper card's "Save as note" (fx event paper_save): data/notes/papers/<date>-<title>.md, never overwriting."""
    folder = Path(root or NOTES) / "papers"
    folder.mkdir(parents=True, exist_ok=True)
    base = f"{time.strftime('%Y-%m-%d')}-{_slug(title) if title else 'paper'}"
    path, n = folder / f"{base}.md", 2
    while path.exists():
        path, n = folder / f"{base}-{n}.md", n + 1
    body = str(markdown or "").strip() or f"# {title}"
    tmp = path.with_suffix(".part")
    tmp.write_text(body + "\n", encoding="utf-8")
    tmp.replace(path)
    return path


def _json_obj(text: str) -> dict:
    m = re.search(r"\{.*\}", str(text or ""), re.S)
    if not m:
        return {}
    try:
        d = json.loads(m.group(0))
    except ValueError:
        return {}
    return d if isinstance(d, dict) else {}


class Notes:
    def __init__(self, app, root: Path | None = None):
        self.app = app
        self.root = Path(root or NOTES)
        self.lock = threading.Lock()
        self.session = None           # {"dir", "topic", "focus", "who", "started", "entries": [...]}
        self.listeners = []           # fn(extract dict) after each followed turn (merope/progress.py)
        self._load_active()

    # ---- session ------------------------------------------------------------------------------------------
    def _active_file(self):
        return self.root / "active.json"

    def _load_active(self):
        try:
            d = json.loads(self._active_file().read_text(encoding="utf-8"))
            folder = Path(d["dir"])
            s = json.loads((folder / "notes.json").read_text(encoding="utf-8"))
            s["dir"] = str(folder)
            self.session = s
        except (OSError, ValueError, KeyError, TypeError):
            self.session = None

    def start(self, topic="", focus="", who="") -> dict:
        with self.lock:
            if self.session:
                return self.session
            topic = str(topic or "revision").strip()[:60]
            folder = self.root / f"{time.strftime('%Y-%m-%d-%H%M')}-{_slug(topic)}"
            folder.mkdir(parents=True, exist_ok=True)
            self.session = {"dir": str(folder), "topic": topic, "focus": str(focus or "").strip()[:200],
                            "who": str(who or DEFAULT_WHO).strip()[:30] or DEFAULT_WHO,
                            "started": time.strftime("%Y-%m-%d %H:%M"), "entries": []}
            self._save()
            self._active_file().write_text(json.dumps({"dir": str(folder)}), encoding="utf-8")
            return self.session

    def stop(self) -> dict | None:
        with self.lock:
            s, self.session = self.session, None
            try:
                self._active_file().unlink()
            except OSError:
                pass
            return s

    def path(self) -> Path | None:
        return Path(self.session["dir"]) / "note.md" if self.session else None

    # ---- entries ------------------------------------------------------------------------------------------
    def add(self, question="", answer="", slip="", remember="", trick="", image_b64=None, merge=False) -> dict | None:
        """One entry; merge=True folds it into the last entry (a correction or a trick for the same question)."""
        e = {k: str(v or "").strip()[:300] for k, v in
             (("question", question), ("answer", answer), ("slip", slip), ("remember", remember), ("trick", trick))}
        with self.lock:
            s = self.session
            if not s or not any(e.values()) and not image_b64:
                return None
            ents = s["entries"]
            if merge and ents:
                last = ents[-1]
                for k, v in e.items():
                    if v and (k != "question" or not last.get("question")):
                        last[k] = (last.get(k, "") + " " + v).strip() if k in ("slip", "remember", "trick") \
                            and last.get(k) and v not in last[k] else v
                e = last
            elif ents and e["question"] and ents[-1].get("question", "").lower() == e["question"].lower():
                for k, v in e.items():       # the same question again: fill in what's new
                    if v and not ents[-1].get(k):
                        ents[-1][k] = v
                e = ents[-1]
            else:
                if len(ents) >= MAX_ENTRIES:
                    return None
                e["n"] = len(ents) + 1
                ents.append(e)
            if image_b64:
                name = f"q{e.get('n', len(ents))}.jpg"
                try:
                    (Path(s["dir"]) / name).write_bytes(base64.b64decode(image_b64))
                    e["image"] = name
                except (OSError, ValueError):
                    pass
            self._save()
            return e

    def _save(self):
        s = self.session
        folder = Path(s["dir"])
        (folder / "notes.json").write_text(json.dumps({k: v for k, v in s.items() if k != "dir"}, indent=1,
                                                      ensure_ascii=False), encoding="utf-8")
        (folder / "note.md").write_text(render(s), encoding="utf-8")

    def counts(self) -> dict:
        ents = self.session["entries"] if self.session else []
        return {"questions": sum(1 for e in ents if e.get("question")),
                "slips": sum(1 for e in ents if e.get("slip")),
                "tricks": sum(1 for e in ents if e.get("trick") or e.get("remember"))}

    # ---- following the conversation ---------------------------------------------------------------------------
    def follow(self, text: str, reply: str, shot=None):
        """After each turn (background thread): ask the model what to keep from this exchange."""
        if not self.session or not str(text or "").strip():
            return
        focus = self.session.get("focus") or ""
        prompt = (f"What to note: {focus or 'questions, where the student slipped, what to remember with a trick'}.\n"
                  f"Student: {text}\nAssistant: {reply}")
        try:
            d = _json_obj(self.app.complete(EXTRACT, prompt, max_chars=2000))
        except Exception as e:  # noqa: BLE001
            print(f"[notes] {e}", flush=True)
            return
        for fn in list(self.listeners):
            try:
                fn(d)
            except Exception as e:  # noqa: BLE001
                print(f"[notes] listener: {e}", flush=True)
        if not d.get("question") and not d.get("slip"):
            return
        img = None
        if d.get("screenshot") and shot is not None and getattr(shot, "images", None):
            img = shot.images[0][0]
        self.add(d.get("question"), d.get("answer"), d.get("slip"), d.get("remember"), d.get("trick"), img)


def render(s: dict) -> str:
    ents = s.get("entries") or []
    out = [f"# Revision notes: {s.get('topic') or 'session'}", "",
           f"_{s.get('started', '')} · kept by {s.get('who') or DEFAULT_WHO}_"]
    if s.get("focus"):
        out += ["", f"> Noting: {s['focus']}"]
    out += ["", "## Questions", ""]
    qs = [e for e in ents if e.get("question")]
    for e in qs:
        line = f"{e.get('n', '')}. {e['question']}"
        if e.get("answer"):
            line += f"  \n   **Answer:** {e['answer']}"
        if e.get("image"):
            line += f"  \n   ![question {e.get('n', '')}]({e['image']})"
        out.append(line)
    if not qs:
        out.append("_Nothing yet._")
    slips = [e for e in ents if e.get("slip")]
    out += ["", "## Where you slipped", ""]
    out += [f"- {('Q' + str(e['n']) + ': ') if e.get('question') else ''}{e['slip']}" for e in slips] or ["_None so far._"]
    rem = [e for e in ents if e.get("remember") or e.get("trick")]
    out += ["", "## Remember", ""]
    for e in rem:
        bit = e.get("remember") or ""
        if e.get("trick"):
            bit = (bit + f" **Trick:** {e['trick']}").strip()
        out.append(f"- {bit}")
    if not rem:
        out.append("_Nothing yet._")
    return "\n".join(out) + "\n"


def prompt_line(notes: Notes) -> str:
    s = notes.session
    if not s:
        return ("Study notes: when the user wants someone to note a revision or study session with them (the "
                "questions, where they slipped, things to remember with a trick), call start_notes; a sister then "
                "follows every turn and keeps the note by herself.")
    c = notes.counts()
    return (f"{s['who']} is keeping revision notes now (topic: {s['topic']}; {c['questions']} questions, "
            f"{c['slips']} slips so far). Every turn is noted automatically. When the user says note that, I got it "
            "wrong, or remember this trick, call note_add; screenshot this question: note_screenshot; done: stop_notes.")


def _who(app, name: str) -> str:
    name = str(name or "").strip()
    if not name:
        return DEFAULT_WHO
    try:
        from . import agents_cast as ac
        key = ac.find_key(app.cfg.get("jobs", {}), name)
        if key:
            return ac.persona(app.cfg.get("jobs", {}), key)["name"]
    except Exception:  # noqa: BLE001
        pass
    return name[:30]


def _meeting_on(app) -> bool:
    meet = getattr(app, "meetings", None)
    return bool(meet is not None and meet.on())


def setup(app):
    notes = Notes(app)
    app.notes = notes

    def start_notes(args, ctx):
        if notes.session:
            s = notes.session
            return f"already on: {s['who']} is noting '{s['topic']}' in {notes.path()}"
        s = notes.start(args.get("topic"), args.get("focus"), _who(app, args.get("who")))
        app.log("sys", f"{s['who']} is taking revision notes: {s['topic']}")
        return (f"ok: {s['who']} is noting this session ('{s['topic']}'). She follows every turn by herself. Tell the "
                f"user in one SAY line that {s['who']} is taking notes.")

    def note_add(args, ctx):
        if not notes.session:
            return "error: no notes session; call start_notes first"
        e = notes.add(args.get("question"), args.get("answer"), args.get("slip"), args.get("remember"),
                      args.get("trick"), merge=bool(args.get("same_question", True)) and not args.get("question"))
        return "ok: noted" if e else "error: nothing to note"

    def note_screenshot(args, ctx):
        if not notes.session:
            return "error: no notes session; call start_notes first"
        shot = (ctx or {}).get("shot")
        imgs = getattr(shot, "images", None)
        if not imgs:
            return "error: no screenshot this turn"
        e = notes.add(args.get("question") or "", image_b64=imgs[0][0], merge=not args.get("question"))
        return "ok: screenshot kept with the question" if e else "error: couldn't keep it"

    def stop_notes(args, ctx):
        s = notes.stop()
        if not s:
            meet = getattr(app, "meetings", None)     # "stop notes" during a meeting (merope/meetings.py)
            if meet is not None and meet.on():
                meet.stop("user")
                return "ok: stopped the meeting notes; the summary card follows. Say one short line."
            return "error: no notes session"
        note = Path(s["dir"]) / "note.md"
        app.log("sys", f"Revision notes saved: {note}")
        if args.get("open", True):
            try:
                from .oshelp import startfile
                startfile(note)
            except Exception:  # noqa: BLE001
                pass
        n = sum(1 for e in s["entries"] if e.get("question"))
        slips = sum(1 for e in s["entries"] if e.get("slip"))
        return f"ok: {s['who']} saved {n} questions and {slips} slips to {note} and opened it."

    reg = app.tools.register
    reg(Tool("start_notes", "a sister notes this study/revision session with the user: the questions, where they "
             "slipped, what to remember with a trick. topic: what they revise; focus: what the user asked to note; "
             "who: a sister's name if they named one", '{"topic"?: str, "focus"?: str, "who"?: str}', "safe", start_notes))
    reg(Tool("note_add", "add to the revision notes now (the user said note that / I got it wrong / remember this "
             "trick); leave question out to add to the last question", '{"question"?: str, "answer"?: str, '
             '"slip"?: str, "remember"?: str, "trick"?: str}', "safe", note_add,
             enabled=lambda: notes.session is not None))
    reg(Tool("note_screenshot", "keep this turn's screenshot of the question in the revision notes",
             '{"question"?: str}', "safe", note_screenshot, enabled=lambda: notes.session is not None))
    reg(Tool("stop_notes", "finish the revision notes and open them (or end the meeting notes)", '{"open"?: bool}',
             "safe", stop_notes, enabled=lambda: notes.session is not None or _meeting_on(app)))
    app.add_prompt_extra(lambda: prompt_line(notes), dynamic=True)

    def after_turn(text, reply, shot):
        if notes.session:
            threading.Thread(target=notes.follow, args=(text, reply, shot), daemon=True, name="notes").start()
    if hasattr(app, "add_turn_hook"):
        app.add_turn_hook(after_turn)
