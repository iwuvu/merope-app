import QtQuick
import QtQuick.Layouts
import ".."

// Page title + one-line subtitle (HeyClicky style) with an optional chip; trailing actions go inside.
//   PageHeader { title: "Jobs"; subtitle: "Background work on your Claude plan"; chip: "2 running"; GelButton {...} }
Item {
    id: header
    property string title: ""
    property string subtitle: ""
    property string chip: ""
    property string chipTone: "neutral"
    default property alias actions: actionRow.data
    implicitHeight: Math.max(col.implicitHeight, actionRow.implicitHeight)
    implicitWidth: 400
    ColumnLayout {
        id: col
        anchors { left: parent.left; right: actionRow.left; rightMargin: Theme.lg; verticalCenter: parent.verticalCenter }
        spacing: 4
        RowLayout {
            spacing: 10
            Text {
                text: header.title
                font.family: Theme.fontDisplay
                font.pixelSize: Theme.title
                font.weight: Font.DemiBold
                color: Theme.textPrimary
                elide: Text.ElideRight
                Layout.maximumWidth: col.width - (chipItem.visible ? chipItem.width + 10 : 0)
            }
            Chip {
                id: chipItem
                visible: header.chip !== ""
                text: header.chip
                tone: header.chipTone
                Layout.alignment: Qt.AlignVCenter
            }
        }
        Text {
            visible: header.subtitle !== ""
            text: header.subtitle
            font.family: Theme.font
            font.pixelSize: Theme.body
            color: Theme.textTertiary
            wrapMode: Text.WordWrap
            Layout.fillWidth: true
        }
    }
    Row {
        id: actionRow
        anchors { right: parent.right; verticalCenter: parent.verticalCenter }
        spacing: Theme.sm
    }
}
