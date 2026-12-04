"""Backends for Jobs, Memory, Agents, Routines and Integrations (offscreen, fake JobManager / MemoryStore).

    .venv\\Scripts\\python -m unittest tests.test_ui_jobs -v

Never starts the Claude CLI, never writes config.json (the stub app only counts saves) or secrets.bin (patched).
"""
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ.setdefault("QT_QPA_FONTDIR", os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PySide6.QtCore import QEventLoop, QTimer  # noqa: E402

from merope import jobs, jobs_core, jobs_ui  # noqa: E402
from merope.ui import make_qt_app  # noqa: E402
from merope.ui.jobs_backend import (AgentsBackend, IntegrationsBackend, JobsBackend, RoutinesBackend,  # noqa: E402
                                    manager)
from merope.ui.jobs_fakes import FakeJobManager, FakeMemoryStore  # noqa: E402
from merope.ui.memory_backend import MemoryBackend  # noqa: E402
from merope.ui.preview import DEFAULT_CFG, StubApp  # noqa: E402


def pump(ms=30, until=None, timeout=4.0):
    end = time.time() + timeout
    while True:
        loop = QEventLoop()
        QTimer.singleShot(ms, loop.quit)
        loop.exec()
        if until is None or until() or time.time() > end:
            return


def stub_app(sample=True):
    import copy
    app = StubApp(copy.deepcopy(DEFAULT_CFG))  # explicit cfg: config.json is not even read
    app.jobs = FakeJobManager(app, sample)
    app.memory_store = FakeMemoryStore(sample)
    return app


def answer_consent(app, result="allow"):
    pump(until=lambda: app.consents.count > 0)
    cur = app.consents.current
    if cur:
        app.consents.answer(cur["id"], result)
    return cur


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = make_qt_app()

    def setUp(self):
        self.app = stub_app()
        self.mgr = self.app.jobs
        self.toasts = []
        self.app.bridge.toastRequested.connect(lambda t, tone: self.toasts.append((t, tone)))


# ================================================================================================== jobs
class JobsPage(Base):
    def test_list_and_live_updates(self):
        b = JobsBackend(self.app)
        self.assertEqual(b.jobs.count, 6)
        self.assertEqual(b.jobs.get(0)["title"], "Weekly backup check")  # newest first
        self.assertEqual(b.selectedId, "job-5")
        b.select("job-6")
        self.assertIn("2 running", b.summary)
        self.assertIn("1 needs you", b.summary)
        # a change on a worker thread reaches the model through mgr.listeners -> app.ui
        threading.Thread(target=lambda: (self.mgr.store.update("job-6", state="Done", detail="All done",
                                                               summary="Saved the table."),
                                         self.mgr.changed())).start()
        row6 = lambda: b.jobs.get(b.jobs.indexOf("job-6"))  # noqa: E731
        pump(until=lambda: row6()["state"] == "Done")
        self.assertEqual(row6()["state"], "Done")
        self.assertEqual(b.selected["summary"], "Saved the table.")
        new = self.mgr.new_job("Fresh one", "do it", "Queued")
        self.mgr.changed(new)
        pump(until=lambda: b.jobs.count == 7)
        self.assertEqual(b.jobs.get(0)["id"], new["id"])

    def test_rows(self):
        rows = {r["id"]: r for r in jobs_ui.job_rows(self.mgr)}
        self.assertEqual(rows["job-4"]["stateLabel"], "Needs you")
        self.assertTrue(rows["job-4"]["canReply"])
        self.assertTrue(rows["job-4"]["detail"].startswith("Should I include"))
        self.assertFalse(rows["job-6"]["canReply"])          # working
        self.assertFalse(rows["job-5"]["canReply"])          # no session yet
        self.assertNotEqual(rows["job-5"]["detail"], "Queued")  # the badge says that already
        self.assertEqual(rows["job-2"]["detail"], "Timed out after 30 minutes")

    def test_select_answer_stop_archive(self):
        b = JobsBackend(self.app)
        b.select("job-4")
        self.assertEqual(b.selected["state"], "NeedsYou")
        r = b.answer("job-4", "  Keep it to product news  ")
        self.assertTrue(r["ok"], r)
        self.assertIn(("answer", "job-4", "Keep it to product news"), self.mgr.calls)
        r = b.answer("job-5", "hello")
        self.assertFalse(r["ok"])
        self.assertTrue(r["message"].startswith("This job has no session"))
        self.assertFalse(b.answer("job-4", "   ")["ok"])
        b.stop("job-6")
        pump(until=lambda: ("stop", "job-6") in self.mgr.calls)
        self.assertIn(("stop", "job-6"), self.mgr.calls)
        b.select("job-3")
        b.archive("job-3")
        pump(until=lambda: b.jobs.indexOf("job-3") < 0)
        self.assertEqual(b.jobs.indexOf("job-3"), -1)
        self.assertNotEqual(b.selectedId, "job-3")

    def test_start_asks_on_a_worker_thread(self):
        b = JobsBackend(self.app)
        b.start("Find a quiet cafe near me", "Cafe")
        cur = answer_consent(self.app, "allow")
        self.assertIn("Cafe", cur["title"])
        pump(until=lambda: b.jobs.count == 7)
        self.assertEqual(b.jobs.get(0)["title"], "Cafe")
        self.assertEqual(b.selectedId, b.jobs.get(0)["id"])
        b.start("Something else", "")
        answer_consent(self.app, "deny")
        pump(until=lambda: any("didn't start" in t for t, _ in self.toasts))
        self.assertEqual(b.jobs.count, 7)
        b.start("   ", "")
        self.assertTrue(any("Say what" in t for t, _ in self.toasts))

    def test_without_cli(self):
        app = stub_app()
        app.jobs = None
        b = JobsBackend(app)
        self.assertFalse(b.cliFound)
        self.assertEqual(b.jobs.count, 0)
        self.assertFalse(b.answer("x", "y")["ok"])
        self.assertIsInstance(manager(app), jobs_ui.CfgOnly)


# ================================================================================================== speak
class SpeakUpdates(unittest.TestCase):
    def test_announce_respects_setting_and_quiet(self):
        app = mock.Mock()
        app.cfg = {"jobs": {}}
        with tempfile.TemporaryDirectory() as d:
            mgr = jobs.JobManager(app, "claude", Path(d))
            with mock.patch("merope.proactive.quiet_reason", return_value=None):
                self.assertTrue(mgr.announce("done"))
                app.cfg["jobs"]["speak_updates"] = False
                self.assertFalse(mgr.announce("done"))
            app.cfg["jobs"]["speak_updates"] = True
            with mock.patch("merope.proactive.quiet_reason", return_value="on_call"):
                self.assertFalse(mgr.announce("done"))
        self.assertEqual(app.speak.call_count, 1)


# ================================================================================================== agents
class Agents(Base):
    def test_status(self):
        b = AgentsBackend(self.app)
        self.assertTrue(b.cliFound)
        self.assertTrue(b.cliInstalled)
        self.assertTrue(b.cliPath.endswith("claude.cmd"))
        self.assertTrue(b.folder.endswith("jobs"))


# ================================================================================================== routines
class Routines(Base):
    def chips(self, b):
        return {b.routines.get(i)["id"]: b.routines.get(i)["chip"] for i in range(b.routines.count)}

    def test_chips(self):
        c = self.chips(RoutinesBackend(self.app))
        self.assertEqual(c["r-backup"], "Running now")
        self.assertTrue(c["r-news"].startswith("Next "))
        self.assertEqual(c["r-price"], "Last run failed")
        self.assertEqual(c["r-tidy"], "Needs your OK")
        self.assertEqual(c["r-build"], "Paused after 3 failed runs")
        r = {x["id"]: x for x in jobs_ui.routine_rows(self.mgr)}
        self.assertEqual(r["r-backup"]["when"], "Every 7 days")
        self.assertEqual(r["r-price"]["when"], "Every 3 hours")
        self.assertEqual(r["r-news"]["when"], "Daily at 07:30")

    def test_actions(self):
        b = RoutinesBackend(self.app)
        b.runNow("r-news")
        pump(until=lambda: any(c[0] == "start" for c in self.mgr.calls))
        self.assertIn(("start", "Five headlines that matter to me.", "Morning news brief", "r-news", False), self.mgr.calls)
        b.runNow("r-tidy")  # not approved: nothing starts
        self.assertTrue(any("OK first" in t for t, _ in self.toasts))
        pump(until=lambda: self.chips(b)["r-news"] == "Running now")
        self.assertEqual(self.chips(b)["r-news"], "Running now")  # its job is queued now
        b.toggle("r-news")
        pump(until=lambda: not self.mgr.routines[1]["enabled"])
        self.assertFalse(next(r for r in self.mgr.routines if r["id"] == "r-news")["enabled"])
        b.toggle("r-price")
        pump(until=lambda: self.chips(b)["r-price"] == "Off")
        self.assertEqual(self.chips(b)["r-price"], "Off")
        b.toggle("r-build")  # resume clears the failures
        pump(until=lambda: self.chips(b)["r-build"].startswith("Next"))
        self.assertTrue(self.chips(b)["r-build"].startswith("Next"))
        b.remove("r-price")
        pump(until=lambda: "r-price" not in self.chips(b))
        self.assertNotIn("r-price", self.chips(b))
        b.approve("r-tidy")
        cur = answer_consent(self.app, "allow")
        self.assertIn("Tidy", cur["title"])
        pump(until=lambda: self.chips(b)["r-tidy"].startswith("Next"))
        self.assertTrue(self.chips(b)["r-tidy"].startswith("Next"))

    def test_add_validation(self):
        b = RoutinesBackend(self.app)
        r = b.add("", "", "every", "60")
        self.assertIn("task", r["errors"])
        self.assertIn("5 or more", b.add("t", "check things", "every", "2")["errors"]["when"])
        self.assertIn("5 or more", b.add("t", "check things", "every", "soon")["errors"]["when"])
        self.assertIn("07:30", b.add("t", "check things", "daily", "25:00")["errors"]["when"])
        n = b.routines.count
        r = b.add("Plants", "Remind me to water the plants", "daily", "7:05")
        self.assertTrue(r["ok"], r)
        cur = answer_consent(self.app, "allow")
        self.assertIn("Plants", cur["title"])
        pump(until=lambda: b.routines.count == n + 1)
        new = [x for x in self.mgr.routines if x["title"] == "Plants"][0]
        self.assertEqual(new["at"], "07:05")
        self.assertTrue(new["approved"] and new["enabled"])

    def test_old_helper_still_validates(self):
        self.assertIsNotNone(jobs_ui.add_routine(self.app, self.mgr, "x", "", "60"))


# ================================================================================================== integrations
class Integrations(Base):
    def names(self, model):
        return [model.get(i)["name"] for i in range(model.count)]

    def test_sections_and_toggle(self):
        b = IntegrationsBackend(self.app)
        self.assertEqual(self.names(b.connected), ["github", "notes"])
        self.assertIn("browser", self.names(b.available))
        browser = b.available.get(self.names(b.available).index("browser"))
        self.assertTrue(browser["browser"])
        self.assertEqual(browser["title"], "Browser")
        self.assertIn("Playwright", browser["note"])
        self.assertTrue(b.connected.get(0)["hasToken"])
        b.setEnabled("browser", True)
        self.assertIn("browser", self.names(b.connected))
        self.assertTrue(next(c for c in self.mgr.cfg["connections"] if c["name"] == "browser")["enabled"])

    def test_add_validation_and_remove(self):
        b = IntegrationsBackend(self.app)
        with mock.patch.object(jobs, "_secret_set") as secret_set:
            r = b.add({"name": "", "kind": "http", "target": "https://x.example/mcp"})
            self.assertFalse(r["ok"])
            self.assertIn("name", r["errors"])
            r = b.add({"name": "mail", "kind": "http", "target": "mcp.example.com"})
            self.assertFalse(r["ok"])
            self.assertIn("https://", r["message"])
            r = b.add({"name": "github", "kind": "http", "target": "https://a.example/mcp"})
            self.assertIn("exists", r["message"])
            r = b.add({"name": "mail", "kind": "http", "target": "https://mail.example/mcp", "headers": "oops"})
            self.assertIn("headers", r["errors"])
            r = b.add({"name": "mail box", "kind": "http", "target": "https://mail.example/mcp", "token": " t0k ",
                       "headers": "X-Team: blue\n\n# note\nX-Region: eu"})
            self.assertTrue(r["ok"], r)
            secret_set.assert_called_with("mail_box", "t0k")
            entry = next(c for c in self.mgr.cfg["connections"] if c["name"] == "mail_box")
            self.assertEqual(entry["headers"], {"X-Team": "blue", "X-Region": "eu"})
            self.assertIn("mail_box", self.names(b.connected))
            r = b.add({"name": "fs", "kind": "stdio", "target": "npx -y some-server C:\\Notes", "env": "NOTES=C:\\Notes"})
            self.assertTrue(r["ok"], r)
            fs = next(c for c in self.mgr.cfg["connections"] if c["name"] == "fs")
            self.assertEqual(fs["command"], "cmd")
            self.assertEqual(fs["args"][:3], ["/c", "npx", "-y"])
            self.assertEqual(fs["env"], {"NOTES": "C:\\Notes"})
            self.assertIn("env", b.add({"name": "x2", "kind": "stdio", "target": "srv", "env": "1BAD=x"})["errors"])
            # headers and env reach the MCP config, tokens only as ${VAR}
            conf, env, _ = jobs_core.mcp_servers(self.mgr.cfg["connections"], lambda n: "t0k" if n == "mail_box" else "")
            self.assertEqual(conf["mcpServers"]["mail_box"]["headers"]["X-Team"], "blue")
            self.assertIn("${MEROPE_MCP_TOKEN_MAIL_BOX}", conf["mcpServers"]["mail_box"]["headers"]["Authorization"])
            self.assertEqual(env["MEROPE_MCP_TOKEN_MAIL_BOX"], "t0k")
            b.remove("mail_box")
            secret_set.assert_called_with("mail_box", "")
        self.assertNotIn("mail_box", self.names(b.connected))
        self.assertGreater(self.app.saves, 0)


# ================================================================================================== memory
class Memory(Base):
    def test_add_search_delete_clear(self):
        store = self.app.memory_store
        b = MemoryBackend(self.app, store)
        self.assertEqual(b.total, 6)
        self.assertEqual(b.items.get(0)["id"], "m6")  # newest first
        r = b.add("Drinks oat milk in coffee")
        self.assertTrue(r["ok"] and r["created"])
        self.assertEqual(b.total, 7)
        r = b.add("drinks oat milk in coffee")
        self.assertTrue(r["ok"])
        self.assertFalse(r["created"])
        self.assertFalse(b.add("  ")["ok"])
        b.setQuery("lisbon")
        self.assertEqual(b.items.count, 1)
        b.setQuery("")
        self.assertTrue(b.remove("m1"))
        self.assertFalse(b.remove("nope"))
        self.assertEqual(b.total, 6)
        # a save from another thread (a model tool) refreshes through the store listener
        threading.Thread(target=store.add, args=("Has a cat called Miso",)).start()
        pump(until=lambda: b.total == 7)
        self.assertEqual(b.total, 7)
        b.clear()
        self.assertEqual(b.total, 0)
        self.assertEqual(b.items.count, 0)


# ================================================================================================== QML
class PagesLoad(unittest.TestCase):
    """Builder C's pages load and survive their interactive states without a QML warning."""

    def test_pages(self):
        from PySide6.QtCore import QObject, QtMsgType, qInstallMessageHandler

        from merope.ui import create_shell
        from merope.ui.preview import make_app
        msgs = []
        noise = ("SetProcessDpiAwarenessContext", "DPI awareness", "QWindowsContext", "propagateSizeHints",
                 "This plugin does not support")

        def handler(mode, ctx, msg):
            if mode in (QtMsgType.QtWarningMsg, QtMsgType.QtCriticalMsg) and not any(n in msg for n in noise):
                msgs.append(msg)
        make_qt_app()
        prev = qInstallMessageHandler(handler)
        try:
            app = make_app()
            shell = create_shell(app, native=False)
            win = shell.main
            win.resize(1100, 720)
            win.show()
            pump(150)

            def page_item(prop):
                hit = None
                for it in win.findChildren(QObject):
                    mo = it.metaObject()
                    if mo.indexOfProperty(prop) >= 0 and mo.indexOfProperty("pageId") >= 0:
                        hit = it
                return hit
            for pid, args, prop in (("jobs", {"select": "job-4"}, "composing"), ("memory", {}, "confirmClear"),
                                    ("settings/agents", {}, None), ("settings/routines", {}, "adding"),
                                    ("settings/integrations", {}, "adding")):
                app.bridge.pageRequested.emit(pid, args)
                pump(300)
                if prop:
                    item = page_item(prop)
                    self.assertIsNotNone(item, pid)
                    item.setProperty(prop, True)
                    pump(150)
            app.bridge.pageRequested.emit("jobs", {"select": "job-6"})
            pump(200)
            self.assertEqual(app.pages.backend("jobs").selectedId, "job-6")
            app.jobs.store.update("job-6", state="NeedsYou", ask="Which one?")
            app.jobs.changed()
            pump(200)
            app.memory_store.clear()
            app.bridge.pageRequested.emit("memory", {})
            pump(200)
            app.consents.deny_all()
            shell.close()
        finally:
            qInstallMessageHandler(prev)
        self.assertEqual(msgs, [], "; ".join(msgs))


if __name__ == "__main__":
    unittest.main()
