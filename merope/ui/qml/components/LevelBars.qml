import QtQuick
import ".."

// Microphone level bars (HeyClicky waveform recipe: 5 bars, weights 0.4/0.7/1/0.7/0.4, level shaped
// L = (min(max(level-0.008,0)*2.85,1))^0.76, a slow sine shimmer). level: 0..1 raw mic level.
// barWidth/gap/maxHeight scale it up for settings ("mic test"); active: animate the shimmer.
Item {
    id: bars
    property real level: 0
    property int count: 5
    property real barWidth: 3
    property real gap: 3
    property real maxHeight: 22
    property color color: Theme.starlight
    property bool active: true
    property real t: 0
    readonly property real shaped: Math.pow(Math.min(Math.max(level - 0.008, 0) * 2.85, 1), 0.76)
    property real shown: shaped
    Behavior on shown { NumberAnimation { duration: 80 } }
    implicitWidth: count * barWidth + (count - 1) * gap
    implicitHeight: maxHeight
    NumberAnimation on t {
        running: bars.active && bars.visible && !Theme.reducedMotion
        from: 0; to: 2 * Math.PI / 3.6 * 10; duration: 10000
        loops: Animation.Infinite
    }
    Row {
        anchors.centerIn: parent
        spacing: bars.gap
        Repeater {
            model: bars.count
            Rectangle {
                id: bar
                required property int index
                readonly property real w: {
                    var mid = (bars.count - 1) / 2
                    return 1 - 0.6 * Math.abs(index - mid) / Math.max(mid, 1)
                }
                width: bars.barWidth
                radius: bars.barWidth / 2
                anchors.verticalCenter: parent.verticalCenter
                height: Math.min(bars.maxHeight, (3 + bars.shown * (bars.maxHeight - 5) * w
                        + 0.75 + 0.75 * Math.sin(3.6 * bars.t + 0.35 * index)) * 1.0)
                color: bars.color
                opacity: 0.55 + 0.45 * bars.shown
            }
        }
    }
}
