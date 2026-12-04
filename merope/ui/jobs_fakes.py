"""Fake JobManager and MemoryStore with sample data, for the preview harness and tests (no CLI, no disk writes).

    from merope.ui.jobs_fakes import install
    install(app)          # sets app.jobs and app.memory_store, adds sample routines/connections to app.cfg
"""
import threading
from datetime import datetime, timedelta
from pathlib import Path

from .. import jobs_core as core
from ..config import ROOT
from ..memory import MemoryStore


class FakeStore:
    def __init__(self):
        self.lock = threading.RLock()
        self.jobs: dict[str, dict] = {}

    def list(self, include_archived=False):
        with self.lock:
            out = [dict(j) for j in self.jobs.values() if include_archived or not j.get("archived")]
        return sorted(out, key=lambda j: j.get("created", ""))

    def get(self, jid):
        with self.lock:
            j = self.jobs.get(jid)
            return dict(j) if j else None

    def update(self, jid, **kw):
        with self.lock:
            j = self.jobs.get(jid)
            if not j:
                return None
            j.update(kw)
            j["updated"] = core.now_iso()
            return dict(j)

    def put(self, job):
        with self.lock:
            self.jobs[job["id"]] = job


class FakeJobManager:
    """The parts of jobs.JobManager the UI uses. Records calls in .calls; never starts a process."""

    def __init__(self, app, sample=True):
        self.app = app
        self.exe = r"C:\Users\you\AppData\Roaming\npm\claude.cmd"
        self.data = ROOT / "data" / "jobs"
        self.store = FakeStore()
        self.listeners = []
        self.running: set[str] = set()
        self.calls: list[tuple] = []
        self.tokens = {"github"}
        self._n = 0
        self.cfg.setdefault("connections", [dict(core.BROWSER_DEFAULT)])
        if sample:
            self._sample()

    @property
    def cfg(self):
        return self.app.cfg.setdefault("jobs", {})

    @property
    def routines(self):
        return self.app.cfg.setdefault("routines", [])

    def save_cfg(self):
        self.calls.append(("save_cfg",))
        self.app.save_config()

    def has_token(self, name):
        return name in self.tokens

    def changed(self, job=None, force=True):
        for fn in list(self.listeners):
            fn()

    # ---- actions
    def new_job(self, title, task, state="Queued", ago_min=0, **kw):
        self._n += 1
        t = (datetime.now() - timedelta(minutes=ago_min)).isoformat(timespec="seconds")
        jid = f"job-{self._n}"
        job = {"id": jid, "title": title, "task": task, "state": state, "created": t, "updated": t,
               "session_id": None, "summary": "", "answer": "", "ask": "", "error": "", "detail": state,
               "folder": str(self.data / jid), "routine_id": None, "archived": False, "runs": 0}
        job.update(kw)
        self.store.put(job)
        return job

    def start(self, task, title="", routine_id=None, consent=True):
        self.calls.append(("start", task, title, routine_id, consent))
        if consent and self.app.consent(f"Start a background job: {title or task[:40]}", task,
                                        allow_label="Start job") not in ("allow", "always"):
            return None
        job = self.new_job(title or task[:40], task, routine_id=routine_id)
        self.changed(job)
        return self.store.get(job["id"])

    def answer(self, jid, text):
        self.calls.append(("answer", jid, text))
        job = self.store.get(jid)
        if not job:
            return f"error: no job {jid}"
        if not job.get("session_id"):
            return "error: this job has no session to continue yet"
        self.store.update(jid, state="Queued", ask="", detail="Got your answer")
        self.changed()
        return f"ok: sent to job '{job['title']}'"

    def stop(self, jid):
        self.calls.append(("stop", jid))
        job = self.store.get(jid)
        if job and job["state"] in core.ACTIVE:
            self.store.update(jid, state="Stopped", detail="Stopped")
            self.changed()
        return "ok"

    def archive(self, jid):
        self.calls.append(("archive", jid))
        self.store.update(jid, archived=True)
        self.changed()

    def output_dir(self, jid):
        job = self.store.get(jid)
        return Path(job["folder"]) / "output" if job else None

    def routine_busy(self, rid):
        return any(j.get("routine_id") == rid and j["state"] in ("Queued", "Working") for j in self.store.list())

    def add_routine(self, req, approved):
        r = core.normalize_routine(req)
        r["approved"] = bool(approved)
        self.routines.append(r)
        self.calls.append(("add_routine", r["id"]))
        self.save_cfg()
        self.changed()
        return r

    def status_text(self, jid=None):
        j = self.store.get(jid) if jid else None
        if not j:
            return "no jobs"
        parts = [f"{j['id']} '{j['title']}': {j['state']}", f"task: {j['task']}"]
        for k in ("detail", "summary", "answer", "ask", "error"):
            if j.get(k):
                parts.append(f"{k}: {j[k]}")
        return "\n".join(parts)

    # ---- sample data
    def _sample(self):
        now = datetime.now()
        self.new_job("Plan a weekend in Lisbon", "Plan a relaxed weekend in Lisbon for two in May: neighbourhoods, "
                     "two dinners, one day trip.", "Stopped", 60 * 26, detail="Stopped", session_id="s6", runs=1)
        self.new_job("Rename the vacation photos", "Rename the photos in Pictures\\Crete by date taken.", "Failed",
                     60 * 5, error="Timed out after 30 minutes", detail="Failed: timed out", session_id="s5", runs=1)
        self.new_job("Find a dentist open Saturdays", "Find three dentists near Mitte that are open on Saturdays "
                     "and take new patients.", "Done", 95, session_id="s4", runs=1,
                     summary="I found three practices near Mitte that open on Saturdays and take new patients.",
                     answer="Zahnarztpraxis Torstrasse (9-14), Dental Studio Rosenthaler (10-15), "
                            "Praxis am Weinbergspark (9-13). Details are in dentists.md.",
                     detail="I found three practices near Mitte that open on Saturdays.")
        self.new_job("Draft the quarterly update", "Draft the Q3 update for the team from the notes in "
                     "Documents\\Q3.", "NeedsYou", 18, session_id="s3", runs=1,
                     ask="Should I include the hiring numbers, or keep it to product news?",
                     summary="The draft is ready except for one section.")
        self.new_job("Weekly backup check", "Check that last night's backup finished and list any errors.",
                     "Queued", 2, routine_id="r-backup", detail="Queued")
        self.new_job("Compare three standing desks", "Compare the Flexispot E7, Uplift V2 and IKEA Trotten on "
                     "stability, noise and price; save a table.", "Working", 6, session_id="s1", runs=1,
                     detail="Reading rtings.com/desk/reviews/uplift/v2")
        self.running = {"job-6"}
        if not self.routines:
            day = 86400
            ts = now.timestamp()
            self.routines.extend([
                {"id": "r-backup", "title": "Weekly backup check", "task": "Check last night's backup.",
                 "every_minutes": 10080, "enabled": True, "approved": True, "failures": 0,
                 "created": ts - 30 * day, "last_run": ts - 120},
                {"id": "r-news", "title": "Morning news brief", "task": "Five headlines that matter to me.",
                 "at": "07:30", "enabled": True, "approved": True, "failures": 0, "created": ts - 9 * day,
                 "last_run": (now.replace(hour=7, minute=30) - timedelta(days=0 if now.hour >= 8 else 1)).timestamp()},
                {"id": "r-price", "title": "Watch the headphone price", "task": "Check the price of the Sony "
                 "WH-1000XM6 at three shops.", "every_minutes": 180, "enabled": True, "approved": True,
                 "failures": 1, "created": ts - 3 * day, "last_run": ts - 3600},
                {"id": "r-tidy", "title": "Tidy the Downloads folder", "task": "Sort Downloads into folders.",
                 "at": "18:00", "enabled": False, "approved": False, "failures": 0, "created": ts - 600,
                 "last_run": None},
                {"id": "r-build", "title": "Check the build status", "task": "Read the CI page and report.",
                 "every_minutes": 30, "enabled": False, "approved": True, "failures": 3, "created": ts - 2 * day,
                 "last_run": ts - 5400, "paused_reason": "paused after 3 failed runs in a row"},
            ])
        conns = self.cfg["connections"]
        names = {c.get("name") for c in conns}
        if "github" not in names:
            conns.append({"name": "github", "enabled": True, "type": "http",
                          "url": "https://api.githubcopilot.com/mcp/"})
        if "notes" not in names:
            conns.append({"name": "notes", "enabled": True, "type": "stdio", "command": "cmd",
                          "args": ["/c", "npx", "-y", "@modelcontextprotocol/server-filesystem", "C:\\Users\\you\\Notes"],
                          "env": {}})
        if "jira" not in names:
            conns.append({"name": "jira", "enabled": False, "type": "http", "url": "https://mcp.example.com/jira",
                          "headers": {"X-Workspace": "team"}})


