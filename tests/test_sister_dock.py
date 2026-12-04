"""The helpers dock (merope/fx_tasks.py) and its chat panel, with fake jobs: rows render, a reply goes to
JobManager.tell with the right job id, a NeedsYou answer goes to JobManager.answer (merope/jobs.py dock_event)."""
import os
import sys
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PySide6.QtCore import QPointF, Qt  # noqa: E402
from PySide6.QtGui import QImage  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from merope import fx_tasks, jobs  # noqa: E402

QApplication.instance() or QApplication([])


class FakeStore:
    def __init__(self, jobs_):
        self.jobs = {j["id"]: j for j in jobs_}

    def get(self, jid):
        return self.jobs.get(jid)


class FakeMgr:
    def __init__(self, *jobs_):
        self.store = FakeStore(jobs_)
        self.calls = []

    def tell(self, jid, text):
        self.calls.append(("tell", jid, text))
        return "ok: noted"

    def answer(self, jid, text):
        self.calls.append(("answer", jid, text))
        return "ok: sent"

    def keep_going(self, jid):
        self.calls.append(("keep_going", jid))
        return "ok: going"


class FakeApp:
    def __init__(self):
        self.logs = []

    def log(self, kind, text):
        self.logs.append((kind, text))


WORKING = {"id": "j1", "title": "Research flights", "who": "Electra", "color": "#8FCBE3", "state": "Working",
           "line": "Comparing three airlines", "steps": [{"id": "s1", "label": "Reading prices", "state": "run"}],
           "msgs": [{"from": "you", "text": "Find flights to Lisbon"}]}
ASKING = {"id": "j2", "title": "Book the table", "who": "Maia", "state": "NeedsYou",
          "line": "Should I book for 8 pm?", "ask": "Should I book for 8 pm?", "choices": ["Yes", "No"],
          "msgs": [{"from": "you", "text": "Book a table for Friday"}]}


def make_rail():
    sent = []
    rail = fx_tasks.TaskRail(Qt.Widget, lambda w: None, emit=sent.append)
    return rail, sent


def settle(rail):
    for c in rail.cards.values():
        c["t_in"] -= 1.0
        c["t_state"] -= 1.0


class Rows(unittest.TestCase):
    def test_rows_render_for_fake_jobs(self):
        rail, _ = make_rail()
        rail.set_task(WORKING)
        rail.set_task(ASKING)
        rail.set_task({"id": "j3", "title": "Tidy downloads", "who": "Atlas", "state": "Done",
                       "line": "Moved 40 files", "steps": []})
        settle(rail)
        img = QImage(rail.size(), QImage.Format_ARGB32_Premultiplied)
        img.fill(0xFF1B2030)
        rail.render(img)
        self.assertEqual(rail.order, ["j3", "j2", "j1"])       # newest on top
        self.assertEqual(len(rail._hits), 3)                   # one clickable row each, nothing else
        heights = {round(r.height()) for _j, r in rail._hits}
        self.assertEqual(heights, {round(fx_tasks.ROW_H)})
        self.assertLessEqual(rail.width(), fx_tasks.W)
        # one line per row: the question for a NeedsYou job, else her live line, else her running step
        self.assertEqual(fx_tasks.current_step(rail.cards["j2"]), "Should I book for 8 pm?")
        self.assertEqual(fx_tasks.current_step(rail.cards["j1"]), "Comparing three airlines")
        self.assertEqual(fx_tasks.current_step({"state": "Working", "line": "", "steps": WORKING["steps"]}),
                         "Reading prices")
        self.assertEqual(fx_tasks.dot_color(rail.cards["j2"]).name().upper(), fx_tasks.ASK_C.upper())

    def test_mask_covers_only_rows(self):
        rail, _ = make_rail()
        rail.set_task(WORKING)
        settle(rail)
        rail.render(QImage(rail.size(), QImage.Format_ARGB32_Premultiplied))
        rail._apply_mask()
        mask = rail.mask()
        self.assertTrue(mask.contains(rail._hits[0][1].center().toPoint()))
        self.assertFalse(mask.contains(QPointF(5, fx_tasks.ROW_H + fx_tasks.GAP + 30).toPoint()))

    def test_finished_row_stays_while_its_panel_is_open(self):
        rail, _ = make_rail()
        rail.set_task(dict(WORKING, state="Done"))
        settle(rail)
        rail.render(QImage(rail.size(), QImage.Format_ARGB32_Premultiplied))
        rail.open_panel("j1")
        rail.cards["j1"]["t_state"] -= fx_tasks.HOLD["Done"] + 1
        rail._frame()
        self.assertIsNone(rail.cards["j1"]["out"])
        rail.panel.close_panel()
        rail._frame()
        self.assertIsNotNone(rail.cards["j1"]["out"])


