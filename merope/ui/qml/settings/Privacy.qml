import QtQuick
import QtQuick.Layouts
import ".."
import "../components"

// Settings > Privacy & approvals: how freely Merope acts (permissions.mode, merope/guard.py), what she did on
// her own, what she reads, what she may do without asking, and what she keeps on this PC.
// Backend: merope/ui/settings_backend.py PrivacyBackend.
Page {
    id: page
    readonly property var pv: page.backend
    property bool confirmChats: false
    readonly property string permMode: (Config.revision, Config.get("permissions.mode", "auto"))
    onVisibleChanged: if (visible && page.pv) page.pv.refresh()

    ScrollPage {
        anchors.fill: parent
        padding: 28
        spacing: Theme.xxl

        PageHeader {
            width: parent.width
            title: "Privacy & approvals"
            subtitle: "Everything stays on this PC, except what goes to the model you picked"
            chip: "On this PC"
            chipTone: "success"
        }

        Group {
            objectName: "permissionsGroup"
            title: "Permissions"
            footer: page.permMode === "auto"
                    ? "Auto: Merope just does everyday things (reading, looking things up, making and editing your files with a backup, running ordinary commands). She asks before deleting your files, installing software, changing system or security settings, sending data off this PC, closing programs or buying anything. A few things she never does, even if asked."
                    : page.permMode === "ask"
                      ? "Ask first: Merope asks before every command, file change, typing or computer use, like before."
                      : "Full access: no questions at all, except the few things Merope never does (wiping disks, deleting Windows, typing passwords, sending your secrets out). Only for tasks you trust."
            SettingRow {
                icon: "shield"
                title: "How freely Merope acts"
                subtitle: "You can also say \"you can just do it\" or \"ask me first for deletes\""
                SegmentedControl {
                    objectName: "permModePicker"
                    anchors.verticalCenter: parent.verticalCenter
                    small: true
                    options: [{ value: "auto", label: "Auto" }, { value: "ask", label: "Ask first" }, { value: "full", label: "Full access" }]
                    value: page.permMode
                    onPicked: (v) => Config.set("permissions.mode", v)
                }
            }
            ToggleRow {
                visible: page.permMode === "auto"
                icon: "bolt"
                title: "Quick check for unclear commands"
                subtitle: "When the rules can't tell what a command does, ask the model before asking you"
                checked: (Config.revision, Config.get("permissions.model_check", true)) === true
                onToggled: (on) => Config.set("permissions.model_check", on)
            }
            ToggleRow {
                visible: page.permMode === "full"
                icon: "agents"
                title: "Background jobs get full access too"
                subtitle: "Off: jobs use Claude Code's auto mode. On: they skip every check (bypassPermissions)"
                checked: (Config.revision, Config.get("permissions.jobs_bypass", false)) === true
                onToggled: (on) => Config.set("permissions.jobs_bypass", on)
            }
        }

        Alert {
            visible: page.permMode === "full"
            tone: "danger"
            title: "Merope won't ask before anything"
            text: (Config.revision, Config.get("permissions.jobs_bypass", false)) === true
                  ? "She and her background jobs can delete files, install software and change settings without asking, and jobs skip Claude Code's safety checks entirely. Switch back to Auto when you're done."
                  : "She can delete files, install software and change settings without asking. Switch back to Auto when you're done."
        }

        Group {
            visible: page.permMode === "auto"
            title: "Always ask me first for"
            footer: "These ask even when Auto would just do them. Payments, passwords and security settings always ask."
            Repeater {
                model: page.pv ? page.pv.categories : []
                ToggleRow {
                    required property var modelData
                    required property int index
                    showDivider: index > 0
                    title: modelData.title
                    subtitle: "Ask me before Merope does this"
                    checked: modelData.ask
                    onToggled: (on) => page.pv.setAskFirst(modelData.key, on)
                }
            }
        }

        Group {
            objectName: "auditGroup"
            title: "What Merope did on her own"
            footer: "The last 100 things she did without asking. When she replaced or deleted a file, the old copy is kept for 7 days."
            Repeater {
                model: page.pv ? page.pv.auditLog : []
                SettingRow {
                    required property var modelData
                    required property int index
                    showDivider: index > 0
                    icon: "history"
                    title: modelData.summary
                    subtitle: modelData.when + " · " + modelData.category + (modelData.undo ? " · " + modelData.undo : "")
                    GelButton {
                        visible: modelData.canRestore
                        anchors.verticalCenter: parent.verticalCenter
                        text: "Restore"; small: true; variant: "secondary"
                        onClicked: page.pv.restore(modelData.id)
                    }
                }
            }
            SettingRow {
                visible: !page.pv || page.pv.auditLog.length === 0
                icon: "history"
                title: "Nothing yet"
                subtitle: "Things Merope does without asking show up here"
            }
            SettingRow {
                showDivider: true
                icon: "folder"
                title: "Backups"
                subtitle: page.pv ? page.pv.backupsFolder : ""
                GelButton {
                    anchors.verticalCenter: parent.verticalCenter
                    text: "Open"; small: true; variant: "secondary"; iconName: "open"
                    onClicked: page.pv.openBackups()
                }
                GelButton {
                    visible: page.pv !== null && page.pv.auditLog.length > 0
                    anchors.verticalCenter: parent.verticalCenter
                    text: "Clear list"; small: true; variant: "ghost"
                    onClicked: page.pv.clearAudit()
                }
            }
        }

        Group {
            title: "What Merope reads"
            advanced: true
            footer: "Screenshots and page text go only to the model in Settings > Models, with your question."
            SettingRow {
                icon: "open"
                title: "Page reader"
                subtitle: "Send the text of the window in front with your question. Auto reads it when your words point at it"
                SegmentedControl {
                    anchors.verticalCenter: parent.verticalCenter
                    small: true
                    options: [{ value: "auto", label: "Auto" }, { value: "always", label: "Always" }, { value: "off", label: "Off" }]
                    value: (Config.revision, Config.get("page_reader.mode", "auto"))
                    onPicked: (v) => Config.set("page_reader.mode", v)
                }
            }
            SettingRow {
                icon: "eye"
                title: "Screenshots"
                subtitle: "When Merope looks at your screen"
                GelButton {
                    anchors.verticalCenter: parent.verticalCenter
                    text: "Open Models"; small: true; variant: "secondary"
                    onClicked: Merope.openPage("settings/models")
                }
            }
        }

        Group {
            title: "Always allowed"
            advanced: true
            footer: "Merope asks before it runs commands, writes files or acts for you. These you told it to stop asking about."
            Repeater {
                model: page.pv ? page.pv.alwaysAllowed : []
                SettingRow {
                    required property var modelData
                    required property int index
                    showDivider: index > 0
                    icon: "shield"
                    title: modelData.title
                    subtitle: modelData.desc
                    GelButton {
                        anchors.verticalCenter: parent.verticalCenter
                        text: "Ask again"; small: true; variant: "secondary"
                        onClicked: page.pv.revoke(modelData.name)
                    }
                }
            }
            SettingRow {
                visible: !page.pv || page.pv.alwaysAllowed.length === 0
                icon: "shield"
                title: "Nothing is always allowed"
                subtitle: "Merope asks every time"
            }
            SettingRow {
                visible: page.pv !== null && page.pv.alwaysAllowed.length > 1
                showDivider: true
                title: "Ask again for all of them"
                subtitle: "Forget every Always allow, so Merope asks first again"
                GelButton {
                    anchors.verticalCenter: parent.verticalCenter
                    text: "Ask for all"; small: true; variant: "secondary"
                    onClicked: page.pv.revokeAll()
                }
            }
        }

        Group {
            title: "What Merope keeps"
            SettingRow {
                icon: "history"
                title: "Chat history"
                subtitle: page.pv ? (page.pv.chatCount === 1 ? "1 saved conversation" : page.pv.chatCount + " saved conversations") : ""
                Text {
                    visible: page.confirmChats
                    anchors.verticalCenter: parent.verticalCenter
                    text: "Delete them all?"
                    font.family: Theme.font
                    font.pixelSize: Theme.small
                    color: Theme.danger
                }
                GelButton {
                    visible: page.confirmChats
                    anchors.verticalCenter: parent.verticalCenter
                    text: "Cancel"; small: true; variant: "ghost"
                    onClicked: page.confirmChats = false
                }
                GelButton {
                    anchors.verticalCenter: parent.verticalCenter
                    text: page.confirmChats ? "Delete" : "Clear history"
                    small: true
                    variant: page.confirmChats ? "danger" : "secondary"
                    enabled: page.pv !== null && (page.pv.chatCount > 0 || page.confirmChats)
                    onClicked: {
                        if (page.confirmChats) { page.pv.clearChats(); page.confirmChats = false }
                        else page.confirmChats = true
                    }
                }
            }
            SettingRow {
                icon: "memory"
                title: "Memories"
                subtitle: page.pv ? (page.pv.memoryCount === 1 ? "1 thing Merope remembers about you" : page.pv.memoryCount + " things Merope remembers about you") : ""
                GelButton {
                    anchors.verticalCenter: parent.verticalCenter
                    text: "Open Memory"; small: true; variant: "secondary"
                    onClicked: Merope.openPage("memory")
                }
            }
            SettingRow {
                icon: "folder"
                title: "Data folder"
                subtitle: page.pv ? page.pv.dataFolder : ""
                GelButton {
                    anchors.verticalCenter: parent.verticalCenter
                    text: "Open"; small: true; variant: "secondary"; iconName: "open"
                    onClicked: Merope.openPath(page.pv.dataFolder)
                }
            }
            SettingRow {
                icon: "lock"
                title: "API keys"
                subtitle: "Encrypted with Windows DPAPI in secrets.bin. Only your Windows account can read them"
            }
        }
    }
}
