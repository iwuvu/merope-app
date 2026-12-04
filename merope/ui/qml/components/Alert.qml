import QtQuick
import QtQuick.Layouts
import ".."

// Inline notice. tone: info | success | warning | danger. title (optional), text, actionText -> signal action().
// dismissible -> signal dismissed().
Rectangle {
    id: alert
    property string tone: "info"
    property string title: ""
    property string text: ""
    property string actionText: ""
    property bool dismissible: false
    signal action()
    signal dismissed()
    readonly property color toneColor: Theme.tone(tone)
    readonly property string glyph: tone === "success" ? "success" : tone === "danger" ? "error" : tone === "warning" ? "warning" : "info"
    width: parent ? parent.width : 400
    implicitHeight: layout.implicitHeight + 24
    radius: Theme.radius - 2
    color: Qt.alpha(toneColor, 0.09)
    border.width: 1
    border.color: Qt.alpha(toneColor, 0.3)
    RowLayout {
        id: layout
        anchors { fill: parent; leftMargin: 14; rightMargin: 10; topMargin: 12; bottomMargin: 12 }
        spacing: 12
        Glyph {
            name: alert.glyph
            size: 15
            color: alert.toneColor
            Layout.alignment: Qt.AlignTop
            Layout.topMargin: 1
        }
        ColumnLayout {
            Layout.fillWidth: true
            spacing: 2
            Text {
                visible: alert.title !== ""
                text: alert.title
                Layout.fillWidth: true
                wrapMode: Text.WordWrap
                font.family: Theme.font
                font.pixelSize: Theme.body
                font.weight: Font.DemiBold
                color: Theme.textPrimary
            }
            Text {
                visible: alert.text !== ""
                text: alert.text
                Layout.fillWidth: true
                wrapMode: Text.WordWrap
                font.family: Theme.font
                font.pixelSize: Theme.body
                color: Theme.textSecondary
                lineHeight: 1.1
            }
        }
        GelButton {
            visible: alert.actionText !== ""
            text: alert.actionText
            variant: "secondary"
            small: true
            Layout.alignment: Qt.AlignVCenter
            onClicked: alert.action()
        }
        IconButton {
            visible: alert.dismissible
            iconName: "close"
            size: 24
            tip: "Dismiss"
            Layout.alignment: Qt.AlignTop
            onClicked: alert.dismissed()
        }
    }
}
