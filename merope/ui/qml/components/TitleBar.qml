import QtQuick
import QtQuick.Window
import ".."

// Custom title bar (44 high): drag to move (startSystemMove), double-click to maximise/restore, caption buttons
// on the right. Put leading content (breadcrumbs, buttons) inside; it sits left of the caption buttons.
// title: optional centred-left text. Signal closeClicked() (Main hides the window).
Item {
    id: bar
    property var window: null
    property string title: ""
    property bool showMaximize: true
    default property alias content: slot.data
    signal closeClicked()
    height: Theme.headerHeight

    MouseArea {
        anchors.fill: parent
        acceptedButtons: Qt.LeftButton
        onPressed: (mouse) => { if (bar.window) bar.window.startSystemMove() }
        onDoubleClicked: {
            if (!bar.window || !bar.showMaximize) return
            if (bar.window.visibility === Window.Maximized) bar.window.showNormal(); else bar.window.showMaximized()
        }
    }
    Text {
        visible: bar.title !== ""
        text: bar.title
        anchors { left: parent.left; leftMargin: 16; verticalCenter: parent.verticalCenter }
        font.family: Theme.font
        font.pixelSize: Theme.small
        color: Theme.textTertiary
    }
    Item {
        id: slot
        anchors { left: parent.left; right: captions.left; top: parent.top; bottom: parent.bottom }
    }
    CaptionButtons {
        id: captions
        anchors { right: parent.right; top: parent.top }
        window: bar.window
        showMaximize: bar.showMaximize
        onCloseClicked: bar.closeClicked()
    }
}
