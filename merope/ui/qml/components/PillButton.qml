import QtQuick
import QtQuick.Controls.Basic
import ".."

// A quiet rounded pill (suggestions, filters, "Try saying"). checkable/checked for toggle pills.
// iconName: Theme.icons name. accent: tint used when checked (default starlight). small: 26 high.
Button {
    id: control
    property string iconName: ""
    property color accent: Theme.starlight
    property bool small: false
    implicitHeight: small ? 26 : 30
    implicitWidth: row.implicitWidth + (small ? 20 : 26)
    hoverEnabled: true
    focusPolicy: Qt.StrongFocus
    opacity: enabled ? 1 : 0.45
    Accessible.name: text
    background: Rectangle {
        radius: height / 2
        color: control.checked ? Qt.alpha(control.accent, 0.16)
             : control.down ? Theme.press : control.hovered ? Qt.rgba(0.62, 0.72, 1, 0.1) : Qt.rgba(0.62, 0.72, 1, 0.05)
        border.width: 1
        border.color: control.checked ? Qt.alpha(control.accent, 0.5) : (control.hovered ? Theme.border : Theme.borderSubtle)
        Behavior on color { ColorAnimation { duration: Theme.dur(Theme.instant) } }
        Rectangle {
            visible: control.visualFocus
            anchors.fill: parent
            anchors.margins: -3
            radius: height / 2
            color: "transparent"
            border.width: 2
            border.color: Theme.focusRing
        }
    }
    contentItem: Item {
        implicitWidth: row.implicitWidth
        implicitHeight: row.implicitHeight
        Row {
            id: row
            anchors.centerIn: parent
            spacing: 6
            Glyph {
                visible: control.iconName !== ""
                name: control.iconName
                size: control.small ? 11 : 12
                color: control.checked ? control.accent : Theme.textSecondary
                anchors.verticalCenter: parent.verticalCenter
            }
            Text {
                text: control.text
                font.family: Theme.font
                font.pixelSize: control.small ? Theme.small : Theme.body
                color: control.checked || control.hovered ? Theme.textPrimary : Theme.textSecondary
                anchors.verticalCenter: parent.verticalCenter
            }
        }
    }
}
