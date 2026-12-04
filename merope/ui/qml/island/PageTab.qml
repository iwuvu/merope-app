import QtQuick
import ".."
import "../components"

// One island tab showing a registered page (Pages entry `pageId`) with compact: true. Loaded the first time it is
// shown and kept, so switching tabs keeps the page's state. Crossfades in/out in 0.18 s (HeyClicky FadeInTab).
// Peek.tabArgs(tab, args) reaches the page's opened(args) (e.g. {select: jobId}, {sub: "models"}).
Item {
    id: tab
    property string pageId: ""
    property bool active: false
    property bool visited: false
    property var pendingArgs: ({})
    readonly property var entry: (Pages.pages, Pages.settings, Pages.get(pageId))
    readonly property Item page: loader.item
    // a page sets `property int islandWidth: 536` once it has a 500-wide layout (0 = the island's default)
    readonly property int islandWidth: page && page.islandWidth !== undefined ? page.islandWidth : 0
    opacity: active ? 1 : 0
    visible: opacity > 0.001
    enabled: active
    Behavior on opacity { NumberAnimation { duration: Theme.dur(180); easing.type: Easing.BezierSpline; easing.bezierCurve: Theme.easeOut } }
    onActiveChanged: if (active) visited = true
    Component.onCompleted: if (active) visited = true

    Loader {
        id: loader
        anchors.fill: parent
        active: tab.visited && !!(tab.entry && tab.entry.url)
        source: tab.entry && tab.entry.url ? tab.entry.url : ""
        onLoaded: {
            const it = item as Page
            if (!it) {
                console.warn("Island: page " + tab.pageId + " should derive from Page")
                return
            }
            it.compact = true
            it.pageId = tab.pageId
            if (!it.title) it.title = tab.entry.title
            if (tab.entry.hasBackend) it.backend = Pages.backend(tab.pageId)
            it.opened(tab.pendingArgs)
            tab.pendingArgs = ({})
        }
    }
    EmptyState {
        anchors.centerIn: parent
        width: Math.min(parent.width - 40, 360)
        visible: tab.visited && !(tab.entry && tab.entry.url)
        markSize: 22
        title: "Not here yet"
        text: "This part of Merope isn't installed."
    }
    Connections {
        target: Peek
        function onTabArgs(t, a) {
            if (t !== tab.pageId) return
            const it = loader.item as Page
            if (it) it.opened(a)
            else tab.pendingArgs = a
        }
    }
}
