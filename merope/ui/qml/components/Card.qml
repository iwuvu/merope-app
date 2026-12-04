import QtQuick
import ".."

// A raised night surface with a hairline border. Put content inside; `padding` insets it.
// tone: "" | "accent" | "gold" | "danger" tints the border. hoverable: lifts on hover. Signal clicked.
Rectangle {
    id: card
    property int padding: Theme.lg
    property string tone: ""
    property bool hoverable: false
    property bool hovered: hoverArea.containsMouse
    default property alias content: inner.data
    signal clicked()
    radius: Theme.radius
    color: hoverable && hovered ? Theme.cardHover : Theme.card
    border.width: 1
    border.color: tone === "" ? Theme.borderSubtle : Qt.alpha(Theme.tone(tone), 0.45)
    implicitWidth: inner.childrenRect.width + 2 * padding
    implicitHeight: inner.childrenRect.height + 2 * padding
    Behavior on color { ColorAnimation { duration: Theme.dur(Theme.fast) } }
    // a faint top highlight: night surfaces catch a little starlight on their upper edge
    Rectangle {
        anchors { left: parent.left; right: parent.right; top: parent.top; margins: 1 }
        height: 1; radius: card.radius
        color: Qt.rgba(0.85, 0.9, 1, 0.05)
    }
    MouseArea {
        id: hoverArea
        anchors.fill: parent
        enabled: card.hoverable
        hoverEnabled: card.hoverable
        cursorShape: card.hoverable ? Qt.PointingHandCursor : Qt.ArrowCursor
        onClicked: card.clicked()
    }
    Item {
        id: inner
        anchors.fill: parent
        anchors.margins: card.padding
    }
}
