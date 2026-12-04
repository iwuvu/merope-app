import QtQuick
import QtQuick.Controls.Basic
import "../.."
import ".."

// The chat composer: a rounded night field "Ask Merope…" that grows to five lines, a read-aloud switch and a
// Send button that becomes Stop while Merope answers and a mic (tap to talk) while the box is empty. Enter sends,
// Shift+Enter starts a new line.
Rectangle {
    id: composer
    property bool busy: false
    property bool readAloud: true
    property bool talking: false          // a recording runs (the mic button glows; tap it again to send)
    property string addressee: "Merope"   // who answers (Chat: Merope, Atlas or both)
    property alias text: area.text
    signal send(string text)
    signal stop()
    signal talk()
    signal readAloudToggled(bool on)
    function focusField() { area.forceActiveFocus() }
    function setDraft(t) { area.text = t; area.cursorPosition = area.length; area.forceActiveFocus() }

    implicitHeight: Math.min(area.implicitHeight, 5 * 20 + 20) + 52
    radius: 22
    color: "#2A3942"            // WhatsApp's message field
    border.width: area.activeFocus ? 1 : 0
    border.color: Qt.alpha("#00A884", 0.55)
    Behavior on border.color { ColorAnimation { duration: Theme.dur(Theme.fast) } }
    Behavior on implicitHeight {
        enabled: !Theme.reducedMotion
        NumberAnimation { duration: Theme.dur(Theme.fast); easing.type: Easing.OutCubic }
    }
    Rectangle {  // the lit upper edge
        anchors { left: parent.left; right: parent.right; top: parent.top; leftMargin: 14; rightMargin: 14; topMargin: 1 }
        height: 1
        color: Qt.rgba(0.85, 0.9, 1, 0.07)
    }

    function submit() {
        const t = area.text.trim()
        if (t === "" || composer.busy) return
        composer.send(t)
        area.text = ""
    }

    ScrollView {
        id: scroller
        anchors { left: parent.left; right: parent.right; top: parent.top; bottom: bar.top; leftMargin: 6; rightMargin: 6; topMargin: 6 }
        clip: true
        ScrollBar.horizontal.policy: ScrollBar.AlwaysOff
        TextArea {
            id: area
            placeholderText: "Message " + composer.addressee
            placeholderTextColor: "#8696A0"
            wrapMode: TextArea.Wrap
            font.family: Theme.font
            font.pixelSize: Theme.bodyLarge
            color: "#E9EDEF"
            selectionColor: Qt.alpha("#53BDEB", 0.35)
            selectedTextColor: Theme.textPrimary
            selectByMouse: true
            leftPadding: 10
            rightPadding: 10
            topPadding: 8
            bottomPadding: 4
            background: null
            Accessible.name: "Message " + composer.addressee
            Keys.onPressed: (e) => {
                if ((e.key === Qt.Key_Return || e.key === Qt.Key_Enter) && !(e.modifiers & Qt.ShiftModifier)) {
                    e.accepted = true
                    composer.submit()
                } else if (e.key === Qt.Key_Escape && area.text !== "") {
                    e.accepted = true
                    area.text = ""
                }
            }
        }
    }

    Item {
        id: bar
        anchors { left: parent.left; right: parent.right; bottom: parent.bottom; leftMargin: 14; rightMargin: 8; bottomMargin: 8 }
        height: 32
        Row {
            anchors { left: parent.left; verticalCenter: parent.verticalCenter }
            spacing: 8
            Glyph {
                name: "volume"
                size: 13
                color: composer.readAloud ? "#00A884" : "#8696A0"
                anchors.verticalCenter: parent.verticalCenter
            }
            Text {
                text: "Read answers aloud"
                font.family: Theme.font
                font.pixelSize: Theme.small
                color: Theme.textTertiary
                anchors.verticalCenter: parent.verticalCenter
                MouseArea { anchors.fill: parent; onClicked: composer.readAloudToggled(!composer.readAloud) }
            }
            StarSwitch {
                checked: composer.readAloud
                scale: 0.85
                anchors.verticalCenter: parent.verticalCenter
                Accessible.name: "Read answers aloud"
                onToggled: composer.readAloudToggled(checked)
            }
        }
        Text {
            visible: area.activeFocus && !composer.busy && area.text !== ""
            text: "Enter to send · Shift+Enter for a new line"
            anchors { right: sendBtn.left; rightMargin: 12; verticalCenter: parent.verticalCenter }
            font.family: Theme.font
            font.pixelSize: Theme.caption
            color: Theme.textDisabled
        }
        Rectangle {   // WhatsApp's round green send button (Stop while the family answers)
            id: sendBtn
            objectName: "sendButton"
            readonly property bool mic: !composer.busy && area.text.trim() === ""
            anchors { right: parent.right; verticalCenter: parent.verticalCenter }
            width: 36
            height: 36
            radius: 18
            color: composer.busy ? "#3B4A54" : mic ? (composer.talking ? "#E5484D" : sendMouse.pressed ? "#3B4A54" : "#2F3B43")
                                  : (sendMouse.pressed ? "#008F72" : "#00A884")
            Behavior on color { ColorAnimation { duration: Theme.dur(Theme.fast) } }
            Glyph {
                anchors.centerIn: parent
                name: composer.busy ? "stop" : sendBtn.mic ? "mic" : "send"
                size: 15
                color: sendBtn.mic && !composer.talking ? "#AEBAC1" : "#FFFFFF"
            }
            MouseArea {
                id: sendMouse
                anchors.fill: parent
                cursorShape: Qt.PointingHandCursor
                onClicked: composer.busy ? composer.stop() : sendBtn.mic ? composer.talk() : composer.submit()
            }
            Accessible.role: Accessible.Button
            Accessible.name: composer.busy ? "Stop" : sendBtn.mic ? (composer.talking ? "Send what I said" : "Talk") : "Send"
        }
    }
}
