import QtQuick
import QtQuick.Controls.Basic
import ".."
import "../components"

// Integrations: the click-to-connect list (components/IntegrationsList.qml, builder N; backend
// Peek.backend("integrations-catalog")), scrolling in the 500-wide body. Until that file exists the
// Settings > Integrations page stands in (compact); the list loads once it is there (Peek.integrationsListUrl
// re-checks the file whenever the island changes).
Item {
    id: tab
    property bool active: false
    property bool visited: false
    readonly property string listUrl: Peek.integrationsListUrl
    readonly property var entry: (Pages.settings, Pages.get("integrations"))
    readonly property bool standIn: listUrl === ""
    opacity: active ? 1 : 0
    visible: opacity > 0.001
    enabled: active
    Behavior on opacity { NumberAnimation { duration: Theme.dur(180); easing.type: Easing.BezierSpline; easing.bezierCurve: Theme.easeOut } }
    onActiveChanged: if (active) visited = true
    Component.onCompleted: if (active) visited = true

    // ---- the list (builder N)
    Flickable {
        id: flick
        anchors.fill: parent
        visible: !tab.standIn
        contentWidth: width
        contentHeight: listCol.height + 24
        clip: true
        boundsBehavior: Flickable.StopAtBounds
        ScrollBar.vertical: ScrollBar { width: 6; policy: flick.contentHeight > flick.height ? ScrollBar.AsNeeded : ScrollBar.AlwaysOff }
        Column {
            id: listCol
            width: flick.width
            spacing: 10
            topPadding: 6
            Text {
                text: "Connect your apps"
                font.family: Theme.fontDisplay
                font.pixelSize: Theme.heading
                font.weight: Font.DemiBold
                color: Theme.textPrimary
            }
            Text {
                width: parent.width
                wrapMode: Text.WordWrap
                text: "Click an app to sign in. Merope and your jobs can then read and act in it, asking first."
                font.family: Theme.font
                font.pixelSize: Theme.small
                color: Theme.textTertiary
            }
            WhatsAppLink {   // WhatsApp as a linked device (merope/ui/wa_link_backend.py)
                width: parent.width
                visible: tab.visited
                backend: tab.visited ? Peek.backend("whatsapp-link") : null
            }
            Loader {
                id: listLoader
                width: parent.width
                active: tab.visited && !tab.standIn
                source: tab.listUrl
                onLoaded: {
                    item.width = Qt.binding(() => listLoader.width)
                    if ("backend" in item) item.backend = Peek.backend("integrations-catalog")
                    if ("compact" in item) item.compact = true
                }
            }
        }
    }

    // ---- stand-in: Settings > Integrations (compact)
    Loader {
        id: pageLoader
        anchors.fill: parent
        active: tab.visited && tab.standIn && !!(tab.entry && tab.entry.url)
        source: tab.entry && tab.entry.url ? tab.entry.url : ""
        onLoaded: {
            const pg = item as Page
            if (!pg) return
            pg.compact = true
            pg.pageId = "integrations"
            pg.title = tab.entry.title
            if (tab.entry.hasBackend) pg.backend = Pages.backend("integrations")
            pg.opened({})
        }
    }
    EmptyState {
        anchors.centerIn: parent
        width: Math.min(parent.width - 40, 360)
        visible: tab.visited && tab.standIn && !(tab.entry && tab.entry.url)
        markSize: 22
        title: "Integrations are on their way"
        text: "Apps you can connect with one click will be listed here."
    }
}
