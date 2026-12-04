"""Tasks (Merope doing changes with full Claude Code), the side task rail, Drive fill/drag, the online voice."""
import json
import os
import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from merope import drive as D  # noqa: E402
from merope import jobs_core as core  # noqa: E402
from merope import tts as T  # noqa: E402


def ev(kind, blocks):
    role = "assistant" if kind == "assistant" else "user"
    return json.dumps({"type": kind, "message": {"role": role, "content": blocks}})


class Steps(unittest.TestCase):
    def test_tool_steps_spin_then_tick(self):
        st = core.StreamState()
        st.feed(ev("assistant", [{"type": "tool_use", "id": "t1", "name": "Read", "input": {"file_path": "C:/a/b.html"}}]))
        st.feed(ev("assistant", [{"type": "tool_use", "id": "t2", "name": "Bash", "input": {"command": "ls"}}]))
        snap = st.snapshot()
        self.assertEqual([s["state"] for s in snap["steps"]], ["run", "run"])
        st.feed(ev("user", [{"type": "tool_result", "tool_use_id": "t1"}]))
        st.feed(ev("user", [{"type": "tool_result", "tool_use_id": "t2", "is_error": True}]))
        self.assertTrue(st.dirty)
        self.assertEqual([s["state"] for s in st.snapshot()["steps"]], ["done", "fail"])
        self.assertFalse(st.dirty)

    def test_todowrite_becomes_plan_not_step(self):
        st = core.StreamState()
        st.feed(ev("assistant", [{"type": "tool_use", "id": "t1", "name": "TodoWrite", "input": {"todos": [
            {"content": "Find the config", "status": "completed", "activeForm": "Finding"},
            {"content": "Remove the date", "status": "in_progress", "activeForm": "Removing the date"},
            {"content": "Reload the bar", "status": "pending", "activeForm": "Reloading"}]}}]))
        snap = st.snapshot()
        self.assertEqual(snap["steps"], [])
        self.assertEqual([(p["text"], p["state"]) for p in snap["plan"]],
                         [("Find the config", "done"), ("Removing the date", "run"), ("Reload the bar", "todo")])

    def test_task_tools_plan(self):
        st = core.StreamState()
        for i, subj in enumerate(["A", "B"]):
            st.feed(ev("assistant", [{"type": "tool_use", "id": f"c{i}", "name": "TaskCreate",
                                      "input": {"subject": subj, "description": subj}}]))
        st.feed(ev("assistant", [{"type": "tool_use", "id": "u", "name": "TaskUpdate",
                                  "input": {"taskId": "1", "status": "completed"}}]))
        self.assertEqual([p["state"] for p in st.snapshot()["plan"]], ["done", "todo"])
        st.finish_steps(True)
        self.assertEqual([p["state"] for p in st.snapshot()["plan"]], ["done", "done"])

    def test_commentary_line_skips_contract_lines(self):
        st = core.StreamState()
        st.feed(ev("assistant", [{"type": "text", "text": "Found the bar config, editing it now."}]))
        st.feed(ev("assistant", [{"type": "text", "text": "SUMMARY: removed the date."}]))
        self.assertEqual(st.snapshot()["line"], "Found the bar config, editing it now.")

    def test_task_gets_all_tools(self):
        cmd = core.build_command("claude", "x", model="sonnet", folder="f", tools=["default", "mcp__browser"],
                                 system="s", permission_mode="auto", add_dirs=["C:/Users/u"])
        self.assertEqual(cmd[cmd.index("--tools") + 1], "default")
        self.assertIn("C:/Users/u", cmd)
        self.assertEqual(cmd[cmd.index("--permission-mode") + 1], "auto")


class DriveActions(unittest.TestCase):
    def test_fill(self):
        a = D.parse_action('{"action":"fill","x":10,"y":20,"text":"hello","submit":true}')
        self.assertEqual((a["action"], a["text"], a["submit"]), ("fill", "hello", True))

    def test_fill_empty_clears(self):
        self.assertEqual(D.parse_action('{"action":"fill","x":1,"y":2,"text":""}')["text"], "")

    def test_drag_needs_drop_point(self):
        with self.assertRaises(ValueError):
            D.parse_action('{"action":"drag","x":1,"y":2}')
        a = D.parse_action('{"action":"drag","x":1,"y":2,"x2":30,"y2":40}')
        self.assertEqual((a["x2"], a["y2"]), (30.0, 40.0))

    def test_step_label(self):
        self.assertEqual(D._step_label({"action": "key", "keys": "ctrl+s", "summary": ""}), "Pressing ctrl+s")
        self.assertEqual(D._step_label({"action": "click", "summary": "Open settings"}), "Open settings")


class OnlineVoice(unittest.TestCase):
    def test_helpers(self):
        self.assertTrue(T.is_edge_voice("en-US-AvaMultilingualNeural"))
        self.assertFalse(T.is_edge_voice("af_heart"))
        self.assertEqual(T.edge_rate(1.2), "+20%")
        self.assertEqual(T.edge_rate(0.85), "-15%")

    @unittest.skipUnless(os.environ.get("MEROPE_NET_TESTS"), "set MEROPE_NET_TESTS=1 to call the online voice")
    def test_synth(self):
        samples, sr = T.edge_synth("Hello.", T.EDGE_DEFAULT)
        self.assertGreater(len(samples), sr // 4)


class Rail(unittest.TestCase):
    """Renders the rail offscreen (QT_QPA_PLATFORM=offscreen) with a working and a finished card."""

    def test_render(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtGui import QImage, QPainter
        from PySide6.QtWidgets import QApplication
        from merope.fx_tasks import TaskRail
        QApplication.instance() or QApplication([])
        from PySide6.QtCore import Qt
        rail = TaskRail(Qt.Widget, lambda w: None)
        rail.set_task({"id": "a", "title": "Remove the date from the bar", "who": "Merope", "state": "Working",
                       "line": "Found the Zebar config, editing it now",
                       "plan": [{"id": "1", "text": "Find the bar config", "state": "done"},
                                {"id": "2", "text": "Removing the date", "state": "run"},
                                {"id": "3", "text": "Reload the bar", "state": "todo"}],
                       "steps": [{"id": "s1", "label": "Reading …/my-bar/with-glazewm.html", "state": "done"},
                                 {"id": "s2", "label": "Editing …/my-bar/with-glazewm.html", "state": "run"}]})
        rail.set_task({"id": "b", "title": "Research flights", "who": "Electra", "color": "#FF9EC8",
                       "state": "Done", "line": "Found three options under 120 OMR.", "plan": [], "steps": []})
        for c in rail.cards.values():
            c["t_in"] -= 1.0
            c["t_state"] -= 1.0
            for r in c["rows"].values():
                r["t_in"] -= 1.0
                r["t_change"] -= 1.0
        img = QImage(rail.size(), QImage.Format_ARGB32_Premultiplied)
        img.fill(0xFF1B2030)
        rail.render(img)
        out = os.environ.get("MEROPE_RAIL_PNG")
        if out:
            img.copy(0, 0, img.width(), 330).save(out)
        self.assertEqual(len(rail.order), 2)
        rail.remove("b")
        self.assertIsNotNone(rail.cards["b"]["out"])


if __name__ == "__main__":
    unittest.main()
