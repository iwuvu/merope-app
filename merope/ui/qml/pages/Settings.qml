import QtQuick
import ".."
import "../components"

// Settings: a list column (224) of ~8 sections from Pages.sections (bridge.SETTINGS_SECTIONS), and the selected
// sub-page on the right (its own QML, or a SchemaPage built from its schema). A section with several sub-pages shows
// them as tabs above the page. args.sub selects a sub-page ("settings/voice"), a section ("settings/listening") or
// an alias (Pages.resolveSettings); args.anchor also scrolls to the row or group with that title and flashes it,
// opening a folded "More options" group first.
// The search box on top (Ctrl+F / Cmd+F) searches every sub-page through SettingsSearch (ui/settings_search.py):
// results replace the list while there is text; Up/Down + Enter or a click opens one; Esc clears.
// Builder B owns the real sub-pages; this shell part is stable.
Page {
    id: page
    objectName: "settingsPage"
    property string currentSub: ""
    readonly property var subs: Pages.settings
    readonly property var sub: subs.find(s => s.id === currentSub) || (subs.length > 0 ? subs[0] : null)
    readonly property var sections: Pages.sections
    readonly property var section: page.sub ? (sections.find(s => s.pages.indexOf(page.sub.id) >= 0) || null) : null
    property var lastInSection: ({})     // section id -> the tab last open in it
    function openSection(sec) {
        const keep = page.lastInSection[sec.id]
        page.currentSub = keep && sec.pages.indexOf(keep) >= 0 ? keep : sec.pages[0]
    }
    onCurrentSubChanged: if (page.section) { var m = page.lastInSection; m[page.section.id] = page.currentSub; page.lastInSection = m }
    onOpenedWith: (a) => {
        if (a && a.sub) page.currentSub = Pages.resolveSettings(String(a.sub)) || String(a.sub)
        if (a && a.anchor !== undefined) page.reveal(String(a.anchor))
    }

    // ---- search
    property string query: ""
    property var results: []
    property int resultIndex: 0
    readonly property bool searching: query.trim() !== ""

    function runSearch() {
        page.results = page.searching && typeof SettingsSearch !== "undefined" ? SettingsSearch.search(page.query) : []
        page.resultIndex = 0
        resultsView.positionViewAtBeginning()
    }
    function moveResult(step) {
        if (page.results.length === 0) return
        page.resultIndex = Math.max(0, Math.min(page.results.length - 1, page.resultIndex + step))
        resultsView.positionViewAtIndex(page.resultIndex, ListView.Contain)
    }
    function openResult(i) {
        const r = page.results[i]
        if (!r) return
        page.resultIndex = i
        page.currentSub = Pages.resolveSettings(r.page) || r.page
        page.reveal(r.anchor || "")
    }
    Connections {
        target: typeof SettingsSearch !== "undefined" ? SettingsSearch : null
        function onChanged() { if (page.searching) page.runSearch() }
    }
    Shortcut {
        sequences: [StandardKey.Find]     // Ctrl+F on Windows, Cmd+F on macOS
        enabled: page.visible
        onActivated: { searchBox.forceActiveFocus(); searchBox.selectAll() }
    }

    // ---- reveal: scroll the open sub-page to the row/group titled `anchor` and flash it ("" = top)
    property string pendingAnchor: ""
    property int revealTries: 0
    property string revealed: ""     // title of the last item revealed (tests)
    function reveal(anchor) {
        page.pendingAnchor = anchor
        page.revealTries = 0
        revealTimer.restart()     // after the sub-page (and its lists) had a moment to load
    }
    Timer {
        id: revealTimer
        interval: 120
        onTriggered: {
            const root = subLoader.item
            const target = root && page.pendingAnchor !== "" ? page.findAnchor(root, page.pendingAnchor) : null
            if (target === null && page.pendingAnchor !== "" && page.unfold(root, page.pendingAnchor) && ++page.revealTries < 15) { restart(); return }
            if (target === null && page.pendingAnchor !== "" && ++page.revealTries < 15) { restart(); return }
            if (target === null) { page.scrollTo(root ? page.findFlickable(root) : null, 0); return }
            if (target.advanced === true) target.expanded = true
            const flick = page.flickableOf(target)
            if (flick) {
                const y = target.mapToItem(flick.contentItem, 0, 0).y
                page.scrollTo(flick, y - 56)
            }
            page.revealed = String(target.title !== undefined ? target.title : target.text)
            page.flash(target, flick)
        }
    }
    function children(it) {
        var out = []
        const kids = it.children
        if (kids) for (var i = 0; i < kids.length; i++) out.push(kids[i])
        return out
    }
    // the first visible SettingRow / Group titled anchor; else any visible item whose title or text is anchor
    function findAnchor(root, anchor) {
        var loose = null
        var stack = [root]
        while (stack.length > 0) {
            const it = stack.pop()
            if (!it || it.visible === false) continue
            if (it.title === anchor) {
                if (it.trailing !== undefined || it.rows !== undefined) return it
                if (loose === null) loose = it
            } else if (loose === null && it.text === anchor) {
                loose = it
            }
            const kids = page.children(it)
            for (var i = kids.length - 1; i >= 0; i--) stack.push(kids[i])
        }
        return loose
    }
    // the anchor sits in a folded "More options" group: open the folds round it (true when one opened)
    function unfold(root, anchor) {
        var stack = [root]
        while (stack.length > 0) {
            const it = stack.pop()
            if (!it) continue
            if (it.title === anchor || it.text === anchor) {
                var opened = false
                for (var p = it.parent; p; p = p.parent)
                    if (p.advanced === true && p.expanded === false) { p.expanded = true; opened = true }
                if (opened) return true
            }
            const kids = page.children(it)
            for (var i = kids.length - 1; i >= 0; i--) stack.push(kids[i])
        }
        return false
    }
    function isFlickable(it) { return it && it.contentY !== undefined && it.contentItem !== undefined && it.flickableDirection !== undefined }
    function flickableOf(it) {
        for (var p = it ? it.parent : null; p; p = p.parent) if (page.isFlickable(p)) return p
        return null
    }
    function findFlickable(root) {
        var stack = [root]
        while (stack.length > 0) {
            const it = stack.shift()
            if (!it) continue
            if (page.isFlickable(it)) return it
            stack = stack.concat(page.children(it))
        }
        return null
    }
    function scrollTo(flick, y) {
        if (!flick) return
        const max = Math.max(0, flick.contentHeight - flick.height)
        scrollAnim.stop()
        scrollAnim.target = flick
        scrollAnim.to = Math.max(0, Math.min(max, y))
        scrollAnim.start()
    }
    NumberAnimation { id: scrollAnim; property: "contentY"; duration: Theme.dur(Theme.page); easing.type: Easing.OutCubic }
    function flash(target, flick) {
        const host = flick ? flick.contentItem : subLoader
        const p = target.mapToItem(host, 0, 0)
        flashComp.createObject(host, { x: p.x - 4, y: p.y - 3, width: target.width + 8, height: target.height + 6 })
    }
    Component {
        id: flashComp
        Rectangle {
            id: fl
            z: 100
            radius: Theme.radiusSmall
            color: Qt.alpha(Theme.starlight, 0.13)
            border.width: 1.5
            border.color: Qt.alpha(Theme.starlight, 0.7)
            opacity: 0
            SequentialAnimation {
                running: true
                NumberAnimation { target: fl; property: "opacity"; to: 1; duration: Theme.dur(Theme.base); easing.type: Easing.OutCubic }
                PauseAnimation { duration: 1100 }
                NumberAnimation { target: fl; property: "opacity"; to: 0; duration: 700; easing.type: Easing.InOutQuad }
                ScriptAction { script: fl.destroy() }
            }
        }
    }

    // ---- list column
    Rectangle {
        id: list
        anchors { left: parent.left; top: parent.top; bottom: parent.bottom }
        width: Theme.settingsListWidth
        color: "transparent"
        Rectangle {
            anchors { top: parent.top; bottom: parent.bottom; right: parent.right }
            width: 1
            color: Theme.borderSubtle
        }
        Text {
            id: listTitle
            text: "Settings"
            x: 20
            y: 8
            font.family: Theme.fontDisplay
            font.pixelSize: Theme.title
            font.weight: Font.DemiBold
            color: Theme.textPrimary
        }
        SearchBox {
            id: searchBox
            objectName: "settingsSearch"
            anchors { left: parent.left; right: parent.right; top: listTitle.bottom; topMargin: 12; leftMargin: Theme.inset + 4; rightMargin: Theme.inset + 5 }
            implicitWidth: 0
            placeholderText: "Search settings"
            onTextChanged: { page.query = text; page.runSearch() }
            onAccepted: page.openResult(page.resultIndex)
            Keys.onDownPressed: page.moveResult(1)
            Keys.onUpPressed: page.moveResult(-1)
            Accessible.name: "Search settings"
        }
        ListView {
            id: listView
            visible: !page.searching
            anchors { left: parent.left; right: parent.right; top: searchBox.bottom; topMargin: 12; bottom: parent.bottom }
            anchors.rightMargin: 1
            model: page.sections
            spacing: 2
            clip: true
            boundsBehavior: Flickable.StopAtBounds
            delegate: SidebarItem {
                required property var modelData
                width: ListView.view.width
                text: modelData.title
                icon: modelData.icon || ""
                selected: page.section !== null && page.section.id === modelData.id
                onClicked: page.openSection(modelData)
            }
        }
        ListView {
            id: resultsView
            visible: page.searching
            anchors { left: parent.left; right: parent.right; top: searchBox.bottom; topMargin: 12; bottom: parent.bottom }
            anchors.rightMargin: 1
            model: page.results
            currentIndex: page.resultIndex
            spacing: 2
            clip: true
            boundsBehavior: Flickable.StopAtBounds
            Accessible.role: Accessible.List
            Accessible.name: "Search results"
            delegate: Item {
                id: res
                required property var modelData
                required property int index
                readonly property bool current: page.resultIndex === index
                readonly property string where: modelData.kind === "page" ? (modelData.subtitle || "")
                                               : (modelData.group && modelData.group !== modelData.pageTitle ? modelData.group + "  ›  " : "") + modelData.pageTitle + (modelData.section !== "" && modelData.section !== modelData.title ? "  ›  " + modelData.section : "")
                width: ListView.view.width
                height: 50
                Accessible.role: Accessible.ListItem
                Accessible.name: modelData.title + ", " + where
                Rectangle {
                    anchors { fill: parent; leftMargin: Theme.inset; rightMargin: Theme.inset }
                    radius: Theme.radiusSmall
                    color: res.current ? Theme.selected : (resArea.pressed ? Theme.press : resArea.containsMouse ? Theme.hover : "transparent")
                    border.width: res.current ? 1 : 0
                    border.color: Qt.alpha(Theme.starlight, 0.16)
                    Behavior on color { ColorAnimation { duration: Theme.dur(Theme.fast) } }
                    Glyph {
                        name: res.modelData.icon || "settings"
                        size: 14
                        color: res.current ? Theme.starlight : Theme.textTertiary
                        anchors { left: parent.left; leftMargin: 12; top: parent.top; topMargin: 10 }
                    }
                    Column {
                        anchors { left: parent.left; leftMargin: 36; right: parent.right; rightMargin: 8; verticalCenter: parent.verticalCenter }
                        spacing: 2
                        Text {
                            width: parent.width
                            text: res.modelData.title
                            font.family: Theme.font
                            font.pixelSize: Theme.body + 0.5
                            font.weight: res.modelData.kind === "page" ? Font.DemiBold : Font.Normal
                            color: res.current || resArea.containsMouse ? Theme.textPrimary : Theme.textSecondary
                            elide: Text.ElideRight
                        }
                        Text {
                            width: parent.width
                            visible: text !== ""
                            text: res.where
                            font.family: Theme.font
                            font.pixelSize: Theme.caption
                            color: Theme.textTertiary
                            elide: Text.ElideRight
                        }
                    }
                }
                MouseArea {
                    id: resArea
                    anchors.fill: parent
                    hoverEnabled: true
                    cursorShape: Qt.PointingHandCursor
                    onClicked: page.openResult(res.index)
                }
            }
        }
        EmptyState {
            visible: page.searching && page.results.length === 0
            anchors { left: parent.left; right: parent.right; top: searchBox.bottom; topMargin: 28; leftMargin: 12; rightMargin: 12 }
            height: implicitHeight
            markSize: 16
            icon: "search"
            title: "No results"
            text: "Try a shorter word, or another one: “voice”, “key”, “startup”."
        }
        EmptyState {
            visible: page.subs.length === 0
            anchors.centerIn: parent
            width: parent.width - 24
            markSize: 20
            text: "No settings yet."
        }
    }

    // ---- the section's tabs (only when it holds more than one sub-page)
    Row {
        id: tabs
        objectName: "settingsTabs"
        readonly property bool shown: page.section !== null && page.section.pages.length > 1
        visible: shown
        anchors { left: list.right; leftMargin: 24; top: parent.top; topMargin: 8 }
        height: shown ? 34 : 0
        spacing: 4
        Repeater {
            model: tabs.shown ? page.section.pages : []
            Item {
                id: tab
                required property var modelData
                readonly property var entry: page.subs.find(s => s.id === modelData) || ({ title: modelData })
                readonly property bool current: page.sub !== null && page.sub.id === modelData
                width: tabText.implicitWidth + 24
                height: 30
                Accessible.role: Accessible.PageTab
                Accessible.name: tab.entry.title
                Rectangle {
                    anchors.fill: parent
                    radius: Theme.radiusSmall
                    color: tab.current ? Theme.selected : (tabArea.containsMouse ? Theme.hover : "transparent")
                    border.width: tab.current ? 1 : 0
                    border.color: Qt.alpha(Theme.starlight, 0.16)
                }
                Text {
                    id: tabText
                    anchors.centerIn: parent
                    text: tab.entry.title
                    font.family: Theme.font
                    font.pixelSize: Theme.body
                    font.weight: tab.current ? Font.DemiBold : Font.Normal
                    color: tab.current ? Theme.textPrimary : Theme.textSecondary
                }
                MouseArea {
                    id: tabArea
                    anchors.fill: parent
                    hoverEnabled: true
                    cursorShape: Qt.PointingHandCursor
                    onClicked: page.currentSub = tab.modelData
                }
            }
        }
    }

    // ---- selected sub-page
    Loader {
        id: subLoader
        anchors { left: list.right; right: parent.right; top: tabs.shown ? tabs.bottom : parent.top; bottom: parent.bottom }
        sourceComponent: page.sub === null ? null : (page.sub.url !== "" ? fileSub : schemaSub)
        property string loadedId: page.sub ? page.sub.id : ""
        onLoadedIdChanged: if (status === Loader.Ready) fade.restart()
        Component {
            id: fileSub
            Loader {
                source: page.sub ? page.sub.url : ""
                onLoaded: {
                    const it = item as Page   // settings sub-pages derive from Page too
                    if (!it) return
                    if (page.sub.hasBackend) it.backend = Pages.backend(page.sub.id)
                    it.pageId = page.sub.id
                    it.title = page.sub.title
                    it.opened(page.args)
                }
            }
        }
        Component {
            id: schemaSub
            SchemaPage {
                schema: page.sub ? page.sub.schema : []
                title: page.sub ? page.sub.title : ""
                subtitle: page.sub ? page.sub.subtitle : ""
                backend: page.sub && page.sub.hasBackend ? Pages.backend(page.sub.id) : null
                padding: 28
            }
        }
        NumberAnimation { id: fade; target: subLoader; property: "opacity"; from: 0.2; to: 1; duration: Theme.dur(Theme.base); easing.type: Easing.OutCubic }
    }
}
