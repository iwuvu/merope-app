"""Mac push-to-talk keeps listening while the key is held (macOS 26.5: CGEventSourceKeyState reads False for a held
modifier, which cancelled push-to-talk at the hold timer). Also: Mac shortcuts are single keys, the recorder takes
held modifiers from macOS (AppBridge.macModifiers), and Settings > Shortcuts knows Mac modifier names.

    .venv\\Scripts\\python -m unittest tests.test_mac_ptt_hold -v
"""
import json
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

os.environ["QT_QPA_PLATFORM"] = "offscreen"
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from merope.hotkeys import DEVICE_MASK, MacHotkeys  # noqa: E402
from merope.ui import keys_backend  # noqa: E402

COMPONENTS = (ROOT / "merope" / "ui" / "qml" / "components").as_uri()


class ManualTimer:
    def __init__(self):
        self.fns = []

    def __call__(self, delay, fn):
        self.fns.append(fn)
        return mock.MagicMock()

    def fire(self):
        fns, self.fns = self.fns, []
        for fn in fns:
            fn()


class HoldUsesTapState(unittest.TestCase):
    def test_held_modifier_survives_the_hold_timer(self):
        hk = MacHotkeys(hold_delay=0.2)
        pressed, released = [], []
        hk.bind("push_to_talk", "right option", lambda: pressed.append(1), lambda: released.append(1), ptt=True,
                cfg={"mac_ptt_key": "right option"})
        hold = hk.bindings[0]["ptt"]
        timer = ManualTimer()
        hold.timer = timer
        hold.mouse_busy = lambda: False
        with mock.patch.object(MacHotkeys, "_key_state", staticmethod(lambda kc: False)):
            hk.handle("flags", 61, DEVICE_MASK[61])          # Right Option down
            self.assertTrue(hold.key_held())                 # from the tap, not CGEventSourceKeyState
            timer.fire()
            self.assertEqual(pressed, [1])
            hk.handle("flags", 61, 0)                        # up
            self.assertFalse(hold.key_held())
        self.assertEqual(released, [1])


class MacSingleKeys(unittest.TestCase):
    def kb(self):
        kb = keys_backend.KeysBackend.__new__(keys_backend.KeysBackend)
        kb.app = mock.MagicMock()
        kb.app.cfg = {"hotkeys": {}, "mac_ptt_key": "right option"}
        kb.app._hotkeys = {}
        kb.changed = mock.MagicMock()
        return kb

    def test_combo_allowed_on_mac(self):
        # v1.6.1: normal shortcuts may be modifier + key on a Mac (Option+Space opens the Ask bar);
        # push-to-talk keeps its own single key (mac_ptt_key), which is what the v1.5.1 rule was about.
        with mock.patch.object(sys, "platform", "darwin"):
            self.assertEqual("", self.kb().assign("stop", "cmd+shift+a"))

    def test_combo_with_unknown_key_rejected_on_mac(self):
        with mock.patch.object(sys, "platform", "darwin"):
            self.assertTrue(self.kb().assign("stop", "cmd+nosuchkey"))   # refused with a reason

    def test_unwatchable_key_rejected_on_mac(self):
        with mock.patch.object(sys, "platform", "darwin"):
            self.assertIn("can't be watched", self.kb().assign("stop", "nosuchkey"))

    def test_combo_fine_on_windows(self):
        with mock.patch.object(sys, "platform", "win32"):
            kb = self.kb()
            kb.conflict = lambda n, c: ""
            self.assertEqual(kb.assign("stop", "ctrl+shift+a"), "")


class BridgeModifiers(unittest.TestCase):
    def test_empty_off_mac(self):
        from merope.ui.bridge import AppBridge
        with mock.patch.object(sys, "platform", "win32"):
            self.assertEqual(AppBridge.macModifiers(mock.MagicMock()), [])


class RecorderAsksMacOS(unittest.TestCase):
    def test_modifiers_come_from_macos(self):
        from PySide6.QtCore import QObject, QUrl, Slot
        from PySide6.QtQml import QQmlComponent, QQmlEngine
        from merope.ui import make_qt_app
        make_qt_app()

        class FakeMerope(QObject):
            held = []

            @Slot(result="QVariantList")
            def macModifiers(self):  # noqa: N802
                return list(self.held)

            @Slot()
            def activateWindow(self):  # noqa: N802
                pass

        fake = FakeMerope()
        eng = QQmlEngine()
        eng.rootContext().setContextProperty("Merope", fake)
        comp = QQmlComponent(eng)
        comp.setData(b'''
import QtQuick
KeyRecorder {
    id: r
    mac: true
}''', QUrl(COMPONENTS + "/probe.qml"))
        r = comp.create()
        self.assertIsNotNone(r, [e.toString() for e in comp.errors()])
        r.setProperty("held", ["a"])
        fake.held = ["right option"]
        self.assertTrue(r.macSync(True))
        self.assertEqual(r.property("held").toVariant() if hasattr(r.property("held"), "toVariant")
                         else r.property("held"), ["right option", "a"])
        fake.held = []
        self.assertFalse(r.macSync(True))                    # macOS hasn't seen it: use the key code
        self.assertTrue(r.macSync(False))
        held = r.property("held")
        self.assertEqual(held.toVariant() if hasattr(held, "toVariant") else held, ["a"])
        r.deleteLater()


class ShortcutsPage(unittest.TestCase):
    def test_mac_names_count_as_lone_modifiers(self):
        src = (ROOT / "merope" / "ui" / "qml" / "settings" / "Shortcuts.qml").read_text(encoding="utf-8")
        for name in ("right option", "right cmd", "right control", "fn"):
            self.assertIn(json.dumps(name), src)


if __name__ == "__main__":
    unittest.main()
