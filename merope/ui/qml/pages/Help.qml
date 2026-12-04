import QtQuick
import ".."
import "../components"
import "../components/chat"

// Help: live shortcuts, Try saying, feature guides with Show me, the troubleshooter (Doctor), bug report and
// what's new. Backend: merope/ui/doctor.py HelpBackend. args: {section: "doctor"} scrolls to the troubleshooter.
Page {
    id: page
    readonly property var help: backend
    readonly property var keys: Merope.hotkeys
    readonly property string talkKey: keys["push_to_talk"] || "right ctrl"
    readonly property string dictKey: keys["dictation"] || ""
    readonly property var chat: Pages.backend("chat")

    onOpenedWith: (a) => { if (a.section === "doctor") Qt.callLater(() => scroller.contentY = doctorGroup.y - 8) }

    function keyName(k) {
        var s = String(k || "")
        return s.length > 0 ? s.split("+").map(p => p.length <= 1 ? p.toUpperCase()
                              : p.split(" ").map(w => w.charAt(0).toUpperCase() + w.slice(1)).join(" ")).join("+") : ""
    }
    function keyOrder(name) {
        const i = ["push_to_talk", "stop", "dictation"].indexOf(name)
        return i < 0 ? 10 : i
    }
    function ask(text) {
        if (!page.chat) return
        page.chat.send(text)
        Merope.openPage("chat")
    }
    function draft(text) { Merope.openPage("chat", { draft: text }) }

    readonly property var hotkeyNotes: ({
        push_to_talk: "Hold it, talk, let go. Move the cursor while you hold to highlight",
        stop: "Stop talking, erase drawings, stop a turn",
        dictation: "Hold to dictate into any app"
    })
    readonly property var windowKeys: [
        { keys: "esc", title: "Hide this window", note: "Merope keeps running in the notch" },
        { keys: "ctrl+tab", title: "Next page", note: "Ctrl+Shift+Tab goes back" },
        { keys: "ctrl+,", title: "Settings", note: "" },
        { keys: "enter", title: "Send in Chat", note: "Shift+Enter starts a new line" }
    ]
    readonly property var tries: [
        { text: "Explain what's on my screen" }, { text: "Help me think something through" },
        { text: "Summarize this page" }, { text: "Plan my week" },
        { text: "Start a background job to research…", draft: "Start a background job to research " },
        { text: "Switch to Haiku" }
    ]
    readonly property var guides: [
        { id: "talk", icon: "mic", title: "Talk and point",
          text: "Hold " + keyName(talkKey) + ", ask, let go. Merope looks at your screen and points at the answer." },
        { id: "highlight", icon: "cursor", title: "Highlight to ask",
          text: "Hold " + keyName(talkKey) + " and move the cursor over something to paint it gold, then ask about it." },
        { id: "dictation", icon: "dictation", title: "Dictation",
          text: (dictKey !== "" ? "Hold " + keyName(dictKey) : "Hold the dictation key") + " in any text box and speak. Merope types it for you, cleaned up." },
        { id: "jobs", icon: "jobs", title: "Background jobs",
          text: "Ask Merope to research or make something. It keeps working and checks in when it needs you." },
        { id: "routines", icon: "routine", title: "Routines",
          text: "Ask for something on a schedule. Merope asks before the first run, and you can pause it in Settings › Routines." },
        { id: "memory", icon: "memory", title: "Memory",
          text: "Tell Merope what's worth keeping. Read, edit or forget any of it on the Memory page." },
        { id: "proactive", icon: "bolt", title: "Speaking up first",
          text: "A morning hello and meeting heads-ups. Merope stays quiet in full-screen apps, calls and Focus." },
        { id: "models", icon: "model", title: "Switching models",
          text: "Say switch to Haiku, or use the local model. You can also choose one in Settings, Models." },
        { id: "approvals", icon: "shield", title: "Approvals",
          text: "Before it runs a command or changes a file, Merope asks you. Esc always means no." }
    ]
    readonly property var news: [
        "One window for chat, jobs, memory, settings and help, in the night sky.",
        "Chat keeps your conversations. Pick up an old one from the sidebar.",
        (Qt.platform.os === "osx" ? "Hold Right Option" : "Hold Right Ctrl") + " to talk. Move the cursor while you hold it to highlight.",
        "Say switch to Haiku to change models by voice.",
        "A troubleshooter on this page finds common problems and fixes them."
    ]

    ScrollPage {
        id: scroller
        anchors.fill: parent

        PageHeader {
            width: parent.width
            title: "Help"
            subtitle: "Shortcuts, guides and troubleshooting"
            GelButton {
                text: "Replay the tour"
                iconName: "play"
                variant: "secondary"
                small: true
                anchors.verticalCenter: parent.verticalCenter
                onClicked: Merope.replayTour()
            }
        }

        // -------------------------------------------------------------- try saying
        Column {
            width: parent.width
            spacing: Theme.sm
            Text {
                text: "Try saying"
                leftPadding: 4
                font.family: Theme.font
                font.pixelSize: Theme.small
                font.weight: Font.DemiBold
                font.letterSpacing: 0.2
                color: Theme.textTertiary
            }
            Flow {
                width: parent.width
                spacing: 8
                Repeater {
                    model: page.tries
                    PillButton {
                        required property var modelData
                        text: modelData.text
                        iconName: "chat"
                        onClicked: modelData.draft ? page.draft(modelData.draft) : page.ask(modelData.text)
                    }
                }
            }
        }

        // -------------------------------------------------------------- shortcuts
        Group {
            title: "Shortcuts"
            footer: "These work in any app. Change them in Settings, Shortcuts."
            Repeater {
                model: Object.keys(page.keys).sort((a, b) => page.keyOrder(a) - page.keyOrder(b))
                SettingRow {
                    id: hk
                    required property string modelData
                    required property int index
                    showDivider: index > 0
                    title: Merope.hotkeyTitle(modelData)
                    subtitle: page.hotkeyNotes[modelData] || ""
                    KeyCaps { keys: page.keys[hk.modelData] || ""; anchors.verticalCenter: parent.verticalCenter }
                    GelButton {
                        text: "Change"
                        variant: "ghost"
                        small: true
                        anchors.verticalCenter: parent.verticalCenter
                        onClicked: Merope.openPage("settings/shortcuts")
                    }
                }
            }
        }
        Group {
            title: "In this window"
            Repeater {
                model: page.windowKeys
                SettingRow {
                    id: wk
                    required property var modelData
                    required property int index
                    showDivider: index > 0
                    title: modelData.title
                    subtitle: modelData.note
                    KeyCaps { keys: wk.modelData.keys; small: true; anchors.verticalCenter: parent.verticalCenter }
                }
            }
        }

        // -------------------------------------------------------------- guides
        Column {
            width: parent.width
            spacing: Theme.sm
            Text {
                text: "Guides"
                leftPadding: 4
                font.family: Theme.font
                font.pixelSize: Theme.small
                font.weight: Font.DemiBold
                font.letterSpacing: 0.2
                color: Theme.textTertiary
            }
            Grid {
                id: guideGrid
                width: parent.width
                columns: width > 560 ? 2 : 1
                spacing: 10
                readonly property real cellW: (width - (columns - 1) * spacing) / columns
                Repeater {
                    model: page.guides
                    Card {
                        id: guide
                        required property var modelData
                        width: guideGrid.cellW
                        height: 132
                        padding: 14
                        Item {
                            width: guide.width - 28
                            height: guide.height - 28
                            Rectangle {
                                id: gicon
                                width: 30; height: 30; radius: 8
                                color: Qt.rgba(0.62, 0.72, 1, 0.08)
                                Glyph { anchors.centerIn: parent; name: guide.modelData.icon; size: 15; color: Theme.starlight }
                            }
                            Text {
                                anchors { left: gicon.right; leftMargin: 10; right: parent.right; verticalCenter: gicon.verticalCenter }
                                text: guide.modelData.title
                                elide: Text.ElideRight
                                font.family: Theme.font
                                font.pixelSize: Theme.bodyLarge
                                font.weight: Font.DemiBold
                                color: Theme.textPrimary
                            }
                            Text {
                                anchors { left: parent.left; right: parent.right; top: gicon.bottom; topMargin: 8 }
                                text: guide.modelData.text
                                wrapMode: Text.WordWrap
                                maximumLineCount: 2
                                elide: Text.ElideRight
                                font.family: Theme.font
                                font.pixelSize: Theme.small
                                lineHeight: 1.15
                                color: Theme.textTertiary
                            }
                            GelButton {
                                anchors { left: parent.left; bottom: parent.bottom }
                                text: "Show me"
                                iconName: "play"
                                variant: "secondary"
                                small: true
                                enabled: page.help !== null
                                onClicked: page.help.showMe(guide.modelData.id)
                            }
                        }
                    }
                }
            }
        }

        // -------------------------------------------------------------- troubleshooting (Doctor)
        Column {
            id: doctorGroup
            width: parent.width
            spacing: Theme.sm
            Item {
                width: parent.width
                height: 32
                Column {
                    anchors { left: parent.left; verticalCenter: parent.verticalCenter }
                    spacing: 2
                    Row {
                        spacing: 8
                        Text {
                            text: "Troubleshooting"
                            leftPadding: 4
                            font.family: Theme.font
                            font.pixelSize: Theme.small
                            font.weight: Font.DemiBold
                            font.letterSpacing: 0.2
                            color: Theme.textTertiary
                            anchors.verticalCenter: parent.verticalCenter
                        }
                        Chip {
                            visible: page.help !== null && page.help.summary !== ""
                            text: page.help ? page.help.summary : ""
                            tone: page.help && page.help.summary === "Everything looks right" ? "success" : "warning"
                            small: true
                            anchors.verticalCenter: parent.verticalCenter
                        }
                    }
                }
                GelButton {
                    anchors { right: parent.right; verticalCenter: parent.verticalCenter }
                    text: page.help && page.help.ran ? "Run again" : "Run checks"
                    iconName: "refresh"
                    variant: page.help && page.help.ran ? "secondary" : "primary"
                    small: true
                    busy: page.help !== null && page.help.running
                    enabled: page.help !== null && !page.help.running
                    onClicked: page.help.runChecks()
                }
            }
            Rectangle {
                width: parent.width
                height: checks.implicitHeight
                radius: Theme.radius
                color: Theme.card
                border.width: 1
                border.color: Theme.borderSubtle
                clip: true
                Column {
                    id: checks
                    width: parent.width
                    Repeater {
                        model: page.help ? page.help.checks : null
                        CheckRow {
                            required property var model
                            required property int index
                            showDivider: index > 0
                            title: model.title
                            subtitle: model.subtitle
                            status: model.state
                            detail: model.detail
                            fixLabel: model.fixLabel
                            progress: model.progress
                            busy: model.busy
                            onFixClicked: page.help.fix(model.id)
                        }
                    }
                }
            }
            Text {
                width: parent.width
                leftPadding: 4
                wrapMode: Text.WordWrap
                text: "The microphone check listens for one second. Nothing is recorded or sent."
                font.family: Theme.font
                font.pixelSize: Theme.small
                color: Theme.textTertiary
            }
        }

        // -------------------------------------------------------------- report a bug
        Group {
            title: "Something not right"
            SettingRow {
                icon: "bug"
                title: "Report a bug"
                subtitle: "Copies the last lines of Merope's log and your versions, ready to paste into a report"
                GelButton {
                    text: "Copy details"
                    iconName: "copy"
                    variant: "secondary"
                    small: true
                    enabled: page.help !== null
                    anchors.verticalCenter: parent.verticalCenter
                    onClicked: page.help.reportBug()
                }
            }
            SettingRow {
                icon: "folder"
                title: "Open the data folder"
                subtitle: "Logs, chats, memory and jobs live here"
                GelButton {
                    text: "Open"
                    variant: "secondary"
                    small: true
                    enabled: page.help !== null
                    anchors.verticalCenter: parent.verticalCenter
                    onClicked: page.help.openDataFolder()
                }
            }
        }

        // -------------------------------------------------------------- what's new
        Group {
            title: "What's new"
            footer: page.help ? page.help.versionList.map(v => v.name + " " + v.value).join("  ·  ") : ""
            Column {
                width: parent.width
                topPadding: 14
                bottomPadding: 14
                spacing: 10
                Repeater {
                    model: page.news
                    Row {
                        id: newsRow
                        required property string modelData
                        x: Theme.rowPadH
                        width: parent.width - 2 * Theme.rowPadH
                        spacing: 10
                        StarMark { size: 10; bloom: 0.4; anchors.top: parent.top; anchors.topMargin: 3 }
                        Text {
                            width: parent.width - 20
                            text: newsRow.modelData
                            wrapMode: Text.WordWrap
                            font.family: Theme.font
                            font.pixelSize: Theme.body
                            color: Theme.textSecondary
                        }
                    }
                }
            }
        }
    }
}
