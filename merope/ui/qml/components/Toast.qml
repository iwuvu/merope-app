import QtQuick
import ".."

// One toast pill (normally created by ToastHost). text, tone (info | success | warning | danger),
// actionText -> signal action(); signal dismissed() when clicked.
Rectangle {
    id: toast
    property string text: ""
    property string tone: "info"
    property string actionText: ""
    signal action()
    signal dismissed()
    readonly property color toneColor: Theme.tone(tone)
    implicitWidth: Math.min(row.implicitWidth + 32, 520)
    implicitHeight: 40
    radius: 20
    color: Theme.raised
    border.width: 1
    border.color: Qt.alpha(toneColor, 0.35)
    Rectangle {  // soft lift shadow
        z: -1
        anchors.fill: parent
        anchors.topMargin: 4
        anchors.bottomMargin: -6
        radius: parent.radius + 4
        color: Qt.rgba(0, 0, 0, 0.28)
    }
    Row {
        id: row
        anchors.centerIn: parent
        spacing: 10
        Rectangle {
            width: 6; height: 6; radius: 3
            color: toast.toneColor
            anchors.verticalCenter: parent.verticalCenter
        }
        Text {
            text: toast.text
            font.family: Theme.font
            font.pixelSize: Theme.body
            color: Theme.textPrimary
            elide: Text.ElideRight
            width: Math.min(implicitWidth, 420)
            anchors.verticalCenter: parent.verticalCenter
        }
        Text {
            visible: toast.actionText !== ""
            text: toast.actionText
            font.family: Theme.font
            font.pixelSize: Theme.body
            font.weight: Font.DemiBold
            color: Theme.starlight
            anchors.verticalCenter: parent.verticalCenter
            MouseArea { anchors.fill: parent; anchors.margins: -6; cursorShape: Qt.PointingHandCursor; onClicked: toast.action() }
        }
    }
    MouseArea { anchors.fill: parent; z: -1; onClicked: toast.dismissed() }
}
