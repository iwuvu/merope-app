import QtQuick
import QtQuick.Controls.Basic
import ".."

// Merope's switch (named StarSwitch so it doesn't shadow Controls' Switch). 40x22; on = starlight gel track
// with a star-core thumb that carries a tiny sparkle. Use `checked` and the `toggled` signal (from Switch).
Switch {
    id: control
    padding: 0
    spacing: 0
    implicitWidth: 40
    implicitHeight: 22
    focusPolicy: Qt.StrongFocus
    hoverEnabled: true
    indicator: Rectangle {
        id: track
        implicitWidth: 40
        implicitHeight: 22
        radius: 11
        x: control.leftPadding
        y: control.topPadding + (control.availableHeight - height) / 2
        opacity: control.enabled ? 1 : 0.45
        color: control.checked ? Theme.starlight : (control.hovered ? "#262D63" : "#1E2453")
        border.width: 1
        border.color: control.checked ? "#C9D8FF" : Theme.border
        Behavior on color { ColorAnimation { duration: Theme.dur(Theme.fast) } }
        gradient: Gradient {
            GradientStop { position: 0.0; color: control.checked ? "#C8D7FF" : (control.hovered ? "#262D63" : "#1C2250") }
            GradientStop { position: 1.0; color: control.checked ? "#8EAAF5" : (control.hovered ? "#20275A" : "#171C46") }
        }
        Rectangle {
            id: thumb
            width: 16; height: 16; radius: 8
            y: 3
            x: control.checked ? parent.width - width - 3 : 3
            color: control.checked ? "#FFFFFF" : "#B9C6EC"
            border.width: 1
            border.color: control.checked ? "#6F8BE0" : Qt.rgba(0, 0, 0, 0.25)
            scale: control.pressed ? 0.9 : 1
            Behavior on x { SpringAnimation { spring: Theme.springs.control.spring; damping: Theme.springs.control.damping; epsilon: 0.25 } enabled: !Theme.reducedMotion }
            Behavior on scale { NumberAnimation { duration: Theme.dur(Theme.instant) } }
            Text {
                anchors.centerIn: parent
                text: "✦"
                font.pixelSize: 8
                color: Theme.starlight
                opacity: control.checked ? 1 : 0
                Behavior on opacity { NumberAnimation { duration: Theme.dur(Theme.fast) } }
            }
        }
        Rectangle {
            visible: control.visualFocus
            anchors.fill: parent; anchors.margins: -3
            radius: 14; color: "transparent"
            border.width: 2; border.color: Theme.focusRing
        }
    }
    contentItem: Item {}
}
