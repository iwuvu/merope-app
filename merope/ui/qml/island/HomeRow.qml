import QtQuick
import ".."
import "../components"

// A Home row: an agent dot (or a glyph), a kicker (agent name), a title and trailing content inside (chip, pill).
Rectangle {
    id: r
    property color dotColor: Theme.starlight
    property string glyph: ""
    property string kicker: ""
    property string title: ""
    property string detail: ""
    property bool compactRow: false
    default property alias trailing: trail.data
    signal clicked()
    height: compactRow ? 34 : 44
    radius: 10
    color: area.pressed ? Qt.alpha(Theme.starlight, 0.11) : (area.containsMouse ? Qt.alpha(Theme.starlight, 0.08) : Qt.alpha(Theme.starlight, 0.04))
    border.width: 1
    border.color: area.containsMouse ? Theme.border : Theme.borderSubtle
    Behavior on color { ColorAnimation { duration: Theme.dur(Theme.instant) } }

    MouseArea {
        id: area
        anchors.fill: parent
        hoverEnabled: true
        cursorShape: Qt.PointingHandCursor
        onClicked: r.clicked()
    }
    Item {
        id: lead
        anchors { left: parent.left; leftMargin: 12; verticalCenter: parent.verticalCenter }
        width: 14; height: 14
        Rectangle {   // the agent's star colour, with a little glow
            visible: r.glyph === ""
            anchors.centerIn: parent
            width: 8; height: 8; radius: 4
            color: r.dotColor
            Rectangle { anchors.centerIn: parent; width: 16; height: 16; radius: 8; color: Qt.alpha(r.dotColor, 0.16); z: -1 }
        }
        Glyph {
            visible: r.glyph !== ""
            anchors.centerIn: parent
            name: r.glyph
            size: 13
            color: Theme.textTertiary
        }
    }
    Column {
        anchors { left: lead.right; leftMargin: 10; right: trail.left; rightMargin: 10; verticalCenter: parent.verticalCenter }
        spacing: 1
        Text {
            width: parent.width
            visible: r.kicker !== ""
            text: r.kicker
            elide: Text.ElideRight
            font.family: Theme.font
            font.pixelSize: Theme.caption
            font.weight: Font.DemiBold
            color: Qt.lighter(r.dotColor, 1.15)
        }
        Text {
            width: parent.width
            text: r.title
            elide: Text.ElideRight
            font.family: Theme.font
            font.pixelSize: Theme.body
            color: Theme.textPrimary
        }
    }
    Row {
        id: trail
        anchors { right: parent.right; rightMargin: 10; verticalCenter: parent.verticalCenter }
        spacing: 8
    }
}
