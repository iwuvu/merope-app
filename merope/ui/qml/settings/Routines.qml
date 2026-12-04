import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import ".."
import "../components"

// Settings > Routines: jobs that repeat (merope/ui/jobs_backend.py RoutinesBackend over config `routines`).
// State chips: Running now / Needs your OK / Paused after N failed runs / Last run failed / Next {time} / Off.
Page {
    id: page
    readonly property var rb: page.backend
    readonly property int count: rb ? rb.routines.count : 0
    property bool adding: false
    property string mode: "every"
    property var errors: ({})

    function openForm() {
        page.adding = true
        page.errors = {}
        Qt.callLater(() => titleField.forceActiveFocus())
    }
    function submit() {
        if (!page.rb) return
        const r = page.rb.add(titleField.text, taskArea.text, page.mode, whenField.text)
        page.errors = r.errors || {}
        if (r.ok) {
            titleField.text = ""; taskArea.text = ""; whenField.text = page.mode === "daily" ? "08:00" : "60"
            page.adding = false
            Merope.toast("Routine added. Give it your OK on the card.", "info")
        }
    }

    component NightArea: TextArea {
        id: area
        property string error: ""
        wrapMode: TextEdit.Wrap
        font.family: Theme.font
        font.pixelSize: Theme.body
        color: Theme.textPrimary
        placeholderTextColor: Theme.textDisabled
        selectionColor: Qt.alpha(Theme.starlight, 0.35)
        selectedTextColor: Theme.textPrimary
        selectByMouse: true
        leftPadding: 12; rightPadding: 12; topPadding: 9; bottomPadding: 9
        background: Rectangle {
            radius: Theme.radiusSmall
            color: Theme.sunken
            border.width: area.activeFocus ? 1.5 : 1
            border.color: area.error !== "" ? Theme.danger : area.activeFocus ? Qt.alpha(Theme.starlight, 0.75) : (area.hovered ? Theme.borderStrong : Theme.border)
        }
    }
    component FieldLabel: Text {
        font.family: Theme.font
        font.pixelSize: Theme.small
        font.weight: Font.DemiBold
        color: Theme.textTertiary
    }
    component ErrorText: Text {
        visible: text !== ""
        font.family: Theme.font
        font.pixelSize: Theme.small
        color: Theme.danger
        wrapMode: Text.WordWrap
    }

    ScrollPage {
        anchors.fill: parent
        padding: 28
        topPadding: 8
        spacing: Theme.xl

        PageHeader {
            width: parent.width
            title: "Routines"
            subtitle: "Jobs that repeat on a schedule"
            GelButton {
                text: "New routine"; iconName: "add"; small: true
                variant: page.adding ? "secondary" : "primary"
                onClicked: page.adding ? (page.adding = false) : page.openForm()
            }
        }

        Alert {
            visible: page.rb !== null && !page.rb.cliFound
            tone: "warning"
            text: "Routines run as background jobs, so they need the Claude Code CLI. You can still set them up now."
            actionText: "Open Agents"
            onAction: Merope.openPage("settings/agents")
        }

        // ---- new routine
        Card {
            visible: page.adding
            width: parent.width
            tone: "accent"
            implicitHeight: form.implicitHeight + 2 * padding
            Column {
                id: form
                width: parent.width
                spacing: Theme.md
                Text {
                    text: "New routine"
                    font.family: Theme.fontDisplay
                    font.pixelSize: Theme.heading
                    font.weight: Font.DemiBold
                    color: Theme.textPrimary
                }
                Column {
                    width: parent.width
                    spacing: 6
                    FieldLabel { text: "Title" }
                    InputField { id: titleField; width: parent.width; placeholderText: "Morning news brief"; maximumLength: 80 }
                }
                Column {
                    width: parent.width
                    spacing: 6
                    FieldLabel { text: "What the job does each time" }
                    NightArea {
                        id: taskArea
                        width: parent.width
                        height: Math.max(64, Math.min(140, implicitHeight))
                        error: page.errors.task || ""
                        placeholderText: "Read three news sites and save the five headlines that matter to me."
                        onTextChanged: if (page.errors.task) page.errors = Object.assign({}, page.errors, { task: "" })
                    }
                    ErrorText { width: parent.width; text: page.errors.task || "" }
                }
                Column {
                    width: parent.width
                    spacing: 6
                    FieldLabel { text: "When" }
                    Row {
                        spacing: Theme.sm
                        SegmentedControl {
                            options: [{ value: "every", label: "Every" }, { value: "daily", label: "Daily at" }]
                            value: page.mode
                            onPicked: (v) => {
                                page.mode = v
                                whenField.text = v === "daily" ? "08:00" : "60"
                                page.errors = Object.assign({}, page.errors, { when: "" })
                            }
                        }
                        InputField {
                            id: whenField
                            width: 96
                            text: "60"
                            horizontalAlignment: TextInput.AlignHCenter
                            inputMethodHints: page.mode === "daily" ? Qt.ImhTime : Qt.ImhDigitsOnly
                            onTextEdited: if (page.errors.when) page.errors = Object.assign({}, page.errors, { when: "" })
                            onAccepted: page.submit()
                            background: Rectangle {
                                radius: Theme.radiusSmall
                                color: Theme.sunken
                                border.width: whenField.activeFocus ? 1.5 : 1
                                border.color: (page.errors.when || "") !== "" ? Theme.danger
                                            : whenField.activeFocus ? Qt.alpha(Theme.starlight, 0.75) : Theme.border
                            }
                        }
                        Text {
                            anchors.verticalCenter: parent.verticalCenter
                            text: page.mode === "daily" ? "24-hour time" : "minutes"
                            font.family: Theme.font
                            font.pixelSize: Theme.body
                            color: Theme.textTertiary
                        }
                    }
                    ErrorText { width: parent.width; text: page.errors.when || "" }
                }
                RowLayout {
                    width: parent.width
                    spacing: Theme.sm
                    Text {
                        Layout.fillWidth: true
                        text: "You'll be asked to OK it once. After that each run starts a job without asking, and it pauses after 3 failed runs in a row."
                        wrapMode: Text.WordWrap
                        font.family: Theme.font
                        font.pixelSize: Theme.small
                        color: Theme.textTertiary
                    }
                    GelButton { text: "Cancel"; variant: "ghost"; onClicked: page.adding = false }
                    GelButton { text: "Add routine"; onClicked: page.submit() }
                }
            }
        }

        // ---- list
        Group {
            visible: page.count > 0
            title: "Your routines"
            footer: "Merope checks every 30 seconds. A routine waits while its last job is still running."
            Repeater {
                model: page.rb ? page.rb.routines : null
                delegate: SettingRow {
                    id: row
                    required property var model
                    property bool confirm: false
                    icon: "routine"
                    title: model.title
                    subtitle: model.when + (model.lastRun !== "" ? "  ·  last run " + model.lastRun : "  ·  hasn't run yet")
                    Chip {
                        visible: !row.confirm
                        anchors.verticalCenter: parent.verticalCenter
                        text: row.model.chip
                        tone: row.model.tone
                        dot: true
                        pulse: row.model.busy
                        small: true
                    }
                    GelButton {
                        visible: !row.model.approved && !row.confirm
                        anchors.verticalCenter: parent.verticalCenter
                        text: "Approve"; small: true; variant: "gold"
                        onClicked: page.rb.approve(row.model.id)
                    }
                    IconButton {
                        visible: row.model.approved && !row.confirm
                        anchors.verticalCenter: parent.verticalCenter
                        iconName: "play"; tip: row.model.busy ? "Running now" : "Run now"; size: 28
                        enabled: !row.model.busy
                        onClicked: page.rb.runNow(row.model.id)
                    }
                    IconButton {
                        visible: row.model.approved && !row.confirm
                        anchors.verticalCenter: parent.verticalCenter
                        iconName: row.model.enabled ? "pause" : "refresh"
                        tip: row.model.enabled ? "Pause" : "Resume"; size: 28
                        onClicked: page.rb.toggle(row.model.id)
                    }
                    IconButton {
                        visible: !row.confirm
                        anchors.verticalCenter: parent.verticalCenter
                        iconName: "delete"; tip: "Delete"; size: 28
                        onClicked: row.confirm = true
                    }
                    Text {
                        visible: row.confirm
                        anchors.verticalCenter: parent.verticalCenter
                        text: "Delete this routine?"
                        font.family: Theme.font; font.pixelSize: Theme.small; color: Theme.textSecondary
                    }
                    GelButton {
                        visible: row.confirm
                        anchors.verticalCenter: parent.verticalCenter
                        text: "Delete"; small: true; variant: "danger"
                        onClicked: page.rb.remove(row.model.id)
                    }
                    GelButton {
                        visible: row.confirm
                        anchors.verticalCenter: parent.verticalCenter
                        text: "Keep"; small: true; variant: "ghost"
                        onClicked: row.confirm = false
                    }
                }
            }
        }

        EmptyState {
            visible: page.count === 0 && !page.adding
            width: parent.width
            height: 260
            icon: "routine"
            title: "No routines yet"
            text: "Ask Merope to do something every morning, or every few hours, and it shows up here."
            PillButton { text: "New routine"; iconName: "add"; onClicked: page.openForm() }
        }
    }
}
