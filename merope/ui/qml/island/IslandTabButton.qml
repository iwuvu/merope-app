import QtQuick
import QtQuick.Controls.Basic
import ".."
import "../components"

// One switcher button (HeyClicky: Pressable 34 x 24, glyph 11 px SemiBold; tint 0.50 idle / 0.75 hover /
// 0.92 selected). Home shows Merope's star instead of a glyph.
Button {
    id: b
    property string tabId: ""
    property string title: ""
    property string iconName: ""
    property bool star: false
    property bool selected: false
    objectName: "tab-" + tabId
    width: 34
    height: 24
    hoverEnabled: true
    focusPolicy: Qt.NoFocus
    Accessible.name: title
    Accessible.description: selected ? "Selected" : ""
    ToolTip.visible: hovered
    ToolTip.delay: 500
    ToolTip.text: title
    readonly property real tint: selected ? 0.92 : (hovered ? 0.75 : 0.5)
    background: Item {}
    contentItem: Item {
        Glyph {
            anchors.centerIn: parent
            visible: !b.star
            name: b.iconName
            size: 12
            font.weight: Font.DemiBold
            color: Qt.alpha(Theme.starCore, b.tint)
            Behavior on color { ColorAnimation { duration: Theme.dur(Theme.instant) } }
        }
        StarMark {
            id: mark
            anchors.centerIn: parent
            visible: b.star
            size: 15
            bloom: b.selected ? 0.55 : 0
            color: Qt.tint(Theme.starlight, Qt.rgba(1, 1, 1, b.selected ? 0.25 : 0))
            opacity: b.tint + 0.08
            scale: blink.running ? 1 : 1
        }
    }
    SequentialAnimation {   // Home blinks the mark when picked (BrandMark.BlinkOnce)
        id: blink
        NumberAnimation { target: mark; property: "scale"; to: 1.22; duration: Theme.dur(110); easing.type: Easing.OutCubic }
        NumberAnimation { target: mark; property: "scale"; to: 1.0; duration: Theme.dur(220); easing.type: Easing.OutBack }
    }
    onClicked: if (star && !Theme.reducedMotion) blink.restart()
}
