import QtQuick
import QtQuick.Controls.Basic
import "../.."
import ".."

// Chat sessions in the sidebar slot: "Recents" (last 7 days) and "Earlier", newest first. A click continues
// that conversation on the Chat page; hover shows a remove button. backend: the chat page backend (ui/chat.py).
// Search (Ctrl+F / Cmd+F on the Chat page, Esc clears): every conversation's messages; a result opens that
// conversation and scrolls to the message.
Item {
    id: list
    property var backend: null
    property string currentPage: ""
    readonly property var sessions: backend ? backend.sessions : null
    property string query: ""
    property var results: []
    visible: sessions !== null && sessions.count > 0
    onQueryChanged: { list.results = list.query.trim() === "" || !list.backend ? [] : list.backend.search(list.query); hits.currentIndex = 0 }

    function openHit(h) {
        if (!h || !list.backend) return
        list.backend.openMessage(h.sid, h.msgId)
        Merope.openPage("chat")
    }

    Shortcut {
        sequences: [StandardKey.Find]
        enabled: list.visible && list.currentPage === "chat"
        onActivated: { search.forceActiveFocus(); search.selectAll() }
    }

    SearchBox {
        id: search
        objectName: "chatSearch"
        anchors { left: parent.left; right: parent.right; top: parent.top; leftMargin: 10; rightMargin: 10 }
        height: 30
        placeholderText: "Search chats"
        onTextChanged: list.query = text
        onCleared: list.query = ""
        onAccepted: list.openHit(list.results[hits.currentIndex])
        Keys.onDownPressed: hits.currentIndex = Math.min(hits.currentIndex + 1, list.results.length - 1)
        Keys.onUpPressed: hits.currentIndex = Math.max(hits.currentIndex - 1, 0)
    }

    ListView {
        id: hits
        visible: list.query.trim() !== ""
        anchors { left: parent.left; right: parent.right; top: search.bottom; bottom: parent.bottom; topMargin: 6; leftMargin: 10; rightMargin: 10; bottomMargin: 6 }
        clip: true
        model: list.results
        spacing: 1
        boundsBehavior: Flickable.StopAtBounds
        delegate: Rectangle {
            id: hit
            required property var modelData
            required property int index
            width: hits.width
            height: hitCol.implicitHeight + 10
            radius: Theme.radiusSmall
            color: ListView.isCurrentItem ? Theme.selected : (hitMouse.containsMouse ? Theme.hover : "transparent")
            Column {
                id: hitCol
                x: 10
                width: parent.width - 20
                anchors.verticalCenter: parent.verticalCenter
                spacing: 1
                Text {
                    width: parent.width
                    text: hit.modelData.title + "  ·  " + hit.modelData.when
                    elide: Text.ElideRight
                    font.family: Theme.font
                    font.pixelSize: Theme.caption
                    color: Theme.textTertiary
                }
                Text {
                    width: parent.width
                    visible: hit.modelData.snippet !== ""
                    text: hit.modelData.name + ": " + hit.modelData.snippet
                    wrapMode: Text.WordWrap
                    maximumLineCount: 2
                    elide: Text.ElideRight
                    font.family: Theme.font
                    font.pixelSize: Theme.small
                    color: Theme.textSecondary
                }
            }
            MouseArea {
                id: hitMouse
                anchors.fill: parent
                hoverEnabled: true
                cursorShape: Qt.PointingHandCursor
                onClicked: { hits.currentIndex = hit.index; list.openHit(hit.modelData) }
            }
        }
    }
    Text {
        visible: list.query.trim() !== "" && list.results.length === 0
        anchors { left: parent.left; right: parent.right; top: search.bottom; topMargin: 12; leftMargin: 20; rightMargin: 20 }
        wrapMode: Text.WordWrap
        text: "No messages match \u201C" + list.query.trim() + "\u201D"
        font.family: Theme.font
        font.pixelSize: Theme.small
        color: Theme.textTertiary
    }

    ListView {
        id: view
        visible: list.query.trim() === ""
        anchors { left: parent.left; right: parent.right; top: search.bottom; bottom: parent.bottom; topMargin: 2; leftMargin: 10; rightMargin: 10; bottomMargin: 6 }
        clip: true
        model: list.sessions
        spacing: 1
        boundsBehavior: Flickable.StopAtBounds
        ScrollBar.vertical: ScrollBar {
            id: sb
            width: 6
            policy: view.contentHeight > view.height ? ScrollBar.AsNeeded : ScrollBar.AlwaysOff
            contentItem: Rectangle { implicitWidth: 3; radius: 1.5; color: Qt.rgba(0.62, 0.72, 1, sb.active ? 0.22 : 0.0) }
            background: Item {}
        }
        section.property: "section"
        section.delegate: Item {
            id: head
            required property string section
            width: view.width
            height: 30
            Text {
                text: head.section
                anchors { left: parent.left; leftMargin: 8; bottom: parent.bottom; bottomMargin: 6 }
                font.family: Theme.font
                font.pixelSize: Theme.caption
                font.weight: Font.DemiBold
                font.letterSpacing: 0.4
                color: Theme.textTertiary
            }
            IconButton {
                visible: head.section === "Recents" && list.backend !== null
                iconName: "add"
                tip: "New chat"
                size: 22
                anchors { right: parent.right; rightMargin: 2; bottom: parent.bottom; bottomMargin: 3 }
                onClicked: { list.backend.newChat(); Merope.openPage("chat") }
            }
        }
        delegate: Rectangle {
            id: item
            required property var model
            required property string title
            required property string when
            required property bool current
            readonly property bool selected: current && list.currentPage === "chat"
            width: view.width
            height: 30
            radius: Theme.radiusSmall
            color: selected ? Theme.selected : (mouse.containsMouse ? Theme.hover : "transparent")
            Behavior on color { ColorAnimation { duration: Theme.dur(Theme.instant) } }
            MouseArea {
                id: mouse
                anchors.fill: parent
                hoverEnabled: true
                cursorShape: Qt.PointingHandCursor
                onClicked: { list.backend.openSession(item.model.id); Merope.openPage("chat") }
            }
            Text {
                anchors { left: parent.left; leftMargin: 10; right: tail.left; rightMargin: 6; verticalCenter: parent.verticalCenter }
                text: item.title
                elide: Text.ElideRight
                font.family: Theme.font
                font.pixelSize: Theme.small
                color: item.selected ? Theme.textPrimary : Theme.textSecondary
            }
            Item {
                id: tail
                width: mouse.containsMouse || del.hovered ? del.width : whenText.implicitWidth
                height: parent.height
                anchors { right: parent.right; rightMargin: 6 }
                Text {
                    id: whenText
                    visible: !(mouse.containsMouse || del.hovered)
                    anchors { right: parent.right; verticalCenter: parent.verticalCenter }
                    text: item.when
                    font.family: Theme.font
                    font.pixelSize: Theme.caption
                    color: Theme.textDisabled
                }
                IconButton {
                    id: del
                    visible: mouse.containsMouse || hovered
                    iconName: "close"
                    tip: "Remove"
                    size: 22
                    anchors { right: parent.right; verticalCenter: parent.verticalCenter }
                    onClicked: list.backend.deleteSession(item.model.id)
                }
            }
        }
    }
}
