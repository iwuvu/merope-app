import QtQuick
import ".."

// A selectable tile (voice tiles, colour swatches, connector cards). title / subtitle / icon; selected draws a
// starlight ring and a check; accent: a colour dot/strip (e.g. a swatch). Extra content goes inside (below text).
// Signal clicked().
Rectangle {
    id: tile
    property string title: ""
    property string subtitle: ""
    property string icon: ""
    property bool selected: false
    property color accent: "transparent"
    property bool hovered: area.containsMouse
    default property alias content: extra.data
    signal clicked()
    implicitWidth: 168
    implicitHeight: col.implicitHeight + 28
    radius: Theme.radius
    color: selected ? Theme.selected : (hovered ? Theme.cardHover : Theme.card)
    border.width: selected ? 1.5 : 1
    border.color: selected ? Qt.alpha(Theme.starlight, 0.75) : (hovered ? Theme.border : Theme.borderSubtle)
    scale: area.pressed ? 0.98 : 1
    Behavior on color { ColorAnimation { duration: Theme.dur(Theme.fast) } }
    Behavior on scale { NumberAnimation { duration: Theme.dur(Theme.instant) } }
    Accessible.role: Accessible.RadioButton
    Accessible.name: title
    Accessible.checked: selected
    Column {
        id: col
        anchors { left: parent.left; right: parent.right; top: parent.top; margins: 14 }
        spacing: 6
        Row {
            spacing: 8
            Rectangle {
                visible: tile.accent.a > 0
                width: 14; height: 14; radius: 7
                color: tile.accent
                border.width: 1
                border.color: Qt.rgba(1, 1, 1, 0.25)
                anchors.verticalCenter: parent.verticalCenter
            }
            Glyph {
                visible: tile.icon !== ""
                name: tile.icon
                size: 14
                color: tile.selected ? Theme.starlight : Theme.textSecondary
                anchors.verticalCenter: parent.verticalCenter
            }
            Text {
                text: tile.title
                font.family: Theme.font
                font.pixelSize: Theme.bodyLarge
                font.weight: Font.DemiBold
                color: Theme.textPrimary
                elide: Text.ElideRight
                width: Math.min(implicitWidth, col.width - 40)
                anchors.verticalCenter: parent.verticalCenter
            }
        }
        Text {
            visible: tile.subtitle !== ""
            text: tile.subtitle
            width: col.width
            wrapMode: Text.WordWrap
            font.family: Theme.font
            font.pixelSize: Theme.small
            color: Theme.textTertiary
        }
        Item {
            id: extra
            width: col.width
            height: childrenRect.height
        }
    }
    Rectangle {
        visible: tile.selected
        width: 18; height: 18; radius: 9
        anchors { right: parent.right; top: parent.top; margins: 10 }
        color: Theme.starlight
        Glyph { anchors.centerIn: parent; name: "check"; size: 10; color: "#141A3C" }
    }
    MouseArea {
        id: area
        anchors.fill: parent
        hoverEnabled: true
        cursorShape: Qt.PointingHandCursor
        onClicked: tile.clicked()
    }
}
