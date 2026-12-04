import QtQuick
import QtQuick.Controls.Basic
import ".."
import "../components"

// The Apps pill in Home's footer (HeyClicky AppsPill: 32 high, fully round, fill .11 / hover .17, label 11 px
// SemiBold, a chevron; tooltip "Connected apps" / "Connect apps"). Click -> the Integrations tab.
Button {
    id: p
    property int connected: 0
    height: 32
    implicitWidth: row.implicitWidth + 24
    hoverEnabled: true
    focusPolicy: Qt.NoFocus
    Accessible.name: "Apps"
    ToolTip.visible: hovered
    ToolTip.delay: 500
    ToolTip.text: connected > 0 ? "Connected apps" : "Connect apps"
    background: Rectangle {
        radius: height / 2
        color: p.down ? Qt.alpha(Theme.starlight, 0.16) : (p.hovered ? Qt.alpha(Theme.starlight, 0.11) : Qt.alpha(Theme.starlight, 0.06))
        border.width: 1
        border.color: Qt.alpha(Theme.starlight, p.hovered ? 0.24 : 0.12)
        Behavior on color { ColorAnimation { duration: Theme.dur(Theme.instant) } }
    }
    contentItem: Item {
        Row {
            id: row
            anchors.centerIn: parent
            spacing: 6
            Glyph { text: "\uE71D"; size: 11; color: Qt.alpha(Theme.starlight, 0.9); anchors.verticalCenter: parent.verticalCenter }
            Text {
                text: p.connected > 0 ? p.connected + " connected" : "Connect apps"
                font.family: Theme.font
                font.pixelSize: 11
                font.weight: Font.DemiBold
                color: Qt.alpha(Theme.starCore, 0.78)
                anchors.verticalCenter: parent.verticalCenter
            }
            Glyph { name: "chevronRight"; size: 8; font.weight: Font.Bold; color: Qt.alpha(Theme.starCore, 0.6); anchors.verticalCenter: parent.verticalCenter }
        }
    }
}
