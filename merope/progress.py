"""What she noticed: quiet detection of "solved / finished / slipped", and a one-time offer after a NEW task.

Signals (each explicit, checked after every answered turn; app.add_turn_hook):
  (a) phrase   the user's own words: done / finished / got it / solved it / that worked / it worked, خلصت / تم
  (b) ocr      words on screen near the last marks, read only in that region and only when a turn drew marks or ran
               a task: Correct / Incorrect / Sent / Saved / Done (merope/ocr.py, Windows OCR or Apple Vision)
  (c) task     a do_app / drive result ended OK (Finished)                       (merope/tiers/ladder.note_task)
  (d) notes    the notetaker's extract, while a notes session is on, says an answer was given (or a slip)
Actions, never anything shown as a suggestion:
  - one line in data/progress.jsonl: {t, kind: solved|finished|slipped, signal, skill?}
  - the skill ladder counts it (merope/tiers/ladder.py confirm), not for (c), which the ladder counted already
  - the notes get it when a notes session is on (not for (d), which came from the notes)
  - the drawings go (app.fx.clear) only when the finished thing is the walkthrough still on screen
recent(n) feeds Settings' "What she noticed" list.

Offer (merope/docs/self/compounding.md): a task that is NEW (no ladder entry, no Hermes skill for it) and finished on
the screen (Tier 3/4) or through the user's own take-over demo (data/demos/*.json) gets ONE question at the end of the
turn: "That was new. Want me to build a faster way for next time?" [best option, "Record my clicks as a workflow",
"No"]. The best option, in order: a connected MCP/API (capabilities.match), a findable free connector
(connectors.find_connector), a synthesized API from the site's traffic (websites), else a recorded click workflow.
Yes starts a background job and registers the route on the ladder as "building". "No" is remembered for 30 days;
a skill is never asked about twice; never during a walkthrough or while a question is open.
"""
import json
import re
import threading
import time
from pathlib import Path

from .config import ROOT

DATA = ROOT / "data"
NO_DAYS = 30
CLICKS = "Record my clicks as a workflow"
QUESTION = "That was new. Want me to build a faster way for next time?"

_SOLVED = re.compile(r"(?i)(?<!\w)(solved it|that worked|it worked|got it( right)?|nailed it)(?!\w)")
_FINISHED = re.compile(r"(?i)(?<!\w)(done|finished|all done|i'?m done|that'?s it)(?!\w)|(?<!\w)(خلصت|تم)(?!\w)")
_NEG = re.compile(r"(?i)\b(not|n't|never|didn'?t|isn'?t|haven'?t|almost|yet)\b|لم|ما خلصت")
SCREEN_WORDS = {"correct": "solved", "incorrect": "slipped", "sent": "finished", "saved": "finished",
                "done": "finished"}


def phrase_kind(text: str) -> str | None:
    """(a) The user's words -> solved / finished, or None (questions, negations and long sentences don't count)."""
    t = " ".join(str(text or "").split())
    if not t or t.endswith("?") or len(t.split()) > 12 or _NEG.search(t):
        return None
    if _SOLVED.search(t):
        return "solved"
    if _FINISHED.search(t):
        return "finished"
    return None


def screen_words(lines) -> set:
    """OCR lines -> the progress words among them (lower case)."""
    out = set()
    for ln in lines or ():
        for w in re.findall(r"[A-Za-z]+", str(ln.get("text") if isinstance(ln, dict) else ln)):
            if w.lower() in SCREEN_WORDS:
                out.add(w.lower())
    return out


def mark_region(marks, pad: float = 60.0):
    """Union box (0-1000 grid) of marks that have a position, padded; None when none has one."""
    xs, ys = [], []
    for m in marks or ():
        try:
            if isinstance(m.get("x"), (int, float)) and isinstance(m.get("y"), (int, float)):
                x, y = float(m["x"]), float(m["y"])
                w, h = float(m.get("w") or 0), float(m.get("h") or 0)
                xs += [x, x + w]
                ys += [y, y + h]
            elif all(isinstance(m.get(k), (int, float)) for k in ("x1", "y1", "x2", "y2")):
                xs += [float(m["x1"]), float(m["x2"])]
                ys += [float(m["y1"]), float(m["y2"])]
        except (TypeError, ValueError):
            continue
    if not xs:
        return None
    x0, y0 = max(0.0, min(xs) - pad), max(0.0, min(ys) - pad)
    x1, y1 = min(1000.0, max(xs) + pad), min(1000.0, max(ys) + pad)
    return (x0, y0, x1 - x0, y1 - y0)


def _grab(left, top, w, h):
    from . import capture
    return capture.grab_region(left, top, w, h)


def _read(img):
    from . import ocr
    return ocr.read(img)


