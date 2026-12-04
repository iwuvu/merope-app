import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Window
import "components"

// Ask Merope from anywhere (merope/ui/quickask.py): a 620-wide floating bar, always on top, hidden from capture.
// Enter sends to Merope like the chat composer; Esc closes. The shell positions it each time it opens and parks it
// off-screen while hidden, so it never takes focus or paints a box when nobody asked for it.
Window {
    id: bar
    objectName: "quickAsk"
    title: "Ask Merope"
    flags: Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint
    width: 620
    height: 64
    visible: false
    color: "transparent"

    Binding { target: Theme; property: "reducedMotion"; value: Merope.reducedMotion }
    onClosing: (close) => { if (!Merope.quitting) close.accepted = false; QuickAsk.close() }
    onVisibleChanged: if (visible) { field.text = ""; field.forceActiveFocus() }
    Shortcut { sequence: "Esc"; onActivated: QuickAsk.close() }

    Rectangle {
        id: plate
        anchors.fill: parent
        radius: Theme.radiusLarge
        color: Theme.card
        border.width: 1
        border.color: Qt.alpha(Theme.starlight, 0.28)
        MouseArea {   // drag by the plate
            anchors.fill: parent
            onPressed: bar.startSystemMove()
        }
        StarMark {
            id: star
            size: 18
            twinkle: bar.visible
            anchors { left: parent.left; leftMargin: 20; verticalCenter: parent.verticalCenter }
        }
        TextField {
            id: field
            objectName: "quickAskField"
            anchors { left: star.right; leftMargin: 14; right: hint.left; rightMargin: 12; verticalCenter: parent.verticalCenter }
            height: 40
            background: null
            leftPadding: 0
            rightPadding: 0
            verticalAlignment: TextInput.AlignVCenter
            font.family: Theme.font
            font.pixelSize: Theme.bodyLarge + 2
            color: Theme.textPrimary
            placeholderText: "Ask Merope anything…"
            placeholderTextColor: Theme.textTertiary
            selectionColor: Qt.alpha(Theme.starlight, 0.35)
            selectByMouse: true
            Accessible.name: "Ask Merope"
            onAccepted: QuickAsk.send(text)
            Keys.onEscapePressed: QuickAsk.close()
        }
        Text {
            id: hint
            anchors { right: parent.right; rightMargin: 18; verticalCenter: parent.verticalCenter }
            text: field.text.trim() !== "" ? "Enter to send" : "Esc to close"
            font.family: Theme.font
            font.pixelSize: Theme.small
            color: Theme.textTertiary
        }
    }
}
