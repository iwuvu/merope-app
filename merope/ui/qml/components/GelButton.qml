import QtQuick
import QtQuick.Controls.Basic
import ".."

// Merope's gel button: vertical gradient, 1 px stroke, embossed label (HeyClicky's gel recipe, night palette).
// variant: "primary" (starlight gel) | "secondary" (indigo) | "danger" (coral) | "gold" (the one chosen thing)
//        | "ghost" (text only). small: 26 high. iconName: Theme.icons name. busy: label dims, three dots pulse.
Button {
    id: control
    property string variant: "primary"
    property bool small: false
    property string iconName: ""
    property bool busy: false
    readonly property var pal: ({
        primary:   { g: ["#F4F8FF", "#DCE6FF", "#B3C8FF", "#9DB8FF", "#A9C2FF"], stroke: "#2B3A86", text: "#141A3C", emboss: Qt.rgba(1, 1, 1, 0.7) },
        secondary: { g: ["#2C3475", "#262D69", "#1F255A", "#1B2152", "#1D2357"], stroke: "#39448A", text: "#F4F8FF", emboss: Qt.rgba(0, 0, 0, 0.45) },
        danger:    { g: ["#FFD9D2", "#FFB9AD", "#F68E7D", "#E9715F", "#EE7C6A"], stroke: "#7A2417", text: "#2A0E09", emboss: Qt.rgba(1, 1, 1, 0.55) },
        gold:      { g: ["#FFF3D6", "#FFE3A3", "#FFCF6B", "#FFC95C", "#FFD27A"], stroke: "#7A5200", text: "#2A1E00", emboss: Qt.rgba(1, 1, 1, 0.6) },
        ghost:     { g: ["#00000000", "#00000000", "#00000000", "#00000000", "#00000000"], stroke: "#00000000", text: "#9DB8FF", emboss: "#00000000" }
    })
    readonly property var p: pal[variant] || pal.primary
    readonly property bool ghost: variant === "ghost"
    implicitHeight: small ? Theme.controlHeightSmall : Theme.controlHeight
    implicitWidth: Math.max(small ? 56 : 72, label.implicitWidth + (small ? 22 : 30))
    hoverEnabled: true
    focusPolicy: Qt.StrongFocus
    opacity: enabled ? 1 : 0.45
    scale: down ? 0.97 : 1
    Accessible.name: text
    Behavior on scale { NumberAnimation { duration: Theme.dur(Theme.instant); easing.type: Easing.OutQuad } }
    background: Rectangle {
        radius: control.small ? 8 : 9
        border.width: control.ghost ? 0 : 1
        border.color: control.p.stroke
        gradient: Gradient {
            GradientStop { position: 0.0; color: control.p.g[0] }
            GradientStop { position: 0.18; color: control.p.g[1] }
            GradientStop { position: 0.5; color: control.p.g[2] }
            GradientStop { position: 0.82; color: control.p.g[3] }
            GradientStop { position: 1.0; color: control.p.g[4] }
        }
        // hover sheen / press shade (ghost: the plate itself)
        Rectangle {
            anchors.fill: parent
            radius: parent.radius
            color: control.down ? (control.ghost ? Theme.press : Qt.rgba(0, 0, 0, 0.12))
                 : control.hovered ? (control.ghost ? Theme.hover : Qt.rgba(1, 1, 1, 0.08)) : "transparent"
            Behavior on color { ColorAnimation { duration: Theme.dur(Theme.instant) } }
        }
        // inner top highlight: the "gel"
        Rectangle {
            visible: !control.ghost
            anchors { left: parent.left; right: parent.right; top: parent.top; margins: 1 }
            height: parent.height * 0.45
            radius: parent.radius - 1
            gradient: Gradient {
                GradientStop { position: 0; color: Qt.rgba(1, 1, 1, control.variant === "secondary" ? 0.07 : 0.28) }
                GradientStop { position: 1; color: Qt.rgba(1, 1, 1, 0) }
            }
        }
        Rectangle {
            visible: control.visualFocus
            anchors.fill: parent
            anchors.margins: -3
            radius: parent.radius + 3
            color: "transparent"
            border.width: 2
            border.color: Theme.focusRing
        }
    }
    contentItem: Item {
        implicitWidth: label.implicitWidth
        implicitHeight: label.implicitHeight
        Row {
            id: label
            anchors.centerIn: parent
            spacing: 6
            opacity: control.busy ? 0 : 1
            Glyph {
                visible: control.iconName !== ""
                name: control.iconName
                size: control.small ? 11 : 13
                color: control.p.text
                anchors.verticalCenter: parent.verticalCenter
            }
            Item {
                width: txt.implicitWidth
                height: txt.implicitHeight
                anchors.verticalCenter: parent.verticalCenter
                Text {  // the emboss: a soft copy one pixel off
                    visible: control.enabled
                    y: control.variant === "secondary" ? -1 : 1
                    text: control.text
                    font: txt.font
                    color: control.p.emboss
                }
                Text {
                    id: txt
                    text: control.text
                    font.family: Theme.font
                    font.pixelSize: control.small ? Theme.small : Theme.body
                    font.weight: Font.DemiBold
                    color: control.p.text
                }
            }
        }
        Row {
            anchors.centerIn: parent
            visible: control.busy
            spacing: 4
            Repeater {
                model: 3
                Rectangle {
                    id: dot
                    required property int index
                    width: 5
                    height: 5
                    radius: 2.5
                    color: control.p.text
                    opacity: 0.3
                    SequentialAnimation on opacity {
                        running: control.busy && !Theme.reducedMotion
                        loops: Animation.Infinite
                        PauseAnimation { duration: dot.index * 140 }
                        NumberAnimation { from: 0.25; to: 1; duration: 320 }
                        NumberAnimation { from: 1; to: 0.25; duration: 320 }
                        PauseAnimation { duration: (2 - dot.index) * 140 }
                    }
                }
            }
        }
    }
}