class FakeMemoryStore(MemoryStore):
    """MemoryStore that never touches the disk."""

    def __init__(self, sample=True):
        super().__init__(Path("::fake-memory::"))
        self.saves = 0
        if sample:
            now = datetime.now().timestamp()
            texts = [("Prefers metric units and 24-hour times", 40, 6),
                     ("Works as a product designer at a small studio in Berlin", 30, 3),
                     ("Partner is called Sam; their anniversary is 14 June", 20, 1),
                     ("Likes short answers first, details only when asked", 9, 12),
                     ("Is learning Portuguese before a trip to Lisbon", 2, 0),
                     ("Keeps project notes in Documents\\Notes as Markdown", 0.2, 0)]
            for i, (t, days, uses) in enumerate(texts, 1):
                self.items.append({"id": f"m{i}", "text": t, "created": now - days * 86400,
                                   "last_used": now - days * 43200, "uses": uses})

    def load(self):
        self.items = []

    def save(self):
        with self.lock:
            self.version += 1
            self.saves += 1
        for fn in list(self.listeners):
            fn()


def sample_learner(app, store):
    """Builder M: a memory-only Learner (merope/learn.py) with sources, categories, a style profile, a recently
    learned feed and recent exchanges, for the Memory page preview. Adds learned / agent memories to store."""
    from ..learn import Learner
    now = datetime.now().timestamp()
    meta = {"m1": ("told", "preference"), "m2": ("told", "work"), "m3": ("learned", "person"),
            "m4": ("told", "preference"), "m5": ("learned", "project"), "m6": ("learned", "tool")}
    for m in store.items:
        src, cat = meta.get(m["id"], ("told", "other"))
        m.update(source=src, category=cat)
        if src == "learned":
            m["confidence"] = 0.85
    extra = [("Goes by Ana", "told", "identity", 12),
             ("Uses Figma and Linear for client work", "learned", "tool", 0.05),
             ("Has a weekly Monday stand-up at 9:30 with the studio", "learned", "routine", 0.02),
             ("Export Figma frames with the REST API, not the plugin: it keeps layer names", "agent", "howto", 3)]
    n = len(store.items)
    for i, (t, src, cat, days) in enumerate(extra, n + 1):
        store.items.append({"id": f"m{i}", "text": t, "created": now - days * 86400, "last_used": now - days * 86400,
                            "uses": 0, "source": src, "category": cat, **({"confidence": 0.8} if src == "learned" else {})})
    lr = Learner(app, store, data_dir=None, threaded=False)
    lr.style.rules = {"length": {"value": "short", "origin": "said", "at": now - 86400},
                      "format": {"value": "no_lists", "origin": "noticed", "at": now - 3600},
                      "pace": {"value": "slower", "origin": "said", "at": now - 7200}}
    by_text = {m["text"]: m["id"] for m in store.items}
    lr.feed = [{"id": by_text["Is learning Portuguese before a trip to Lisbon"], "at": now - 2 * 86400, "prev": None,
                "text": "Is learning Portuguese before a trip to Lisbon"},
               {"id": by_text["Uses Figma and Linear for client work"], "at": now - 4000,
                "prev": "Uses Figma for client work", "text": "Uses Figma and Linear for client work"},
               {"id": by_text["Has a weekly Monday stand-up at 9:30 with the studio"], "at": now - 1500, "prev": None,
                "text": "Has a weekly Monday stand-up at 9:30 with the studio"}]
    lr.recent = [{"at": now - 5 * 3600, "user": "What's a good way to say thank you in Portuguese?",
                  "reply": "Obrigada, if you're speaking as a woman; obrigado otherwise."}]
    lr.last_note = "Learned 2 things · skipped 1"
    return lr


def install(app, sample=True):
    if getattr(app, "jobs", None) is None:
        app.jobs = FakeJobManager(app, sample)
    if getattr(app, "memory_store", None) is None:
        app.memory_store = FakeMemoryStore(sample)
        if sample and getattr(app, "learner", None) is None:
            app.learner = sample_learner(app, app.memory_store)
    return app.jobs, app.memory_store