class Panel(unittest.TestCase):
    def open(self, card):
        rail, sent = make_rail()
        rail.set_task(card)
        settle(rail)
        rail.render(QImage(rail.size(), QImage.Format_ARGB32_Premultiplied))
        panel = rail.toggle_panel(card["id"])
        self.assertIsNotNone(panel)
        return rail, panel, sent

    def test_reply_calls_tell_with_the_right_job(self):
        rail, panel, sent = self.open(WORKING)
        self.assertTrue(panel.isVisible())
        self.assertEqual(panel.jid, "j1")
        self.assertIn("Find flights to Lisbon", [m["text"] for m in panel.messages()])
        panel.field.setText("Only direct flights please")
        panel.field.returnPressed.emit()
        self.assertEqual(sent, [{"event": "sister_reply", "id": "j1", "text": "Only direct flights please"}])
        self.assertEqual(panel.field.text(), "")
        self.assertEqual(panel.messages()[-1], {"from": "you", "text": "Only direct flights please"})
        mgr = FakeMgr({"id": "j1", "state": "Working"})
        self.assertEqual(jobs.dock_event(FakeApp(), mgr, sent[0]), "ok: noted")
        self.assertEqual(mgr.calls, [("tell", "j1", "Only direct flights please")])

    def test_needs_you_chip_and_field_call_answer(self):
        rail, panel, sent = self.open(ASKING)
        self.assertTrue(panel.needs_you())
        self.assertEqual([b.text() for b in panel.chips], ["Yes", "No"])
        self.assertFalse(panel.ask.isHidden())
        panel.chips[0].click()
        self.assertEqual(sent[-1], {"event": "sister_answer", "id": "j2", "text": "Yes"})
        mgr = FakeMgr({"id": "j2", "state": "NeedsYou"})
        jobs.dock_event(FakeApp(), mgr, sent[-1])
        self.assertEqual(mgr.calls, [("answer", "j2", "Yes")])
        # the field answers too while she waits
        rail.set_task(ASKING)
        panel.field.setText("Make it 9 pm")
        panel.send()
        self.assertEqual(sent[-1], {"event": "sister_answer", "id": "j2", "text": "Make it 9 pm"})

    def test_keep_going_chip_and_errors(self):
        mgr = FakeMgr({"id": "j4", "state": "NeedsYou", "keep_going": True})
        jobs.dock_event(FakeApp(), mgr, {"event": "sister_answer", "id": "j4", "text": jobs.KEEP_GOING})
        self.assertEqual(mgr.calls, [("keep_going", "j4")])
        app = FakeApp()
        mgr.tell = lambda jid, text: "error: no job x"
        jobs.dock_event(app, mgr, {"event": "sister_reply", "id": "x", "text": "hi"})
        self.assertTrue(app.logs and "no job x" in app.logs[0][1])
        self.assertTrue(jobs.dock_event(app, mgr, {"event": "sister_reply", "id": "", "text": "hi"}).startswith("error"))

    def test_escape_closes_and_link_opens_jobs(self):
        from PySide6.QtCore import QEvent
        from PySide6.QtGui import QKeyEvent
        rail, panel, sent = self.open(WORKING)
        QApplication.sendEvent(panel, QKeyEvent(QEvent.KeyPress, Qt.Key_Escape, Qt.NoModifier))
        self.assertFalse(panel.isVisible())
        panel = rail.toggle_panel("j1")
        panel._open_jobs()
        self.assertEqual(sent[-1], {"event": "job_click", "id": "j1"})
        self.assertFalse(panel.isVisible())
        # clicking the same row again closes the panel
        panel = rail.toggle_panel("j1")
        self.assertIsNone(rail.toggle_panel("j1"))
        self.assertFalse(panel.isVisible())


class JobRecord(unittest.TestCase):
    def test_messages_and_choices_from_a_job(self):
        job = {"task": "Find flights", "summary": "Three options", "user_notes": ["Only direct"], "state": "NeedsYou",
               "ask": "Should I book the cheapest?"}
        self.assertEqual(jobs.job_messages(job), [{"from": "you", "text": "Find flights"},
                                                  {"from": "her", "text": "Three options"},
                                                  {"from": "you", "text": "Only direct"}])
        self.assertEqual(jobs.answer_choices(job), ["Yes", "No"])
        self.assertEqual(jobs.answer_choices(dict(job, ask="Which day, Friday or Saturday?")), [])
        self.assertEqual(jobs.answer_choices(dict(job, keep_going=True)), [jobs.KEEP_GOING])
        self.assertEqual(jobs.answer_choices(dict(job, state="Working")), [])


class MacPath(unittest.TestCase):
    """Untested on a real Mac here: the panel's macOS setup with a fake plat (topmost, capture exclusion,
    activation so the field takes keys)."""

    def test_panel_setup_mac(self):
        from unittest import mock
        from merope import fx
        calls = []
        fake = mock.Mock()
        fake.set_topmost.side_effect = lambda w: calls.append("topmost")
        fake.exclude_from_capture.side_effect = lambda w, on: calls.append(("exclude", on))
        mac = mock.Mock()
        mac.activate_self.side_effect = lambda: calls.append("activate")
        w = fx_tasks.SisterPanel(lambda e: None)
        with mock.patch.object(fx, "IS_MAC", True), mock.patch.object(fx, "_plat", lambda: fake), \
                mock.patch.object(fx, "_excluded", lambda: True), \
                mock.patch.dict(sys.modules, {"merope.plat.mac": mac}):
            import merope.plat as plat_pkg
            with mock.patch.object(plat_pkg, "mac", mac, create=True):
                fx.panel_setup(w)
        self.assertEqual(calls, ["topmost", ("exclude", True), "activate"])
        self.assertTrue(w.testAttribute(Qt.WA_MacAlwaysShowToolWindow))


if __name__ == "__main__":
    unittest.main()
