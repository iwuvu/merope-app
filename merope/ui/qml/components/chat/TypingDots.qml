import QtQuick
import "../.."

// Three soft dots that rise and fade in turn: Merope is thinking. running: animate (off when hidden).
Row {
    id: dots
    property bool running: true
    property color color: Theme.mist
    spacing: 5
    Repeater {
        model: 3
        Rectangle {
            id: dot
            required property int index
            width: 6
            height: 6
            radius: 3
            color: dots.color
            opacity: 0.35
            transform: Translate { id: lift; y: 0 }
            SequentialAnimation {
                running: dots.running && dots.visible && !Theme.reducedMotion
                loops: Animation.Infinite
                PauseAnimation { duration: dot.index * 160 }
                ParallelAnimation {
                    NumberAnimation { target: dot; property: "opacity"; to: 1.0; duration: 280; easing.type: Easing.OutQuad }
                    NumberAnimation { target: lift; property: "y"; to: -3; duration: 280; easing.type: Easing.OutQuad }
                }
                ParallelAnimation {
                    NumberAnimation { target: dot; property: "opacity"; to: 0.35; duration: 380; easing.type: Easing.InOutQuad }
                    NumberAnimation { target: lift; property: "y"; to: 0; duration: 380; easing.type: Easing.InOutQuad }
                }
                PauseAnimation { duration: (2 - dot.index) * 160 + 200 }
            }
        }
    }
}
