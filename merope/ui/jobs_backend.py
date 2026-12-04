"""Backends for pages/Jobs.qml and Settings > Agents, Routines, Integrations (settings/*.qml).

They wrap merope.jobs.JobManager (app.jobs) and the helpers in merope.jobs_ui. When the Claude Code CLI is missing
there is no JobManager: a jobs_ui.CfgOnly stand-in keeps connections and routines editable, and the pages say how
to get the CLI. Live updates: JobManager.listeners (any thread) -> app.ui -> a short coalescing timer -> the list
models diff by id, so delegates keep their state (shimmer, inline confirmations, typed answers).
Agents: each job row carries its agent (name, role, star colour); the Jobs page can change it, Retry a failed job,
answer "Keep going?", and lists today's task ideas (merope.proactive SuggestionBox: Do it / Dismiss). Settings >
Agents edits the cast (names, voices, a voice preview).
"""
import shutil
import threading
import traceback
from pathlib import Path

from PySide6.QtCore import Property, QObject, QTimer, Signal, Slot

from .. import agents_cast as ac
from .. import jobs_ui as ju
from .models import DictListModel

CLI_URL = "https://docs.anthropic.com/en/docs/claude-code/overview"


def manager(app):
    """app.jobs (the JobManager) or a shared config-only stand-in."""
    mgr = getattr(app, "jobs", None)
    if mgr is not None:
        return mgr
    if getattr(app, "_jobs_cfg_only", None) is None:
        app._jobs_cfg_only = ju.CfgOnly(app)
    return app._jobs_cfg_only


def runs_jobs(mgr) -> bool:
    return hasattr(mgr, "store") and hasattr(mgr, "start")


def _bg(fn, *args):
    def run():
        try:
            fn(*args)
        except Exception:  # noqa: BLE001
            traceback.print_exc()
    threading.Thread(target=run, daemon=True).start()


def _clean(msg: str) -> str:
    msg = str(msg or "")
    for p in ("ok: ", "error: "):
        if msg.startswith(p):
            msg = msg[len(p):]
    return msg[:1].upper() + msg[1:]


class _Live(QObject):
    """Base: subscribes to mgr.listeners and refreshes (coalesced) on the GUI thread; also ticks every 30 s so
    relative times ("4 min ago", "Next in 3 min") stay true. Subclasses declare `changed` (PySide properties need
    their notify signal in the same class) and use LIVE_PROPS."""

    def __init__(self, app, parent=None):
        super().__init__(parent)
        self.app = app
        self.mgr = manager(app)
        self._timer = QTimer(self, singleShot=True, interval=60)
        self._timer.timeout.connect(self.refresh)
        self._tick = QTimer(self, interval=30_000)
        self._tick.timeout.connect(self.refresh)
        self._tick.start()
        self.mgr.listeners.append(self._on_change)

    def _on_change(self):
        self.app.ui(self._timer.start)

    def toast(self, text, tone="info"):
        bridge = getattr(self.app, "bridge", None)
        if bridge is not None:
            bridge.toast(text, tone)

    @Slot()
    def refresh(self):
        pass

    def _get_cli(self):
        return runs_jobs(self.mgr)


