import QtQuick
import QtQuick.Layouts
import ".."
import "../components"

// Settings > Microphone: input device (Recorder(device=)), a live level test, and a heads-up when another app
// holds the mic. Backend: merope/ui/audio_backend.py AudioBackend.
Page {
    id: page
    readonly property var ab: page.backend
    property string testError: ""
    property real peak: 0
    readonly property string device: (Config.revision, Config.get("audio.input_device", ""))
    onAbChanged: if (page.ab) page.ab.watch(visible)
    Component.onDestruction: if (page.ab) page.ab.watch(false)
    onVisibleChanged: if (page.ab) page.ab.watch(visible)

    Connections {
        target: page.ab
        function onLevelChanged() { page.peak = Math.max(page.peak * 0.96, page.ab.level) }
    }

    ScrollPage {
        anchors.fill: parent
        padding: 28
        spacing: Theme.xxl

        PageHeader {
            width: parent.width
            title: "Microphone"
            subtitle: "Which mic Merope listens to when you hold the talk key"
            chip: page.device !== "" ? "Custom mic" : "Windows default"
        }

        Alert {
            visible: page.ab !== null && page.ab.micUsers.length > 0
            tone: "warning"
            title: page.ab && page.ab.micUsers.length === 1 ? page.ab.micUsers[0] + " is using the microphone"
                                                              : "Other apps are using the microphone"
            text: (page.ab && page.ab.micUsers.length > 1 ? page.ab.micUsers.join(", ") + ". " : "")
                  + "Merope can still listen, but a call or recording app may hear you too, or turn your voice down."
        }

        Group {
            title: "Input"
            // Bluetooth headsets go quiet while their mic is open: never kept open in the background (audio.py)
            footer: page.ab ? (page.ab.btNote !== "" ? page.ab.btNote + " " : "") + page.ab.btLine : ""
            SettingRow {
                icon: "mic"
                title: "Microphone"
                subtitle: page.device === "" && page.ab && page.ab.defaultInput !== "" ? "Now: " + page.ab.defaultInput : "Used for talking and dictation"
                MenuPicker {
                    anchors.verticalCenter: parent.verticalCenter
                    implicitWidth: 280
                    options: page.ab ? page.ab.inputs : []
                    value: page.device
                    onPicked: (v) => {
                        var was = page.ab && page.ab.testing
                        if (was) page.ab.stopTest()
                        Config.set("audio.input_device", v)
                        if (was) Qt.callLater(() => page.testError = page.ab.startTest())
                    }
                }
                IconButton {
                    anchors.verticalCenter: parent.verticalCenter
                    iconName: "refresh"; tip: "Look for devices again"; size: 28
                    onClicked: if (page.ab) page.ab.refresh()
                }
            }
        }

        Group {
            title: "Test"
            footer: "Nothing you say here is saved or sent anywhere."
            Item {
                width: parent.width
                implicitHeight: 132
                Rectangle {
                    id: well
                    anchors { left: parent.left; right: parent.right; top: parent.top; margins: Theme.rowPadH }
                    height: 72
                    radius: Theme.radiusSmall
                    color: Theme.sunken
                    border.width: 1
                    border.color: page.ab && page.ab.testing ? Qt.alpha(Theme.starlight, 0.35) : Theme.borderSubtle
                    LevelBars {
                        anchors.centerIn: parent
                        count: 15
                        barWidth: 6
                        gap: 6
                        maxHeight: 52
                        level: page.ab ? page.ab.level : 0
                        active: page.ab !== null && page.ab.testing
                        visible: active
                    }
                    Text {
                        visible: !(page.ab && page.ab.testing)
                        anchors.centerIn: parent
                        text: "Start the test, then say something"
                        font.family: Theme.font
                        font.pixelSize: Theme.small
                        color: Theme.textTertiary
                    }
                }
                Row {
                    anchors { left: parent.left; leftMargin: Theme.rowPadH; top: well.bottom; topMargin: 12 }
                    spacing: 10
                    GelButton {
                        text: page.ab && page.ab.testing ? "Stop" : "Start the test"
                        small: true
                        variant: page.ab && page.ab.testing ? "secondary" : "primary"
                        iconName: page.ab && page.ab.testing ? "stop" : "mic"
                        onClicked: {
                            if (!page.ab) return
                            if (page.ab.testing) page.ab.stopTest()
                            else { page.peak = 0; page.testError = page.ab.startTest() }
                        }
                    }
                    Text {
                        anchors.verticalCenter: parent.verticalCenter
                        text: page.testError !== "" ? page.testError
                              : !(page.ab && page.ab.testing) ? ""
                              : page.peak > 0.05 ? "Merope hears you clearly."
                              : page.peak > 0.012 ? "A little quiet. Move closer or raise the mic level in Windows."
                              : "Listening…"
                        font.family: Theme.font
                        font.pixelSize: Theme.small
                        color: page.testError !== "" ? Theme.danger : page.peak > 0.05 ? Theme.success : Theme.textSecondary
                    }
                }
            }
        }
    }
}
