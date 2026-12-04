import QtQuick
import QtQuick.Controls.Basic
import ".."
import "../components"

// The right-side pill of the island header (HeyClicky's plan/update pill slot): the current model ("Sonnet"),
// click -> the quick switch menu. While listening is paused it says so (click resumes).
Button {
    id: p
    property string label: ""
    property bool paused: false
    property bool open: false
    objectName: "islandModelPill"
    height: 24
    width: Math.min(implicitWidth, 190)
    implicitWidth: row.implicitWidth + 20
    hoverEnabled: true
    focusPolicy: Qt.NoFocus
    Accessible.name: paused ? "Listening paused. Resume" : "Model: " + label
    ToolTip.visible: hovered
    ToolTip.delay: 600
    ToolTip.text: paused ? "Listening is paused. Click to resume" : "Switch model"
    background: Rectangle {
        radius: 12
        color: p.open || p.down ? Qt.alpha(Theme.starlight, 0.14) : (p.hovered ? Qt.alpha(Theme.starlight, 0.10) : Qt.alpha(Theme.starlight, 0.05))
        border.width: 1
        border.color: p.paused ? Qt.alpha(Theme.gold, 0.45) : Qt.alpha(Theme.starlight, p.hovered || p.open ? 0.22 : 0.10)
        Behavior on color { ColorAnimation { duration: Theme.dur(Theme.instant) } }
    }
    contentItem: Item {
        Row {
            id: row
            anchors.centerIn: parent
            spacing: 6
            Rectangle {
                visible: p.paused
                width: 6; height: 6; radius: 3
                color: Theme.gold
                anchors.verticalCenter: parent.verticalCenter
            }
            Glyph {
                visible: !p.paused
                name: "model"
                size: 11
                color: Qt.alpha(Theme.starlight, 0.85)
                anchors.verticalCenter: parent.verticalCenter
            }
            Text {
                text: p.paused ? "Paused" : (p.label || "Model")
                font.family: Theme.font
                font.pixelSize: 11
                font.weight: Font.DemiBold
                color: p.paused ? Theme.gold : Qt.alpha(Theme.starCore, 0.86)
                elide: Text.ElideRight
                width: Math.min(implicitWidth, 130)
                anchors.verticalCenter: parent.verticalCenter
            }
            Glyph {
                visible: !p.paused
                name: "chevronDown"
                size: 8
                font.weight: Font.Bold
                color: Qt.alpha(Theme.starCore, 0.6)
                rotation: p.open ? 180 : 0
                Behavior on rotation { NumberAnimation { duration: Theme.dur(Theme.fast) } }
                anchors.verticalCenter: parent.verticalCenter
            }
        }
    }
}