# ============================================================================================== Jobs page
class JobsBackend(_Live):
    changed = Signal()
    cliFound = Property(bool, _Live._get_cli, notify=changed)
    selectedChanged = Signal()

    def __init__(self, app, parent=None):
        self._model = DictListModel(roles=["id", "title", "state", "stateLabel", "detail", "updated", "active",
                                           "agentName", "agentRole", "agentColor"])
        self._ideas = DictListModel(roles=["id", "title", "plan", "agentName", "agentColor", "agentRole"])
        self._selected_id = ""
        self._selected = {}
        self._counts = {}
        self._show_archived = False
        self._archived_count = 0
        super().__init__(app, parent)
        self._model.setParent(self)
        self._ideas.setParent(self)
        try:
            from .. import proactive
            self._box = proactive.box(app)
            self._box.listeners.append(self._on_change)
        except Exception:  # noqa: BLE001
            traceback.print_exc()
            self._box = None
        self.refresh()

    def _idea_rows(self):
        if self._box is None or not runs_jobs(self.mgr):
            return []
        rows = []
        for it in self._box.items():
            p = ac.persona(self.app.cfg, it.get("agent") or ac.classify_rules(it["title"])[0])
            rows.append({"id": it["id"], "title": it["title"], "plan": it.get("plan", ""), "agentName": p["name"],
                         "agentColor": p["color"], "agentRole": p["role"]})
        return rows

    @Slot()
    def refresh(self):
        rows = ju.job_rows(self.mgr, archived=self._show_archived) if runs_jobs(self.mgr) else []
        self._archived_count = ju.archived_count(self.mgr) if runs_jobs(self.mgr) else 0
        self._ideas.set_items(self._idea_rows())
        self._model.set_items(rows)
        counts = {}
        for r in rows:
            counts[r["state"]] = counts.get(r["state"], 0) + 1
        self._counts = counts
        sel = next((r for r in rows if r["id"] == self._selected_id), None)
        if sel is None and rows:
            sel = rows[0]
            self._selected_id = sel["id"]
        self._selected = dict(sel or {})
        self.changed.emit()
        self.selectedChanged.emit()

    # ---- properties
    def _get_jobs(self):
        return self._model

    jobs = Property(QObject, _get_jobs, constant=True)

    def _get_show_archived(self):
        return self._show_archived

    showArchived = Property(bool, _get_show_archived, notify=changed)

    def _get_archived_count(self):
        return self._archived_count

    archivedCount = Property(int, _get_archived_count, notify=changed)

    @Slot(bool)
    def setShowArchived(self, on: bool):  # noqa: N802
        if bool(on) != self._show_archived:
            self._show_archived = bool(on)
            self._selected_id = ""
            self.refresh()

    @Slot(str)
    def unarchive(self, jid: str):
        if not runs_jobs(self.mgr):
            return
        if jid == self._selected_id:
            self._selected_id = ""
        ju.unarchive(self.mgr, jid)
        self.refresh()

    def _get_ideas(self):
        return self._ideas

    ideas = Property(QObject, _get_ideas, constant=True)

    def _get_cast(self):
        return [{"value": p["key"], "label": f"{p['name']} · {p['role']}", "name": p["name"], "color": p["color"]}
                for p in ac.cast(self.app.cfg)]

    cast = Property("QVariantList", _get_cast, notify=changed)

    def _get_selected(self):
        return self._selected

    selected = Property("QVariantMap", _get_selected, notify=selectedChanged)

    def _get_selected_id(self):
        return self._selected_id

    selectedId = Property(str, _get_selected_id, notify=selectedChanged)

    def _get_summary(self):
        c = self._counts
        working = c.get("Working", 0) + c.get("Queued", 0)
        parts = []
        if working:
            parts.append(f"{working} running")
        if c.get("NeedsYou"):
            parts.append(f"{c['NeedsYou']} need{'s' if c['NeedsYou'] == 1 else ''} you")
        return " · ".join(parts)

    summary = Property(str, _get_summary, notify=changed)

    def _get_summary_tone(self):
        return "gold" if self._counts.get("NeedsYou") else "success"

    summaryTone = Property(str, _get_summary_tone, notify=changed)

    # ---- actions
    @Slot(str)
    def select(self, jid: str):
        jid = str(jid or "")
        if jid and jid != self._selected_id:
            self._selected_id = jid
            if hasattr(self.mgr, "mark_seen"):    # an opened routine result is no longer unread
                self.mgr.mark_seen(jid)
            self.refresh()

    @Slot(str, str)
    def start(self, task: str, title: str = ""):
        task = (task or "").strip()
        if not task:
            self.toast("Say what the job should do.", "warning")
            return
        if not runs_jobs(self.mgr):
            self.toast("Jobs need the Claude Code CLI. See Settings › Agents.", "warning")
            return

        def go():
            try:
                job = self.mgr.start(task, title)  # shows the consent card (blocking, worker thread)
            except ValueError as e:
                self.app.ui(self.toast, str(e), "danger")
                return
            self.app.ui(self._started, job)
        _bg(go)

    def _started(self, job):
        if job:
            self._selected_id = job["id"]
            self.refresh()
            self.toast(f"Started “{job['title']}”", "success")
        else:
            self.toast("The job didn't start.", "info")

    @Slot(str, str, result="QVariantMap")
    def answer(self, jid: str, text: str):
        text = (text or "").strip()
        if not text:
            return {"ok": False, "message": "Write your answer first."}
        if not runs_jobs(self.mgr):
            return {"ok": False, "message": "Jobs need the Claude Code CLI."}
        msg = self.mgr.answer(jid, text)
        ok = msg.startswith("ok")
        if ok:
            self.toast("Sent. The job picks it up from here.", "success")
        return {"ok": ok, "message": _clean(msg)}

    @Slot(str)
    def stop(self, jid: str):
        if runs_jobs(self.mgr):
            _bg(self.mgr.stop, jid)  # taskkill can take a moment

    @Slot(str)
    def retry(self, jid: str):
        """Retry a failed / stopped job, or the Keep going action on a job that reached the time limit."""
        if not runs_jobs(self.mgr):
            return
        msg = ju.retry(self.mgr, jid)
        if msg.startswith("ok"):
            self.toast(_clean(msg), "success")
        else:
            self.toast(_clean(msg), "warning")
        self.refresh()

    @Slot(str)
    def keepGoing(self, jid: str):  # noqa: N802
        self.retry(jid)

    @Slot(str)
    def accept(self, jid: str):
        """A "Needs a look" job the user checked themselves: mark it done (JobManager.accept)."""
        if not runs_jobs(self.mgr) or not hasattr(self.mgr, "accept"):
            return
        msg = self.mgr.accept(jid)
        self.toast(_clean(msg), "success" if msg.startswith("ok") else "warning")
        self.refresh()

    @Slot(str, str)
    def setAgent(self, jid: str, key: str):  # noqa: N802
        if not runs_jobs(self.mgr):
            return
        msg = ju.set_agent(self.mgr, jid, key)
        if not msg.startswith("ok"):
            self.toast(_clean(msg), "warning")
        self.refresh()

    @Slot(str)
    def doIdea(self, sid: str):  # noqa: N802
        """Start a job for one of today's ideas (the consent card shows on a worker thread)."""
        if not runs_jobs(self.mgr):
            self.toast("Jobs need the Claude Code CLI. See Settings › Agents.", "warning")
            return
        from .. import proactive
        _bg(proactive.do_suggestion, self.app, sid)

    @Slot(str)
    def dismissIdea(self, sid: str):  # noqa: N802
        if self._box is not None:
            self._box.mark(sid, "dismissed")
        self.refresh()

    @Slot(str)
    def archive(self, jid: str):
        if not runs_jobs(self.mgr):
            return
        rows = self._model.items()
        idx = next((i for i, r in enumerate(rows) if r["id"] == jid), -1)
        if jid == self._selected_id and idx >= 0:
            rest = rows[:idx] + rows[idx + 1:]
            self._selected_id = rest[min(idx, len(rest) - 1)]["id"] if rest else ""
        _bg(self.mgr.archive, jid)

    @Slot(str)
    def openFolder(self, jid: str):
        if not runs_jobs(self.mgr):
            return
        try:
            ju.open_output(self.mgr, jid)
        except OSError as e:
            self.toast(f"Couldn't open the folder: {e}", "danger")

    @Slot(str, result=str)
    def statusText(self, jid: str) -> str:
        return self.mgr.status_text(jid) if runs_jobs(self.mgr) else ""

    @Slot(str)
    def copyDetails(self, jid: str):
        bridge = getattr(self.app, "bridge", None)
        if bridge is not None:
            bridge.copy(self.statusText(jid))


