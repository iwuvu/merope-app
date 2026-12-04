import QtQuick
import ".."

// Renders a hotkey as keycaps: keys "right ctrl" -> [Right Ctrl], "ctrl+shift+a" -> [Ctrl] [Shift] [A].
// keys: "keyboard"-library combo string (or an array of key names). small: compact caps. lit: starlight caps.
Row {
    id: caps
    property var keys: ""
    property bool small: false
    property bool lit: false
    property bool mac: Qt.platform.os === "osx"      // Mac names and symbols: ⌥ Option, ⌘ Command, ⌃ Control, ⇧ Shift
    spacing: 4
    readonly property var parts: Array.isArray(keys) ? keys
        : String(keys || "").split("+").map(s => s.trim()).filter(s => s.length > 0)
    function pretty(k) {
        var map = { "ctrl": "Ctrl", "control": "Ctrl", "alt": "Alt", "shift": "Shift", "windows": "Win", "win": "Win",
                    "esc": "Esc", "escape": "Esc", "enter": "Enter", "return": "Enter", "space": "Space", "tab": "Tab",
                    "backspace": "Backspace", "delete": "Del", "page up": "PgUp", "page down": "PgDn",
                    "caps lock": "Caps", "print screen": "PrtSc", "up": "↑", "down": "↓",
                    "left": "←", "right": "→" }
        var s = String(k).toLowerCase()
        if (caps.mac) {
            var macMap = { "alt": "⌥ Option", "option": "⌥ Option", "opt": "⌥ Option", "alt gr": "⌥ Option",
                           "windows": "⌘ Command", "win": "⌘ Command", "cmd": "⌘ Command", "command": "⌘ Command",
                           "ctrl": "⌃ Control", "control": "⌃ Control", "shift": "⇧ Shift", "fn": "fn",
                           "globe": "fn" }
            if (macMap[s] !== undefined) return macMap[s]
            var mm = s.match(/^(left|right) (.+)$/)
            if (mm && macMap[mm[2]] !== undefined) {
                var parts = macMap[mm[2]].split(" ")
                return parts[0] + " " + (mm[1] === "left" ? "Left " : "Right ") + parts.slice(1).join(" ")
            }
        }
        if (map[s] !== undefined) return map[s]
        var m = s.match(/^(left|right) (.+)$/)
        if (m) return (m[1] === "left" ? "Left " : "Right ") + pretty(m[2])
        if (/^f\d{1,2}$/.test(s)) return s.toUpperCase()
        return s.length === 1 ? s.toUpperCase() : s.charAt(0).toUpperCase() + s.slice(1)
    }
    Repeater {
        model: caps.parts
        Rectangle {
            id: cap
            required property var modelData
            height: caps.small ? 20 : 24
            width: Math.max(height, label.implicitWidth + (caps.small ? 12 : 16))
            radius: 6
            gradient: Gradient {
                GradientStop { position: 0; color: caps.lit ? "#C9D8FF" : "#262D66" }
                GradientStop { position: 1; color: caps.lit ? "#9DB8FF" : "#1A1F4E" }
            }
            border.width: 1
            border.color: caps.lit ? "#6F8BE0" : Theme.border
            // the key's lower lip
            Rectangle {
                anchors { left: parent.left; right: parent.right; bottom: parent.bottom; margins: 1 }
                height: 2
                radius: 2
                color: caps.lit ? Qt.rgba(0.1, 0.15, 0.4, 0.25) : Qt.rgba(0, 0, 0, 0.3)
            }
            Text {
                id: label
                anchors.centerIn: parent
                anchors.verticalCenterOffset: -1
                text: caps.pretty(cap.modelData)
                font.family: Theme.font
                font.pixelSize: caps.small ? Theme.caption : Theme.small
                font.weight: Font.DemiBold
                color: caps.lit ? "#141A3C" : Theme.textPrimary
            }
        }
    }
}
