import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import ".."
import "../components"

// Memory: what Merope knows about the user (merope/ui/memory_backend.py over MemoryStore + merope/learn.py; live
// through their listeners). Profile (editable), answer style (chips + reset), the four-question interview,
// recently learned (undo), memories filtered by source (told / learned / from jobs) with search, edit and forget,
// pause learning, forget everything (inline confirmation). Two-tier memory adds: suggestions waiting for the user's
// OK, undo last change, standing instructions, and importing from another assistant (collapsed).
Page {
    id: page
    readonly property var mb: page.backend
    readonly property int total: mb ? mb.total : 0
    readonly property int shown: mb ? mb.items.count : 0
    readonly property var counts: mb ? mb.counts : ({})
    readonly property var iv: mb ? mb.interview : ({})
    readonly property bool learning: mb ? mb.learning : false
    property bool confirmClear: false
    property string note: ""
    property string noteTone: "info"
    property string editingId: ""

    function addMemory() {
        if (!page.mb) return
        const r = page.mb.add(addField.text)
        page.note = r.message
        page.noteTone = r.ok ? "success" : "danger"
        if (r.ok) { addField.text = ""; noteTimer.restart() }
    }
    Timer { id: noteTimer; interval: 3500; onTriggered: page.note = "" }

    component SectionTitle: Text {
        font.family: Theme.font
        font.pixelSize: Theme.small
        font.weight: Font.DemiBold
        font.letterSpacing: 0.2
        color: Theme.textTertiary
        leftPadding: 4
    }
    component Caption: Text {
        font.family: Theme.font
        font.pixelSize: Theme.small
        color: Theme.textTertiary
        wrapMode: Text.WordWrap
        lineHeight: 1.15
    }

    ScrollPage {
        id: scroller
        anchors.fill: parent
        spacing: Theme.xl

        PageHeader {
            width: parent.width
            title: "Memory"
            subtitle: "What Merope knows about you, sent with a question when it helps"
            chip: page.total > 0 ? page.total + (page.total === 1 ? " memory" : " memories") : ""
            chipTone: "accent"
            Row {
                anchors.verticalCenter: parent.verticalCenter
                spacing: Theme.sm
                PillButton {
                    text: page.learning ? "Pause learning" : "Resume learning"
                    iconName: page.learning ? "pause" : "play"
                    small: true
                    onClicked: page.mb.setLearning(!page.learning)
                }
                GelButton {
                    visible: !page.confirmClear
                    text: "Forget everything"
                    small: true
                    variant: "ghost"
                    iconName: "delete"
                    onClicked: page.confirmClear = true
                }
            }
        }

        // ---- forget-everything confirmation (inline, no dialog)
        Rectangle {
            visible: page.confirmClear
            width: parent.width
            height: 56
            radius: Theme.radius
            color: Qt.alpha(Theme.danger, 0.08)
            border.width: 1
            border.color: Qt.alpha(Theme.danger, 0.35)
            RowLayout {
                anchors { fill: parent; leftMargin: 16; rightMargin: 10 }
                spacing: Theme.sm
                Glyph { name: "warning"; size: 15; color: Theme.danger }
                Text {
                    Layout.fillWidth: true
                    text: "Forget all " + page.total + (page.total === 1 ? " memory" : " memories") + ", your profile and answer style? This can't be undone."
                    elide: Text.ElideRight
                    font.family: Theme.font
                    font.pixelSize: Theme.body
                    color: Theme.textPrimary
                }
                GelButton { text: "Keep them"; small: true; variant: "ghost"; onClicked: page.confirmClear = false }
                GelButton {
                    text: "Forget everything"; small: true; variant: "danger"
                    onClicked: { page.confirmClear = false; page.mb.clear(); Merope.toast("Memory cleared", "info") }
                }
            }
        }

        // ---- learning status
        Rectangle {
            width: parent.width
            height: statusRow.implicitHeight + 18
            radius: Theme.radius
            color: page.learning ? Qt.alpha(Theme.starlight, 0.06) : Qt.alpha(Theme.warning, 0.07)
            border.width: 1
            border.color: page.learning ? Qt.alpha(Theme.starlight, 0.18) : Qt.alpha(Theme.warning, 0.3)
            RowLayout {
                id: statusRow
                anchors { left: parent.left; right: parent.right; verticalCenter: parent.verticalCenter; leftMargin: 14; rightMargin: 12 }
                spacing: Theme.md
                StarMark { size: 12; twinkle: page.learning; opacity: page.learning ? 1 : 0.5 }
                Text {
                    Layout.fillWidth: true
                    text: page.mb ? page.mb.learnNote : ""
                    wrapMode: Text.WordWrap
                    font.family: Theme.font
                    font.pixelSize: Theme.body
                    color: Theme.textSecondary
                }
                Text { text: "Sensitive topics"; font.family: Theme.font; font.pixelSize: Theme.small; color: Theme.textTertiary }
                StarSwitch {
                    id: sensSwitch
                    checked: page.mb ? page.mb.learnSensitive : false
                    enabled: page.learning
                    onToggled: page.mb.setLearnSensitive(sensSwitch.checked)
                    ToolTip.visible: hovered
                    ToolTip.text: "Also learn health and money details on its own. Passwords and card numbers are never learned."
                }
            }
        }

        // ---- suggestions waiting for the user's OK (nightly tidy, imports; merope/memory_tidy.py) + undo
        Column {
            width: parent.width
            spacing: Theme.sm
            visible: page.mb && page.mb.tiered && (page.mb.proposals.length > 0 || page.mb.lastChange !== "")
            RowLayout {
                width: parent.width
                SectionTitle {
                    Layout.fillWidth: true
                    text: page.mb && page.mb.proposals.length > 0 ? "Waiting for your OK (" + page.mb.proposals.length + ")" : "Last change"
                }
                GelButton {
                    visible: page.mb && page.mb.lastChange !== ""
                    text: "Undo last change"
                    small: true
                    variant: "ghost"
                    iconName: "refresh"
                    onClicked: Merope.toast(page.mb.undoLast(), "info")
                    ToolTip.visible: hovered
                    ToolTip.text: page.mb ? "Last change: " + page.mb.lastChange : ""
                }
            }
            Rectangle {
                visible: page.mb && page.mb.proposals.length > 0
                width: parent.width
                height: propCol.implicitHeight
                radius: Theme.radius
                color: Theme.card
                border.width: 1
                border.color: Theme.borderSubtle
                Column {
                    id: propCol
                    width: parent.width
                    Repeater {
                        model: page.mb ? page.mb.proposals : []
                        delegate: Item {
                            id: qrow
                            required property var modelData
                            required property int index
                            width: propCol.width
                            height: Math.max(48, qtext.implicitHeight + 22)
                            Divider { visible: qrow.index > 0; anchors { left: parent.left; right: parent.right; top: parent.top; leftMargin: 14; rightMargin: 14 } }
                            RowLayout {
                                anchors { fill: parent; leftMargin: 16; rightMargin: 10 }
                                spacing: Theme.md
                                Glyph { name: qrow.modelData.source === "import" ? "add" : "edit"; size: 13; color: Theme.starlight }
                                Text {
                                    id: qtext
                                    Layout.fillWidth: true
                                    text: qrow.modelData.summary
                                    wrapMode: Text.WordWrap
                                    font.family: Theme.font; font.pixelSize: Theme.body
                                    color: Theme.textPrimary
                                }
                                GelButton { text: "Approve"; small: true; onClicked: page.mb.approve(qrow.modelData.id) }
                                GelButton { text: "Reject"; small: true; variant: "ghost"; onClicked: page.mb.reject(qrow.modelData.id) }
                            }
                        }
                    }
                }
            }
            Caption {
                visible: page.mb && page.mb.proposals.length > 0
                width: parent.width
                text: "Merope tidies her memory once a night and never changes it on her own. Or say “walk me through them”."
            }
        }

        // ---- interview (four quick questions)
        Card {
            id: ivCard
            visible: page.iv.active === true
            width: parent.width
            tone: "accent"
            padding: Theme.lg
            Column {
                width: parent.width
                spacing: Theme.md
                RowLayout {
                    width: parent.width
                    Text {
                        Layout.fillWidth: true
                        text: "Question " + ((page.iv.step || 0) + 1) + " of " + (page.iv.count || 4)
                        font.family: Theme.font; font.pixelSize: Theme.small; font.weight: Font.DemiBold
                        color: Theme.starlight
                    }
                    ProgressDots { count: page.iv.count || 4; current: page.iv.step || 0 }
                }
                Text {
                    width: parent.width
                    text: page.iv.question || ""
                    wrapMode: Text.WordWrap
                    font.family: Theme.fontDisplay; font.pixelSize: Theme.heading + 2; font.weight: Font.DemiBold
                    color: Theme.textPrimary
                }
                Caption {
                    visible: page.iv.mode === "voice"
                    width: parent.width
                    text: "Hold " + (Merope.hotkeys && Merope.hotkeys.push_to_talk ? Merope.hotkeys.push_to_talk : "the talk key") + " and answer out loud, or type it here."
                }
                RowLayout {
                    width: parent.width
                    spacing: Theme.sm
                    InputField {
                        id: ivField
                        Layout.fillWidth: true
                        placeholderText: page.iv.hint || ""
                        maximumLength: 200
                        onAccepted: { page.mb.answerInterview(text); text = "" }
                    }
                    GelButton { text: "Next"; enabled: ivField.text.trim().length >= 2; onClicked: { page.mb.answerInterview(ivField.text); ivField.text = "" } }
                    GelButton { text: "Skip"; variant: "ghost"; onClicked: { page.mb.answerInterview(""); ivField.text = "" } }
                    IconButton { iconName: "close"; tip: "Stop"; size: 30; onClicked: page.mb.stopInterview() }
                }
            }
        }

        // ---- profile
        Column {
            width: parent.width
            spacing: Theme.sm
            RowLayout {
                width: parent.width
                SectionTitle { Layout.fillWidth: true; text: "About you" }
                PillButton {
                    visible: !page.iv.active
                    text: "Tell me about yourself"
                    iconName: "person"
                    small: true
                    onClicked: page.mb.startInterview("typed")
                }
                PillButton {
                    visible: !page.iv.active
                    text: "Ask me out loud"
                    iconName: "mic"
                    small: true
                    onClicked: page.mb.startInterview("voice")
                }
            }
            Rectangle {
                width: parent.width
                height: profCol.implicitHeight
                radius: Theme.radius
                color: Theme.card
                border.width: 1
                border.color: Theme.borderSubtle
                Column {
                    id: profCol
                    width: parent.width
                    Repeater {
                        model: page.mb ? page.mb.profile : []
                        delegate: Item {
                            id: prow
                            required property var modelData
                            required property int index
                            width: profCol.width
                            height: 52
                            Divider { visible: prow.index > 0; anchors { left: parent.left; right: parent.right; top: parent.top; leftMargin: 14; rightMargin: 14 } }
                            RowLayout {
                                anchors { fill: parent; leftMargin: 16; rightMargin: 10 }
                                spacing: Theme.md
                                Text {
                                    Layout.preferredWidth: 92
                                    text: prow.modelData.label
                                    font.family: Theme.font; font.pixelSize: Theme.body; font.weight: Font.DemiBold
                                    color: Theme.textSecondary
                                }
                                InputField {
                                    id: pfield
                                    Layout.fillWidth: true
                                    text: prow.modelData.value
                                    placeholderText: prow.modelData.hint
                                    maximumLength: 220
                                    onEditingFinished: if (page.mb && text !== prow.modelData.value) page.mb.setProfile(prow.modelData.key, text)
                                    onTextChanged: if (!activeFocus) cursorPosition = 0
                                    onActiveFocusChanged: if (!activeFocus) cursorPosition = 0
                                }
                                Chip {
                                    visible: !prow.modelData.edited && prow.modelData.value !== ""
                                    text: "from memories"
                                    small: true
                                }
                                IconButton {
                                    visible: prow.modelData.edited
                                    iconName: "refresh"
                                    tip: page.mb && page.mb.tiered ? "Clear" : "Back to automatic"
                                    size: 28
                                    onClicked: page.mb.resetProfile(prow.modelData.key)
                                }
                            }
                        }
                    }
                }
            }
            Caption {
                width: parent.width
                text: page.mb && page.mb.tiered
                      ? "Always with Merope, kept short. She only changes it when you do, or when you approve a suggestion."
                      : "Sent with each question as a short profile. Edit a line to correct it; your wording wins over what Merope picked up."
            }
            // standing instructions (two-tier profile)
            Column {
                visible: page.mb && page.mb.tiered
                width: parent.width
                spacing: Theme.sm
                topPadding: Theme.sm
                SectionTitle { text: "Standing instructions" }
                Repeater {
                    model: page.mb ? page.mb.instructions : []
                    delegate: RowLayout {
                        id: irow
                        required property var modelData
                        required property int index
                        width: parent ? parent.width : 0
                        spacing: Theme.sm
                        Text {
                            Layout.fillWidth: true
                            text: irow.modelData
                            wrapMode: Text.WordWrap
                            font.family: Theme.font; font.pixelSize: Theme.body
                            color: Theme.textPrimary
                            leftPadding: 4
                        }
                        IconButton { iconName: "close"; tip: "Remove"; size: 24; onClicked: page.mb.removeInstruction(irow.index) }
                    }
                }
                InputField {
                    id: insField
                    width: parent.width
                    placeholderText: "Add one, like “Always use metric units”"
                    maximumLength: 200
                    onAccepted: {
                        const r = page.mb.addInstruction(text)
                        if (r.ok) text = ""
                        else Merope.toast(r.message, "danger")
                    }
                }
            }
        }

        // ---- answer style
        Column {
            width: parent.width
            spacing: Theme.sm
            RowLayout {
                width: parent.width
                SectionTitle { Layout.fillWidth: true; text: "Answer style" }
                GelButton {
                    visible: page.mb && page.mb.styleChips.length > 0
                    text: "Reset"
                    small: true
                    variant: "ghost"
                    iconName: "refresh"
                    onClicked: { page.mb.resetStyle(); Merope.toast("Answer style reset", "info") }
                }
            }
            Flow {
                width: parent.width
                spacing: Theme.sm
                visible: page.mb && page.mb.styleChips.length > 0
                Repeater {
                    model: page.mb ? page.mb.styleChips : []
                    delegate: Rectangle {
                        id: chipItem
                        required property var modelData
                        height: 30
                        width: chipRow.implicitWidth + 12
                        radius: 15
                        color: Qt.alpha(Theme.starlight, 0.1)
                        border.width: 1
                        border.color: Qt.alpha(Theme.starlight, 0.3)
                        Row {
                            id: chipRow
                            anchors { left: parent.left; leftMargin: 12; verticalCenter: parent.verticalCenter }
                            spacing: 6
                            Text {
                                anchors.verticalCenter: parent.verticalCenter
                                text: chipItem.modelData.label
                                font.family: Theme.font; font.pixelSize: Theme.body
                                color: Theme.textPrimary
                            }
                            Text {
                                anchors.verticalCenter: parent.verticalCenter
                                text: chipItem.modelData.origin === "noticed" ? "noticed" : "you said"
                                font.family: Theme.font; font.pixelSize: Theme.caption
                                color: Theme.textTertiary
                            }
                            IconButton {
                                anchors.verticalCenter: parent.verticalCenter
                                iconName: "close"; tip: "Remove"; size: 22
                                onClicked: page.mb.removeStyle(chipItem.modelData.dim)
                            }
                        }
                    }
                }
            }
            Caption {
                width: parent.width
                text: page.mb && page.mb.styleChips.length > 0
                      ? "Added to every answer as one short line. Change it by saying so, like “more detail”."
                      : "Say things like “shorter”, “no bullet points” or “talk slower” and Merope keeps answering that way."
            }
        }

        // ---- her journal (merope/journal.py): private, written on this computer, never sent anywhere
        Column {
            width: parent.width
            spacing: Theme.sm
            visible: page.mb && page.mb.journalAvailable
            RowLayout {
                width: parent.width
                SectionTitle { Layout.fillWidth: true; text: "Her journal" }
                Text { text: "Write it"; font.family: Theme.font; font.pixelSize: Theme.small; color: Theme.textTertiary }
                StarSwitch {
                    id: journalSwitch
                    checked: page.mb ? page.mb.journalOn : true
                    onToggled: page.mb.setJournalOn(journalSwitch.checked)
                    ToolTip.visible: hovered
                    ToolTip.text: "A few lines at the end of each day: what you did together, what went wrong, what she'll do differently. Private: it stays on this computer."
                }
            }
            Text {
                visible: page.mb && page.mb.journal.length === 0
                width: parent.width
                wrapMode: Text.WordWrap
                font.family: Theme.font; font.pixelSize: Theme.small
                color: Theme.textTertiary
                text: page.mb && page.mb.journalOn
                      ? "Nothing yet. She writes a page at the end of a day you worked together. Ask “what did you write in your journal today?”"
                      : "The journal is off."
            }
            Repeater {
                model: page.mb ? page.mb.journal : []
                delegate: Rectangle {
                    id: jrow
                    required property var modelData
                    width: parent ? parent.width : 0
                    height: jcol.implicitHeight + 20
                    radius: Theme.radius
                    color: Theme.card
                    border.width: 1
                    border.color: Theme.borderSubtle
                    Column {
                        id: jcol
                        anchors { left: parent.left; right: parent.right; top: parent.top; margins: 10; leftMargin: 16 }
                        spacing: 4
                        Text {
                            text: jrow.modelData.day
                            font.family: Theme.font; font.pixelSize: Theme.caption
                            color: Theme.textTertiary
                        }
                        Text {
                            width: parent.width
                            text: jrow.modelData.text
                            wrapMode: Text.WordWrap
                            font.family: Theme.font; font.pixelSize: Theme.body
                            color: Theme.textPrimary
                        }
                    }
                }
            }
        }

        // ---- recently learned
        Column {
            width: parent.width
            spacing: Theme.sm
            visible: page.mb && page.mb.feed.length > 0
            SectionTitle { text: "Recently learned" }
            Rectangle {
                width: parent.width
                height: feedCol.implicitHeight
                radius: Theme.radius
                color: Theme.card
                border.width: 1
                border.color: Theme.borderSubtle
                Column {
                    id: feedCol
                    width: parent.width
                    Repeater {
                        model: page.mb ? page.mb.feed : []
                        delegate: Item {
                            id: frow
                            required property var modelData
                            required property int index
                            width: feedCol.width
                            height: Math.max(44, ftext.implicitHeight + 20)
                            Divider { visible: frow.index > 0; anchors { left: parent.left; right: parent.right; top: parent.top; leftMargin: 14; rightMargin: 14 } }
                            RowLayout {
                                anchors { fill: parent; leftMargin: 16; rightMargin: 10 }
                                spacing: Theme.md
                                Glyph { name: frow.modelData.merged ? "edit" : "add"; size: 13; color: Theme.starlight }
                                Text {
                                    id: ftext
                                    Layout.fillWidth: true
                                    text: frow.modelData.text
                                    wrapMode: Text.WordWrap
                                    font.family: Theme.font; font.pixelSize: Theme.body
                                    color: Theme.textPrimary
                                }
                                Text {
                                    text: (frow.modelData.merged ? "Updated " : "") + frow.modelData.when
                                    font.family: Theme.font; font.pixelSize: Theme.caption
                                    color: Theme.textTertiary
                                }
                                GelButton {
                                    text: "Undo"; small: true; variant: "ghost"
                                    onClicked: page.mb.undo(frow.modelData.id)
                                }
                            }
                        }
                    }
                }
            }
        }

        // ---- bring memories from another assistant (collapsed until opened)
        Column {
            id: importBox
            visible: page.mb && page.mb.tiered
            width: parent.width
            spacing: Theme.sm
            property bool open: false
            RowLayout {
                width: parent.width
                SectionTitle { Layout.fillWidth: true; text: "Bring memories from another assistant" }
                GelButton {
                    text: importBox.open ? "Hide" : "Show"
                    small: true
                    variant: "ghost"
                    onClicked: importBox.open = !importBox.open
                }
            }
            Column {
                visible: importBox.open
                width: parent.width
                spacing: Theme.sm
                Caption {
                    width: parent.width
                    text: "1. Copy the prompt and paste it into your other assistant. 2. Paste its answer here. Each fact waits for your OK; passwords and keys are never kept."
                }
                GelButton {
                    text: "Copy the prompt"
                    small: true
                    iconName: "copy"
                    onClicked: Merope.toast(page.mb.copyExportPrompt() ? "Prompt copied" : "Couldn't copy it", "info")
                }
                Rectangle {
                    width: parent.width
                    height: 120
                    radius: Theme.radius
                    color: Theme.card
                    border.width: 1
                    border.color: Theme.borderSubtle
                    ScrollView {
                        anchors { fill: parent; margins: 8 }
                        TextArea {
                            id: importArea
                            placeholderText: "Paste the other assistant's answer here"
                            wrapMode: TextEdit.Wrap
                            font.family: Theme.font
                            font.pixelSize: Theme.body
                            color: Theme.textPrimary
                            placeholderTextColor: Theme.textDisabled
                            background: null
                        }
                    }
                }
                GelButton {
                    text: "Import"
                    small: true
                    enabled: importArea.text.trim().length > 3
                    onClicked: {
                        const r = page.mb.importText(importArea.text)
                        Merope.toast(r.message, r.ok ? "success" : "info")
                        if (r.ok) importArea.text = ""
                    }
                }
            }
        }

        // ---- memories
        Column {
            width: parent.width
            spacing: Theme.md
            RowLayout {
                width: parent.width
                spacing: Theme.sm
                SectionTitle { text: "Memories"; Layout.alignment: Qt.AlignVCenter }
                Item { Layout.fillWidth: true }
                SegmentedControl {
                    small: true
                    value: page.mb ? page.mb.filter : "all"
                    options: [{ value: "all", label: "All " + (page.counts.all || 0) },
                              { value: "told", label: "Told " + (page.counts.told || 0) },
                              { value: "learned", label: "Learned " + (page.counts.learned || 0) },
                              { value: "agent", label: "Agents " + (page.counts.agent || 0) }]
                    onPicked: (v) => page.mb.setFilter(v)
                }
                SearchBox {
                    id: search
                    Layout.preferredWidth: 200
                    placeholderText: "Search memories"
                    onTextChanged: if (page.mb) page.mb.setQuery(text)
                }
            }
            RowLayout {
                width: parent.width
                spacing: Theme.sm
                InputField {
                    id: addField
                    Layout.fillWidth: true
                    leadingIcon: "add"
                    placeholderText: "Something lasting to remember, like “I prefer metric units”"
                    maximumLength: 300
                    onAccepted: page.addMemory()
                    onTextEdited: if (page.noteTone === "danger") page.note = ""
                }
                GelButton { text: "Remember"; enabled: addField.text.trim().length >= 3; onClicked: page.addMemory() }
            }
            Text {
                visible: page.note !== ""
                text: page.note
                font.family: Theme.font
                font.pixelSize: Theme.small
                color: page.noteTone === "danger" ? Theme.danger : Theme.success
                leftPadding: 2
            }

            EmptyState {
                visible: page.total === 0
                width: parent.width
                height: 220
                icon: "memory"
                title: "Nothing remembered yet"
                text: "Tell Merope a lasting fact or preference, answer the four quick questions above, or add one here."
            }
            EmptyState {
                visible: page.total > 0 && page.shown === 0
                width: parent.width
                height: 160
                icon: "search"
                markSize: 26
                title: "No memories match"
                text: "Try fewer or different words, or another filter."
            }

            Column {
                width: parent.width
                spacing: 6
                Repeater {
                    model: page.mb ? page.mb.items : null
                    delegate: Rectangle {
                        id: item
                        required property var model
                        property bool confirm: false
                        readonly property bool editing: page.editingId === item.model.id
                        onEditingChanged: if (editing) { editField.text = item.model.text; editField.forceActiveFocus() }
                        width: parent ? parent.width : 400
                        height: Math.max(56, content.implicitHeight + 24)
                        radius: Theme.radius
                        color: confirm ? Qt.alpha(Theme.danger, 0.07) : (hover.hovered || editing ? Theme.cardHover : Theme.card)
                        border.width: 1
                        border.color: confirm ? Qt.alpha(Theme.danger, 0.3) : (editing ? Qt.alpha(Theme.starlight, 0.4) : Theme.borderSubtle)
                        Behavior on color { ColorAnimation { duration: Theme.dur(Theme.fast) } }
                        HoverHandler { id: hover }
                        RowLayout {
                            id: content
                            anchors { left: parent.left; right: parent.right; verticalCenter: parent.verticalCenter; leftMargin: 14; rightMargin: 10 }
                            spacing: Theme.md
                            StarMark {
                                size: 10; Layout.alignment: Qt.AlignTop; Layout.topMargin: 5
                                color: item.model.source === "learned" ? Theme.violet : (item.model.source === "agent" ? Theme.gold : Theme.starlight)
                                opacity: 0.85
                            }
                            ColumnLayout {
                                Layout.fillWidth: true
                                spacing: 4
                                TextEdit {
                                    visible: !item.editing
                                    Layout.fillWidth: true
                                    text: item.model.text
                                    readOnly: true
                                    selectByMouse: true
                                    wrapMode: TextEdit.Wrap
                                    font.family: Theme.font
                                    font.pixelSize: Theme.bodyLarge
                                    color: Theme.textPrimary
                                    selectionColor: Qt.alpha(Theme.starlight, 0.35)
                                }
                                InputField {
                                    id: editField
                                    visible: item.editing
                                    Layout.fillWidth: true
                                    maximumLength: 300
                                    onAccepted: saveBtn.clicked()
                                    Keys.onEscapePressed: page.editingId = ""
                                }
                                Row {
                                    spacing: Theme.sm
                                    Chip {
                                        text: item.model.sourceLabel
                                        small: true
                                        tone: item.model.source === "learned" ? "violet" : (item.model.source === "agent" ? "gold" : "neutral")
                                    }
                                    Text {
                                        anchors.verticalCenter: parent.verticalCenter
                                        visible: text !== ""
                                        text: item.model.when
                                        font.family: Theme.font
                                        font.pixelSize: Theme.caption
                                        color: Theme.textTertiary
                                    }
                                }
                            }
                            Row {
                                visible: !item.confirm && !item.editing
                                spacing: 2
                                Layout.alignment: Qt.AlignVCenter
                                opacity: hover.hovered ? 1 : 0.55
                                Behavior on opacity { NumberAnimation { duration: Theme.dur(Theme.fast) } }
                                IconButton {
                                    iconName: "edit"; tip: "Edit"; size: 28
                                    onClicked: { editField.text = item.model.text; page.editingId = item.model.id; editField.forceActiveFocus() }
                                }
                                IconButton { iconName: "copy"; tip: "Copy"; size: 28; onClicked: Merope.copy(item.model.text) }
                                IconButton { iconName: "delete"; tip: "Forget"; size: 28; onClicked: item.confirm = true }
                            }
                            Row {
                                visible: item.editing
                                spacing: 6
                                Layout.alignment: Qt.AlignVCenter
                                GelButton {
                                    id: saveBtn
                                    text: "Save"; small: true
                                    enabled: editField.text.trim().length >= 3
                                    onClicked: {
                                        const r = page.mb.edit(item.model.id, editField.text)
                                        if (r.ok) page.editingId = ""
                                        else Merope.toast(r.message, "danger")
                                    }
                                }
                                GelButton { text: "Cancel"; small: true; variant: "ghost"; onClicked: page.editingId = "" }
                            }
                            Row {
                                visible: item.confirm
                                spacing: 6
                                Layout.alignment: Qt.AlignVCenter
                                Text { text: "Forget this?"; anchors.verticalCenter: parent.verticalCenter; font.family: Theme.font; font.pixelSize: Theme.small; color: Theme.textSecondary }
                                GelButton { text: "Forget"; small: true; variant: "danger"; onClicked: page.mb.remove(item.model.id) }
                                GelButton { text: "Keep"; small: true; variant: "ghost"; onClicked: item.confirm = false }
                            }
                        }
                    }
                }
            }
        }
    }
}
