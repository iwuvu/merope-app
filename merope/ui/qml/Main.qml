import QtQuick
import QtQuick.Window
import "components"
import "components/chat"

// Merope's one window: frameless, sidebar (Chat, Jobs, Memory, Settings, Help from Pages) + page Loader.
// Esc or the close button hides it (Merope keeps running in the tray / notch).
Window {
    id: root
    title: "Merope"
    flags: Qt.Window | Qt.FramelessWindowHint
    minimumWidth: 720
    minimumHeight: 520
    width: 1040
    height: 700
    visible: false
    color: Theme.ground

    property string currentId: ""
    property var pendingArgs: ({})
    readonly property var pageList: Pages.pages
    readonly property var current: pageList.find(p => p.id === currentId) || null

    Binding { target: Theme; property: "reducedMotion"; value: Merope.reducedMotion }

    // "settings/voice" -> Settings page with args.sub = "voice"
    function navigate(id, args) {
        var a = Object.assign({}, args || {})
        var parts = String(id || "").split("/")
        var pid = parts[0]
        if (parts.length > 1) a.sub = parts.slice(1).join("/")
        if (!pageList.some(p => p.id === pid)) pid = pageList.length > 0 ? pageList[0].id : ""
        const shown = loader.item as Page
        if (pid === currentId && shown) {
            shown.opened(a)
            return
        }
        pendingArgs = a
        currentId = pid
    }
    function cycle(step) {
        var i = pageList.findIndex(p => p.id === currentId)
        if (pageList.length > 0) navigate(pageList[(i + step + pageList.length) % pageList.length].id, {})
    }
    Component.onCompleted: if (currentId === "") navigate("chat", {})
    onPageListChanged: if (currentId === "" || !pageList.some(p => p.id === currentId)) navigate("chat", {})

    onClosing: (close) => { if (Merope.quitting) return; close.accepted = false; Merope.hide() }
    Shortcut { sequence: "Esc"; onActivated: Merope.hide() }
    Shortcut { sequence: "Ctrl+Tab"; onActivated: root.cycle(1) }
    Shortcut { sequence: "Ctrl+Shift+Tab"; onActivated: root.cycle(-1) }
    Shortcut { sequence: "Ctrl+,"; onActivated: root.navigate("settings", {}) }

    Connections {
        target: Merope
        function onPageRequested(id, args) { root.navigate(id, args) }
        function onToastRequested(text, tone) { toasts.show(text, tone) }
    }

    Sidebar {
        id: sidebar
        anchors { left: parent.left; top: parent.top; bottom: parent.bottom }
        window: root
        pages: root.pageList
        currentId: root.currentId
        status: Merope.state
        stateDetail: Merope.stateDetail
        paused: Merope.paused
        hotkey: Merope.hotkeys["push_to_talk"] || ""
        onNavigate: (id) => root.navigate(id, {})
        // chat sessions (Recents / Earlier) in the sidebar slot (builder A: components/chat/SessionList.qml)
        SessionList {
            anchors.fill: parent
            backend: Pages.backend("chat")
            currentPage: root.currentId
        }
    }

    Item {
        id: content
        anchors { left: sidebar.right; right: parent.right; top: parent.top; bottom: parent.bottom }

        TitleBar {
            id: titleBar
            anchors { left: parent.left; right: parent.right; top: parent.top }
            window: root
            z: 2
            onCloseClicked: Merope.hide()
        }

        Loader {
            id: loader
            anchors { left: parent.left; right: parent.right; top: titleBar.bottom; bottom: parent.bottom }
            source: root.current ? root.current.url : ""
            asynchronous: false
            opacity: 0
            property real slide: 0
            transform: Translate { y: loader.slide }
            onLoaded: {
                const it = item as Page   // pages derive from components/Page.qml
                if (it) {
                    it.pageId = root.currentId
                    if (root.current && !it.title) it.title = root.current.title
                    if (root.current && root.current.hasBackend) it.backend = Pages.backend(root.currentId)
                    it.opened(root.pendingArgs)
                } else {
                    console.warn("Page " + root.currentId + " should derive from Page (components/Page.qml)")
                }
                root.pendingArgs = ({})
                reveal.restart()
            }
            ParallelAnimation {
                id: reveal
                NumberAnimation { target: loader; property: "opacity"; from: 0; to: 1; duration: Theme.dur(Theme.page); easing.type: Easing.OutCubic }
                NumberAnimation { target: loader; property: "slide"; from: Theme.reducedMotion ? 0 : 8; to: 0; duration: Theme.dur(Theme.page); easing.type: Easing.BezierSpline; easing.bezierCurve: Theme.expressive }
            }
        }

        ToastHost {
            id: toasts
            anchors.fill: parent
            z: 10
        }
    }

    ResizeEdges {
        anchors.fill: parent
        window: root
    }
}
