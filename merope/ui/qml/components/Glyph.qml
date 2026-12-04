import QtQuick
import ".."

// An icon from Segoe Fluent Icons by Theme.icons name ("settings") or a raw glyph ("").
Text {
    property string name: ""
    property int size: 16
    text: Theme.hasIcons ? Theme.icon(name) : ""
    font.family: Theme.fontIcons
    font.pixelSize: size
    color: Theme.textSecondary
    horizontalAlignment: Text.AlignHCenter
    verticalAlignment: Text.AlignVCenter
    renderType: Text.NativeRendering
}
