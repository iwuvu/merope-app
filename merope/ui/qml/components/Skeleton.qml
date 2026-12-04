import QtQuick
import ".."

// Loading placeholder with a soft starlight shimmer sweeping across (runs only while visible).
//   Skeleton { width: 220; height: 14 }   lines: N stacks N bars (the last one shorter).
Item {
    id: sk
    property int lines: 1
    property int lineHeight: 12
    property int lineGap: 10
    property real radius: lines > 1 ? lineHeight / 2 : Theme.radiusSmall
    implicitWidth: 240
    implicitHeight: lines > 1 ? lines * lineHeight + (lines - 1) * lineGap : 16
    Column {
        anchors.fill: parent
        spacing: sk.lineGap
        Repeater {
            model: sk.lines
            Rectangle {
                id: bar
                required property int index
                width: sk.lines > 1 && index === sk.lines - 1 ? sk.width * 0.6 : sk.width
                height: sk.lines > 1 ? sk.lineHeight : sk.height
                radius: sk.radius
                color: Qt.rgba(0.62, 0.72, 1, 0.07)
                clip: true
                Rectangle {
                    id: sheen
                    width: Math.max(80, bar.width * 0.35)
                    height: bar.height
                    x: -width
                    gradient: Gradient {
                        orientation: Gradient.Horizontal
                        GradientStop { position: 0; color: Qt.rgba(0.62, 0.72, 1, 0) }
                        GradientStop { position: 0.5; color: Qt.rgba(0.62, 0.72, 1, 0.10) }
                        GradientStop { position: 1; color: Qt.rgba(0.62, 0.72, 1, 0) }
                    }
                    SequentialAnimation on x {
                        running: sk.visible && !Theme.reducedMotion
                        loops: Animation.Infinite
                        NumberAnimation { from: -sheen.width; to: bar.width; duration: 1100; easing.type: Easing.InOutQuad }
                        PauseAnimation { duration: 500 }
                    }
                }
            }
        }
    }
}
