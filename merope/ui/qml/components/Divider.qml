import QtQuick
import ".."

// Hairline separator. vertical: true for a vertical line. inset: left/top indent.
Rectangle {
    property bool vertical: false
    property int inset: 0
    property bool strong: false
    color: strong ? Theme.border : Theme.borderSubtle
    implicitWidth: vertical ? 1 : 100
    implicitHeight: vertical ? 100 : 1
    width: vertical ? 1 : (parent ? parent.width - inset : implicitWidth)
    x: vertical ? 0 : inset
}
