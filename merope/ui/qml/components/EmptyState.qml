import QtQuick
import ".."

// A calm empty state: a twinkling StarMark (or a glyph via icon), a title, a line of text, then any content
// you put inside (buttons, KeyCaps) centred below.
Item {
    id: empty
    property string title: ""
    property string text: ""
    property string icon: ""          // Theme.icons name; empty = the star
    property real markSize: 34
    default property alias content: extra.data
    implicitWidth: 420
    implicitHeight: col.implicitHeight
    Column {
        id: col
        width: Math.min(parent.width, 440)
        anchors.horizontalCenter: parent.horizontalCenter
        anchors.verticalCenter: parent.verticalCenter
        spacing: 10
        Item {
            width: parent.width
            height: empty.markSize * 2
            StarMark {
                visible: empty.icon === ""
                anchors.centerIn: parent
                size: empty.markSize
                twinkle: true
            }
            Rectangle {
                visible: empty.icon !== ""
                anchors.centerIn: parent
                width: empty.markSize * 1.6
                height: width
                radius: width / 2
                color: Qt.rgba(0.62, 0.72, 1, 0.07)
                border.width: 1
                border.color: Theme.borderSubtle
                Glyph { anchors.centerIn: parent; name: empty.icon; size: empty.markSize * 0.62; color: Theme.starlight }
            }
        }
        Text {
            text: empty.title
            visible: text !== ""
            width: parent.width
            horizontalAlignment: Text.AlignHCenter
            wrapMode: Text.WordWrap
            font.family: Theme.fontDisplay
            font.pixelSize: 17
            font.weight: Font.DemiBold
            color: Theme.textPrimary
        }
        Text {
            text: empty.text
            visible: text !== ""
            width: parent.width
            horizontalAlignment: Text.AlignHCenter
            wrapMode: Text.WordWrap
            font.family: Theme.font
            font.pixelSize: Theme.body
            lineHeight: 1.2
            color: Theme.textTertiary
        }
        Item { width: 1; height: extra.childrenRect.height > 0 ? 6 : 0 }
        Item {
            id: extra
            width: childrenRect.width
            height: childrenRect.height
            anchors.horizontalCenter: parent.horizontalCenter
        }
    }
}