# ============================================================================================== Agents
class AgentsBackend(_Live):
    changed = Signal()
    cliFound = Property(bool, _Live._get_cli, notify=changed)
    def __init__(self, app, parent=None):
        self._cast = DictListModel(roles=["id", "key", "name", "role", "color", "voice", "voiceLabel", "speed",
                                          "personality", "edited", "sameAsMerope"])
        super().__init__(app, parent)
        self._cast.setParent(self)
        self._cli = ""
        self._npx = False
        self.refresh()
        self.recheck()

    @Slot()
    def refresh(self):
        default = ((self.app.cfg.get("tts") or {}).get("kokoro_voice") or "af_heart")
        self._cast.set_items(ju.cast_rows(self.app.cfg, default))

    def _get_cast(self):
        return self._cast

    cast = Property(QObject, _get_cast, constant=True)

    def _get_voices(self):
        sp = getattr(self.app, "speaker", None)
        avail = sp.voices() if sp is not None and hasattr(sp, "voices") else None
        return ju.voice_options(avail or None)

    voices = Property("QVariantList", _get_voices, constant=True)

    def _cast_changed(self):
        self.mgr.save_cfg()
        self.refresh()
        self.mgr.changed()  # the Jobs page and dock titles pick up new names

    @Slot(str, str)
    def rename(self, key: str, name: str):
        name = " ".join(str(name or "").split())[:24]
        try:
            p = ac.edit(self.mgr.cfg, key, name=name)
        except KeyError:
            return
        self._cast_changed()
        if name:
            self.toast(f"{p['role']} is now {p['name']}", "success")

    @Slot(str, str)
    def setVoice(self, key: str, voice: str):  # noqa: N802
        try:
            ac.edit(self.mgr.cfg, key, voice=str(voice or ""))
        except KeyError:
            return
        self._cast_changed()

    @Slot(str)
    def resetAgent(self, key: str):  # noqa: N802
        ac.reset(self.mgr.cfg, key)
        self._cast_changed()

    @Slot(str)
    def preview(self, key: str):
        """Say a short hello in the agent's voice (Merope's own voice setting stays as it is)."""
        _bg(ju.preview_agent, self.app, key)

    @Slot()
    def recheck(self):
        self._cli = getattr(self.mgr, "exe", None) or shutil.which("claude") or ""
        self._npx = bool(shutil.which("npx"))
        self.changed.emit()

    def _get_cli_path(self):
        return self._cli

    cliPath = Property(str, _get_cli_path, notify=changed)

    def _get_installed(self):
        return bool(self._cli)

    cliInstalled = Property(bool, _get_installed, notify=changed)

    def _get_folder(self):
        data = getattr(self.mgr, "data", None)
        if data is None:
            from ..jobs import DATA
            data = DATA
        return str(Path(data))

    folder = Property(str, _get_folder, constant=True)

    def _get_url(self):
        return CLI_URL

    cliUrl = Property(str, _get_url, constant=True)

    @Slot()
    def openFolder(self):
        p = Path(self._get_folder())
        try:
            p.mkdir(parents=True, exist_ok=True)
            from ..oshelp import startfile
            startfile(p)   # os.startfile on Windows, `open` on macOS
        except OSError as e:
            self.toast(f"Couldn't open the folder: {e}", "danger")


