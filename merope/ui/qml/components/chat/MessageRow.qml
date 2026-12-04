import QtQuick
import "../.."
import ".."

// One row of the family group chat, WhatsApp style. role "user": a green bubble on the right with the time and
// blue double ticks inside. role "assistant": a grey bubble on the left from whoever spoke (Merope, Atlas or a
// sister): on the first message of a run, a round avatar in her colour, her name in that colour inside the bubble
// and the bubble's tail; the time sits inside the bubble, bottom right. Activity lines ("Looked at your screen")
// sit quietly above, a typing bubble grows into the reply while it streams, the turn's drawing is a mini card,
// follow-up pills under the newest reply. role "note": a centred system pill. dayLabel: a "Today" chip above.
Item {
    id: row
    property string role: "assistant"
    property string text: ""
    property var activities: []
    property bool streaming: false
    property int marks: 0
    property string stats: ""
    property string error: ""
    property bool cancelled: false
    property string tone: ""
    property string source: ""
    property bool animate: true
    property var drawing: ({})
    property string imageUrl: ""
    property var nextSteps: []
    property bool showNext: false
    property string who: "merope"
    property string name: ""
    property color whoColor: Theme.starlight
    property bool aside: false            // kept for the model; asides are ordinary messages here
    property string clock: ""             // "14:05"
    property bool first: true             // first message of a run from this sender: avatar, name, tail
    property string dayLabel: ""          // "Today" / "Yesterday" / a date above this message
    signal copyRequested(string text)
    signal askRequested(string text)
    signal drawingOpened()
    signal replayRequested()

    // the one flat bubble (Theme.bubble*): solid fill, hairline, radius 10; no gradient, glow or shadow
    readonly property color fill: Theme.bubbleFill
    readonly property color ink: Theme.bubbleText
    readonly property color meta: "#8696A0"
    readonly property color tick: "#53BDEB"

    readonly property bool isUser: role === "user"
    readonly property bool isNote: role === "note"
    readonly property int avatar: 30
    readonly property int inset: isUser ? 0 : avatar + 10
    readonly property int maxBubble: Math.min(isUser ? 460 : 480, Math.max(160, width * 0.78 - inset))
    readonly property int padH: 10
    readonly property int padV: 6
    readonly property bool hovered: hover.hovered
    readonly property bool typing: !isUser && streaming && text === "" && error === ""
    readonly property bool hasDrawing: !isUser && !streaming && drawing && drawing.marks !== undefined
                                       && drawing.marks.length > 0
    readonly property string shown: text !== "" ? text : error
    readonly property int metaW: metaRow.implicitWidth + 8

    width: parent ? parent.width : 600
    implicitHeight: (dayChip.visible ? dayChip.height + 10 : 0)
                    + (isNote ? noteBox.height + 8 : col.implicitHeight + (first ? 6 : 1))

    HoverHandler { id: hover }

    // ------------------------------------------------------------------ "Today" chip
    Rectangle {
        id: dayChip
        visible: row.dayLabel !== ""
        anchors.horizontalCenter: parent.horizontalCenter
        y: 2
        width: dayText.implicitWidth + 24
        height: visible ? 24 : 0
        radius: Theme.bubbleRadius
        color: row.fill
        border.width: 1
        border.color: Theme.bubbleBorder
        Text {
            id: dayText
            anchors.centerIn: parent
            text: row.dayLabel
            font.family: Theme.font
            font.pixelSize: Theme.caption
            font.weight: Font.DemiBold
            color: row.meta
        }
    }

    // ------------------------------------------------------------------ system note
    Rectangle {
        id: noteBox
        visible: row.isNote
        anchors.horizontalCenter: parent.horizontalCenter
        y: dayChip.visible ? dayChip.height + 12 : 2
        width: Math.min(noteText.implicitWidth + 24, row.width - 80)
        height: noteText.implicitHeight + 10
        radius: Theme.bubbleRadius
        color: row.fill
        border.width: 1
        border.color: Theme.bubbleBorder
        Text {
            id: noteText
            anchors.centerIn: parent
            width: Math.min(implicitWidth, row.width - 104)
            text: row.text
            horizontalAlignment: Text.AlignHCenter
            wrapMode: Text.Wrap
            font.family: Theme.font
            font.pixelSize: Theme.small
            color: row.tone === "danger" ? Theme.danger : "#FFD279"
        }
    }

    // ------------------------------------------------------------------ message
    Column {
        id: col
        visible: !row.isNote
        y: dayChip.visible ? dayChip.height + 12 : 0
        width: parent.width
        spacing: 4

        // what the speaker did before answering ("Looked at your screen"), small and grey
        Column {
            visible: !row.isUser && row.activities.length > 0
            x: row.inset + 4
            spacing: 2
            Repeater {
                model: row.isUser ? [] : row.activities
                Row {
                    id: act
                    required property var modelData
                    spacing: 6
                    Glyph {
                        name: act.modelData.icon || "check"
                        size: 10
                        color: row.meta
                        anchors.verticalCenter: parent.verticalCenter
                    }
                    Text {
                        text: act.modelData.text
                        font.family: Theme.font
                        font.pixelSize: Theme.caption
                        color: row.meta
                        anchors.verticalCenter: parent.verticalCenter
                    }
                }
            }
        }

        Item {
            id: line
            width: parent.width
            height: bubble.height

            // the speaker's avatar: a round dark tile with her star, on the first message of a run
            Rectangle {
                visible: !row.isUser && row.first
                width: row.avatar
                height: row.avatar
                radius: width / 2
                color: Qt.darker(row.whoColor, 3.2)
                border.width: 1
                border.color: Qt.alpha(row.whoColor, 0.55)
                StarMark {
                    anchors.centerIn: parent
                    size: 16
                    color: row.whoColor
                    twinkle: row.streaming
                    bloom: row.streaming ? 1.0 : 0.6
                }
            }
            Glyph {  // a spoken message
                visible: row.isUser && row.source === "voice"
                name: "mic"
                size: 11
                color: row.meta
                anchors { right: bubble.left; rightMargin: 8; verticalCenter: bubble.verticalCenter }
            }

            Text {  // measures the unwrapped text
                id: measure
                visible: false
                text: row.shown
                font: body.font
            }
            Text {  // measures the name
                id: nameMeasure
                visible: false
                text: row.name
                font: speaker.font
            }

            Rectangle {
                id: bubble
                readonly property bool showName: !row.isUser && row.first && row.name !== ""
                readonly property real textW: Math.ceil(measure.implicitWidth)
                readonly property real nameW: showName ? Math.ceil(nameMeasure.implicitWidth) : 0
                // the time sits on the last line when there is room, else on a line of its own
                readonly property bool metaInline: textW + row.metaW + 2 * row.padH <= row.maxBubble
                readonly property real wantW: row.typing ? 64
                    : Math.min(row.maxBubble, Math.max(nameW + 2 * row.padH,
                                                      (metaInline ? textW + row.metaW : Math.max(textW, row.metaW)) + 2 * row.padH + 1))
                readonly property real wantH: row.typing ? 34
                    : (showName ? speaker.implicitHeight + 2 : 0) + body.implicitHeight + 2 * row.padV
                      + (metaInline ? 0 : metaRow.implicitHeight)
                x: row.isUser ? row.width - width - 8 : row.inset
                width: wantW
                height: wantH
                radius: Theme.bubbleRadius
                color: row.fill
                border.width: 1
                border.color: Theme.bubbleBorder
                Behavior on width {
                    enabled: row.animate && !Theme.reducedMotion
                    SpringAnimation { spring: Theme.springs.content.spring; damping: Theme.springs.content.damping; epsilon: 0.3 }
                }
                Behavior on height {
                    enabled: row.animate && !Theme.reducedMotion
                    SpringAnimation { spring: Theme.springs.content.spring; damping: Theme.springs.content.damping; epsilon: 0.3 }
                }
                clip: true

                TypingDots {
                    anchors.centerIn: parent
                    running: row.typing
                    opacity: row.typing ? 1 : 0
                    visible: opacity > 0
                    Behavior on opacity { NumberAnimation { duration: Theme.dur(Theme.fast) } }
                }
                Text {
                    id: speaker
                    objectName: "speakerName"
                    visible: bubble.showName && !row.typing
                    x: row.padH
                    y: row.padV - 1
                    text: row.name
                    font.family: Theme.font
                    font.pixelSize: Theme.small
                    font.weight: Font.DemiBold
                    color: row.whoColor
                }
                TextEdit {
                    id: body
                    x: row.padH
                    y: row.padV + (bubble.showName ? speaker.implicitHeight + 2 : 0)
                    width: Math.max(10, bubble.wantW - 2 * row.padH - (bubble.metaInline ? row.metaW : 0))
                    text: row.shown
                    readOnly: true
                    selectByMouse: true
                    wrapMode: TextEdit.Wrap
                    textFormat: TextEdit.PlainText
                    font.family: Theme.font
                    font.pixelSize: Theme.bodyLarge
                    color: row.text === "" && row.error !== "" ? Theme.danger : row.ink
                    selectionColor: Qt.alpha("#53BDEB", 0.35)
                    selectedTextColor: row.ink
                    opacity: row.typing ? 0 : 1
                    Behavior on opacity { NumberAnimation { duration: Theme.dur(Theme.base) } enabled: row.animate }
                }
                Row {
                    id: metaRow
                    visible: !row.typing
                    anchors { right: parent.right; bottom: parent.bottom; rightMargin: row.padH - 2; bottomMargin: 4 }
                    spacing: 3
                    Text {
                        visible: row.cancelled
                        text: "stopped ·"
                        font.family: Theme.font
                        font.pixelSize: Theme.caption - 1
                        color: row.meta
                    }
                    Text {
                        text: row.clock
                        font.family: Theme.font
                        font.pixelSize: Theme.caption - 1
                        color: row.isUser ? Qt.alpha(row.ink, 0.6) : row.meta
                    }
                    Text {  // read receipts: the family saw it
                        visible: row.isUser
                        text: "✓✓"
                        font.family: Theme.font
                        font.pixelSize: Theme.caption - 1
                        font.weight: Font.DemiBold
                        color: row.tick
                    }
                }
            }
        }

        // the drawing this turn made, on its screenshot
        DrawingCard {
            id: drawingCard
            objectName: "drawingCard"
            visible: row.hasDrawing
            x: row.inset
            width: Math.min(row.maxBubble, 300)
            height: visible ? implicitHeight : 0
            aspect: row.hasDrawing && row.drawing.w > 0 && row.drawing.h > 0 ? row.drawing.w / row.drawing.h : 16 / 9
            source: row.imageUrl
            marks: row.hasDrawing ? row.drawing.marks : []
            onOpened: row.drawingOpened()

            // Replay: the turn's beats again on the screen, in her voice (merope/lessons.py)
            IconButton {
                objectName: "replayButton"
                visible: row.hasDrawing && row.drawing.lesson !== undefined && row.drawing.lesson !== ""
                anchors { right: parent.right; bottom: parent.bottom; margins: 6 }
                size: 30
                iconName: "play"
                iconColor: Theme.textPrimary
                tip: "Replay this drawing"
                background: Rectangle {
                    radius: width / 2
                    color: Qt.rgba(0.035, 0.035, 0.043, 0.82)
                    border.width: 1
                    border.color: Qt.rgba(1, 1, 1, 0.08)
                }
                onClicked: row.replayRequested()
            }
        }

        // real photos she showed (merope/photos.py), with their credit
        Repeater {
            model: row.hasDrawing && row.drawing.photos ? row.drawing.photos : []
            delegate: Column {
                x: row.inset
                width: Math.min(row.maxBubble, 300)
                spacing: 2
                Image {
                    width: parent.width
                    height: Math.min(220, implicitHeight > 0 ? width * implicitHeight / Math.max(1, implicitWidth) : 160)
                    source: modelData.url || ""
                    fillMode: Image.PreserveAspectCrop
                    asynchronous: true
                    sourceSize.width: 600
                    smooth: true
                }
                Text {
                    width: parent.width
                    text: (modelData.caption ? modelData.caption + "  ·  " : "") + (modelData.credit || "")
                    elide: Text.ElideRight
                    font.family: Theme.font
                    font.pixelSize: Theme.caption - 1
                    color: Theme.textSecondary
                }
            }
        }

        // error under a reply that has text
        Text {
            visible: !row.isUser && row.error !== "" && row.text !== ""
            x: row.inset + 4
            width: row.maxBubble
            text: row.error
            wrapMode: Text.Wrap
            font.family: Theme.font
            font.pixelSize: Theme.small
            color: Theme.danger
        }

        // an expired Claude login: one button instead of the same error every turn
        GelButton {
            visible: !row.isUser && row.error.indexOf("Sign in to Claude again") >= 0
            x: row.inset + 4
            small: true
            variant: "gold"
            iconName: "lock"
            text: "Sign in to Claude again"
            onClicked: Merope.signInClaude()
        }

        // marks, stats and Copy (on hover), small under the bubble
        Item {
            id: footer
            width: parent.width
            height: visible ? 16 : 0
            visible: !row.streaming && (row.marks > 0 || ((row.hovered || copyMouse.containsMouse) && row.text !== ""))
            Row {
                x: row.isUser ? row.width - width - 12 : row.inset + 4
                anchors.verticalCenter: parent.verticalCenter
                spacing: 10
                layoutDirection: row.isUser ? Qt.RightToLeft : Qt.LeftToRight
                Text {
                    visible: row.marks > 0
                    text: row.marks === 1 ? "Drew 1 mark" : "Drew " + row.marks + " marks"
                    font.family: Theme.font
                    font.pixelSize: Theme.caption
                    color: row.meta
                    anchors.verticalCenter: parent.verticalCenter
                }
                Text {
                    visible: row.stats !== "" && row.hovered
                    text: row.stats
                    font.family: Theme.font
                    font.pixelSize: Theme.caption
                    color: Qt.alpha(row.meta, 0.7)
                    anchors.verticalCenter: parent.verticalCenter
                }
                Text {
                    visible: (row.text !== "") && (row.hovered || copyMouse.containsMouse)
                    text: "Copy"
                    font.family: Theme.font
                    font.pixelSize: Theme.caption
                    color: copyMouse.containsMouse ? row.ink : row.meta
                    anchors.verticalCenter: parent.verticalCenter
                    MouseArea {
                        id: copyMouse
                        anchors.fill: parent
                        anchors.margins: -4
                        hoverEnabled: true
                        cursorShape: Qt.PointingHandCursor
                        onClicked: row.copyRequested(row.text)
                    }
                }
            }
        }

        // suggested next steps: click one to send it
        Flow {
            id: nextRow
            objectName: "nextSteps"
            visible: !row.isUser && row.showNext && row.nextSteps.length > 0
            x: row.inset
            width: row.width - row.inset
            spacing: 6
            topPadding: 2
            opacity: visible ? 1 : 0
            Behavior on opacity { NumberAnimation { duration: Theme.dur(Theme.base) } enabled: row.animate }
            Repeater {
                model: nextRow.visible ? row.nextSteps : []
                PillButton {
                    required property string modelData
                    small: true
                    iconName: "send"
                    text: modelData
                    onClicked: row.askRequested(modelData)
                }
            }
        }
    }
}