class Progress:
    def __init__(self, app, root=None, grab=None, read=None, ask=None, start_job=None, options=None,
                 threaded=True, now=None, skills_base=None):
        self.app = app
        self.skills_base = skills_base
        self.root = Path(root or DATA)
        self.grab = grab or _grab
        self.read = read or _read
        self._ask = ask                  # tests: fn(question, options) -> answer
        self._start_job = start_job      # tests: fn(goal, title) -> job id
        self._options = options          # tests: fn(skill, app_name, text) -> (label, tier, kind)
        self.threaded = threaded
        self.now = now or time.time
        self.lock = threading.Lock()
        self.turn_tasks: list[dict] = []
        self.last_skill = None
        self.region = None               # (monitor, grid box, baseline words) of the last marks
        self.demos_seen: set = set()

    # ---- inputs -----------------------------------------------------------------------------------------------
    def task_ended(self, skill, ok, ending="", tier=None, new=False, app_name="", text=""):
        with self.lock:
            self.turn_tasks.append({"skill": skill, "ok": bool(ok), "ending": ending, "tier": tier, "new": new,
                                    "app": app_name, "text": text})
        self.last_skill = skill

    def on_turn(self, text, reply, shot):
        """The turn hook: quick checks here, OCR and offers on a thread."""
        with self.lock:
            tasks, self.turn_tasks = self.turn_tasks, []
        turn = getattr(self.app, "turn_id", None)
        kind = phrase_kind(text)
        if kind:
            self.handle(kind, "phrase", self.last_skill, detail=str(text)[:80], turn=turn)
        for t in tasks:
            if t["ok"] and t["ending"] in ("Finished", ""):
                self.handle("finished", "task", t["skill"], detail=t["ending"] or "OK", turn=turn)
        ret = getattr(self.app, "retention", None)
        marks = list(getattr(ret, "turn_marks", []) or [])
        if ret is not None:
            ret.turn_marks = []      # consumed: the next turn's check only sees the next turn's marks
        work = (lambda: self._after_turn(tasks, marks, shot, turn))
        if self.threaded:
            threading.Thread(target=work, daemon=True, name="progress").start()
        else:
            work()

    def _after_turn(self, tasks, marks, shot, turn):
        try:
            self._ocr_check(tasks, marks, shot, turn)
        except Exception as e:  # noqa: BLE001
            print(f"[progress] ocr: {e}", flush=True)
        try:
            for t in tasks:
                if t["ok"] and t.get("new") and int(t.get("tier") or 4) >= 3:
                    self.maybe_offer(t["skill"], t.get("app") or "", t.get("text") or "", via=f"tier {t['tier']}")
            self.scan_demos()
        except Exception as e:  # noqa: BLE001
            print(f"[progress] offer: {e}", flush=True)

    def on_notes(self, d: dict):
        """(d) The notetaker's extract for the last exchange."""
        if str(d.get("slip") or "").strip():
            self.handle("slipped", "notes", self.last_skill, detail=str(d["slip"])[:80])
        elif str(d.get("answer") or "").strip():
            self.handle("solved", "notes", self.last_skill, detail=str(d["answer"])[:80])

    # ---- (b) OCR near the last marks ---------------------------------------------------------------------------
    def _ocr_check(self, tasks, marks, shot, turn):
        prev = self.region
        if prev is not None:
            mon, box, base = prev
            new = self._words_at(mon, box) - base
            for w in sorted(new):
                self.handle(SCREEN_WORDS[w], "ocr", self.last_skill, detail=w.capitalize(), turn=turn)
            self.region = None
        if not (marks or tasks) or shot is None or not getattr(shot, "width", 0):
            return
        box = mark_region(marks)
        if box is None:
            return
        mon = (shot.left, shot.top, shot.width, shot.height)
        now_words = self._words_at(mon, box)
        if tasks:   # an action ran this turn: what is on screen now is its result
            for w in sorted(now_words):
                self.handle(SCREEN_WORDS[w], "ocr", tasks[-1]["skill"], detail=w.capitalize(), turn=turn)
        self.region = (mon, box, now_words)

    def _words_at(self, mon, box) -> set:
        left, top, w, h = mon
        x, y, bw, bh = box
        px = (int(left + x / 1000 * w), int(top + y / 1000 * h), max(1, int(bw / 1000 * w)), max(1, int(bh / 1000 * h)))
        try:
            img = self.grab(*px)
            return screen_words(self.read(img))
        except Exception as e:  # noqa: BLE001
            print(f"[progress] read: {e}", flush=True)
            return set()

    # ---- actions -----------------------------------------------------------------------------------------------
    def handle(self, kind, signal, skill=None, detail="", turn=None):
        ev = {"t": round(self.now(), 2), "kind": kind, "signal": signal}
        if skill:
            ev["skill"] = skill
        if detail:
            ev["detail"] = str(detail)[:80]
        self._log(ev)
        print(f"[progress] {kind} ({signal}){' ' + skill if skill else ''}", flush=True)
        if skill and signal != "task":
            try:
                lad = getattr(self.app, "ladder", None)
                if lad is None:
                    from .tiers import ladder as L
                    lad = L.get(self.app)
                lad.confirm(skill, kind != "slipped", f"{signal}: {detail}")
            except Exception as e:  # noqa: BLE001
                print(f"[progress] ladder: {e}", flush=True)
        notes = getattr(self.app, "notes", None)
        if signal != "notes" and notes is not None and getattr(notes, "session", None):
            try:
                if kind == "slipped":
                    notes.add(slip=f"marked wrong on screen ({detail})", merge=True)
                else:
                    notes.add(remember=f"{kind.capitalize()} ({signal}: {detail})", merge=True)
            except Exception as e:  # noqa: BLE001
                print(f"[progress] notes: {e}", flush=True)
        if kind in ("solved", "finished"):
            self._clear_walkthrough(turn)
        return ev

    def _clear_walkthrough(self, turn):
        """Only the walkthrough still on screen, in the same turn (a later turn's drawing is never touched)."""
        ret = getattr(self.app, "retention", None)
        if ret is None or not getattr(ret, "walkthrough", False):
            return
        if turn is not None and getattr(self.app, "turn_id", turn) != turn:
            return
        try:
            self.app.fx.clear()
            ret.reset()
        except Exception as e:  # noqa: BLE001
            print(f"[progress] clear: {e}", flush=True)

    def _log(self, ev):
        f = self.root / "progress.jsonl"
        f.parent.mkdir(parents=True, exist_ok=True)
        with self.lock, open(f, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(ev, ensure_ascii=False) + "\n")

    def recent(self, n: int = 20) -> list[dict]:
        """The last n things she noticed, newest first (Settings: "What she noticed")."""
        try:
            lines = (self.root / "progress.jsonl").read_text(encoding="utf-8").splitlines()
        except OSError:
            return []
        out = []
        for ln in reversed(lines):
            try:
                out.append(json.loads(ln))
            except ValueError:
                continue
            if len(out) >= n:
                break
        return out

    # ---- the one-time offer after a new task -------------------------------------------------------------------
    def _offers(self) -> dict:
        try:
            d = json.loads((self.root / "offers.json").read_text("utf-8"))
            return d if isinstance(d, dict) else {}
        except (OSError, ValueError):
            return {}

    def _save_offers(self, d):
        f = self.root / "offers.json"
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps(d, indent=1, ensure_ascii=False), encoding="utf-8")

    def known(self, skill: str, text: str = "") -> bool:
        """A ladder entry with history (more than this one run), or a Hermes skill that covers it."""
        lad = getattr(self.app, "ladder", None)
        try:
            s = lad.get(skill) if lad is not None else None
            if s and int(s.get("runs", 0)) > 1:
                return True
        except Exception:  # noqa: BLE001
            pass
        try:
            from . import skills
            if skills.similar(skill, text or skill, base=self.skills_base):
                return True
        except Exception:  # noqa: BLE001
            pass
        return False

    def busy(self) -> bool:
        ret = getattr(self.app, "retention", None)
        if ret is not None and getattr(ret, "walkthrough", False):
            return True
        asks = getattr(self.app, "asks", None)
        return bool(asks is not None and asks.pending())

    def best_option(self, skill: str, app_name: str, text: str):
        """(label, tier, kind) of the fastest way that looks buildable, checked in order."""
        if self._options is not None:
            return self._options(skill, app_name, text)
        target = app_name or skill.split(".", 1)[0]
        try:
            from . import capabilities   # built by another feature; optional
            hit = capabilities.match(self.app, f"{text} {target}")
            if hit:
                name = hit.get("name") if isinstance(hit, dict) else str(hit)
                return f"Use {name}", 2, "capability"
        except Exception:  # noqa: BLE001
            pass
        try:
            from . import connectors
            res = connectors.find_connector({"query": target}, app=self.app)
            if res and not res.startswith(("No free connector", "FAILED")):
                return f"Add a free {target} connector", 2, "connector"
        except Exception:  # noqa: BLE001
            pass
        if re.search(r"(?i)\b[a-z0-9-]+\.(com|org|net|io|app|dev|ai|co)\b|chrome|edge|safari|firefox|browser", f"{target} {text}"):
            return "Learn the site's API", 1, "synth"
        return CLICKS, 3, "clicks"

    def maybe_offer(self, skill: str, app_name: str = "", text: str = "", via: str = "") -> str | None:
        offers = self._offers()
        prev = offers.get(skill)
        if prev is not None:
            if prev.get("answer") != "No" or self.now() - float(prev.get("t", 0)) < NO_DAYS * 86400:
                return None
        if self.known(skill, text) or self.busy():
            return None
        label, tier, kind = self.best_option(skill, app_name, text)
        opts = [label] + ([CLICKS] if label != CLICKS else []) + ["No"]
        asker = self._ask
        if asker is None:
            def asker(q, o):
                from . import askuser
                return askuser.ask(self.app, q, o)
        offers[skill] = {"t": self.now(), "answer": None, "option": label, "via": via}
        self._save_offers(offers)
        try:
            ans = asker(QUESTION, opts)
        except Exception:  # noqa: BLE001
            ans = None
        ans = str(ans or "").strip()
        no = not ans or ans.lower() in ("no", "not now", "nope", "لا")
        offers[skill]["answer"] = "No" if no else ans
        self._save_offers(offers)
        self._log({"t": round(self.now(), 2), "kind": "offer", "signal": "new-task", "skill": skill,
                   "answer": offers[skill]["answer"]})
        if no:
            return "No"
        if ans == CLICKS and label != CLICKS:
            tier, kind = 3, "clicks"
        self._build(skill, app_name, text, tier, kind, ans)
        return ans

    def _build(self, skill, app_name, text, tier, kind, label):
        goal = {"capability": f"Build a Tier 2 route for '{skill}' using the connected tool ({label}).",
                "connector": f"Build a Tier 2 route for '{skill}': add the free {app_name or 'app'} MCP connector "
                             "(connectors: find_connector / add_connector) and map the task to one of its tools.",
                "synth": f"Build a Tier 1 route for '{skill}': learn the website's HTTP API from two recorded runs "
                         "(merope/synth/learn.py) and save it as a replayable operation.",
                "clicks": f"Build a Tier 3 click workflow for '{skill}' from the recorded steps (UI Automation "
                          "names on Windows, AX names on the Mac) so it replays without vision."}[kind]
        goal += f" The task was: {text or skill}. Register the route on the skill ladder (merope/tiers/ladder.py " \
                f"register_route) when it works."
        job = None
        try:
            if self._start_job is not None:
                job = self._start_job(goal, f"Faster way: {skill}"[:60])
            elif getattr(self.app, "jobs", None) is not None:
                j = self.app.jobs.start(goal, f"Faster way: {skill}"[:60], consent=False)
                job = (j or {}).get("id")
        except Exception as e:  # noqa: BLE001
            print(f"[progress] build job: {e}", flush=True)
        try:
            lad = getattr(self.app, "ladder", None)
            if lad is None:
                from .tiers import ladder as L
                lad = L.get(self.app)
            lad.register_route(skill, tier, {"kind": kind, "status": "building", "job": job}, label,
                               app_name=app_name)
        except Exception as e:  # noqa: BLE001
            print(f"[progress] ladder: {e}", flush=True)
        return job

    # ---- the user's take-over demos (another feature writes data/demos/*.json) ---------------------------------
    def scan_demos(self):
        d = self.root / "demos"
        if not d.is_dir():
            return
        for f in sorted(d.glob("*.json")):
            if f.name in self.demos_seen:
                continue
            self.demos_seen.add(f.name)
            try:
                demo = json.loads(f.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if not isinstance(demo, dict) or demo.get("_progress_seen"):
                continue
            goal = str(demo.get("goal") or demo.get("task") or demo.get("title") or f.stem)
            app_name = str(demo.get("app") or "")
            steps = [str(s.get("label") or s.get("name") or s) if isinstance(s, dict) else str(s)
                     for s in (demo.get("steps") or demo.get("events") or [])][:20]
            from .tiers import ladder as L
            skill = L.slug(goal)
            kh = getattr(self.app, "knowhow", None)
            if kh is not None:
                kh.learn_async(kind="demo", task=goal, ok=True, ending="Finished", trace={"steps": steps},
                               app_name=app_name)
            lad = getattr(self.app, "ladder", None)
            new = lad is None or lad.get(skill) is None
            if new:
                self.maybe_offer(skill, app_name, goal, via="demo")


def setup(app):
    prog = Progress(app)
    app.progress = prog
    try:
        from .tiers import ladder
        lad = ladder.get(app)
        app.add_prompt_extra(lad.prompt_line, dynamic=True)
    except Exception as e:  # noqa: BLE001
        print(f"[progress] ladder: {e}", flush=True)
    notes = getattr(app, "notes", None)
    if notes is not None and hasattr(notes, "listeners"):
        notes.listeners.append(prog.on_notes)
    for f in sorted((prog.root / "demos").glob("*.json")) if (prog.root / "demos").is_dir() else []:
        prog.demos_seen.add(f.name)   # demos from before this start were handled then
    app.add_turn_hook(prog.on_turn)
