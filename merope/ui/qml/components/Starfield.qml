import QtQuick
import ".."

// A faint night sky texture: a cached, seamlessly tiled pinpoint image (image://merope/starfield) plus a few
// stars that twinkle slowly. Cheap: one texture, `twinkles` small items, animations only while visible.
// Use on the sidebar / backgrounds only (never behind text the user is reading).
Item {
    id: field
    property int seed: 23
    property real density: 1.0
    property int tile: 384
    property real strength: 0.55
    property int twinkles: 5
    clip: true
    Image {
        anchors.fill: parent
        source: "image://merope/starfield/" + field.tile + "/" + field.seed + "/" + field.density
        fillMode: Image.Tile
        horizontalAlignment: Image.AlignLeft
        verticalAlignment: Image.AlignTop
        opacity: field.strength
        smooth: false
        cache: true
        asynchronous: false
    }
    Repeater {
        model: field.twinkles
        Item {
            id: tw
            required property int index
            // deterministic spots from the seed
            readonly property real fx: ((Math.sin((tw.index + 1) * 12.9898 + field.seed) * 43758.5453) % 1 + 1) % 1
            readonly property real fy: ((Math.sin((tw.index + 1) * 78.233 + field.seed * 3) * 12543.237) % 1 + 1) % 1
            x: 8 + fx * Math.max(0, field.width - 16)
            y: 8 + fy * Math.max(0, field.height - 16)
            width: 1
            height: 1
            Rectangle {
                id: halo
                anchors.centerIn: parent
                width: 7; height: 7; radius: 3.5
                color: Qt.alpha(Theme.starlight, 0.16)
            }
            Rectangle {
                anchors.centerIn: parent
                width: 1.8; height: 1.8; radius: 0.9
                color: Theme.starCore
                opacity: halo.opacity * 1.6
            }
            SequentialAnimation {
                running: field.visible && !Theme.reducedMotion
                loops: Animation.Infinite
                PauseAnimation { duration: 600 + tw.index * 900 }
                NumberAnimation { target: halo; property: "opacity"; to: 0.15; duration: 1600; easing.type: Easing.InOutSine }
                NumberAnimation { target: halo; property: "opacity"; to: 0.7; duration: 1600; easing.type: Easing.InOutSine }
            }
            Component.onCompleted: halo.opacity = 0.5
        }
    }
}
