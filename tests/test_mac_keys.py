"""Mac shortcuts: the recorder names keys by virtual key code (KeyRecorder.qml with mac: true), conflict checks know
Mac names (keys_backend), a recorded "right option" is stored as-is and bound to push-to-talk, and every label says
Option / Command, never Alt / Win. Runs on any OS (offscreen QML, fake events).

    .venv\\Scripts\\python -m unittest tests.test_mac_keys -v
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

from merope.ui import keys_backend  # noqa: E402
from merope.ui.onboarding import pretty_key  # noqa: E402

COMPONENTS = (ROOT / "merope" / "ui" / "qml" / "components").as_uri()


def _qml_probe(src: str):
    from PySide6.QtCore import QUrl
    from PySide6.QtQml import QQmlComponent, QQmlEngine
    from merope.ui import make_qt_app
    make_qt_app()
    eng = QQmlEngine()
    comp = QQmlComponent(eng)
    comp.setData(src.encode("utf-8"), QUrl(COMPONENTS + "/probe.qml"))
    obj = comp.create()
    if obj is None:
        raise AssertionError("\n".join(e.toString() for e in comp.errors()))
    out = json.loads(obj.property("result"))
    obj.deleteLater()
    return out


class RecorderKeyNames(unittest.TestCase):
    def test_mac_virtual_keys(self):
        out = _qml_probe('''
import QtQuick
KeyRecorder {
    id: r
    mac: true
    property string result: ""
    function ev(vk, key, text) { return { nativeVirtualKey: vk, nativeScanCode: 0, key: key || 0, text: text || "" } }
    Component.onCompleted: result = JSON.stringify({
        mods: [61, 58, 54, 55, 62, 59, 60, 56, 63].map(v => r.keyName(ev(v, Qt.Key_Alt))),
        letters: [r.keyName(ev(0, Qt.Key_A, "å")), r.keyName(ev(2, Qt.Key_D, "∂")), r.keyName(ev(29, Qt.Key_0))],
        noVk: [r.keyName({ key: Qt.Key_Control, text: "" }), r.keyName({ key: Qt.Key_Meta, text: "" })],
        composed: r.keyName({ key: 0, text: "å" }),
        order: r.order(["a", "right option", "left cmd", "right shift", "control"]),
        release: r.release(["right option", "left option", "a"], "option"),
        releaseSide: r.release(["right option", "left option"], "right option")
    })
}''')
        self.assertEqual(out["mods"], ["right option", "left option", "right cmd", "left cmd", "right control",
                                       "left control", "right shift", "left shift", "fn"])
        self.assertEqual(out["letters"], ["a", "d", "0"])          # never the composed å / ∂
        self.assertEqual(out["noVk"], ["cmd", "control"])          # Qt: Key_Control is Command on a Mac
        self.assertEqual(out["composed"], "")
        self.assertEqual(out["order"], ["control", "right option", "right shift", "left cmd", "a"])
        self.assertEqual(out["release"], ["a"])
        self.assertEqual(out["releaseSide"], ["left option"])

    def test_windows_names_unchanged(self):
        out = _qml_probe('''
import QtQuick
KeyRecorder {
    id: r
    mac: false
    property string result: ""
    Component.onCompleted: result = JSON.stringify([
        r.keyName({ key: Qt.Key_Control, nativeScanCode: 0x11D, text: "" }),
        r.keyName({ key: Qt.Key_Control, nativeScanCode: 0x1D, text: "" }),
        r.keyName({ key: Qt.Key_Alt, nativeScanCode: 0x138, text: "" }),
        r.keyName({ key: Qt.Key_A, nativeScanCode: 0x1E, text: "a" })])
}''')
        self.assertEqual(out, ["right ctrl", "ctrl", "right alt", "a"])

    def test_mac_key_caps(self):
        out = _qml_probe('''
import QtQuick
KeyCaps {
    id: c
    mac: true
    property string result: JSON.stringify(["right option", "cmd", "left control", "shift", "a"].map(k => c.pretty(k)))
}''')
        self.assertEqual(out, ["⌥ Right Option", "⌘ Command", "⌃ Left Control", "⇧ Shift", "A"])


class Conflicts(unittest.TestCase):
    def test_mac_names_in_families(self):
        ov = keys_backend.overlaps
        self.assertTrue(ov("right option", "alt"))
        self.assertTrue(ov("option", "right alt"))
        self.assertFalse(ov("right option", "left option"))
        self.assertTrue(ov("left cmd", "windows"))
        self.assertTrue(ov("cmd+shift+a", "windows+shift+a"))
        self.assertTrue(ov("right control", "ctrl"))
        self.assertFalse(ov("right option", "right cmd"))

    def test_clean_keeps_mac_names(self):
        self.assertEqual(keys_backend.clean(" Right  Option "), "right option")
        self.assertEqual(keys_backend.clean("Cmd+Shift+A"), "cmd+shift+a")


class FakeBridge:
    def __init__(self, cfg):
        self.cfg, self.sets = cfg, []

    def set(self, key, value):
        self.sets.append((key, value))
        node = self.cfg
        *path, last = key.split(".")
        for k in path:
            node = node.setdefault(k, {})
        node[last] = value


class SavePushToTalk(unittest.TestCase):
    def test_recorded_right_option_binds_push_to_talk(self):
        from merope.main import App
        app = mock.MagicMock()
        app.cfg = {"hotkeys": {"push_to_talk": "right ctrl"}, "mac_ptt_key": "right option"}
        app._hotkeys = {"push_to_talk": ("right ctrl", None, None), "stop": ("esc", None, None)}
        app.config_bridge = FakeBridge(app.cfg)
        with mock.patch.object(sys, "platform", "darwin"):
            app.hotkey = lambda n: App.hotkey(app, n)
            kb = keys_backend.KeysBackend.__new__(keys_backend.KeysBackend)
            kb.app = app
            kb.changed = mock.MagicMock()
            self.assertEqual(kb.assign("push_to_talk", "right option"), "")
            self.assertEqual(app.config_bridge.sets, [("hotkeys.push_to_talk", "right option")])
            self.assertEqual(app.hotkey("push_to_talk"), "right option")
            from merope.hotkeys import mac_key
            self.assertEqual(mac_key(app.hotkey("push_to_talk"), app.cfg), ((61,), True))   # Right Option only
            self.assertEqual(pretty_key(app.hotkey("push_to_talk")), "Right Option")

    def test_labels(self):
        self.assertEqual(pretty_key("right option", mac=True), "Right Option")
        self.assertEqual(pretty_key("cmd+shift+a", mac=True), "Command+Shift+A")
        self.assertEqual(pretty_key("right ctrl", mac=False), "Right Ctrl")


if __name__ == "__main__":
    unittest.main()
