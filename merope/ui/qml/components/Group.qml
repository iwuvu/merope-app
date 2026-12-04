import QtQuick
import ".."

// A titled settings group: small heading above a card; rows stack inside with hairlines between them.
//   Group { title: "Startup"; footer: "Optional caption"; ToggleRow {...} SettingRow {...} }
// advanced: true folds the group under a "More options" line until clicked (progressive disclosure, CLAUDE.md §3.4).
// Settings search opens the fold before it scrolls to a row inside (Settings.qml unfold()).
Column {
    id: group
    property string title: ""
    property string footer: ""
    property bool advanced: false
    property bool expanded: false
    readonly property bool open: !advanced || expanded
    default property alias rows: stack.data
    spacing: Theme.sm
    width: parent ? parent.width : 400
    Text {
        visible: group.title !== "" && !group.advanced
        text: group.title
        leftPadding: 4
        font.family: Theme.font
        font.pixelSize: Theme.small
        font.weight: Font.DemiBold
        font.letterSpacing: 0.2
        color: Theme.textTertiary
    }
    Item {   // the fold: "More options · <title>" with a chevron
        visible: group.advanced
        width: parent.width
        height: 26
        Accessible.role: Accessible.Button
        Accessible.name: (group.expanded ? "Hide " : "More options: ") + group.title
        Row {
            anchors.verticalCenter: parent.verticalCenter
            leftPadding: 4
            spacing: 6
            Text {
                text: group.expanded ? "▾" : "▸"
                font.pixelSize: Theme.small
                color: foldArea.containsMouse ? Theme.textSecondary : Theme.textTertiary
                anchors.verticalCenter: parent.verticalCenter
            }
            Text {
                text: "More options" + (group.title !== "" ? "  ·  " + group.title : "")
                font.family: Theme.font
                font.pixelSize: Theme.small
                font.weight: Font.DemiBold
                font.letterSpacing: 0.2
                color: foldArea.containsMouse ? Theme.textSecondary : Theme.textTertiary
                anchors.verticalCenter: parent.verticalCenter
            }
        }
        MouseArea {
            id: foldArea
            anchors.fill: parent
            hoverEnabled: true
            cursorShape: Qt.PointingHandCursor
            onClicked: group.expanded = !group.expanded
        }
    }
    Rectangle {
        visible: group.open
        width: parent.width
        height: stack.implicitHeight
        radius: Theme.radius
        color: Theme.card
        border.width: 1
        border.color: Theme.borderSubtle
        clip: true
        Column {
            id: stack
            width: parent.width
        }
    }
    Text {
        visible: group.footer !== "" && group.open
        text: group.footer
        width: parent.width
        leftPadding: 4
        rightPadding: 4
        wrapMode: Text.WordWrap
        font.family: Theme.font
        font.pixelSize: Theme.small
        color: Theme.textTertiary
        lineHeight: 1.15
    }
}
