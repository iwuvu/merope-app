import QtQuick
import QtQuick.Controls.Basic
import ".."
import "../components"

// Home (HeyClicky NotchHomeTab: rows 58 / * / 44): greeting + status line, what's happening now (running jobs with
// their agents, ideas and next steps, the last answer, recent chats, quick actions), and a footer with the
// push-to-talk hint and the Apps pill (-> Integrations). Data: Peek.home (merope/ui/island.py home_data).
Item {
    id: home
    property bool active: false
    readonly property var d: Peek.home || ({})
    readonly property var running: d.running || []
    readonly property var ideas: d.ideas || []
    readonly property var nextSteps: d.next || []
    readonly property var recent: d.recent || []
    readonly property var integrations: (Peek.isOpen, Peek.backend("integrations-catalog"))
    readonly property int connectedCount: integrations && integrations.connected ? integrations.connected.count : 0
    readonly property bool quiet: running.length === 0 && ideas.length === 0 && nextSteps.length === 0
    // rows 58 / content / 44 (HeyClicky NotchHomeTab); the island sizes the panel from this
    readonly property real preferredHeight: Math.min(560, Math.max(150, 58 + col.height + 4 + 44))
    opacity: active ? 1 : 0
    visible: opacity > 0.001
    enabled: active
    Behavior on opacity { NumberAnimation { duration: Theme.dur(180); easing.type: Easing.BezierSpline; easing.bezierCurve: Theme.easeOut } }

    function stateTone(s) { return s === "NeedsYou" ? "gold" : s === "Working" ? "success" : s === "Queued" ? "info" : "neutral" }
    function chat() { return Peek.backend("chat") }

    // ---------------------------------------------------------------- row 0: greeting (58)
    Column {
        id: greet
        anchors { left: parent.left; right: parent.right; top: parent.top }
        height: 58
        topPadding: 6
        spacing: 4
        Text {
            objectName: "homeGreeting"
            width: parent.width
            horizontalAlignment: Text.AlignHCenter
            text: home.d.greeting || "Hello"
            font.family: Theme.fontDisplay
            font.pixelSize: 19
            font.weight: Font.DemiBold
            color: Qt.alpha(Theme.starCore, 0.95)
        }
        Text {
            objectName: "homeStatus"
            width: parent.width
            horizontalAlignment: Text.AlignHCenter
            text: home.d.status || ""
            elide: Text.ElideRight
            font.family: Theme.font
            font.pixelSize: 12
            font.weight: Font.Medium
            color: Qt.alpha(Theme.mist, 0.72)
        }
    }

    // ---------------------------------------------------------------- row 1: now
    Flickable {
        id: flick
        anchors { left: parent.left; right: parent.right; top: greet.bottom; bottom: footer.top; bottomMargin: 4 }
        contentWidth: width
        contentHeight: col.height
        clip: true
        boundsBehavior: Flickable.StopAtBounds
        ScrollBar.vertical: ScrollBar { width: 6; policy: flick.contentHeight > flick.height ? ScrollBar.AsNeeded : ScrollBar.AlwaysOff }

        Column {
            id: col
            width: flick.width
            spacing: 14
            topPadding: 4
            bottomPadding: 6

            // ---- running jobs (agents)
            Column {
                width: parent.width
                spacing: 6
                visible: home.running.length > 0
                SectionLabel { text: "Running now"; count: home.d.runningCount || 0 }
                Repeater {
                    model: home.running
                    HomeRow {
                        required property var modelData
                        objectName: "homeJob"
                        width: col.width
                        dotColor: modelData.agentColor || Theme.starlight
                        kicker: modelData.agentName || ""
                        title: modelData.title || "Job"
                        detail: modelData.detail || ""
                        onClicked: Peek.showTabWith("jobs", { select: modelData.id })
                        Chip {
                            small: true
                            dot: true
                            pulse: modelData.state === "Working"
                            text: modelData.stateLabel || modelData.state
                            tone: home.stateTone(modelData.state)
                            anchors.verticalCenter: parent.verticalCenter
                        }
                    }
                }
            }

            // ---- up next: ideas + next steps from the last answer
            Column {
                width: parent.width
                spacing: 6
                visible: home.ideas.length > 0 || home.nextSteps.length > 0
                SectionLabel { text: "Up next" }
                Repeater {
                    model: home.ideas
                    HomeRow {
                        required property var modelData
                        objectName: "homeIdea"
                        width: col.width
                        dotColor: modelData.agentColor || Theme.violet
                        kicker: modelData.agentName ? modelData.agentName + " could" : "Idea"
                        title: modelData.title || ""
                        onClicked: Peek.showTab("jobs")
                        PillButton {
                            small: true
                            text: "Do it"
                            anchors.verticalCenter: parent.verticalCenter
                            onClicked: { const jb = Peek.backend("jobs"); if (jb) jb.doIdea(modelData.id) }
                        }
                    }
                }
                Flow {
                    width: parent.width
                    spacing: 6
                    visible: home.nextSteps.length > 0
                    Repeater {
                        model: home.nextSteps
                        PillButton {
                            required property var modelData
                            objectName: "homeNext"
                            small: true
                            iconName: "send"
                            text: modelData
                            onClicked: Peek.ask(modelData)
                        }
                    }
                }
            }

            // ---- the last answer
            Column {
                width: parent.width
                spacing: 6
                visible: false   // compact like HeyClicky: the answer is in Chat
                SectionLabel { text: "Last answer" }
                Rectangle {
                    objectName: "homeAnswer"
                    width: parent.width
                    height: ans.height + 20
                    radius: 12
                    color: answerArea.containsMouse ? Qt.alpha(Theme.starlight, 0.08) : Qt.alpha(Theme.starlight, 0.045)
                    border.width: 1
                    border.color: Theme.borderSubtle
                    Column {
                        id: ans
                        x: 14; y: 10
                        width: parent.width - 28
                        spacing: 3
                        Text {
                            width: parent.width
                            visible: text !== ""
                            text: home.d.question || ""
                            elide: Text.ElideRight
                            font.family: Theme.font
                            font.pixelSize: Theme.small
                            color: Theme.textTertiary
                        }
                        Text {
                            width: parent.width
                            text: home.d.answer || ""
                            wrapMode: Text.WordWrap
                            maximumLineCount: 2
                            elide: Text.ElideRight
                            font.family: Theme.font
                            font.pixelSize: Theme.body
                            lineHeight: 1.15
                            color: Theme.textSecondary
                        }
                    }
                    MouseArea {
                        id: answerArea
                        anchors.fill: parent
                        hoverEnabled: true
                        cursorShape: Qt.PointingHandCursor
                        onClicked: Peek.showTab("chat")
                    }
                }
            }

            // ---- recent chats
            Column {
                width: parent.width
                spacing: 6
                visible: false   // compact like HeyClicky: recent chats are in the window sidebar
                SectionLabel { text: "Recent chats" }
                Repeater {
                    model: home.recent
                    HomeRow {
                        required property var modelData
                        objectName: "homeRecent"
                        width: col.width
                        compactRow: true
                        glyph: "chat"
                        title: modelData.title
                        detail: ""
                        onClicked: { const c = home.chat(); if (c) c.openSession(modelData.id); Peek.showTab("chat") }
                        Text {
                            text: modelData.when || ""
                            font.family: Theme.font
                            font.pixelSize: Theme.caption
                            color: Theme.textTertiary
                            anchors.verticalCenter: parent.verticalCenter
                        }
                    }
                }
            }

            // ---- nothing yet
            Item {
                width: parent.width
                height: 84
                visible: home.quiet
                Column {
                    anchors.centerIn: parent
                    spacing: 8
                    StarMark { size: 22; twinkle: home.active; anchors.horizontalCenter: parent.horizontalCenter }
                    Text {
                        text: "Nothing running. Ask me anything, or start a job."
                        font.family: Theme.font
                        font.pixelSize: Theme.body
                        color: Theme.textTertiary
                        anchors.horizontalCenter: parent.horizontalCenter
                    }
                }
            }

            // ---- quick actions (hidden, compact like HeyClicky: Chat is a tab, the window is in the header)
            Row {
                visible: false
                spacing: 8
                PillButton {
                    objectName: "homeNewChat"
                    text: "New chat"
                    iconName: "add"
                    onClicked: { const c = home.chat(); if (c) c.newChat(); Peek.showTab("chat") }
                }
                PillButton {
                    objectName: "homeStartJob"
                    visible: home.d.jobs === true
                    text: "Start a job"
                    iconName: "jobs"
                    onClicked: Peek.showTabWith("jobs", { compose: true })
                }
                PillButton {
                    objectName: "homeOpenWindow"
                    text: "Open window"
                    iconName: "open"
                    onClicked: Peek.foldToWindow()
                }
            }
        }
    }

    // ---------------------------------------------------------------- row 2: footer (44)
    Item {
        id: footer
        anchors { left: parent.left; right: parent.right; bottom: parent.bottom; leftMargin: -6; rightMargin: -6 }
        height: 44
        Rectangle {   // hairline above the footer
            anchors { left: parent.left; right: parent.right; top: parent.top; leftMargin: 6; rightMargin: 6 }
            height: 1
            color: Theme.borderSubtle
        }
        Row {   // push-to-talk hint (HeyClicky: invite + usage pills)
            anchors { left: parent.left; verticalCenter: parent.verticalCenter }
            spacing: 8
            Rectangle {
                height: 32
                width: hint.width + 24
                radius: 16
                color: Qt.alpha(Theme.starlight, 0.05)
                border.width: 1
                border.color: Theme.borderSubtle
                Row {
                    id: hint
                    anchors.centerIn: parent
                    spacing: 7
                    Text {
                        text: Merope.paused ? "Listening paused" : "Hold"
                        font.family: Theme.font
                        font.pixelSize: 11
                        font.weight: Font.DemiBold
                        color: Merope.paused ? Theme.gold : Qt.alpha(Theme.starCore, 0.7)
                        anchors.verticalCenter: parent.verticalCenter
                    }
                    KeyCaps {
                        visible: !Merope.paused
                        keys: Merope.hotkeys["push_to_talk"] || "right ctrl"
                        small: true
                        anchors.verticalCenter: parent.verticalCenter
                    }
                    Text {
                        visible: !Merope.paused
                        text: "to talk"
                        font.family: Theme.font
                        font.pixelSize: 11
                        font.weight: Font.DemiBold
                        color: Qt.alpha(Theme.starCore, 0.7)
                        anchors.verticalCenter: parent.verticalCenter
                    }
                }
            }
        }
        AppsPill {
            objectName: "homeApps"
            anchors { right: parent.right; verticalCenter: parent.verticalCenter }
            connected: home.connectedCount
            onClicked: Peek.showTab("integrations")
        }
    }

    component SectionLabel: Row {
        property alias text: lbl.text
        property int count: 0
        spacing: 6
        Text {
            id: lbl
            font.family: Theme.font
            font.pixelSize: Theme.caption
            font.weight: Font.DemiBold
            font.letterSpacing: 0.3
            color: Theme.textTertiary
        }
        Text {
            visible: parent.count > 1
            text: parent.count
            font.family: Theme.font
            font.pixelSize: Theme.caption
            color: Theme.textDisabled
        }
    }
}
