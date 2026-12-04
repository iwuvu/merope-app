import QtQuick
import QtQuick.Layouts
import ".."
import "../components"

// Settings > About: versions, the model, voice and speech recognition in use, and the log.
// Backend: merope/ui/settings_backend.py AboutBackend.
Page {
    id: page
    readonly property var info: page.backend ? page.backend.info : ({})

    component InfoRow: SettingRow {
        property string value: ""
        property bool mono: false
        Text {
            anchors.verticalCenter: parent.verticalCenter
            text: value
            font.family: mono ? Theme.fontMono : Theme.font
            font.pixelSize: Theme.small
            color: Theme.textSecondary
            elide: Text.ElideMiddle
            width: Math.min(implicitWidth, 320)
            horizontalAlignment: Text.AlignRight
        }
    }

    ScrollPage {
        anchors.fill: parent
        padding: 28
        spacing: Theme.xxl

        Item {
            width: parent.width
            implicitHeight: 112
            Rectangle {
                anchors.fill: parent
                radius: Theme.radiusLarge
                gradient: Gradient {
                    GradientStop { position: 0; color: "#18181B" }
                    GradientStop { position: 1; color: "#0C0C0E" }
                }
                border.width: 1
                border.color: Theme.borderSubtle
                clip: true
                Starfield { anchors.fill: parent; seed: 7; density: 0.8; strength: 0.7 }
            }
            Row {
                anchors { left: parent.left; leftMargin: 26; verticalCenter: parent.verticalCenter }
                spacing: 18
                StarMark { size: 52; twinkle: true; anchors.verticalCenter: parent.verticalCenter }
                Column {
                    anchors.verticalCenter: parent.verticalCenter
                    spacing: 4
                    Text {
                        text: "Merope"
                        font.family: Theme.fontDisplay
                        font.pixelSize: Theme.display
                        font.weight: Font.DemiBold
                        color: Theme.textPrimary
                    }
                    Text {
                        text: "Version " + (page.info.version || "") + " · a voice companion that sees your screen"
                        font.family: Theme.font
                        font.pixelSize: Theme.body
                        color: Theme.textTertiary
                    }
                }
            }
        }

        Group {
            title: "Right now"
            InfoRow { icon: "model"; title: "Model"; subtitle: page.info.provider || ""; value: page.info.model || ""; mono: true }
            InfoRow { icon: "volume"; title: "Voice"; subtitle: "The voice that reads her answers"; value: page.info.voice || "" }
            InfoRow { icon: "mic"; title: "Speech recognition"; subtitle: "Turns what you say into words, on this computer"; value: page.info.stt || "" }
            InfoRow { icon: "agents"; title: "Claude Code CLI"; subtitle: "What background helpers run on"; value: page.info.claudeCli ? "Installed" : "Not found" }
        }

        Group {
            title: "Versions"
            advanced: true
            InfoRow { icon: "settings"; title: "Python"; value: page.info.python || ""; mono: true }
            InfoRow { icon: "settings"; title: "Qt (PySide6)"; value: page.info.qt || ""; mono: true }
            InfoRow { icon: "settings"; title: "Windows"; value: page.info.windows || ""; mono: true }
        }

        Group {
            title: "Troubleshooting"
            SettingRow {
                icon: "bug"
                title: "Log"
                subtitle: page.info.log || ""
                GelButton {
                    anchors.verticalCenter: parent.verticalCenter
                    text: "Open log"; small: true; variant: "secondary"; iconName: "open"
                    onClicked: page.backend.openLog()
                }
            }
            SettingRow {
                icon: "help"
                title: "Something not working"
                subtitle: "Help checks the microphone, the model and the overlay, and fixes what it can"
                GelButton {
                    anchors.verticalCenter: parent.verticalCenter
                    text: "Open Help"; small: true; variant: "secondary"
                    onClicked: Merope.openPage("help")
                }
            }
            SettingRow {
                icon: "folder"
                title: "Merope's folder"
                subtitle: page.info.root || ""
                GelButton {
                    anchors.verticalCenter: parent.verticalCenter
                    text: "Open"; small: true; variant: "secondary"; iconName: "open"
                    onClicked: Merope.openPath(page.info.root)
                }
            }
        }
    }
}
