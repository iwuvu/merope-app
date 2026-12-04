import QtQuick
import QtQuick.Controls.Basic
import ".."

// A square, borderless icon button with a soft hover plate. iconName: Theme.icons name; tip: tooltip + a11y name.
Button {
    id: control
    property string iconName: ""
    property string tip: ""
    property int size: 30
    property color iconColor: Theme.textSecondary
    implicitWidth: size
    implicitHeight: size
    hoverEnabled: true
    focusPolicy: Qt.StrongFocus
    opacity: enabled ? 1 : 0.4
    Accessible.name: tip
    ToolTip.visible: tip !== "" && hovered
    ToolTip.delay: 600
    ToolTip.text: tip
    background: Rectangle {
        radius: Theme.radiusSmall
        color: control.down ? Theme.press : (control.hovered ? Theme.hover : "transparent")
        border.width: control.visualFocus ? 2 : 0
        border.color: Theme.focusRing
        Behavior on color { ColorAnimation { duration: Theme.dur(Theme.instant) } }
    }
    contentItem: Glyph {
        name: control.iconName
        size: Math.round(control.size * 0.47)
        color: control.hovered ? Theme.textPrimary : control.iconColor
    }
}
