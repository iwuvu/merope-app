import QtQuick
import QtQuick.Layouts
import ".."

// One settings row (min 56, padding 14/13): optional icon, title, subtitle; trailing controls go inside.
// (Named SettingRow so it doesn't shadow QtQuick's Row.)  clickable: whole row reacts; signal clicked.
// In a Group, rows after the first draw a hairline on top.
Item {
    id: row
    property string title: ""
    property string subtitle: ""
    property string icon: ""
    property bool clickable: false
    property bool showDivider: Positioner.index > 0
    property bool dimmed: !enabled
    default property alias trailing: trail.data
    signal clicked()
    width: parent ? parent.width : 400
    implicitHeight: Math.max(Theme.rowMinHeight, layout.implicitHeight + 2 * Theme.rowPadV)
    Rectangle {
        anchors.fill: parent
        color: mouse.pressed ? Theme.press : (mouse.containsMouse ? Theme.hover : "transparent")
        Behavior on color { ColorAnimation { duration: Theme.dur(Theme.instant) } }
    }
    Divider { visible: row.showDivider; anchors.top: parent.top; inset: Theme.rowPadH; width: parent.width - 2 * Theme.rowPadH }
    MouseArea {
        id: mouse
        anchors.fill: parent
        enabled: row.clickable && row.enabled
        hoverEnabled: row.clickable
        cursorShape: row.clickable ? Qt.PointingHandCursor : Qt.ArrowCursor
        onClicked: row.clicked()
    }
    RowLayout {
        id: layout
        anchors { fill: parent; leftMargin: Theme.rowPadH; rightMargin: Theme.rowPadH; topMargin: Theme.rowPadV; bottomMargin: Theme.rowPadV }
        spacing: Theme.md
        opacity: row.dimmed ? 0.5 : 1
        Rectangle {
            visible: row.icon !== ""
            Layout.preferredWidth: 30; Layout.preferredHeight: 30
            radius: 8
            color: Qt.rgba(0.62, 0.72, 1, 0.08)
            Glyph { anchors.centerIn: parent; name: row.icon; size: 15; color: Theme.starlight }
        }
        ColumnLayout {
            Layout.fillWidth: true
            spacing: 2
            Text {
                text: row.title
                Layout.fillWidth: true
                font.family: Theme.font
                font.pixelSize: Theme.bodyLarge
                color: Theme.textPrimary
                elide: Text.ElideRight
            }
            Text {
                visible: row.subtitle !== ""
                text: row.subtitle
                Layout.fillWidth: true
                font.family: Theme.font
                font.pixelSize: Theme.small
                color: Theme.textTertiary
                wrapMode: Text.WordWrap
                lineHeight: 1.1
            }
        }
        Row {
            id: trail
            Layout.alignment: Qt.AlignVCenter | Qt.AlignRight
            spacing: Theme.sm
        }
    }
}
