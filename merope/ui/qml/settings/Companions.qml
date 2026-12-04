import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import ".."
import "../components"

// Settings > Companions: Merope and her big brother Atlas (merope/ui/companions_backend.py, merope/companions.py).
// Who answers, their voices, how much they banter, mood adaptation, speaking up on their own, and quiet time.
Page {
    id: page
    readonly property var cb: page.backend

    ScrollPage {
        anchors.fill: parent
        padding: 28
        topPadding: 8
        spacing: Theme.xxl

        PageHeader {
            width: parent.width
            title: "Companions"
            subtitle: "Merope and her big brother Atlas. Both hear the whole conversation."
        }

        Group {
            id: who
            objectName: "companionCards"
            title: "Who you talk to"
            footer: "Say \"Atlas, ...\", \"talk to Merope\" or \"both of you\" to switch by voice. Atlas also runs your code and file jobs."
            SettingRow {
                icon: "chat"
                title: "Answering now"
                subtitle: page.cb && page.cb.active === "both" ? "Merope answers and Atlas adds his take"
                          : "The other one listens and may add a short aside"
                SegmentedControl {
                    objectName: "settingsSwitcher"
                    anchors.verticalCenter: parent.verticalCenter
                    options: page.cb ? page.cb.modes : []
                    value: page.cb ? page.cb.active : "merope"
                    onPicked: (v) => page.cb.setActive(v)
                }
            }
            Repeater {
                model: page.cb ? page.cb.companions : []
                delegate: Item {
                    id: card
                    required property var modelData
                    required property int index
                    width: who.width
                    height: 66
                    Divider { anchors.top: parent.top; inset: Theme.rowPadH; width: parent.width - 2 * Theme.rowPadH }
                    RowLayout {
                        anchors { fill: parent; leftMargin: Theme.rowPadH; rightMargin: Theme.rowPadH }
                        spacing: Theme.md
                        Rectangle {
                            Layout.preferredWidth: 34; Layout.preferredHeight: 34
                            radius: 17
                            color: Qt.alpha(card.modelData.color, 0.12)
                            border.width: page.cb && (page.cb.active === card.modelData.key || page.cb.active === "both") ? 1 : 0
                            border.color: Qt.alpha(card.modelData.color, 0.6)
                            StarMark { anchors.centerIn: parent; size: 20; color: card.modelData.color }
                        }
                        ColumnLayout {
                            Layout.fillWidth: true
                            spacing: 2
                            Row {
                                spacing: 8
                                Text {
                                    id: nameText
                                    text: card.modelData.name
                                    font.family: Theme.font
                                    font.pixelSize: Theme.bodyLarge
                                    font.weight: Font.DemiBold
                                    color: Theme.textPrimary
                                }
                                Text {
                                    text: card.modelData.role
                                    anchors.baseline: nameText.baseline
                                    font.family: Theme.font
                                    font.pixelSize: Theme.small
                                    color: Qt.alpha(card.modelData.color, 0.9)
                                }
                            }
                            Text {
                                Layout.fillWidth: true
                                text: card.modelData.blurb
                                elide: Text.ElideRight
                                font.family: Theme.font
                                font.pixelSize: Theme.small
                                color: Theme.textTertiary
                            }
                        }
                        MenuPicker {
                            objectName: "companionVoice"
                            implicitWidth: 210
                            Layout.alignment: Qt.AlignVCenter
                            options: page.cb ? page.cb.voices : []
                            value: card.modelData.voice
                            onPicked: (v) => page.cb.setVoice(card.modelData.key, v)
                        }
                        IconButton {
                            iconName: "play"; tip: "Hear " + card.modelData.name; size: 30
                            Layout.alignment: Qt.AlignVCenter
                            onClicked: page.cb.preview(card.modelData.key)
                        }
                    }
                }
            }
        }

        Group {
            title: "Personality"
            advanced: true
            SettingRow {
                icon: "bolt"
                title: "Banter"
                subtitle: "How often the one who isn't answering chimes in. Never when you're busy or serious."
                SegmentedControl {
                    objectName: "banterControl"
                    anchors.verticalCenter: parent.verticalCenter
                    options: [{ value: "off", label: "Off" }, { value: "low", label: "Low" }, { value: "normal", label: "Normal" }]
                    value: page.cb ? page.cb.banter : "low"
                    onPicked: (v) => page.cb.setBanter(v)
                }
            }
            ToggleRow {
                icon: "person"
                title: "Match my mood"
                subtitle: "Serious and brief when you are, lighter when you're joking around"
                checked: page.cb ? page.cb.moodAdapt : true
                onToggled: (on) => page.cb.setMoodAdapt(on)
            }
            SettingRow {
                visible: page.cb ? page.cb.moodAdapt : false
                icon: "eye"
                title: "Your mood right now"
                subtitle: "From how you talk; it fades after a while"
                Chip {
                    anchors.verticalCenter: parent.verticalCenter
                    text: page.cb ? page.cb.mood : "Neutral"
                    dot: true
                }
            }
        }

        Group {
            title: "Speaking up on their own"
            footer: "A short check-in now and then while you're at your PC. Never while you type, in calls, in full-screen apps or with Focus assist on."
            ToggleRow {
                objectName: "chatterToggle"
                icon: "volume"
                title: "Let them start a conversation"
                subtitle: "One of them says something light or useful from what they know about you"
                checked: page.cb ? page.cb.chatter : true
                onToggled: (on) => page.cb.setChatter(on)
            }
            SettingRow {
                enabled: page.cb ? page.cb.chatter : true
                icon: "clock"
                title: "How often"
                subtitle: "How long they wait between starting a chat on their own"
                MenuPicker {
                    anchors.verticalCenter: parent.verticalCenter
                    implicitWidth: 230
                    options: page.cb ? page.cb.frequencies : []
                    value: page.cb ? page.cb.chatterEvery : "normal"
                    onPicked: (v) => page.cb.setChatterEvery(v)
                }
            }
            SettingRow {
                objectName: "quietRow"
                icon: "pause"
                title: page.cb && page.cb.quiet ? page.cb.quietText : "Quiet time"
                subtitle: page.cb && page.cb.quiet ? "No chatter, asides or morning ideas until then. Answers still come when you ask."
                          : "Or just say \"shut up for an hour\" or \"quiet until tomorrow\""
                GelButton {
                    visible: page.cb ? !page.cb.quiet : true
                    anchors.verticalCenter: parent.verticalCenter
                    text: "Quiet for 1 hour"; small: true; variant: "secondary"
                    onClicked: page.cb.quietFor(60)
                }
                GelButton {
                    visible: page.cb ? page.cb.quiet : false
                    anchors.verticalCenter: parent.verticalCenter
                    text: "Talk again"; small: true; variant: "secondary"
                    onClicked: page.cb.talkAgain()
                }
            }
        }
    }
}
