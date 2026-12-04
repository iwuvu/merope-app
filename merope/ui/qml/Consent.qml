import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Window
import "components"

// The approval card: a separate always-on-top frameless window (460 wide), hidden from capture.
// Shows Consents.current; Allow / Always allow this / Not now (30 min, when canLater) / Don't allow.
// Esc = Don't allow.
// The shell shows it while the queue is non-empty and returns focus to the previous window afterwards.
Window {
    id: card
    title: "Merope needs your OK"
    flags: Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint
    width: 460
    height: body.implicitHeight + 2
    visible: false
    color: Theme.card

    readonly property var req: Consents.current
    readonly property bool has: req.id !== undefined
    readonly property bool asking: has && req.kind === "ask"   // a question (merope/askuser.py), not an OK card
    function answer(result) { if (has) Consents.answer(req.id, result) }
    function reply(text) { if (has && String(text).trim() !== "") { Consents.answer(req.id, "say:" + text); replyBox.text = "" } }

    Binding { target: Theme; property: "reducedMotion"; value: Merope.reducedMotion }
    onClosing: (close) => { if (!Merope.quitting) close.accepted = false; card.answer("deny") }
    Shortcut { sequence: "Esc"; onActivated: card.answer("deny") }
    onAskingChanged: if (asking) replyBox.forceActiveFocus()

    Rectangle {  // a faint starlight edge along the top: the card belongs to the night sky
        anchors { left: parent.left; right: parent.right; top: parent.top }
        height: 1
        gradient: Gradient {
            orientation: Gradient.Horizontal
            GradientStop { position: 0; color: Qt.alpha(Theme.starlight, 0) }
            GradientStop { position: 0.5; color: Qt.alpha(Theme.starlight, 0.5) }
            GradientStop { position: 1; color: Qt.alpha(Theme.starlight, 0) }
        }
    }
    MouseArea {  // drag anywhere on the card background
        anchors.fill: parent
        onPressed: card.startSystemMove()
    }

    Column {
        id: body
        x: 22
        width: parent.width - 44
        topPadding: 20
        bottomPadding: 20
        spacing: 14

        Item {
            width: parent.width
            height: 22
            Row {
                spacing: 8
                anchors.verticalCenter: parent.verticalCenter
                StarMark { size: 16; twinkle: card.visible; anchors.verticalCenter: parent.verticalCenter }
                Text {
                    text: card.asking ? "Merope has a question" : "Merope needs your OK"
                    font.family: Theme.font
                    font.pixelSize: Theme.small
                    font.weight: Font.DemiBold
                    color: Theme.textTertiary
                    anchors.verticalCenter: parent.verticalCenter
                }
            }
            Chip {
                visible: Consents.waiting > 0
                anchors { right: parent.right; verticalCenter: parent.verticalCenter }
                text: Consents.waiting + " more waiting"
                tone: "gold"
                small: true
            }
        }

        Text {
            width: parent.width
            text: card.has ? card.req.title : ""
            wrapMode: Text.WordWrap
            font.family: Theme.fontDisplay
            font.pixelSize: 17
            font.weight: Font.DemiBold
            color: Theme.textPrimary
        }

        Rectangle {
            visible: card.has && card.req.detail !== ""
            width: parent.width
            height: Math.min(detail.implicitHeight + 20, 230)
            radius: Theme.radiusSmall
            color: Theme.sunken
            border.width: 1
            border.color: Theme.borderSubtle
            Flickable {
                id: flick
                anchors.fill: parent
                anchors.margins: 10
                clip: true
                contentHeight: detail.implicitHeight
                boundsBehavior: Flickable.StopAtBounds
                ScrollBar.vertical: ScrollBar { policy: flick.contentHeight > flick.height ? ScrollBar.AsNeeded : ScrollBar.AlwaysOff }
                TextEdit {
                    id: detail
                    width: flick.width - 8
                    text: card.has ? card.req.detail : ""
                    readOnly: true
                    selectByMouse: true
                    wrapMode: TextEdit.Wrap
                    font.family: Theme.fontMono
                    font.pixelSize: Theme.small
                    color: Theme.textSecondary
                    selectionColor: Qt.alpha(Theme.starlight, 0.35)
                }
            }
        }

        Flow {   // a question: one button per choice, then a box for your own words (or just say it)
            visible: card.asking
            width: parent.width
            spacing: 8
            Repeater {
                model: card.asking ? (card.req.options || []) : []
                GelButton {
                    required property var modelData
                    required property int index
                    text: modelData
                    variant: index === 0 ? "primary" : "secondary"
                    onClicked: card.reply(modelData)
                }
            }
        }
        Row {
            visible: card.asking
            width: parent.width
            spacing: 8
            InputField {
                id: replyBox
                width: parent.width - send.width - cancel.width - 16
                placeholderText: "Type an answer, or hold your talk key and say it"
                onAccepted: card.reply(text)
            }
            GelButton { id: send; text: "Send"; variant: "secondary"; onClicked: card.reply(replyBox.text) }
            GelButton { id: cancel; text: "Cancel"; variant: "ghost"; onClicked: card.answer("deny") }
        }

        Item {
            id: buttons
            visible: !card.asking
            width: parent.width
            // "Not now" makes four buttons: the deny pair moves to its own line when they don't fit
            readonly property bool wrap: yes.width + no.width + 12 > width
            height: !visible ? 0 : wrap ? 2 * Theme.controlHeight + 8 : Theme.controlHeight
            Row {
                id: yes
                spacing: 8
                GelButton {
                    id: allow
                    text: card.has ? card.req.allowLabel : "Allow"
                    variant: "primary"
                    onClicked: card.answer("allow")
                }
                GelButton {
                    visible: card.has && card.req.canAlways
                    text: "Always allow this"
                    variant: "secondary"
                    onClicked: card.answer("always")
                }
            }
            Row {
                id: no
                spacing: 4
                anchors.right: parent.right
                y: buttons.wrap ? Theme.controlHeight + 8 : 0
                GelButton {
                    objectName: "notNow"
                    visible: card.has && card.req.canLater === true
                    text: "Not now (30 min)"
                    variant: "ghost"
                    onClicked: card.answer("notnow")
                }
                GelButton {
                    text: "Don't allow"
                    variant: "ghost"
                    onClicked: card.answer("deny")
                }
            }
        }
    }
}
