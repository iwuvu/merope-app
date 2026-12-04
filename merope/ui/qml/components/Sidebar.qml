import QtQuick
import ".."

// The window's left column (244): a draggable brand header (StarMark + "Merope"), navigation built from
// `pages` (Pages.pages entries {id, title, icon}), an optional slot under the nav (sessions list, etc.) and a
// status footer. currentId: selected page. badges: {pageId: "2"}. Signal navigate(string id).
Rectangle {
    id: side
    property var pages: []
    property string currentId: ""
    property var badges: ({})
    property var window: null
    property string status: "idle"
    property string stateDetail: ""
    property bool paused: false
    property string hotkey: ""
    default property alias extra: slot.data
    signal navigate(string id)
    width: Theme.sidebarWidth
    color: Theme.sidebar

    Starfield {
        anchors.fill: parent
        strength: 0.5
        density: 0.8
        twinkles: 4
    }
    // a whisper of nebula light behind the brand (light only, never a flat fill)
    Rectangle {
        width: 260; height: 200
        x: -90; y: -110
        radius: 130
        opacity: 0.5
        gradient: Gradient {
            GradientStop { position: 0; color: Qt.alpha(Theme.violet, 0.10) }
            GradientStop { position: 1; color: Qt.alpha(Theme.violet, 0.0) }
        }
    }
    Rectangle {  // right hairline
        anchors { top: parent.top; bottom: parent.bottom; right: parent.right }
        width: 1
        color: Theme.borderSubtle
    }

    // ---- brand header (drag area)
    Item {
        id: brand
        anchors { left: parent.left; right: parent.right; top: parent.top }
        height: 60
        MouseArea {
            anchors.fill: parent
            onPressed: if (side.window) side.window.startSystemMove()
        }
        Row {
            anchors { left: parent.left; leftMargin: 18; verticalCenter: parent.verticalCenter; verticalCenterOffset: 4 }
            spacing: 10
            StarMark {
                size: 24
                twinkle: true
                anchors.verticalCenter: parent.verticalCenter
            }
            Text {
                text: "Merope"
                font.family: Theme.fontDisplay
                font.pixelSize: 17
                font.weight: Font.DemiBold
                font.letterSpacing: 0.2
                color: Theme.textPrimary
                anchors.verticalCenter: parent.verticalCenter
            }
        }
    }

    // ---- navigation
    Column {
        id: nav
        anchors { left: parent.left; right: parent.right; top: brand.bottom; topMargin: 10 }
        spacing: 2
        Repeater {
            model: side.pages
            SidebarItem {
                required property var modelData
                text: modelData.title
                icon: modelData.icon
                selected: side.currentId === modelData.id
                badge: side.badges[modelData.id] !== undefined ? String(side.badges[modelData.id]) : ""
                onClicked: side.navigate(modelData.id)
            }
        }
    }
    Item {
        id: slot
        anchors { left: parent.left; right: parent.right; top: nav.bottom; topMargin: 12; bottom: footer.top }
        clip: true
    }

    // ---- status footer: what Merope is doing right now
    Item {
        id: footer
        anchors { left: parent.left; right: parent.right; bottom: parent.bottom }
        height: 56
        Rectangle {
            anchors { left: parent.left; right: parent.right; top: parent.top; leftMargin: 16; rightMargin: 16 }
            height: 1
            color: Theme.borderSubtle
        }
        readonly property var look: {
            if (side.paused) return { tone: Theme.textTertiary, text: "Listening paused" }
            switch (side.status) {
            case "listening": return { tone: Theme.cyan, text: "Listening" }
            case "transcribing": return { tone: Theme.violet, text: "Got it" }
            case "thinking": return { tone: Theme.violet, text: "Thinking" }
            case "speaking": return { tone: Theme.starlight, text: "Speaking" }
            case "error": return { tone: Theme.danger, text: side.stateDetail !== "" ? side.stateDetail : "Something went wrong" }
            case "idle": case "": return { tone: Theme.success, text: "Ready" }
            default: return { tone: Theme.starlight, text: side.status }
            }
        }
        Row {
            anchors { left: parent.left; leftMargin: 20; verticalCenter: parent.verticalCenter; verticalCenterOffset: 1 }
            spacing: 9
            Rectangle {
                width: 7; height: 7; radius: 3.5
                anchors.verticalCenter: parent.verticalCenter
                color: footer.look.tone
                Rectangle {
                    anchors.centerIn: parent
                    width: 15; height: 15; radius: 7.5
                    color: Qt.alpha(footer.look.tone, 0.18)
                }
            }
            Text {
                text: footer.look.text
                anchors.verticalCenter: parent.verticalCenter
                font.family: Theme.font
                font.pixelSize: Theme.small
                color: Theme.textSecondary
                elide: Text.ElideRight
                width: Math.min(implicitWidth, side.width - 130)
            }
        }
        KeyCaps {
            visible: side.hotkey !== "" && (side.status === "idle" || side.status === "") && !side.paused
            keys: side.hotkey
            small: true
            anchors { right: parent.right; rightMargin: 16; verticalCenter: parent.verticalCenter; verticalCenterOffset: 1 }
        }
    }
}
