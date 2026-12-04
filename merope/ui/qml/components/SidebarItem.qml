import QtQuick
import ".."

// One sidebar navigation row (36 high, inset 8, radius 8). text, icon (Theme.icons name), selected,
// badge (count or short text; "" hides it), badgeTone. Signal clicked().
Item {
    id: item
    property string text: ""
    property string icon: ""
    property bool selected: false
    property string badge: ""
    property string badgeTone: "accent"
    signal clicked()
    width: parent ? parent.width : 228
    height: 36
    Accessible.role: Accessible.PageTab
    Accessible.name: text
    Accessible.selected: selected
    activeFocusOnTab: true
    Keys.onReturnPressed: item.clicked()
    Keys.onSpacePressed: item.clicked()

    Rectangle {
        id: plate
        anchors { fill: parent; leftMargin: Theme.inset; rightMargin: Theme.inset }
        radius: Theme.radiusSmall
        color: item.selected ? Theme.selected : (area.pressed ? Theme.press : area.containsMouse ? Theme.hover : "transparent")
        border.width: item.selected ? 1 : (item.activeFocus ? 2 : 0)
        border.color: item.activeFocus ? Theme.focusRing : Qt.alpha(Theme.starlight, 0.16)
        Behavior on color { ColorAnimation { duration: Theme.dur(Theme.fast) } }
        // starlight edge on the selected item
        Rectangle {
            width: 3
            height: item.selected ? 16 : 0
            radius: 1.5
            anchors { left: parent.left; leftMargin: -1; verticalCenter: parent.verticalCenter }
            color: Theme.starlight
            Behavior on height { NumberAnimation { duration: Theme.dur(Theme.base); easing.type: Easing.OutCubic } }
        }
        Glyph {
            id: glyph
            name: item.icon
            size: 15
            color: item.selected ? Theme.starlight : (area.containsMouse ? Theme.textSecondary : Theme.textTertiary)
            anchors { left: parent.left; leftMargin: 12; verticalCenter: parent.verticalCenter }
        }
        Text {
            text: item.text
            anchors { left: parent.left; leftMargin: 38; right: badgeChip.left; rightMargin: 6; verticalCenter: parent.verticalCenter }
            font.family: Theme.font
            font.pixelSize: Theme.body + 0.5
            font.weight: item.selected ? Font.DemiBold : Font.Normal
            color: item.selected ? Theme.textPrimary : (area.containsMouse ? Theme.textPrimary : Theme.textSecondary)
            elide: Text.ElideRight
        }
        Chip {
            id: badgeChip
            visible: item.badge !== ""
            text: item.badge
            tone: item.badgeTone
            small: true
            anchors { right: parent.right; rightMargin: 8; verticalCenter: parent.verticalCenter }
        }
    }
    MouseArea {
        id: area
        anchors.fill: plate
        hoverEnabled: true
        cursorShape: Qt.PointingHandCursor
        onClicked: item.clicked()
    }
}
