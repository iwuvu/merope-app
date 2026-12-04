import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import ".."
import "../components"

// Settings > Calling: say "Merope, ..." or "Atlas, ..." instead of holding the key (merope/ui/calling_backend.py,
// merope/wake.py). On/off, the follow-up window, how picky the "are you talking to me?" judge is, the chime,
// when to pause, and a live Test row that shows the score and the reasons for whatever it hears.
Page {
    id: page
    readonly property var cb: page.backend
    property string testError: ""
    property string secretError: ""

    ScrollPage {
        anchors.fill: parent
        padding: 28
        topPadding: 8
        spacing: Theme.xxl

        PageHeader {
            width: parent.width
            title: "Calling"
            subtitle: "Say your wake word or a name to start talking. Holding the key still works the same."
        }

        Group {
            title: "Microphone"
            footer: page.cb && page.cb.micMode === "open"
                    ? "Everything you say goes to Merope, no key or word needed. Hold the push-to-talk key to mute for a moment. Say \"stop listening\" to go back to holding the key."
                    : "Hold the push-to-talk key while you talk, or use the wake word below."
            SettingRow {
                icon: "mic"
                title: "How you talk to Merope"
                subtitle: page.cb && page.cb.micMode === "open" ? "Always open: just talk. Hold the key to mute."
                        : "Hold the key to talk"
                SegmentedControl {
                    objectName: "micModeControl"
                    anchors.verticalCenter: parent.verticalCenter
                    options: page.cb ? page.cb.micModes : []
                    value: page.cb ? page.cb.micMode : "push"
                    onPicked: (v) => page.cb.setMicMode(v)
                }
            }
        }

        Group {
            title: "Wake word"
            footer: "Say the word alone and wait for the chime, then ask. Or say it with your request: \"" +
                    (page.cb && page.cb.secretWord !== "" ? page.cb.secretWord : "pineapple") +
                    ", what's on my screen?\" You can also ask Merope to change it."
            ToggleRow {
                objectName: "secretToggle"
                icon: "mic"
                title: "Wake Merope with a word"
                subtitle: page.cb ? page.cb.secretStatus : ""
                checked: page.cb ? page.cb.secretEnabled : true
                onToggled: (on) => page.cb.setSecretEnabled(on)
            }
            SettingRow {
                enabled: page.cb ? page.cb.secretEnabled : true
                icon: "edit"
                title: "The word"
                subtitle: page.secretError !== "" ? page.secretError
                        : "Pick something you don't say often, like pineapple or peekaboo"
                InputField {
                    id: secretField
                    objectName: "secretField"
                    anchors.verticalCenter: parent.verticalCenter
                    implicitWidth: 170
                    text: page.cb ? page.cb.secretWord : ""
                    placeholderText: "pineapple"
                    error: page.secretError
                    onAccepted: page.secretError = page.cb.setSecretWord(text)
                    onActiveFocusChanged: if (!activeFocus && page.cb && text !== page.cb.secretWord)
                                              page.secretError = page.cb.setSecretWord(text)
                }
            }
            SettingRow {
                visible: page.cb ? page.cb.micNote !== "" : false
                icon: "volume"
                title: "Clear voice on Bluetooth earbuds"
                subtitle: page.cb ? page.cb.micNote : ""
                StarSwitch {
                    anchors.verticalCenter: parent.verticalCenter
                    checked: page.cb ? page.cb.clearVoice : true
                    onToggled: page.cb.setClearVoice(checked)
                }
            }
        }

        Group {
            title: "Listen for names"
            footer: "Everything stays on this PC: a small speech model listens for the names, and audio is never saved. Only what you say to them reaches the chat."
            ToggleRow {
                objectName: "wakeToggle"
                icon: "mic"
                title: "Answer when I call their name"
                subtitle: page.cb ? page.cb.status : ""
                checked: page.cb ? page.cb.enabled : true
                onToggled: (on) => page.cb.setEnabled(on)
            }
            SettingRow {
                icon: "person"
                title: "Names"
                subtitle: "Say \"Merope, ...\", \"Atlas, ...\" or a sister's name (\"Taygete, quiz me\"). Whoever you call answers, in her own voice."
                Repeater {
                    model: page.cb ? page.cb.names : []
                    delegate: Chip {
                        required property var modelData
                        anchors.verticalCenter: parent ? parent.verticalCenter : undefined
                        text: modelData.name
                        dot: true
                        tone: "neutral"
                        Rectangle {   // the companion's own colour on the dot
                            x: 9; y: parent.height / 2 - 3
                            width: 6; height: 6; radius: 3
                            color: parent.modelData.color
                        }
                    }
                }
            }
        }

        Group {
            title: "Conversation"
            advanced: true
            footer: "After you call a name, they keep listening for a moment so follow-ups need no name. \"That's all\" or \"thanks, bye\" ends it."
            SettingRow {
                enabled: page.cb ? page.cb.enabled : true
                icon: "clock"
                title: "Keep listening after a reply"
                subtitle: "The window starts again after every answer"
                MenuPicker {
                    objectName: "followPicker"
                    anchors.verticalCenter: parent.verticalCenter
                    implicitWidth: 170
                    options: page.cb ? page.cb.follows : []
                    value: page.cb ? page.cb.followS : 10
                    onPicked: (v) => page.cb.setFollow(v)
                }
            }
            SettingRow {
                enabled: page.cb ? page.cb.enabled : true
                icon: "shield"
                title: "How sure before answering"
                subtitle: page.cb && page.cb.sensitivity === "relaxed" ? "Answers more readily; may pick up a passing mention"
                        : page.cb && page.cb.sensitivity === "strict" ? "Only clear calls like \"Merope, ...\" with a question or request"
                        : "Ignores mentions, rhymes, songs and reading aloud"
                SegmentedControl {
                    objectName: "sensitivityControl"
                    anchors.verticalCenter: parent.verticalCenter
                    options: page.cb ? page.cb.sensitivities : []
                    value: page.cb ? page.cb.sensitivity : "balanced"
                    onPicked: (v) => page.cb.setSensitivity(v)
                }
            }
            ToggleRow {
                enabled: page.cb ? page.cb.enabled : true
                icon: "volume"
                title: "Soft chime when they hear their name"
                subtitle: "So you know they heard you, before they answer"
                checked: page.cb ? page.cb.chime : true
                onToggled: (on) => page.cb.setChime(on)
            }
        }

        Group {
            title: "Pause listening"
            advanced: true
            footer: "They never listen while they're speaking or while you hold the key."
            ToggleRow {
                enabled: page.cb ? page.cb.enabled : true
                icon: "chat"
                title: "During calls"
                subtitle: "When another app is using the microphone"
                checked: page.cb ? page.cb.pauseCalls : true
                onToggled: (on) => page.cb.setPauseCalls(on)
            }
            ToggleRow {
                enabled: page.cb ? page.cb.enabled : true
                icon: "maximize"
                title: "In full-screen apps and games"
                subtitle: "Keep listening while a game or film fills the screen"
                checked: page.cb ? page.cb.pauseFullscreen : true
                onToggled: (on) => page.cb.setPauseFullscreen(on)
            }
            ToggleRow {
                enabled: page.cb ? page.cb.enabled : true
                icon: "pause"
                title: "In quiet mode"
                subtitle: "\"Stop listening for an hour\" turns quiet mode on"
                checked: page.cb ? page.cb.pauseQuiet : true
                onToggled: (on) => page.cb.setPauseQuiet(on)
            }
        }

        Group {
            title: "Test"
            advanced: true
            footer: page.cb ? page.cb.learned : ""
            SettingRow {
                objectName: "testRow"
                icon: "play"
                title: page.cb && page.cb.testing ? "Listening... say a name, a mention or a rhyme" : "Test: say a name"
                subtitle: page.testError !== "" ? page.testError
                          : "For 20 seconds every phrase is judged here and nothing is answered"
                LevelBars {
                    visible: page.cb ? page.cb.testing : false
                    anchors.verticalCenter: parent.verticalCenter
                    level: page.cb ? Math.min(1, page.cb.level * 8) : 0
                    barWidth: 3; gap: 3; maxHeight: 20
                }
                GelButton {
                    objectName: "testButton"
                    anchors.verticalCenter: parent.verticalCenter
                    small: true
                    variant: "secondary"
                    text: page.cb && page.cb.testing ? "Stop" : "Start test"
                    onClicked: {
                        if (page.cb.testing) { page.cb.stopTest(); page.testError = "" }
                        else page.testError = page.cb.startTest()
                    }
                }
            }
            Item {
                id: readout
                objectName: "testReadout"
                visible: page.cb ? page.cb.testHeard !== "" : false
                width: parent ? parent.width : 400
                implicitHeight: visible ? col.implicitHeight + 2 * Theme.rowPadV : 0
                Divider { anchors.top: parent.top; inset: Theme.rowPadH; width: parent.width - 2 * Theme.rowPadH }
                ColumnLayout {
                    id: col
                    anchors { left: parent.left; right: parent.right; top: parent.top
                              leftMargin: Theme.rowPadH; rightMargin: Theme.rowPadH; topMargin: Theme.rowPadV }
                    spacing: 8
                    RowLayout {
                        Layout.fillWidth: true
                        spacing: Theme.md
                        Text {
                            Layout.fillWidth: true
                            text: page.cb ? "“" + page.cb.testHeard + "”" : ""
                            wrapMode: Text.WordWrap
                            font.family: Theme.font
                            font.pixelSize: Theme.bodyLarge
                            color: Theme.textPrimary
                        }
                        Chip {
                            Layout.alignment: Qt.AlignTop
                            text: page.cb ? (page.cb.testAddressed ? "For them" : "Ignored") + " · " + page.cb.testScore.toFixed(2) : ""
                            tone: page.cb && page.cb.testAddressed ? "success" : "neutral"
                            dot: true
                        }
                    }
                    Item {   // the score meter, 0 to 1
                        id: meter
                        Layout.fillWidth: true
                        Layout.preferredHeight: 6
                        Rectangle {
                            anchors.fill: parent
                            radius: 3
                            color: "#1A2050"
                            border.width: 1
                            border.color: Theme.borderSubtle
                        }
                        Rectangle {
                            width: meter.width * (page.cb ? Math.max(0.02, Math.min(1, page.cb.testScore)) : 0)
                            height: meter.height
                            radius: 3
                            color: page.cb && page.cb.testAddressed ? Theme.tone("success") : Theme.starlight
                        }
                    }
                    Text {
                        Layout.fillWidth: true
                        text: page.cb ? page.cb.testSummary : ""
                        wrapMode: Text.WordWrap
                        font.family: Theme.font
                        font.pixelSize: Theme.small
                        color: Theme.textSecondary
                        lineHeight: 1.15
                    }
                }
            }
            SettingRow {
                visible: page.cb ? page.cb.learned.indexOf("Learned") === 0 : false
                icon: "refresh"
                title: "Forget what they learned"
                subtitle: "Corrections and the threshold go back to the start"
                GelButton {
                    anchors.verticalCenter: parent.verticalCenter
                    small: true; variant: "secondary"; text: "Reset"
                    onClicked: page.cb.resetLearning()
                }
            }
        }
    }
}
