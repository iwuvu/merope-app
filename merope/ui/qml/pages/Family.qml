import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import ".."
import "../components"

// Family: Merope, Atlas and the sisters as merope/soul keeps them (merope/ui/family_backend.py). A card per member
// (how she feels, feeling bars, what she's thinking, her voice, hear / let her speak / diary), the family room, the
// Claude plan usage, and settings (on/off, crosstalk, how often they may speak first).
Page {
    id: page
    readonly property var fb: page.backend

    component SectionTitle: Text {
        font.family: Theme.font
        font.pixelSize: Theme.small
        font.weight: Font.DemiBold
        font.letterSpacing: 0.2
        color: Theme.textTertiary
        leftPadding: 4
    }
    component Bar: Item {
        property string label: ""
        property real value: 0
        property color tint: Theme.starlight
        implicitHeight: 16
        Text {
            id: lab
            width: 70
            anchors.verticalCenter: parent.verticalCenter
            text: parent.label
            font.family: Theme.font
            font.pixelSize: Theme.small - 1
            color: Theme.textTertiary
        }
        Rectangle {
            id: track
            anchors { left: lab.right; right: parent.right; verticalCenter: parent.verticalCenter }
            height: 5
            radius: 2.5
            color: "#1A2050"
            Rectangle {
                width: track.width * Math.max(0.02, Math.min(1, parent.parent.value))
                height: parent.height
                radius: 2.5
                color: parent.parent.tint
                opacity: 0.85
                Behavior on width { NumberAnimation { duration: Theme.dur(Theme.normal); easing.type: Easing.OutCubic } }
            }
        }
    }
    component UsageBar: Item {
        property string label: ""
        property real used: 0
        property string resets: ""
        implicitHeight: 34
        Text {
            id: ul
            anchors { left: parent.left; top: parent.top }
            text: parent.label + "  " + Math.round(parent.used * 100) + "%"
                  + (parent.resets !== "" ? "  ·  resets " + parent.resets : "")
            font.family: Theme.font
            font.pixelSize: Theme.small
            color: Theme.textSecondary
        }
        Rectangle {
            id: utrack
            anchors { left: parent.left; right: parent.right; top: ul.bottom; topMargin: 6 }
            height: 6
            radius: 3
            color: "#1A2050"
            Rectangle {
                width: utrack.width * Math.max(0.01, Math.min(1, parent.parent.used))
                height: parent.height
                radius: 3
                color: parent.parent.used >= 0.9 ? Theme.tone("danger") : parent.parent.used >= 0.75 ? Theme.tone("warning")
                                                                                                   : Theme.tone("success")
            }
        }
    }

    ScrollPage {
        anchors.fill: parent
        spacing: Theme.xl

        PageHeader {
            width: parent.width
            title: "Family"
            subtitle: "Merope, Atlas and the sisters: how they feel, what they think, what they said"
            chip: page.fb && page.fb.available ? page.fb.spokenToday + " / " + page.fb.budget + " spoke first today" : ""
            chipTone: "accent"
            Row {
                anchors.verticalCenter: parent.verticalCenter
                spacing: Theme.sm
                Text {
                    anchors.verticalCenter: parent.verticalCenter
                    text: page.fb && page.fb.enabled ? "Alive" : "Paused"
                    font.family: Theme.font
                    font.pixelSize: Theme.small
                    color: Theme.textSecondary
                }
                StarSwitch {
                    objectName: "familyToggle"
                    anchors.verticalCenter: parent.verticalCenter
                    checked: page.fb ? page.fb.enabled : true
                    onToggled: page.fb.setEnabled(checked)
                }
            }
        }

        Text {
            visible: !(page.fb && page.fb.available)
            width: parent.width
            text: "The family's inner life isn't running (the soul plugin didn't load)."
            font.family: Theme.font
            font.pixelSize: Theme.body
            color: Theme.textSecondary
            wrapMode: Text.WordWrap
        }

        // ---- members
        SectionTitle { text: "MEMBERS"; visible: page.fb && page.fb.available }
        Flow {
            id: grid
            width: parent.width
            spacing: Theme.md
            readonly property int cols: width > 980 ? 3 : width > 640 ? 2 : 1
            readonly property real cardW: (width - (cols - 1) * spacing) / cols
            Repeater {
                model: page.fb ? page.fb.members : []
                delegate: Card {
                    id: card
                    required property var modelData
                    width: grid.cardW
                    padding: Theme.lg
                    implicitHeight: col.implicitHeight + 2 * padding
                    tone: page.fb && page.fb.diaryKey === modelData.key ? "accent" : ""
                    Column {
                        id: col
                        width: card.width - 2 * card.padding
                        spacing: 10
                        Row {
                            spacing: Theme.md
                            width: parent.width
                            StarMark {
                                size: 26
                                color: card.modelData.color
                                twinkle: card.modelData.busy || card.modelData.urge > 0.5
                                anchors.verticalCenter: parent.verticalCenter
                            }
                            Column {
                                width: parent.width - 40
                                spacing: 2
                                Text {
                                    text: card.modelData.name
                                    font.family: Theme.font
                                    font.pixelSize: Theme.bodyLarge
                                    font.weight: Font.DemiBold
                                    color: Theme.textPrimary
                                }
                                Text {
                                    width: parent.width
                                    text: card.modelData.role
                                    font.family: Theme.font
                                    font.pixelSize: Theme.small
                                    color: Theme.textTertiary
                                    elide: Text.ElideRight
                                }
                            }
                        }
                        Row {
                            spacing: Theme.sm
                            Chip { text: card.modelData.feeling; dot: true; tone: "accent"; small: true }
                            Chip {
                                visible: card.modelData.spokeToday > 0
                                text: card.modelData.spokeToday + "× today"
                                tone: "neutral"; small: true
                            }
                        }
                        Repeater {
                            model: card.modelData.bars
                            delegate: Bar {
                                required property var modelData
                                width: col.width
                                label: modelData.label
                                value: modelData.value
                                tint: modelData.key === "annoyance" ? Theme.tone("warning")
                                    : modelData.key === "worry" ? "#B9AAE3" : card.modelData.color
                            }
                        }
                        Text {
                            visible: card.modelData.thought !== ""
                            width: col.width
                            text: "Thinking: " + card.modelData.thought
                            font.family: Theme.font
                            font.pixelSize: Theme.small
                            font.italic: true
                            color: Theme.textSecondary
                            wrapMode: Text.WordWrap
                        }
                        Text {
                            width: col.width
                            text: "Voice: " + card.modelData.voice
                                  + (card.modelData.lastSpoke !== "" ? "  ·  spoke first " + card.modelData.lastSpoke : "")
                            font.family: Theme.font
                            font.pixelSize: Theme.small - 1
                            color: Theme.textTertiary
                            wrapMode: Text.WordWrap
                        }
                        Row {
                            spacing: Theme.sm
                            GelButton {
                                small: true; variant: "secondary"; iconName: "volume"; text: "Hear"
                                onClicked: page.fb.hear(card.modelData.key)
                            }
                            GelButton {
                                small: true; variant: "secondary"; iconName: "chat"
                                text: card.modelData.busy ? "Thinking..." : "Let " + card.modelData.pronoun + " speak"
                                busy: card.modelData.busy
                                enabled: !card.modelData.busy
                                onClicked: page.fb.talk(card.modelData.key)
                            }
                            GelButton {
                                small: true; variant: "ghost"; iconName: "memory"
                                text: page.fb && page.fb.diaryKey === card.modelData.key ? "Close diary" : "Diary"
                                onClicked: page.fb.openDiary(card.modelData.key)
                            }
                        }
                        Rectangle {
                            visible: page.fb && page.fb.diaryKey === card.modelData.key
                            width: col.width
                            height: visible ? diaryText.implicitHeight + 24 : 0
                            radius: Theme.radiusSmall
                            color: Theme.sunken
                            Text {
                                id: diaryText
                                anchors { left: parent.left; right: parent.right; top: parent.top; margins: 12 }
                                text: page.fb ? page.fb.diaryText : ""
                                font.family: Theme.font
                                font.pixelSize: Theme.small
                                color: Theme.textSecondary
                                wrapMode: Text.WordWrap
                                lineHeight: 1.2
                            }
                        }
                    }
                }
            }
        }

        // ---- family room
        SectionTitle { text: "FAMILY ROOM"; visible: page.fb && page.fb.available }
        Card {
            visible: page.fb && page.fb.available
            width: parent.width
            padding: Theme.lg
            implicitHeight: roomCol.implicitHeight + 2 * padding
            Column {
                id: roomCol
                width: parent.width
                spacing: 8
                Text {
                    visible: page.fb && page.fb.room.length === 0
                    width: parent.width
                    text: "Quiet so far. They talk among themselves now and then, when they have something on their minds."
                    font.family: Theme.font
                    font.pixelSize: Theme.small
                    color: Theme.textTertiary
                    wrapMode: Text.WordWrap
                }
                Repeater {
                    model: page.fb ? page.fb.room : []
                    delegate: Row {
                        required property var modelData
                        width: roomCol.width
                        spacing: Theme.md
                        Text {
                            width: 70
                            text: modelData.time
                            font.family: Theme.font
                            font.pixelSize: Theme.small - 1
                            color: Theme.textTertiary
                        }
                        Text {
                            width: 80
                            text: modelData.who
                            font.family: Theme.font
                            font.pixelSize: Theme.small
                            font.weight: Font.DemiBold
                            color: modelData.color
                        }
                        Text {
                            width: roomCol.width - 150 - 2 * Theme.md
                            text: modelData.text
                            font.family: Theme.font
                            font.pixelSize: Theme.small
                            color: Theme.textSecondary
                            wrapMode: Text.WordWrap
                        }
                    }
                }
            }
        }

        // ---- usage
        Group {
            visible: page.fb && page.fb.available
            title: "Claude usage"
            footer: page.fb && page.fb.hasUsage
                    ? "Celaeno tells you at 50, 75 and 90% of the 5-hour window. Above 85% the family stops its own background chatter."
                    : "Numbers appear after the next Claude reply."
            Item {
                width: parent ? parent.width : 400
                implicitHeight: usageCol.implicitHeight + 2 * Theme.rowPadV
                Column {
                    id: usageCol
                    anchors { left: parent.left; right: parent.right; top: parent.top
                              leftMargin: Theme.rowPadH; rightMargin: Theme.rowPadH; topMargin: Theme.rowPadV }
                    spacing: 12
                    UsageBar {
                        width: parent.width
                        label: "5-hour window"
                        used: page.fb ? page.fb.fiveUsed : 0
                        resets: page.fb ? page.fb.fiveResets : ""
                    }
                    UsageBar {
                        width: parent.width
                        label: "This week"
                        used: page.fb ? page.fb.weekUsed : 0
                        resets: page.fb ? page.fb.weekResets : ""
                    }
                }
            }
        }

        // ---- settings
        Group {
            visible: page.fb && page.fb.available
            title: "How they behave"
            footer: "Whatever they feel, they always do what you ask, fully. Feelings only change how they say it."
            ToggleRow {
                icon: "chat"
                title: "Family chime-ins"
                subtitle: "Family only speaks when I spawn them as subagents"
                checked: page.fb ? page.fb.silentFamily : true
                onToggled: (on) => page.fb.setSilentFamily(on)
            }
            SettingRow {
                icon: "chat"
                title: "Talking among themselves"
                subtitle: "Quick back-and-forth between sisters in a reply"
                SegmentedControl {
                    anchors.verticalCenter: parent.verticalCenter
                    options: page.fb ? page.fb.crosstalkOptions : []
                    value: page.fb ? page.fb.crosstalk : "auto"
                    onPicked: (v) => page.fb.setCrosstalk(v)
                }
            }
            SettingRow {
                icon: "clock"
                title: "Speaking first"
                subtitle: "How many times a day the family may start talking to you (never in calls, full-screen or quiet hours)"
                MenuPicker {
                    anchors.verticalCenter: parent.verticalCenter
                    implicitWidth: 150
                    options: page.fb ? page.fb.budgetOptions : []
                    value: page.fb ? page.fb.budget : 10
                    onPicked: (v) => page.fb.setBudget(v)
                }
            }
        }
    }
}
