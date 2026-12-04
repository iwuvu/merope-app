import QtQuick
import ".."

// Small status pill. tone: neutral | accent | gold | success | danger | warning | violet.
// dot: leading status dot; pulse: the dot breathes (e.g. "Working"). icon: Theme.icons name.
Rectangle {
    id: chip
    property string text: ""
    property string tone: "neutral"
    property string icon: ""
    property bool dot: false
    property bool pulse: false
    property bool small: false
    readonly property color toneColor: Theme.tone(tone)
    implicitHeight: small ? 20 : 24
    implicitWidth: row.implicitWidth + (small ? 14 : 18)
    radius: height / 2
    color: tone === "neutral" ? Qt.rgba(0.62, 0.72, 1, 0.08) : Qt.alpha(toneColor, 0.13)
    border.width: 1
    border.color: tone === "neutral" ? Theme.borderSubtle : Qt.alpha(toneColor, 0.28)
    Row {
        id: row
        anchors.centerIn: parent
        spacing: 6
        Rectangle {
            visible: chip.dot
            width: 6; height: 6; radius: 3
            anchors.verticalCenter: parent.verticalCenter
            color: chip.toneColor
            SequentialAnimation on opacity {
                running: chip.pulse && chip.visible && !Theme.reducedMotion
                loops: Animation.Infinite
                NumberAnimation { to: 0.35; duration: 700; easing.type: Easing.InOutSine }
                NumberAnimation { to: 1.0; duration: 700; easing.type: Easing.InOutSine }
            }
        }
        Glyph {
            visible: chip.icon !== ""
            name: chip.icon
            size: chip.small ? 10 : 12
            color: chip.tone === "neutral" ? Theme.textSecondary : chip.toneColor
            anchors.verticalCenter: parent.verticalCenter
        }
        Text {
            text: chip.text
            font.family: Theme.font
            font.pixelSize: chip.small ? Theme.caption : Theme.small
            font.weight: Font.Medium
            color: chip.tone === "neutral" ? Theme.textSecondary : Qt.lighter(chip.toneColor, 1.08)
            anchors.verticalCenter: parent.verticalCenter
        }
    }
}
