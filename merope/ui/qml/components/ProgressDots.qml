import QtQuick
import ".."

// Step dots for tours and wizards: the current step is a longer starlight pill with a faint glow, done steps are
// lit dots, steps ahead are dim. count, current (0-based). Signal clicked(int index) when interactive is true.
Row {
    id: dots
    property int count: 5
    property int current: 0
    property bool interactive: false
    signal clicked(int index)
    spacing: 6
    Accessible.role: Accessible.ProgressBar
    Accessible.name: "Step " + (current + 1) + " of " + count
    Repeater {
        model: dots.count
        Item {
            id: d
            required property int index
            readonly property bool isCurrent: index === dots.current
            height: 6
            width: isCurrent ? 20 : 6
            Behavior on width { SpringAnimation { spring: Theme.springs.content.spring; damping: Theme.springs.content.damping; epsilon: 0.25 } enabled: !Theme.reducedMotion }
            Rectangle {  // glow under the current pill
                anchors.centerIn: parent
                width: parent.width + 8
                height: 14
                radius: 7
                color: Qt.alpha(Theme.starlight, 0.16)
                opacity: d.isCurrent ? 1 : 0
                Behavior on opacity { NumberAnimation { duration: Theme.dur(Theme.base) } }
            }
            Rectangle {
                anchors.fill: parent
                radius: 3
                color: d.isCurrent ? Theme.starlight : d.index < dots.current ? Qt.alpha(Theme.starlight, 0.55) : Qt.rgba(0.62, 0.72, 1, 0.18)
                Behavior on color { ColorAnimation { duration: Theme.dur(Theme.base) } }
            }
            MouseArea {
                anchors.fill: parent
                anchors.margins: -4
                enabled: dots.interactive
                cursorShape: dots.interactive ? Qt.PointingHandCursor : Qt.ArrowCursor
                onClicked: dots.clicked(d.index)
            }
        }
    }
}
