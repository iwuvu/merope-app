import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import ".."
import "../components"

// Settings > Agents: how background jobs run (merope/ui/jobs_backend.py AgentsBackend + config jobs.*).
// "Your agents": the cast (merope/agents_cast.py) with a star in each agent's colour, a name to edit, a Kokoro voice
// and a preview button that says hello in that voice. Merope's own voice (Settings > Voice) is not changed.
Page {
    id: page
    readonly property var ab: page.backend
    readonly property string permMode: (Config.revision, Config.get("permissions.mode", "auto"))
    readonly property bool allowCommands: (Config.revision, Config.get("jobs.allow_commands", page.permMode !== "ask")) === true

    ScrollPage {
        anchors.fill: parent
        padding: 28
        topPadding: 8
        spacing: Theme.xxl

        PageHeader {
            width: parent.width
            title: "Agents"
            subtitle: "Background jobs that run with Claude Code on your Claude plan"
        }

        Group {
            title: "Claude Code"
            footer: page.ab && page.ab.cliInstalled
                    ? "Jobs use the claude command you're signed in to, so they count toward your Claude plan, not an API key."
                    : "Install Claude Code, run claude once to sign in with your Claude plan, then restart Merope."
            SettingRow {
                icon: "agents"
                title: "Claude Code CLI"
                subtitle: page.ab && page.ab.cliInstalled ? page.ab.cliPath : "Not found on this PC"
                Chip {
                    anchors.verticalCenter: parent.verticalCenter
                    text: !page.ab || !page.ab.cliInstalled ? "Not found" : (page.ab.cliFound ? "Ready" : "Restart Merope to use it")
                    tone: page.ab && page.ab.cliInstalled && page.ab.cliFound ? "success" : "gold"
                    dot: true
                }
                GelButton {
                    visible: page.ab !== null && !page.ab.cliInstalled
                    anchors.verticalCenter: parent.verticalCenter
                    text: "Get Claude Code"; small: true; variant: "secondary"; iconName: "open"
                    onClicked: Merope.openUrl(page.ab.cliUrl)
                }
                IconButton {
                    anchors.verticalCenter: parent.verticalCenter
                    iconName: "refresh"; tip: "Check again"; size: 28
                    onClicked: if (page.ab) page.ab.recheck()
                }
            }
        }

        Group {
            title: "How jobs run"
            SettingRow {
                icon: "model"
                title: "Model"
                subtitle: "Haiku is quickest, Opus is the most capable, Sonnet balances both"
                SegmentedControl {
                    anchors.verticalCenter: parent.verticalCenter
                    options: [{ value: "haiku", label: "Haiku" }, { value: "sonnet", label: "Sonnet" }, { value: "opus", label: "Opus" }]
                    value: (Config.revision, Config.get("jobs.model", "sonnet"))
                    onPicked: (v) => Config.set("jobs.model", v)
                }
            }
            SettingRow {
                icon: "jobs"
                title: "Jobs at the same time"
                subtitle: "The rest wait in the queue"
                SegmentedControl {
                    anchors.verticalCenter: parent.verticalCenter
                    options: [{ value: 1, label: "1" }, { value: 2, label: "2" }, { value: 3, label: "3" }, { value: 4, label: "4" }]
                    value: Number((Config.revision, Config.get("jobs.max_parallel", 2)))
                    onPicked: (v) => Config.set("jobs.max_parallel", v)
                }
            }
            SettingRow {
                icon: "clock"
                title: "Time limit per run"
                subtitle: "Then the agent asks whether to keep going"
                MenuPicker {
                    anchors.verticalCenter: parent.verticalCenter
                    options: [{ value: 10, label: "10 minutes" }, { value: 15, label: "15 minutes" }, { value: 30, label: "30 minutes" },
                              { value: 60, label: "1 hour" }, { value: 120, label: "2 hours" }]
                    value: Number((Config.revision, Config.get("jobs.timeout_minutes", 30)))
                    onPicked: (v) => Config.set("jobs.timeout_minutes", v)
                }
            }
            SettingRow {
                icon: "pause"
                title: "Stop a job that stalls"
                subtitle: "When it shows no progress for this long. You can retry it"
                MenuPicker {
                    anchors.verticalCenter: parent.verticalCenter
                    options: [{ value: 10, label: "10 minutes" }, { value: 20, label: "20 minutes" }, { value: 30, label: "30 minutes" },
                              { value: 60, label: "1 hour" }, { value: 0, label: "Never" }]
                    value: Number((Config.revision, Config.get("jobs.idle_minutes", 20)))
                    onPicked: (v) => Config.set("jobs.idle_minutes", v)
                }
            }
            ToggleRow {
                icon: "keyboard"
                title: "Allow commands"
                subtitle: page.permMode === "ask" ? "Jobs may run PowerShell commands on this PC without asking"
                                                  : "Jobs may run commands; Claude Code's auto mode checks each one first"
                checked: page.allowCommands
                onToggled: (on) => Config.set("jobs.allow_commands", on)
            }
        }

        Alert {
            visible: page.allowCommands && page.permMode === "ask"
            tone: "warning"
            title: "Commands run without asking"
            text: "A job can then install software, change settings or delete files anywhere you can. Only keep this on for tasks you trust, and turn it off when you're done."
        }

        Group {
            id: castGroup
            objectName: "castGroup"
            title: "Your agents"
            footer: "Each job goes to the agent that fits it best. They speak their updates in their own voice. Click a name to rename it."
            Repeater {
                model: page.ab ? page.ab.cast : null
                delegate: Item {
                    id: agentRow
                    required property var model
                    required property int index
                    width: castGroup.width
                    height: 62
                    Divider { visible: agentRow.index > 0; anchors.top: parent.top; inset: Theme.rowPadH; width: parent.width - 2 * Theme.rowPadH }
                    RowLayout {
                        anchors { fill: parent; leftMargin: Theme.rowPadH; rightMargin: Theme.rowPadH }
                        spacing: Theme.md
                        Rectangle {
                            Layout.preferredWidth: 30; Layout.preferredHeight: 30
                            radius: 15
                            color: Qt.alpha(agentRow.model.color, 0.10)
                            StarMark { anchors.centerIn: parent; size: 18; color: agentRow.model.color }
                        }
                        ColumnLayout {
                            Layout.fillWidth: true
                            spacing: 1
                            TextField {
                                id: nameField
                                objectName: "agentName"
                                Layout.preferredWidth: Math.max(80, Math.min(200, contentWidth + 18))
                                text: agentRow.model.name
                                maximumLength: 24
                                selectByMouse: true
                                leftPadding: 4; rightPadding: 4; topPadding: 1; bottomPadding: 1
                                font.family: Theme.font
                                font.pixelSize: Theme.bodyLarge
                                font.weight: Font.DemiBold
                                color: Theme.textPrimary
                                selectionColor: Qt.alpha(Theme.starlight, 0.35)
                                background: Rectangle {
                                    radius: 5
                                    color: nameField.activeFocus ? Theme.sunken : "transparent"
                                    border.width: nameField.activeFocus || nameField.hovered ? 1 : 0
                                    border.color: nameField.activeFocus ? Qt.alpha(Theme.starlight, 0.7) : Theme.border
                                }
                                onEditingFinished: if (page.ab && text.trim() !== agentRow.model.name) page.ab.rename(agentRow.model.key, text)
                                Keys.onEscapePressed: { text = agentRow.model.name; focus = false }
                            }
                            Text {
                                Layout.fillWidth: true
                                leftPadding: 4
                                text: agentRow.model.role
                                elide: Text.ElideRight
                                font.family: Theme.font
                                font.pixelSize: Theme.small
                                color: Theme.textTertiary
                            }
                        }
                        MenuPicker {
                            objectName: "agentVoice"
                            implicitWidth: 196
                            Layout.alignment: Qt.AlignVCenter
                            options: page.ab ? page.ab.voices : []
                            value: agentRow.model.voice
                            onPicked: (v) => page.ab.setVoice(agentRow.model.key, v)
                        }
                        IconButton {
                            iconName: "play"; tip: "Hear " + agentRow.model.name; size: 30
                            Layout.alignment: Qt.AlignVCenter
                            onClicked: page.ab.preview(agentRow.model.key)
                        }
                        IconButton {
                            iconName: "restore"; tip: "Back to the original name and voice"; size: 30
                            opacity: agentRow.model.edited ? 1 : 0
                            enabled: agentRow.model.edited
                            Layout.alignment: Qt.AlignVCenter
                            onClicked: page.ab.resetAgent(agentRow.model.key)
                        }
                    }
                }
            }
        }

        Group {
            title: "Updates"
            advanced: true
            ToggleRow {
                icon: "volume"
                title: "Speak when a job starts or finishes"
                subtitle: "The job's agent says it. Stays quiet in calls, full-screen apps and Focus assist. Cards on the notch always show."
                checked: (Config.revision, Config.get("jobs.speak_updates", true)) === true
                onToggled: (on) => Config.set("jobs.speak_updates", on)
            }
            ToggleRow {
                objectName: "suggestToggle"
                icon: "bolt"
                title: "Suggest agent tasks"
                subtitle: "Each morning, a few ideas for jobs under the notch and on the Jobs page, from what Merope knows about you"
                checked: (Config.revision, Config.get("jobs.suggest_tasks", false)) === true
                onToggled: (on) => Config.set("jobs.suggest_tasks", on)
            }
        }

        Group {
            title: "Files"
            advanced: true
            footer: "Each job gets its own folder here, with the results in output and the run logs in .merope."
            SettingRow {
                icon: "folder"
                title: "Agent folder"
                subtitle: page.ab ? page.ab.folder : ""
                GelButton {
                    anchors.verticalCenter: parent.verticalCenter
                    text: "Open"; small: true; variant: "secondary"; iconName: "folder"
                    onClicked: if (page.ab) page.ab.openFolder()
                }
            }
        }
    }
}
