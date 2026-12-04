import QtQuick
import QtQuick.Controls.Basic
import ".."

// A vertically scrolling page body: content column centred with Theme.contentMaxWidth and page padding,
// a slim night scrollbar. Put content items inside (they get the column's width via parent.width).
//   ScrollPage { PageHeader {...}  Group {...} }
Flickable {
    id: flick
    property int maxWidth: Theme.contentMaxWidth
    property int padding: Theme.pagePadding
    property int topPadding: 8
    property alias spacing: col.spacing
    default property alias content: col.data
    clip: true
    contentWidth: width
    contentHeight: col.implicitHeight + topPadding + padding
    boundsBehavior: Flickable.StopAtBounds
    flickableDirection: Flickable.VerticalFlick
    ScrollBar.vertical: ScrollBar {
        id: sb
        policy: flick.contentHeight > flick.height ? ScrollBar.AsNeeded : ScrollBar.AlwaysOff
        width: 10
        contentItem: Rectangle {
            implicitWidth: 4
            radius: 2
            color: sb.pressed ? Theme.borderStrong : Qt.rgba(0.62, 0.72, 1, sb.active ? 0.22 : 0.0)
            Behavior on color { ColorAnimation { duration: Theme.dur(Theme.base) } }
        }
        background: Item {}
    }
    Column {
        id: col
        y: flick.topPadding
        x: Math.max(flick.padding, (flick.width - width) / 2)
        width: Math.min(flick.maxWidth, flick.width - 2 * flick.padding)
        spacing: Theme.xxl
    }
}
