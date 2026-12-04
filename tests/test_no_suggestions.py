"""No suggestions by default: chat.next_steps and jobs.suggest_tasks are off, NEXT_HINT stays out of the prompt,
no next pills, and no "Do it" / "Start a background job" buttons drawn over the screen."""
import json
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from merope import extras, proactive, protocol  # noqa: E402


class Defaults(unittest.TestCase):
    def test_config_defaults_are_off(self):
        cfg = json.loads((ROOT / "config.default.json").read_text(encoding="utf-8"))
        self.assertIs(cfg["chat"]["next_steps"], False)
        self.assertIs(cfg["jobs"]["suggest_tasks"], False)
        self.assertFalse(protocol.NEXT_STEPS_DEFAULT)
        self.assertFalse(proactive.SUGGEST_DEFAULT)

    def test_flags_read_off_when_unset(self):
        self.assertFalse(protocol.next_steps_on({}))
        self.assertFalse(protocol.next_steps_on({"chat": {}}))
        self.assertFalse(protocol.next_steps_on(None))
        self.assertTrue(protocol.next_steps_on({"chat": {"next_steps": True}}))
        self.assertFalse(proactive.suggest_enabled(mock.Mock(cfg={})))
        self.assertFalse(proactive.suggest_enabled(mock.Mock(cfg={"jobs": {}})))
        self.assertTrue(proactive.suggest_enabled(mock.Mock(cfg={"jobs": {"suggest_tasks": True}})))

    def test_settings_toggle_kept_and_off(self):
        from merope.ui.preview import make_app
        rows = [r for g in extras.general_schema(make_app()) for r in g["rows"]]
        row = next(r for r in rows if r.get("key") == "chat.next_steps")
        self.assertEqual((row["type"], row["default"]), ("toggle", False))
        agents = (ROOT / "merope" / "ui" / "qml" / "settings" / "Agents.qml").read_text(encoding="utf-8")
        self.assertIn('Config.get("jobs.suggest_tasks", false)', agents)


class Prompt(unittest.TestCase):
    def test_next_hint_absent_when_off(self):
        for coords in ("pixels", "norm"):
            off = protocol.system_for(coords, "extra", next_steps=protocol.next_steps_on({}))
            self.assertNotIn(protocol.NEXT_HINT, off)
            self.assertNotIn("NEXT:", off.split("\n\n")[0].splitlines()[-1])
            self.assertIn(protocol.NEXT_HINT, protocol.system_for(coords, next_steps=True))

    def test_main_reads_the_shared_flag(self):
        src = (ROOT / "merope" / "main.py").read_text(encoding="utf-8")
        self.assertIn("next_on = next_steps_on(self.cfg)", src)
        self.assertNotIn('get("next_steps", True)', src)


class NoButtons(unittest.TestCase):
    def test_ideas_draw_no_buttons(self):
        app = mock.Mock(cfg={"jobs": {"suggest_tasks": True}})
        r = proactive.Proactive.__new__(proactive.Proactive)
        r.app = app
        r.box = proactive.SuggestionBox()
        r.box._save = lambda: None
        r.box.set_today([{"id": "s1", "title": "Compare flights"}])
        r.show_suggestions()
        app.fx.draw.assert_not_called()
        app.fx.card.assert_not_called()
        self.assertFalse(hasattr(proactive, "suggestion_marks"))


if __name__ == "__main__":
    unittest.main()