# ============================================================================================== Routines
class RoutinesBackend(_Live):
    changed = Signal()
    cliFound = Property(bool, _Live._get_cli, notify=changed)
    def __init__(self, app, parent=None):
        self._model = DictListModel(roles=["id", "title", "task", "when", "chip", "tone", "approved", "enabled",
                                           "busy", "lastRun", "failures"])
        super().__init__(app, parent)
        self._model.setParent(self)
        self.refresh()

    @Slot()
    def refresh(self):
        self._model.set_items(ju.routine_rows(self.mgr))
        self.changed.emit()

    def _get_routines(self):
        return self._model

    routines = Property(QObject, _get_routines, constant=True)

    @Slot(str)
    def runNow(self, rid: str):
        if not runs_jobs(self.mgr):
            self.toast("Routines need the Claude Code CLI. See Agents.", "warning")
            return
        r = ju.find_routine(self.mgr, rid)
        if r and not r.get("approved"):
            self.toast("Give it your OK first.", "warning")
            return
        if ju.run_routine_now(self.mgr, rid):
            self.toast(f"Running “{r['title']}” now", "success")

    @Slot(str)
    def toggle(self, rid: str):
        ju.toggle_routine(self.app, self.mgr, rid)  # unapproved -> consent card on a worker thread

    @Slot(str)
    def approve(self, rid: str):
        r = ju.find_routine(self.mgr, rid)
        if r:
            ju.bg(ju.approve, self.app, self.mgr, r)

    @Slot(str)
    def remove(self, rid: str):
        ju.delete_routine(self.mgr, rid)

    @Slot(str, str, str, str, result="QVariantMap")
    def add(self, title: str, task: str, mode: str, value: str):
        """mode "every" (value = minutes) or "daily" (value = HH:MM). Adds the routine, then asks for the OK."""
        req, errors = ju.check_routine(title, task, mode, value)
        if errors:
            return {"ok": False, "errors": errors}

        def go():
            r = self.mgr.add_routine(req, approved=False)
            ju.approve(self.app, self.mgr, r)
        ju.bg(go)
        return {"ok": True, "errors": {}}


