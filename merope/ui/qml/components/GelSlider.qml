import QtQuick
import QtQuick.Controls.Basic
import ".."

// Slider with a starlight gel fill and a star-core thumb. from/to/value/stepSize as on Slider; onMoved.
// valueText: shown to the right (e.g. "1.25x"); set showValue: false to hide.
Slider {
    id: control
    property string valueText: Number(value).toFixed(stepSize > 0 && stepSize < 1 ? 2 : 0)
    property bool showValue: true
    implicitWidth: 220
    implicitHeight: 28
    hoverEnabled: true
    focusPolicy: Qt.StrongFocus
    rightPadding: showValue ? valueLabel.implicitWidth + 12 : 0
    opacity: enabled ? 1 : 0.45
    background: Item {
        x: control.leftPadding
        y: control.topPadding + control.availableHeight / 2 - 3
        width: control.availableWidth
        height: 6
        Rectangle {
            anchors.fill: parent
            radius: 3
            color: "#1A2050"
            border.width: 1
            border.color: Theme.borderSubtle
        }
        Rectangle {
            width: control.visualPosition * parent.width
            height: parent.height
            radius: 3
            gradient: Gradient {
                orientation: Gradient.Horizontal
                GradientStop { position: 0; color: "#6E86D8" }
                GradientStop { position: 1; color: Theme.starlight }
            }
        }
    }
    handle: Rectangle {
        x: control.leftPadding + control.visualPosition * (control.availableWidth - width)
        y: control.topPadding + control.availableHeight / 2 - height / 2
        width: 18
        height: 18
        radius: 9
        gradient: Gradient {
            GradientStop { position: 0; color: "#FFFFFF" }
            GradientStop { position: 1; color: "#D6E2FF" }
        }
        border.width: 1
        border.color: "#6F8BE0"
        scale: control.pressed ? 1.12 : (control.hovered ? 1.05 : 1)
        Behavior on scale { NumberAnimation { duration: Theme.dur(Theme.fast); easing.type: Easing.OutBack } }
        Rectangle {
            anchors.centerIn: parent
            width: 6; height: 6; radius: 3
            color: Theme.starlight
        }
        Rectangle {
            visible: control.visualFocus
            anchors.fill: parent
            anchors.margins: -4
            radius: width / 2
            color: "transparent"
            border.width: 2
            border.color: Theme.focusRing
        }
    }
    Text {
        id: valueLabel
        visible: control.showValue
        anchors { right: parent.right; verticalCenter: parent.verticalCenter }
        text: control.valueText
        font.family: Theme.font
        font.pixelSize: Theme.small
        font.features: { "tnum": 1 }
        color: Theme.textSecondary
    }
}
