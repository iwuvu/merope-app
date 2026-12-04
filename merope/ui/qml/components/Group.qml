import QtQuick
import ".."

// A titled settings group: small heading above a card; rows stack inside with hairlines between them.
//   Group { title: "Startup"; footer: "Optional caption"; ToggleRow {...} SettingRow {...} }
Column {
    id: group
    property string title: ""
    property string footer: ""
    default property alias rows: stack.data
    spacing: Theme.sm
    width: parent ? parent.width : 400
    Text {
        visible: group.title !== ""
        text: group.title
        leftPadding: 4
        font.family: Theme.font
        font.pixelSize: Theme.small
        font.weight: Font.DemiBold
        font.letterSpacing: 0.2
        color: Theme.textTertiary
    }
    Rectangle {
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
        visible: group.footer !== ""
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