# ============================================================================================== Integrations
class IntegrationsBackend(_Live):
    changed = Signal()
    cliFound = Property(bool, _Live._get_cli, notify=changed)
    def __init__(self, app, parent=None, has_token=None):
        roles = ["id", "name", "title", "kind", "type", "enabled", "target", "note", "browser", "hasToken", "headers", "env"]
        self._has_token = has_token or getattr(manager(app), "has_token", None) or ju._has_token
        self._on = DictListModel(roles=roles)
        self._off = DictListModel(roles=roles)
        super().__init__(app, parent)
        self._on.setParent(self)
        self._off.setParent(self)
        self._npx = bool(shutil.which("npx"))
        self.refresh()

    @Slot()
    def refresh(self):
        rows = ju.connection_rows(self.mgr, self._has_token)
        self._on.set_items([r for r in rows if r["enabled"]])
        self._off.set_items([r for r in rows if not r["enabled"]])
        self.changed.emit()

    def _get_on(self):
        return self._on

    connected = Property(QObject, _get_on, constant=True)

    def _get_off(self):
        return self._off

    available = Property(QObject, _get_off, constant=True)

    def _get_note(self):
        return ju.HOSTED_NOTE

    hostedNote = Property(str, _get_note, constant=True)

    def _get_npx(self):
        return self._npx

    npxFound = Property(bool, _get_npx, constant=True)

    @Slot(str, bool)
    def setEnabled(self, name: str, on: bool):
        ju.set_connection(self.mgr, name, on)
        self.refresh()

    @Slot(str)
    def remove(self, name: str):
        ju.remove_connection(self.mgr, name)
        self.refresh()
        self.toast(f"Removed {name}", "info")

    @Slot("QVariantMap", result="QVariantMap")
    def add(self, form):
        """form: {name, kind "http"|"stdio", target, token, headers (text), env (text)}."""
        form = dict(form or {})
        kind = "http" if form.get("kind") == "http" else "stdio"
        errors = {}
        headers, env = {}, {}
        if kind == "http":
            headers, err = ju.parse_pairs(str(form.get("headers") or ""), "headers")
            if err:
                errors["headers"] = err
        else:
            env, err = ju.parse_pairs(str(form.get("env") or ""), "env")
            if err:
                errors["env"] = err
        if errors:
            return {"ok": False, "message": next(iter(errors.values())), "errors": errors}
        ok, msg = ju.add_connection(self.mgr, str(form.get("name") or ""), kind, str(form.get("target") or ""),
                                    str(form.get("token") or ""), True, headers=headers, env=env)
        if ok:
            self.refresh()
            self.toast(msg, "success")
            return {"ok": True, "message": msg, "errors": {}}
        field = "name" if "name" in msg.lower() else "target"
        return {"ok": False, "message": msg, "errors": {field: msg}}


_KINDS = {"jobs": JobsBackend, "agents": AgentsBackend, "routines": RoutinesBackend,
          "integrations": IntegrationsBackend}


def factory(kind: str):
    """A backend factory fn(app) for PageRegistry (created lazily on the GUI thread)."""
    cls = _KINDS[kind]
    # parented to the registry so QML never takes ownership (a parentless QObject returned to JS can be collected)
    return lambda app: cls(app, parent=getattr(app, "pages", None))

