import QtQuick
import ".."

// Records a hotkey (UI only; validation/conflicts come from the backend). Click it, press the keys, let go.
// value: current combo ("right ctrl", "ctrl+shift+m") in the `keyboard` library's naming. On a Mac keys are named
// from the virtual key code with merope/hotkeys.py's names ("right option", "left cmd", "right control", "fn"):
// Qt's nativeScanCode is 0 there, Qt.Key_Control is Command, and Option+letter types composed text.
// defaultValue: shows a reset button when value differs. conflict: e.g. "Already used by Dictation".
// Signals: recorded(string combo), cancelled(), resetRequested(). Esc while recording cancels.
Item {
    id: rec
    property string value: ""
    property string defaultValue: ""
    property string conflict: ""
    property bool recording: false
    property string placeholder: "Press your keys…"
    property var held: []
    property var best: []
    property bool mac: Qt.platform.os === "osx"
    signal recorded(string combo)
    signal cancelled()
    signal resetRequested()
    implicitWidth: Math.max(150, content.implicitWidth + 24) + (resetBtn.visible ? resetBtn.width + 4 : 0)
    implicitHeight: Theme.controlHeight + (conflict !== "" ? 18 : 0)

    function start() {
        held = []; best = []; recording = true
        // the key presses must reach this window, not the app behind it (a Mac window opened from the island
        // isn't always the key window)
        if (typeof Merope !== "undefined" && Merope.activateWindow) Merope.activateWindow()
        if (rec.Window.window) rec.Window.window.requestActivate()
        catcher.forceActiveFocus()
    }
    function stop() { recording = false; held = []; best = [] }

    // macOS virtual key codes (Carbon kVK_*) -> merope/hotkeys.py names
    readonly property var macKeys: ({
        61: "right option", 58: "left option", 54: "right cmd", 55: "left cmd", 62: "right control",
        59: "left control", 60: "right shift", 56: "left shift", 63: "fn", 57: "caps lock",
        0: "a", 11: "b", 8: "c", 2: "d", 14: "e", 3: "f", 5: "g", 4: "h", 34: "i", 38: "j", 40: "k", 37: "l",
        46: "m", 45: "n", 31: "o", 35: "p", 12: "q", 15: "r", 1: "s", 17: "t", 32: "u", 9: "v", 13: "w", 7: "x",
        16: "y", 6: "z", 29: "0", 18: "1", 19: "2", 20: "3", 21: "4", 23: "5", 22: "6", 26: "7", 28: "8", 25: "9",
        49: "space", 36: "enter", 76: "enter", 48: "tab", 51: "backspace", 117: "delete", 53: "esc",
        115: "home", 119: "end", 116: "page up", 121: "page down", 123: "left", 124: "right", 125: "down", 126: "up",
        122: "f1", 120: "f2", 99: "f3", 118: "f4", 96: "f5", 97: "f6", 98: "f7", 100: "f8", 101: "f9", 109: "f10",
        103: "f11", 111: "f12", 105: "f13", 107: "f14", 113: "f15", 106: "f16",
        24: "=", 27: "-", 30: "]", 33: "[", 39: "'", 41: ";", 42: "\\", 43: ",", 44: "/", 47: ".", 50: "`"
    })
    function keyName(event) {
        if (rec.mac) {
            var vk = event.nativeVirtualKey
            if (vk !== undefined && rec.macKeys[vk] !== undefined) return rec.macKeys[vk]
            switch (event.key) {   // no virtual key (synthetic events): Qt's Mac key names
            case Qt.Key_Control: return "cmd"
            case Qt.Key_Meta: return "control"
            case Qt.Key_Alt: case Qt.Key_AltGr: return "option"
            case Qt.Key_Shift: return "shift"
            }
        }
        var sc = event.nativeScanCode
        var ext = (sc & 0x100) !== 0 || sc === 0x11D || sc === 0x138
        switch (event.key) {
        case Qt.Key_Control: return ext ? "right ctrl" : "ctrl"
        case Qt.Key_Shift: return sc === 0x36 ? "right shift" : "shift"
        case Qt.Key_Alt: case Qt.Key_AltGr: return ext ? "right alt" : "alt"
        case Qt.Key_Meta: case Qt.Key_Super_L: case Qt.Key_Super_R: return "windows"
        case Qt.Key_Space: return "space"
        case Qt.Key_Return: case Qt.Key_Enter: return "enter"
        case Qt.Key_Tab: return "tab"
        case Qt.Key_Backspace: return "backspace"
        case Qt.Key_Delete: return "delete"
        case Qt.Key_Insert: return "insert"
        case Qt.Key_Home: return "home"
        case Qt.Key_End: return "end"
        case Qt.Key_PageUp: return "page up"
        case Qt.Key_PageDown: return "page down"
        case Qt.Key_Up: return "up"
        case Qt.Key_Down: return "down"
        case Qt.Key_Left: return "left"
        case Qt.Key_Right: return "right"
        case Qt.Key_CapsLock: return "caps lock"
        case Qt.Key_Pause: return "pause"
        case Qt.Key_Print: return "print screen"
        case Qt.Key_ScrollLock: return "scroll lock"
        }
        if (event.key >= Qt.Key_F1 && event.key <= Qt.Key_F24) return "f" + (event.key - Qt.Key_F1 + 1)
        if (event.key >= Qt.Key_A && event.key <= Qt.Key_Z) return String.fromCharCode(event.key).toLowerCase()
        if (event.key >= Qt.Key_0 && event.key <= Qt.Key_9) return String.fromCharCode(event.key)
        if (rec.mac) return ""     // Option+letter composes text (å, ∂): never record that
        return (event.text || "").toLowerCase()
    }
    function family(k) {
        var base = String(k).replace(/^(left|right) /, "")
        return ({ "ctrl": "ctrl", "control": "ctrl", "alt": "alt", "option": "alt", "alt gr": "alt", "shift": "shift",
                  "windows": "windows", "cmd": "windows", "command": "windows", "fn": "fn" })[base] || ""
    }
    function order(keys) {
        var ranks = { "ctrl": 0, "alt": 1, "shift": 2, "windows": 3, "fn": 4 }
        var rank = k => { var f = rec.family(k); return f in ranks ? ranks[f] : 5 }
        return keys.slice().sort((a, b) => rank(a) - rank(b))
    }
    // a key let go: drop it from held; a generic modifier ("option") also drops its sided twins
    readonly property var macModNames: ["right option", "left option", "right cmd", "left cmd", "right control",
                                        "left control", "right shift", "left shift", "fn"]
    function isModKey(event) {
        return [Qt.Key_Control, Qt.Key_Shift, Qt.Key_Alt, Qt.Key_AltGr, Qt.Key_Meta, Qt.Key_Super_L,
                Qt.Key_Super_R].indexOf(event.key) >= 0
    }
    // Mac: a modifier went down or up. The held modifiers come from macOS itself (Merope.macModifiers, with
    // sides), plus the other keys still held. false = no answer (not a Mac app, or macOS hasn't seen the press
    // yet): the caller falls back to the event's key code.
    function macSync(pressed) {
        if (typeof Merope === "undefined" || !Merope.macModifiers) return false
        var mods = Merope.macModifiers()
        if (!mods || (pressed && mods.length === 0)) return false
        rec.held = mods.concat(rec.held.filter(x => rec.macModNames.indexOf(x) < 0 && rec.family(x) === ""))
        return true
    }
    function release(held, k) {
        var generic = rec.family(k) !== "" && !/^(left|right) /.test(k)
        return held.filter(x => x !== k && !(generic && rec.family(x) === rec.family(k)))
    }

    Rectangle {
        id: plate
        width: rec.width - (resetBtn.visible ? resetBtn.width + 4 : 0)
        height: Theme.controlHeight
        radius: Theme.radiusSmall
        color: rec.recording ? Qt.alpha(Theme.starlight, 0.1) : (area.containsMouse ? "#161B47" : Theme.sunken)
        border.width: rec.recording ? 1.5 : 1
        border.color: rec.conflict !== "" ? Theme.danger : rec.recording ? Qt.alpha(Theme.starlight, 0.8)
                    : area.containsMouse ? Theme.borderStrong : Theme.border
        Behavior on color { ColorAnimation { duration: Theme.dur(Theme.fast) } }
        Item {
            id: content
            anchors.centerIn: parent
            implicitWidth: rec.recording && rec.held.length === 0 ? hint.implicitWidth : caps.implicitWidth
            implicitHeight: caps.implicitHeight
            width: implicitWidth
            height: implicitHeight
            KeyCaps {
                id: caps
                anchors.centerIn: parent
                visible: !(rec.recording && rec.held.length === 0)
                keys: rec.recording ? rec.order(rec.held) : rec.value
                lit: rec.recording
                small: true
            }
            Text {
                id: hint
                anchors.centerIn: parent
                visible: rec.recording && rec.held.length === 0
                text: rec.placeholder
                font.family: Theme.font
                font.pixelSize: Theme.small
                color: Theme.starlight
                SequentialAnimation on opacity {
                    running: hint.visible && !Theme.reducedMotion
                    loops: Animation.Infinite
                    NumberAnimation { to: 0.45; duration: 650; easing.type: Easing.InOutSine }
                    NumberAnimation { to: 1; duration: 650; easing.type: Easing.InOutSine }
                }
            }
        }
        MouseArea {
            id: area
            anchors.fill: parent
            hoverEnabled: true
            cursorShape: Qt.PointingHandCursor
            onClicked: {
                if (rec.recording) { rec.stop(); rec.cancelled() } else rec.start()
            }
        }
    }
    IconButton {
        id: resetBtn
        visible: rec.defaultValue !== "" && rec.value !== rec.defaultValue && !rec.recording
        iconName: "refresh"
        tip: "Reset to default"
        size: 28
        anchors { right: parent.right; top: plate.top; topMargin: 2 }
        onClicked: rec.resetRequested()
    }
    Text {
        visible: rec.conflict !== ""
        text: rec.conflict
        anchors { left: plate.left; top: plate.bottom; topMargin: 3 }
        font.family: Theme.font
        font.pixelSize: Theme.caption
        color: Theme.danger
    }
    Item {
        id: catcher
        focus: rec.recording
        Keys.onShortcutOverride: (event) => { if (rec.recording) event.accepted = true }
        Keys.onPressed: (event) => {
            if (!rec.recording) return
            event.accepted = true
            if (event.key === Qt.Key_Escape && rec.held.length === 0) { rec.stop(); rec.cancelled(); return }
            if (event.isAutoRepeat) return
            if (!(rec.mac && rec.isModKey(event) && rec.macSync(true))) {
                var k = rec.keyName(event)
                if (k && rec.held.indexOf(k) < 0) rec.held = rec.held.concat([k])
            }
            if (rec.held.length >= rec.best.length) rec.best = rec.held.slice()
        }
        Keys.onReleased: (event) => {
            if (!rec.recording || event.isAutoRepeat) return
            event.accepted = true
            if (!(rec.mac && rec.isModKey(event) && rec.macSync(false)))
                rec.held = rec.release(rec.held, rec.keyName(event))
            if (rec.held.length === 0 && rec.best.length > 0) {
                const combo = rec.order(rec.best).join("+")
                rec.stop()
                rec.recorded(combo)
            }
        }
        onActiveFocusChanged: if (!activeFocus && rec.recording) { rec.stop(); rec.cancelled() }
    }
}
