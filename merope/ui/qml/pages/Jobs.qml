import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import ".."
import "../components"

// Jobs: background work that Claude Code runs on the user's Claude plan (merope/ui/jobs_backend.py JobsBackend).
// Left: the job list with state badges (dock colours) and a shimmer while a job works. Right: the selected job
// (progress, question, answer, task), a reply field (answer / follow-up), Stop, Open folder, Archive.
// "New job" opens a composer; starting shows the consent card. args.select picks a job (dock card click).
// Every job is run by a named agent (a small star in its colour, name and role; changeable per job). Failed jobs
// offer Retry; a job past its time limit asks "Keep going?". Today's task ideas sit above the list (Do it / Dismiss).
Page {
    id: page
    readonly property var jb: page.backend
    readonly property var sel: jb ? jb.selected : ({})
    readonly property int jobCount: jb ? jb.jobs.count : 0
    readonly property int ideaCount: jb && jb.ideas ? jb.ideas.count : 0
    property bool composing: false

    onOpenedWith: (a) => {
        if (a && a.select && page.jb) page.jb.select(String(a.select))
        if (a && a.compose) page.openComposer()
    }

    function openComposer() {
        page.composing = true
        Qt.callLater(() => taskArea.forceActiveFocus())
    }
    function startJob() {
        if (!page.jb || taskArea.text.trim() === "") { taskArea.forceActiveFocus(); return }
        page.jb.start(taskArea.text, titleField.text)
        taskArea.text = ""
        titleField.text = ""
        page.composing = false
    }
    function stateColor(s) {
        switch (s) {
        case "Queued": return "#2F7CF6"
        case "Working": case "Done": return "#1ACB4B"
        case "NeedsYou": case "Check": return Theme.gold
        case "Failed": return "#D9543D"
        default: return "#8A8FA8"
        }
    }
    function keyLabel(k) {   // "right ctrl" -> "Right Ctrl"
        return String(k || "right ctrl").split("+").map(p => p.split(" ").map(
            w => (w.length === 1 || /^f\d+$/.test(w)) ? w.toUpperCase() : w.charAt(0).toUpperCase() + w.slice(1)).join(" ")).join("+")
    }

    // ------------------------------------------------------------------ pieces
    component StateBadge: Rectangle {
        id: badge
        property string jobState: ""
        property string label: ""
        property bool small: false
        readonly property color c: page.stateColor(jobState)
        implicitHeight: small ? 20 : 24
        implicitWidth: badgeRow.implicitWidth + (small ? 14 : 18)
        radius: height / 2
        color: Qt.alpha(c, 0.14)
        border.width: 1
        border.color: Qt.alpha(c, 0.36)
        Row {
            id: badgeRow
            anchors.centerIn: parent
            spacing: 6
            Rectangle {
                width: 6; height: 6; radius: 3
                anchors.verticalCenter: parent.verticalCenter
                color: badge.c
                SequentialAnimation on opacity {
                    running: badge.jobState === "Working" && badge.visible && !Theme.reducedMotion
                    loops: Animation.Infinite
                    NumberAnimation { to: 0.35; duration: 700; easing.type: Easing.InOutSine }
                    NumberAnimation { to: 1.0; duration: 700; easing.type: Easing.InOutSine }
                }
            }
            Text {
                text: badge.label
                font.family: Theme.font
                font.pixelSize: badge.small ? Theme.caption : Theme.small
                font.weight: Font.Medium
                color: Qt.lighter(badge.c, badge.jobState === "Stopped" ? 1.25 : 1.3)
                anchors.verticalCenter: parent.verticalCenter
            }
        }
    }

    // A green sweep across its parent while a job works (HeyClicky's working shimmer).
    component Shimmer: Item {
        id: sh
        property bool running: false
        property real strength: 0.10
        clip: true
        visible: running
        Rectangle {
            id: sweep
            width: Math.max(90, sh.width * 0.45)
            height: sh.height
            x: -width
            gradient: Gradient {
                orientation: Gradient.Horizontal
                GradientStop { position: 0; color: Qt.rgba(0.10, 0.80, 0.29, 0) }
                GradientStop { position: 0.5; color: Qt.rgba(0.10, 0.80, 0.29, sh.strength) }
                GradientStop { position: 1; color: Qt.rgba(0.10, 0.80, 0.29, 0) }
            }
            SequentialAnimation on x {
                running: sh.running && sh.visible && !Theme.reducedMotion
                loops: Animation.Infinite
                NumberAnimation { from: -sweep.width; to: sh.width; duration: 1500; easing.type: Easing.InOutQuad }
                PauseAnimation { duration: 400 }
            }
        }
    }

    component SectionLabel: Text {
        font.family: Theme.font
        font.pixelSize: Theme.small
        font.weight: Font.DemiBold
        font.letterSpacing: 0.2
        color: Theme.textTertiary
    }

    component BodyText: TextEdit {
        width: parent ? parent.width : 300
        readOnly: true
        selectByMouse: true
        wrapMode: TextEdit.Wrap
        textFormat: TextEdit.PlainText
        font.family: Theme.font
        font.pixelSize: Theme.bodyLarge
        color: Theme.textSecondary
        selectionColor: Qt.alpha(Theme.starlight, 0.35)
        selectedTextColor: Theme.textPrimary
    }

    component NightArea: TextArea {
        id: area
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
            border.color: area.activeFocus ? Qt.alpha(Theme.starlight, 0.75) : (area.hovered ? Theme.borderStrong : Theme.border)
            Behavior on border.color { ColorAnimation { duration: Theme.dur(Theme.fast) } }
        }
    }

    // ------------------------------------------------------------------ header
    PageHeader {
        id: header
        anchors { left: parent.left; right: parent.right; top: parent.top; leftMargin: Theme.pagePadding; rightMargin: Theme.pagePadding; topMargin: 8 }
        title: "Jobs"
        subtitle: "Background work that runs on your Claude plan"
        chip: page.jb ? page.jb.summary : ""
        chipTone: page.jb ? page.jb.summaryTone : "neutral"
        SegmentedControl {
            small: true
            visible: page.jb !== null && (page.jb.archivedCount > 0 || page.jb.showArchived)
            options: [{ value: false, label: "Active" },
                      { value: true, label: "Archived" + (page.jb && page.jb.archivedCount ? " (" + page.jb.archivedCount + ")" : "") }]
            value: page.jb ? page.jb.showArchived : false
            onPicked: (v) => page.jb.setShowArchived(v)
        }
        GelButton {
            text: "New job"
            iconName: "add"
            variant: page.composing ? "secondary" : "primary"
            enabled: page.jb !== null && page.jb.cliFound
            onClicked: page.composing ? (page.composing = false) : page.openComposer()
        }
    }

    Column {
        id: topArea
        anchors { left: parent.left; right: parent.right; top: header.bottom; leftMargin: Theme.pagePadding; rightMargin: Theme.pagePadding; topMargin: Theme.lg }
        spacing: Theme.md

        Alert {
            visible: page.jb !== null && !page.jb.cliFound
            tone: "warning"
            title: "Jobs need the Claude Code CLI"
            text: "Install Claude Code and sign in with your Claude plan, then restart Merope."
            actionText: "Open Agents settings"
            onAction: Merope.openPage("settings/agents")
        }

        // ---- composer
        Card {
            id: composer
            width: parent.width
            visible: page.composing
            padding: Theme.lg
            tone: "accent"
            implicitHeight: composerCol.implicitHeight + 2 * padding
            Column {
                id: composerCol
                width: parent.width
                spacing: Theme.md
                Text {
                    text: "What should the job do?"
                    font.family: Theme.fontDisplay
                    font.pixelSize: Theme.heading
                    font.weight: Font.DemiBold
                    color: Theme.textPrimary
                }
                NightArea {
                    id: taskArea
                    width: parent.width
                    height: Math.max(76, Math.min(160, implicitHeight))
                    placeholderText: "Research, write, sort files, compare products… It works on its own and tells you when it's done."
                    Keys.onPressed: (e) => {
                        if ((e.key === Qt.Key_Return || e.key === Qt.Key_Enter) && (e.modifiers & Qt.ControlModifier)) { page.startJob(); e.accepted = true }
                        else if (e.key === Qt.Key_Escape) { page.composing = false; e.accepted = true }
                    }
                }
                RowLayout {
                    width: parent.width
                    spacing: Theme.sm
                    InputField {
                        id: titleField
                        Layout.fillWidth: true
                        placeholderText: "Title (optional)"
                        onAccepted: page.startJob()
                    }
                    GelButton { text: "Cancel"; variant: "ghost"; onClicked: page.composing = false }
                    GelButton { text: "Start job"; iconName: "play"; enabled: taskArea.text.trim() !== ""; onClicked: page.startJob() }
                }
                Text {
                    width: parent.width
                    wrapMode: Text.WordWrap
                    text: "You'll see what it can use before it starts. Ctrl+Enter starts it."
                    font.family: Theme.font
                    font.pixelSize: Theme.small
                    color: Theme.textTertiary
                }
            }
        }

        // ---- today's task ideas (merope.proactive): Do it starts a job, Dismiss hides the idea
        Card {
            id: ideasCard
            objectName: "ideasCard"
            width: parent.width
            visible: page.ideaCount > 0 && !page.composing
            padding: Theme.md
            implicitHeight: ideasCol.implicitHeight + 2 * padding
            Column {
                id: ideasCol
                width: parent.width
                spacing: 6
                Row {
                    spacing: 8
                    Glyph { name: "bolt"; size: 13; color: Theme.starlight; anchors.verticalCenter: parent.verticalCenter }
                    Text {
                        text: "Ideas for today"
                        font.family: Theme.font
                        font.pixelSize: Theme.body
                        font.weight: Font.DemiBold
                        color: Theme.textPrimary
                        anchors.verticalCenter: parent.verticalCenter
                    }
                    Text {
                        text: "Your agents could take these on"
                        font.family: Theme.font
                        font.pixelSize: Theme.small
                        color: Theme.textTertiary
                        anchors.verticalCenter: parent.verticalCenter
                    }
                }
                Repeater {
                    model: page.jb ? page.jb.ideas : null
                    delegate: Rectangle {
                        id: idea
                        required property var model
                        width: ideasCol.width
                        height: 46
                        radius: Theme.radiusSmall
                        color: ideaMouse.containsMouse ? Theme.cardHover : "transparent"
                        MouseArea { id: ideaMouse; anchors.fill: parent; hoverEnabled: true }
                        RowLayout {
                            anchors { fill: parent; leftMargin: 8; rightMargin: 4 }
                            spacing: 10
                            StarMark { size: 14; color: idea.model.agentColor; Layout.alignment: Qt.AlignVCenter }
                            Column {
                                Layout.fillWidth: true
                                Layout.alignment: Qt.AlignVCenter
                                spacing: 1
                                Text {
                                    width: parent.width
                                    text: idea.model.title
                                    elide: Text.ElideRight
                                    font.family: Theme.font
                                    font.pixelSize: Theme.body
                                    font.weight: Font.Medium
                                    color: Theme.textPrimary
                                }
                                Text {
                                    width: parent.width
                                    text: idea.model.agentName + (idea.model.plan ? "  ·  " + idea.model.plan : "")
                                    elide: Text.ElideRight
                                    font.family: Theme.font
                                    font.pixelSize: Theme.small
                                    color: Theme.textTertiary
                                }
                            }
                            GelButton {
                                text: "Do it"; small: true; iconName: "play"
                                Layout.alignment: Qt.AlignVCenter
                                onClicked: page.jb.doIdea(idea.model.id)
                            }
                            IconButton {
                                iconName: "close"; tip: "Dismiss"; size: 26
                                Layout.alignment: Qt.AlignVCenter
                                onClicked: page.jb.dismissIdea(idea.model.id)
                            }
                        }
                    }
                }
            }
        }
    }

    // ------------------------------------------------------------------ empty
    EmptyState {
        visible: page.jobCount === 0
        anchors { left: parent.left; right: parent.right; top: topArea.bottom; bottom: parent.bottom; bottomMargin: 40 }
        title: page.jb && page.jb.showArchived ? "No archived jobs" : "Nothing running"
        text: page.jb && page.jb.showArchived ? "Jobs you archive are kept here. Restore one to bring it back."
              : "Hold " + page.keyLabel(Merope.hotkeys["push_to_talk"]) + " and ask me to do something in the background."
        PillButton {
            visible: !page.composing && page.jb !== null && page.jb.cliFound
            text: "Start a job by typing"
            iconName: "add"
            onClicked: page.openComposer()
        }
    }

    // ------------------------------------------------------------------ list + detail
    Item {
        id: body
        visible: page.jobCount > 0
        anchors { left: parent.left; right: parent.right; top: topArea.bottom; bottom: parent.bottom
                  leftMargin: Theme.pagePadding; rightMargin: Theme.pagePadding; topMargin: topArea.height > 0 ? Theme.lg : 0; bottomMargin: Theme.xxl }

        ListView {
            id: list
            anchors { left: parent.left; top: parent.top; bottom: parent.bottom }
            width: Math.min(320, Math.max(240, body.width * 0.38))
            model: page.jb ? page.jb.jobs : null
            spacing: 6
            clip: true
            boundsBehavior: Flickable.StopAtBounds
            keyNavigationEnabled: true
            focus: true
            highlightFollowsCurrentItem: false
            onCurrentIndexChanged: if (page.jb && currentIndex >= 0) page.jb.select(page.jb.jobs.get(currentIndex).id)
            Connections {
                target: page.jb
                function onSelectedChanged() { list.currentIndex = page.jb.jobs.indexOf(page.jb.selectedId) }
            }
            Component.onCompleted: if (page.jb) currentIndex = page.jb.jobs.indexOf(page.jb.selectedId)
            add: Transition { NumberAnimation { properties: "opacity"; from: 0; to: 1; duration: Theme.dur(Theme.base) } }
            displaced: Transition { NumberAnimation { properties: "y"; duration: Theme.dur(Theme.base); easing.type: Easing.OutCubic } }
            ScrollBar.vertical: ScrollBar { width: 8; policy: ScrollBar.AsNeeded }
            delegate: Rectangle {
                id: row
                required property var model
                required property int index
                readonly property bool isSel: page.jb !== null && page.jb.selectedId === model.id
                width: ListView.view.width - 2
                height: 68
                radius: Theme.radius
                color: isSel ? Theme.selected : (rowMouse.containsMouse ? Theme.cardHover : Theme.card)
                border.width: 1
                border.color: isSel ? Qt.alpha(Theme.starlight, 0.35) : Theme.borderSubtle
                Behavior on color { ColorAnimation { duration: Theme.dur(Theme.fast) } }
                Shimmer {
                    anchors.fill: parent
                    anchors.margins: 1
                    running: row.model.state === "Working"
                }
                Rectangle {   // state rail
                    anchors { left: parent.left; top: parent.top; bottom: parent.bottom; leftMargin: 6; topMargin: 14; bottomMargin: 14 }
                    width: 3
                    radius: 1.5
                    color: page.stateColor(row.model.state)
                    opacity: row.model.state === "Stopped" ? 0.5 : 0.9
                }
                MouseArea {
                    id: rowMouse
                    anchors.fill: parent
                    hoverEnabled: true
                    cursorShape: Qt.PointingHandCursor
                    onClicked: { list.forceActiveFocus(); if (page.jb) page.jb.select(row.model.id) }
                }
                ColumnLayout {
                    anchors { fill: parent; leftMargin: 18; rightMargin: 12; topMargin: 10; bottomMargin: 10 }
                    spacing: 4
                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 7
                        StarMark { size: 12; color: row.model.agentColor; Layout.alignment: Qt.AlignVCenter }
                        Text {
                            Layout.fillWidth: true
                            text: row.model.title
                            elide: Text.ElideRight
                            font.family: Theme.font
                            font.pixelSize: Theme.bodyLarge
                            font.weight: row.isSel ? Font.DemiBold : Font.Medium
                            color: Theme.textPrimary
                        }
                        Text {
                            text: row.model.updated
                            font.family: Theme.font
                            font.pixelSize: Theme.caption
                            color: Theme.textTertiary
                        }
                    }
                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 8
                        StateBadge { small: true; jobState: row.model.state; label: row.model.stateLabel }
                        Text {
                            text: row.model.agentName
                            font.family: Theme.font
                            font.pixelSize: Theme.small
                            font.weight: Font.Medium
                            color: Qt.lighter(row.model.agentColor, 1.05)
                        }
                        Text {
                            Layout.fillWidth: true
                            text: row.model.detail
                            elide: Text.ElideRight
                            font.family: Theme.font
                            font.pixelSize: Theme.small
                            color: row.model.state === "NeedsYou" ? Qt.alpha(Theme.gold, 0.9) : Theme.textTertiary
                        }
                    }
                }
            }
        }

        // ---- detail pane
        Rectangle {
            id: pane
            anchors { left: list.right; leftMargin: Theme.lg; right: parent.right; top: parent.top; bottom: parent.bottom }
            radius: Theme.radius
            color: Theme.card
            border.width: 1
            border.color: Theme.borderSubtle
            clip: true
            readonly property string jid: page.sel.id || ""
            readonly property string st: page.sel.state || ""
            onJidChanged: { reply.text = ""; replyError.text = ""; confirmArchive = false }
            property bool confirmArchive: false

            Shimmer { anchors { left: parent.left; right: parent.right; top: parent.top; margins: 1 } height: 3; strength: 0.9; running: pane.st === "Working" }

            Flickable {
                id: detailFlick
                anchors.fill: parent
                anchors.margins: 1
                contentWidth: width
                contentHeight: detail.implicitHeight + 44
                clip: true
                boundsBehavior: Flickable.StopAtBounds
                ScrollBar.vertical: ScrollBar { width: 8; policy: detailFlick.contentHeight > detailFlick.height ? ScrollBar.AsNeeded : ScrollBar.AlwaysOff }

                Column {
                    id: detail
                    x: 22
                    y: 20
                    width: detailFlick.width - 44
                    spacing: Theme.lg

                    // title + meta
                    Column {
                        width: parent.width
                        spacing: 8
                        Text {
                            width: parent.width
                            text: page.sel.title || ""
                            wrapMode: Text.WordWrap
                            font.family: Theme.fontDisplay
                            font.pixelSize: 20
                            font.weight: Font.DemiBold
                            color: Theme.textPrimary
                        }
                        Row {
                            spacing: 10
                            StateBadge { jobState: pane.st; label: page.sel.stateLabel || "" }
                            Text {
                                anchors.verticalCenter: parent.verticalCenter
                                text: ["Started " + (page.sel.created || ""), (page.sel.runs || 0) > 1 ? page.sel.runs + " runs" : "",
                                       page.sel.routine ? "From a routine" : ""].filter(s => s !== "").join("  ·  ")
                                font.family: Theme.font
                                font.pixelSize: Theme.small
                                color: Theme.textTertiary
                            }
                        }
                        RowLayout {   // the agent running this job
                            objectName: "agentRow"
                            width: parent.width
                            spacing: 8
                            StarMark { size: 18; color: page.sel.agentColor || Theme.starlight; twinkle: pane.st === "Working"; Layout.alignment: Qt.AlignVCenter }
                            Text {
                                text: page.sel.agentName || ""
                                font.family: Theme.font
                                font.pixelSize: Theme.bodyLarge
                                font.weight: Font.DemiBold
                                color: Qt.lighter(page.sel.agentColor || Theme.starlight, 1.05)
                                Layout.alignment: Qt.AlignVCenter
                            }
                            Text {
                                Layout.fillWidth: true
                                text: page.sel.agentRole || ""
                                elide: Text.ElideRight
                                font.family: Theme.font
                                font.pixelSize: Theme.small
                                color: Theme.textTertiary
                                Layout.alignment: Qt.AlignVCenter
                            }
                            MenuPicker {
                                objectName: "agentPicker"
                                implicitWidth: 150
                                Layout.alignment: Qt.AlignVCenter
                                options: page.jb ? page.jb.cast.map(c => ({ value: c.value, label: c.name })) : []
                                value: page.sel.agentKey || ""
                                onPicked: (v) => page.jb.setAgent(pane.jid, v)
                                ToolTip.visible: hovered && !popup.visible
                                ToolTip.text: "Change who runs this job"
                                ToolTip.delay: 600
                            }
                        }
                    }

                    // actions
                    Row {
                        spacing: Theme.sm
                        GelButton {
                            visible: page.sel.active === true
                            text: "Stop"; small: true; variant: "danger"; iconName: "stop"
                            onClicked: page.jb.stop(pane.jid)
                        }
                        GelButton {   // failed jobs get Retry in their alert below
                            visible: page.sel.canRetry === true && !(pane.st === "Failed" && (page.sel.error || "") !== "")
                            text: "Retry"; small: true; variant: "primary"; iconName: "refresh"
                            onClicked: page.jb.retry(pane.jid)
                        }
                        GelButton {
                            text: "Open folder"; small: true; variant: "secondary"; iconName: "folder"
                            onClicked: page.jb.openFolder(pane.jid)
                        }
                        GelButton {
                            visible: !pane.confirmArchive
                            text: page.jb && page.jb.showArchived ? "Restore" : "Archive"; small: true; variant: "secondary"; iconName: "history"
                            onClicked: page.jb.showArchived ? page.jb.unarchive(pane.jid)
                                       : (page.sel.active ? (pane.confirmArchive = true) : page.jb.archive(pane.jid))
                        }
                        Row {
                            visible: pane.confirmArchive
                            spacing: 6
                            Text {
                                anchors.verticalCenter: parent.verticalCenter
                                text: "Stop it and archive?"
                                font.family: Theme.font; font.pixelSize: Theme.small; color: Theme.textSecondary
                            }
                            GelButton { text: "Archive"; small: true; variant: "danger"; onClicked: { pane.confirmArchive = false; page.jb.archive(pane.jid) } }
                            GelButton { text: "Keep"; small: true; variant: "ghost"; onClicked: pane.confirmArchive = false }
                        }
                        IconButton {
                            iconName: "copy"; tip: "Copy details"; size: 26
                            onClicked: page.jb.copyDetails(pane.jid)
                        }
                    }

                    // past the time limit: "Keep going?" right under the actions
                    Rectangle {
                        objectName: "keepGoingCard"
                        visible: page.sel.keepGoing === true
                        width: parent.width
                        height: keepCol.implicitHeight + 28
                        radius: Theme.radius
                        color: Qt.alpha(Theme.gold, 0.08)
                        border.width: 1
                        border.color: Qt.alpha(Theme.gold, 0.32)
                        Column {
                            id: keepCol
                            x: 16; y: 14
                            width: parent.width - 32
                            spacing: 8
                            Row {
                                spacing: 6
                                Glyph { name: "clock"; size: 13; color: Theme.gold; anchors.verticalCenter: parent.verticalCenter }
                                Text { text: (page.sel.agentName || "It") + " asks"; font.family: Theme.font; font.pixelSize: Theme.small; font.weight: Font.DemiBold; color: Theme.gold }
                            }
                            BodyText { width: parent.width; text: page.sel.ask || ""; color: Theme.textPrimary }
                            Row {
                                spacing: Theme.sm
                                GelButton { text: "Keep going"; small: true; variant: "gold"; iconName: "play"; onClicked: page.jb.keepGoing(pane.jid) }
                                GelButton { text: "Stop here"; small: true; variant: "ghost"; onClicked: page.jb.stop(pane.jid) }
                            }
                        }
                    }

                    // live progress
                    Rectangle {
                        visible: pane.st === "Working" || pane.st === "Queued"
                        width: parent.width
                        height: progRow.implicitHeight + 20
                        radius: Theme.radiusSmall
                        color: Theme.sunken
                        border.width: 1
                        border.color: Theme.borderSubtle
                        clip: true
                        Shimmer { anchors.fill: parent; running: pane.st === "Working"; strength: 0.08 }
                        Row {
                            id: progRow
                            anchors { left: parent.left; right: parent.right; verticalCenter: parent.verticalCenter; leftMargin: 12; rightMargin: 12 }
                            spacing: 10
                            Glyph { name: pane.st === "Queued" ? "clock" : "bolt"; size: 13; color: page.stateColor(pane.st); anchors.verticalCenter: parent.verticalCenter }
                            Text {
                                width: parent.width - 30
                                text: pane.st === "Queued" ? (page.sel.progress && page.sel.progress !== "Queued" ? page.sel.progress : "Waiting for a free slot")
                                                            : (page.sel.progress || "Working")
                                wrapMode: Text.WordWrap
                                maximumLineCount: 3
                                elide: Text.ElideRight
                                font.family: Theme.font
                                font.pixelSize: Theme.body
                                color: Theme.textSecondary
                            }
                        }
                    }

                    // failure
                    Alert {
                        visible: pane.st === "Failed" && (page.sel.error || "") !== ""
                        tone: "danger"
                        title: "It didn't finish"
                        text: page.sel.error || ""
                        actionText: page.sel.canRetry ? (page.sel.retryLabel || "Retry") : ""
                        onAction: page.jb.retry(pane.jid)
                    }

                    // not confirmed: the sister says done, Merope found no proof (merope/proof.py)
                    Alert {
                        visible: pane.st === "Check"
                        tone: "warning"
                        title: "Needs a look"
                        text: (page.sel.checkReason || "") + "\nRetry re-checks it; if you checked it yourself, mark it done."
                        actionText: page.sel.canRetry ? "Retry" : ""
                        onAction: page.jb.retry(pane.jid)
                    }
                    GelButton {
                        visible: !!page.sel.canAccept
                        text: "It's done, I checked"
                        small: true
                        variant: "ghost"
                        onClicked: page.jb.accept(pane.jid)
                    }

                    // done when + proof
                    Column {
                        visible: (page.sel.doneWhen || "") !== ""
                        width: parent.width
                        spacing: 6
                        SectionLabel { text: "Done when" }
                        BodyText { text: page.sel.doneWhen || "" }
                    }
                    Column {
                        visible: (page.sel.evidence || "") !== ""
                        width: parent.width
                        spacing: 6
                        SectionLabel { text: "Proof" }
                        BodyText { text: page.sel.evidence || "" }
                    }

                    // results
                    Column {
                        visible: (page.sel.summary || "") !== ""
                        width: parent.width
                        spacing: 6
                        SectionLabel { text: "Summary" }
                        BodyText { text: page.sel.summary || ""; color: Theme.textPrimary }
                    }
                    Column {
                        visible: (page.sel.answer || "") !== ""
                        width: parent.width
                        spacing: 6
                        SectionLabel { text: "Answer" }
                        BodyText { text: page.sel.answer || "" }
                    }

                    // question for the user
                    Rectangle {
                        visible: (page.sel.ask || "") !== "" && page.sel.keepGoing !== true
                        width: parent.width
                        height: askCol.implicitHeight + 28
                        radius: Theme.radius
                        color: Qt.alpha(Theme.gold, 0.08)
                        border.width: 1
                        border.color: Qt.alpha(Theme.gold, 0.32)
                        Column {
                            id: askCol
                            x: 16; y: 14
                            width: parent.width - 32
                            spacing: 6
                            Row {
                                spacing: 6
                                Glyph { name: "help"; size: 13; color: Theme.gold; anchors.verticalCenter: parent.verticalCenter }
                                Text { text: (page.sel.agentName || "It") + " needs you"; font.family: Theme.font; font.pixelSize: Theme.small; font.weight: Font.DemiBold; color: Theme.gold }
                            }
                            BodyText { width: parent.width; text: page.sel.ask || ""; color: Theme.textPrimary }
                        }
                    }

                    // reply (answer or follow-up)
                    Column {
                        visible: page.sel.canReply === true
                        width: parent.width
                        spacing: 8
                        SectionLabel { text: pane.st === "NeedsYou" ? "Your answer" : "Follow up" }
                        RowLayout {
                            width: parent.width
                            spacing: Theme.sm
                            NightArea {
                                id: reply
                                Layout.fillWidth: true
                                Layout.preferredHeight: Math.max(38, Math.min(120, implicitHeight))
                                placeholderText: pane.st === "NeedsYou" ? "Type your answer…" : "Ask for a change or a next step…"
                                Keys.onPressed: (e) => {
                                    if ((e.key === Qt.Key_Return || e.key === Qt.Key_Enter) && !(e.modifiers & Qt.ShiftModifier)) { sendBtn.clicked(); e.accepted = true }
                                }
                            }
                            GelButton {
                                id: sendBtn
                                Layout.alignment: Qt.AlignTop
                                text: pane.st === "NeedsYou" ? "Answer" : "Send"
                                variant: pane.st === "NeedsYou" ? "gold" : "primary"
                                iconName: "send"
                                enabled: reply.text.trim() !== ""
                                onClicked: {
                                    const r = page.jb.answer(pane.jid, reply.text)
                                    if (r.ok) { reply.text = ""; replyError.text = "" } else replyError.text = r.message
                                }
                            }
                        }
                        Text {
                            id: replyError
                            visible: text !== ""
                            width: parent.width
                            wrapMode: Text.WordWrap
                            font.family: Theme.font; font.pixelSize: Theme.small; color: Theme.danger
                        }
                    }

                    Rectangle { width: parent.width; height: 1; color: Theme.borderSubtle }

                    Column {
                        width: parent.width
                        spacing: 6
                        SectionLabel { text: "Task" }
                        BodyText { text: page.sel.task || ""; font.pixelSize: Theme.body; color: Theme.textTertiary }
                    }
                    Column {
                        width: parent.width
                        spacing: 6
                        visible: (page.sel.folder || "") !== ""
                        SectionLabel { text: "Results folder" }
                        Text {
                            width: parent.width
                            text: page.sel.folder || ""
                            elide: Text.ElideMiddle
                            font.family: Theme.fontMono
                            font.pixelSize: Theme.small
                            color: Theme.textTertiary
                        }
                    }
                }
            }
        }
    }
}
