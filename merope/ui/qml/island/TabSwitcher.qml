import QtQuick
import QtQuick.Controls.Basic
import ".."
import "../components"

// The island's header row (HeyClicky NotchTabSwitcher): [left group] [gap] [pill] [right group] [open in window],
// column spacing 6. Groups: 2 padding, 2 spacing, radius 14, a 5 % starlight plate. Buttons 34 x 24. The capsule
// (34 x 24, radius 12, 14 %) slides under the selected button on a (0.28 s, 0.86) spring; no slide on first place.
Item {
    id: sw
    property string current: "home"
    property var leftTabs: []
    property var rightTabs: []
    property Item pill: null
    signal picked(string id)
    signal fold()

    readonly property var allTabs: leftTabs.concat(rightTabs)
    function cycle(step) {
        var i = allTabs.findIndex(t => t.id === current)
        if (allTabs.length) picked(allTabs[(i + step + allTabs.length) % allTabs.length].id)
    }
    onPillChanged: if (pill) { pill.parent = pillSlot; pill.anchors.verticalCenter = pillSlot.verticalCenter; pill.anchors.right = pillSlot.right }

    // ---- capsule (under the buttons): its slot is computed from the groups' layout, so it follows resizes too
    readonly property var capsuleSpring: Theme.mkSpring(0.28, 0.86)
    readonly property int leftIndex: leftTabs.findIndex(t => t.id === current)
    readonly property int rightIndex: rightTabs.findIndex(t => t.id === current)
    readonly property real capsuleX: leftIndex >= 0 ? leftGroup.x + 2 + leftIndex * 36
                                   : rightIndex >= 0 ? rightGroup.x + 2 + rightIndex * 36 : -1
    property bool settled: false   // no slide on the first placement (HeyClicky PlaceCapsule)
    Component.onCompleted: Qt.callLater(() => sw.settled = true)

    Rectangle {
        id: capsule
        objectName: "tabCapsule"
        x: sw.capsuleX
        y: (sw.height - height) / 2
        width: 34; height: 24; radius: 12
        color: Qt.alpha(Theme.starlight, 0.16)
        border.width: 1
        border.color: Qt.alpha(Theme.starlight, 0.10)
        opacity: sw.capsuleX >= 0 ? 1 : 0
        z: 1
        Behavior on x {
            enabled: sw.settled && !Theme.reducedMotion
            SpringAnimation { spring: sw.capsuleSpring.spring; damping: sw.capsuleSpring.damping; epsilon: 0.25 }
        }
    }

    Row {
        id: row
        anchors.fill: parent
        spacing: 6
        z: 2

        Rectangle {   // left group
            id: leftGroup
            anchors.verticalCenter: parent.verticalCenter
            width: leftRow.width + 4; height: 28; radius: 14
            color: Qt.alpha(Theme.starlight, 0.05)
            Row {
                id: leftRow
                x: 2; y: 2
                spacing: 2
                Repeater {
                    id: leftRep
                    model: sw.leftTabs
                    IslandTabButton {
                        required property var modelData
                        tabId: modelData.id
                        title: modelData.title
                        iconName: modelData.icon || ""
                        star: !!modelData.star
                        selected: sw.current === modelData.id
                        onClicked: sw.picked(modelData.id)
                    }
                }
            }
        }
        Item {   // the gap, with the pill right-aligned in it
            id: pillSlot
            anchors.verticalCenter: parent.verticalCenter
            width: row.width - leftGroup.width - rightGroup.width - foldButton.width - 3 * row.spacing
            height: 28
            clip: false
        }
        Rectangle {   // right group
            id: rightGroup
            anchors.verticalCenter: parent.verticalCenter
            width: rightRow.width + 4; height: 28; radius: 14
            color: Qt.alpha(Theme.starlight, 0.05)
            Row {
                id: rightRow
                x: 2; y: 2
                spacing: 2
                Repeater {
                    id: rightRep
                    model: sw.rightTabs
                    IslandTabButton {
                        required property var modelData
                        tabId: modelData.id
                        title: modelData.title
                        iconName: modelData.icon || ""
                        selected: sw.current === modelData.id
                        onClicked: sw.picked(modelData.id)
                    }
                }
            }
        }
        // "Open in a window" (HeyClicky ExpandToWindowButton, 32 on a gel; 28 here to sit in the 30-high row)
        Button {
            id: foldButton
            objectName: "islandFold"
            anchors.verticalCenter: parent.verticalCenter
            width: 28; height: 28
            hoverEnabled: true
            focusPolicy: Qt.NoFocus
            Accessible.name: "Open in a window"
            ToolTip.visible: hovered
            ToolTip.delay: 500
            ToolTip.text: "Open in a window"
            scale: down ? 0.92 : (hovered ? 1.06 : 1)
            Behavior on scale { NumberAnimation { duration: Theme.dur(Theme.fast); easing.type: Easing.OutCubic } }
            background: Rectangle {
                radius: 14
                gradient: Gradient {
                    GradientStop { position: 0; color: Qt.alpha(Theme.starlight, foldButton.hovered ? 0.16 : 0.10) }
                    GradientStop { position: 1; color: Qt.alpha(Theme.starlight, foldButton.hovered ? 0.08 : 0.04) }
                }
                border.width: 1
                border.color: Qt.alpha(Theme.starlight, foldButton.hovered ? 0.28 : 0.16)
            }
            contentItem: Glyph {
                text: ""
                size: 11
                font.weight: Font.DemiBold
                color: Qt.alpha(Theme.starCore, foldButton.hovered ? 0.92 : 0.75)
            }
            onClicked: sw.fold()
        }
    }
}
