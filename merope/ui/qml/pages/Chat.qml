import QtQuick
import QtQuick.Controls.Basic
import ".."
import "../components"
import "../components/chat"

// Chat: one WhatsApp-style group chat between you and the family (Merope, Atlas and the sisters; backend
// merope/ui/chat.py ChatBackend). Whoever speaks gets her own bubble, name and colour; there is no "who answers"
// switch: Merope leads, the others chime in (merope/soul crosstalk), and calling one by name hands her the turn.
// args: {session: id} continues that conversation; {draft: text} puts text in the composer.
// compact (the island): no group header.
Page {
    id: page
    readonly property var chat: backend
    readonly property var messages: chat ? chat.messages : null
    readonly property bool empty: !messages || messages.count === 0
    readonly property bool busy: chat ? chat.busy : false
    readonly property bool readAloud: (Config.revision, Config.get("chat.read_aloud", true))
    readonly property bool nextSteps: (Config.revision, Config.get("chat.next_steps", false))
    readonly property string talkKey: Merope.hotkeys["push_to_talk"] || "right ctrl"
    readonly property int column: Math.min(860, width - 2 * Theme.pagePadding)
    property bool settled: false
    readonly property string quietText: chat ? chat.quietText : ""
    readonly property color wallpaper: "#0B141A"     // WhatsApp's dark chat background

    onOpenedWith: (a) => {
        if (a.session && chat) chat.openSession(a.session)
        if (a.draft) composer.setDraft(a.draft)
        else composer.focusField()
        Qt.callLater(() => view.positionViewAtEnd())
    }
    Timer { interval: 400; running: true; onTriggered: page.settled = true }

    readonly property var suggestions: [
        "Taygete, quiz me on renal", "Electra, is my rationale right?", "What does the family think?",
        "Alcyone, plan my evening", "Asterope, lightning round", "How's everyone feeling?"
    ]

    // ------------------------------------------------------------------ the chat wallpaper
    Rectangle {
        anchors { left: parent.left; right: parent.right; top: header.bottom; bottom: parent.bottom }
        visible: !page.compact   // the island already has its night sky: no second backdrop there
        color: page.wallpaper
        Repeater {   // a faint scatter of stars instead of WhatsApp's doodles
            model: 26
            Rectangle {
                required property int index
                readonly property real r: ((index * 7919) % 97) / 97
                x: (((index * 3571) % 1000) / 1000) * parent.width
                y: (((index * 6173) % 1000) / 1000) * parent.height
                width: 2 + r * 2
                height: width
                radius: width / 2
                color: Qt.rgba(0.75, 0.85, 1, 0.05 + r * 0.07)
            }
        }
    }

    // ------------------------------------------------------------------ group header (WhatsApp style)
    Rectangle {
        id: header
        anchors { left: parent.left; right: parent.right; top: parent.top }
        height: page.compact ? 0 : 64
        visible: !page.compact
        color: "#202C33"
        Row {
            anchors { left: parent.left; leftMargin: 18; verticalCenter: parent.verticalCenter }
            spacing: 12
            Rectangle {   // the group avatar: the Pleiades
                width: 40
                height: 40
                radius: 20
                color: "#111B21"
                border.width: 1
                border.color: Qt.alpha(Theme.starlight, 0.35)
                anchors.verticalCenter: parent.verticalCenter
                StarMark { x: 8; y: 9; size: 12; color: "#9DB8FF" }
                StarMark { x: 21; y: 7; size: 9; color: "#E8AE92" }
                StarMark { x: 15; y: 20; size: 14; color: "#E7AFC8"; twinkle: page.busy }
                StarMark { x: 26; y: 22; size: 8; color: "#98D4BF" }
            }
            Column {
                anchors.verticalCenter: parent.verticalCenter
                spacing: 2
                Text {
                    text: "The Pleiades"
                    font.family: Theme.font
                    font.pixelSize: Theme.bodyLarge
                    font.weight: Font.DemiBold
                    color: "#E9EDEF"
                }
                Text {
                    objectName: "groupStatus"
                    width: Math.max(200, header.width - 420)
                    elide: Text.ElideRight
                    text: page.busy ? (page.chat ? page.chat.activeName : "Merope") + " is typing…"
                          : page.quietText !== "" ? page.quietText + ": no chatter"
                          : (page.chat ? page.chat.members : "")
                    font.family: Theme.font
                    font.pixelSize: Theme.small
                    color: page.busy ? "#00A884" : "#8696A0"
                }
            }
        }
        Row {
            anchors { right: parent.right; rightMargin: 14; verticalCenter: parent.verticalCenter }
            spacing: 6
            GelButton {
                visible: page.quietText !== ""
                text: "Talk again"
                iconName: "play"
                variant: "ghost"
                small: true
                anchors.verticalCenter: parent.verticalCenter
                onClicked: page.chat.talkAgain()
            }
            IconButton {
                visible: !page.empty
                iconName: "copy"
                tip: "Copy the conversation"
                anchors.verticalCenter: parent.verticalCenter
                onClicked: Merope.copy(page.chat.transcript(""))
            }
            GelButton {
                visible: !page.empty
                text: "New chat"
                iconName: "add"
                variant: "secondary"
                small: true
                anchors.verticalCenter: parent.verticalCenter
                onClicked: { page.chat.newChat(); composer.focusField() }
            }
        }
    }

    // ------------------------------------------------------------------ search jump
    property string flashId: ""
    Connections {
        target: page.chat
        ignoreUnknownSignals: true
        function onJumpRequested(msgId) { jumpTimer.msgId = msgId; jumpTimer.tries = 0; jumpTimer.restart() }
    }
    Timer {   // after the conversation's messages are in the view: centre the message and flash it
        id: jumpTimer
        property string msgId: ""
        property int tries: 0
        interval: 80
        onTriggered: {
            const i = page.chat ? page.chat.messageIndex(msgId) : -1
            if (i < 0 || i >= view.count) { if (++tries < 10) restart(); return }
            view.stick = false
            view.positionViewAtIndex(i, ListView.Center)
            page.flashId = ""
            page.flashId = msgId
            flashOff.restart()
        }
    }
    Timer { id: flashOff; interval: 1600; onTriggered: page.flashId = "" }

    // ------------------------------------------------------------------ conversation
    ListView {
        id: view
        objectName: "chatView"
        anchors { left: parent.left; right: parent.right; top: header.bottom; bottom: composer.top; bottomMargin: 8 }
        visible: !page.empty
        clip: true
        model: page.messages
        spacing: 2
        // short chats sit right above the composer (like a messenger), not at the top of an empty pane
        // delayed: the margin and the content height feed each other; settle once per frame, not in a loop
        Binding on topMargin { value: Math.max(12, view.height - view.contentHeight - 6); delayed: true }
        bottomMargin: 6
        boundsBehavior: Flickable.StopAtBounds
        property bool stick: true
        onMovementEnded: stick = atYEnd
        onContentHeightChanged: if (stick) Qt.callLater(positionViewAtEnd)
        onCountChanged: { stick = true; Qt.callLater(positionViewAtEnd) }
        onHeightChanged: if (stick) Qt.callLater(positionViewAtEnd)
        ScrollBar.vertical: ScrollBar {
            id: sb
            width: 10
            policy: view.contentHeight > view.height ? ScrollBar.AsNeeded : ScrollBar.AlwaysOff
            contentItem: Rectangle { implicitWidth: 4; radius: 2; color: Qt.rgba(0.62, 0.72, 1, sb.active ? 0.22 : 0.0) }
            background: Item {}
        }
        delegate: Item {
            id: cell
            required property var model
            width: view.width
            height: msg.implicitHeight
            MessageRow {
                id: msg
                x: Math.max(Theme.pagePadding, (view.width - page.column) / 2)
                width: page.column
                animate: page.settled
                role: cell.model.role
                text: cell.model.text || ""
                activities: cell.model.activities || []
                streaming: cell.model.streaming
                marks: cell.model.marks
                stats: cell.model.stats || ""
                error: cell.model.error || ""
                cancelled: cell.model.cancelled
                tone: cell.model.tone || ""
                source: cell.model.source || ""
                drawing: cell.model.drawing || ({})
                imageUrl: cell.model.imageUrl || ""
                nextSteps: cell.model.next || []
                showNext: page.nextSteps && cell.model.showNext === true && !page.busy
                who: cell.model.who || "merope"
                name: cell.model.name || ""
                whoColor: cell.model.color || Theme.starlight
                aside: cell.model.aside === true
                clock: cell.model.clock || ""
                first: cell.model.first !== false
                dayLabel: cell.model.dayLabel || ""
                onCopyRequested: (t) => Merope.copy(t)
                onAskRequested: (t) => { view.stick = true; page.chat.send(t) }
                onDrawingOpened: viewer.show(cell.model.imageUrl || "", cell.model.drawing || ({}))
                onReplayRequested: page.chat.replay(cell.model.id)
            }
            Rectangle {   // a chat search result, flashed once
                anchors.fill: msg
                anchors.margins: -4
                radius: Theme.radiusSmall
                color: Qt.alpha(Theme.starlight, 0.08)
                border.width: 1.5
                border.color: Qt.alpha(Theme.starlight, 0.8)
                opacity: page.flashId !== "" && page.flashId === cell.model.id ? 1 : 0
                Behavior on opacity { NumberAnimation { duration: Theme.dur(300) } }
            }
        }
        add: Transition {
            enabled: page.settled && !Theme.reducedMotion
            NumberAnimation { property: "opacity"; from: 0; to: 1; duration: Theme.dur(Theme.base); easing.type: Easing.OutCubic }
        }
    }

    // ------------------------------------------------------------------ empty state
    Item {
        id: emptyBox
        visible: page.empty
        anchors { left: parent.left; right: parent.right; top: header.bottom; bottom: composer.top }
        Column {
            anchors.centerIn: parent
            anchors.verticalCenterOffset: -10
            width: Math.min(560, parent.width - 2 * Theme.pagePadding)
            spacing: 14
            Rectangle {   // WhatsApp's yellow "encrypted" notice, ours says where things live
                anchors.horizontalCenter: parent.horizontalCenter
                width: Math.min(parent.width, noticeText.implicitWidth + 28)
                height: noticeText.implicitHeight + 14
                radius: 8
                color: "#182229"
                Text {
                    id: noticeText
                    anchors.centerIn: parent
                    width: Math.min(implicitWidth, 520)
                    horizontalAlignment: Text.AlignHCenter
                    wrapMode: Text.WordWrap
                    text: "Messages and voice stay on this computer. Merope leads; Atlas and the sisters chime in, and whoever you call by name answers."
                    font.family: Theme.font
                    font.pixelSize: Theme.small
                    color: "#FFD279"
                }
            }
            Row {
                anchors.horizontalCenter: parent.horizontalCenter
                spacing: 8
                topPadding: 6
                Text {
                    text: "Hold"
                    font.family: Theme.font
                    font.pixelSize: Theme.body
                    color: "#8696A0"
                    anchors.verticalCenter: parent.verticalCenter
                }
                KeyCaps {
                    keys: page.talkKey
                    lit: Merope.state === "listening"
                    anchors.verticalCenter: parent.verticalCenter
                }
                Text {
                    text: Merope.state === "listening" ? "Listening…" : "to talk, or type below"
                    font.family: Theme.font
                    font.pixelSize: Theme.body
                    color: Merope.state === "listening" ? "#00A884" : "#8696A0"
                    anchors.verticalCenter: parent.verticalCenter
                }
            }
            Text {
                width: parent.width
                horizontalAlignment: Text.AlignHCenter
                topPadding: 6
                text: "Try"
                font.family: Theme.font
                font.pixelSize: Theme.caption
                font.weight: Font.DemiBold
                font.letterSpacing: 0.4
                color: "#8696A0"
            }
            Flow {
                id: chips
                width: parent.width
                spacing: 8
                leftPadding: Math.max(0, (width - chipsWidth) / 2)
                readonly property real chipsWidth: {
                    var w = 0
                    for (var i = 0; i < children.length; ++i) w += children[i].width + (i > 0 ? spacing : 0)
                    return Math.min(w, width)
                }
                Repeater {
                    model: page.suggestions
                    PillButton {
                        required property string modelData
                        text: modelData
                        onClicked: page.chat.send(modelData)
                    }
                }
            }
        }
    }

    // ------------------------------------------------------------------ drawing viewer (a reply's card, large)
    Rectangle {
        id: viewer
        objectName: "drawingViewer"
        property string url: ""
        property var drawing: ({})
        function show(u, d) { url = u; drawing = d; open = true }
        property bool open: false
        anchors.fill: parent
        z: 10
        visible: opacity > 0.01
        opacity: open ? 1 : 0
        Behavior on opacity { NumberAnimation { duration: Theme.dur(Theme.fast) } }
        color: Qt.rgba(0.02, 0.03, 0.09, 0.88)
        MouseArea { anchors.fill: parent; onClicked: viewer.open = false }
        Shortcut { sequence: "Esc"; enabled: viewer.open; onActivated: viewer.open = false }
        readonly property real aspect: drawing && drawing.w > 0 && drawing.h > 0 ? drawing.w / drawing.h : 16 / 9
        DrawingCard {
            id: big
            anchors.centerIn: parent
            anchors.verticalCenterOffset: -12
            width: Math.min(parent.width - 80, (parent.height - 150) * viewer.aspect, 1100)
            height: width / viewer.aspect
            radius: 14
            interactive: false
            aspect: viewer.aspect
            source: viewer.url
            marks: viewer.drawing && viewer.drawing.marks ? viewer.drawing.marks : []
            scale: viewer.open ? 1 : 0.96
            Behavior on scale { NumberAnimation { duration: Theme.dur(Theme.base); easing.type: Easing.OutCubic } }
        }
        Text {
            anchors { top: big.bottom; topMargin: 12; horizontalCenter: parent.horizontalCenter }
            readonly property int n: viewer.drawing && viewer.drawing.marks ? viewer.drawing.marks.length : 0
            text: (n === 1 ? "Drew 1 mark" : "Drew " + n + " marks") + "  ·  click anywhere or press Esc to close"
            font.family: Theme.font
            font.pixelSize: Theme.small
            color: Theme.textSecondary
        }
        IconButton {
            anchors { right: big.right; bottom: big.top; bottomMargin: 6 }
            iconName: "close"
            tip: "Close"
            onClicked: viewer.open = false
        }
    }

    // ------------------------------------------------------------------ composer (WhatsApp's message bar)
    Rectangle {
        id: composerBar
        anchors { left: parent.left; right: parent.right; bottom: parent.bottom }
        height: composer.height + 20
        color: page.compact ? "transparent" : "#202C33"
        Rectangle {   // in the island: a hairline instead of a slab
            visible: page.compact
            anchors { left: parent.left; right: parent.right; top: parent.top; leftMargin: 16; rightMargin: 16 }
            height: 1
            color: Qt.alpha(Theme.starlight, 0.10)
        }
    }
    Composer {
        id: composer
        anchors { bottom: parent.bottom; bottomMargin: 10; horizontalCenter: parent.horizontalCenter }
        width: page.column
        busy: page.busy
        readAloud: page.readAloud
        addressee: "the family"
        onSend: (t) => { view.stick = true; page.chat.send(t) }
        onStop: page.chat.stop()
        talking: page.chat ? page.chat.talking : false
        onTalk: page.chat.talk()
        onReadAloudToggled: (on) => Config.set("chat.read_aloud", on)
    }
}
