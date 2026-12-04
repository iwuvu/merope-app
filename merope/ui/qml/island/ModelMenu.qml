import QtQuick
import ".."
import "../components"

// The model quick switch under the pill: presets and models grouped by provider (Peek.models:
// [{provider, model, label, section, current}]), the current one checked; "All models…" opens Settings > Models.
Rectangle {
    id: m
    property var models: []
    signal picked(string provider, string model)
    signal more()
    width: 232
    height: col.height + 12
    radius: 12
    color: Theme.raised
    border.width: 1
    border.color: Theme.border
    opacity: visible ? 1 : 0
    scale: visible ? 1 : 0.96
    transformOrigin: Item.TopRight
    Behavior on opacity { NumberAnimation { duration: Theme.dur(Theme.fast) } }

    Column {
        id: col
        x: 6; y: 6
        width: parent.width - 12
        Repeater {
            model: m.models
            Column {
                required property var modelData
                required property int index
                width: col.width
                readonly property bool newSection: index === 0 || m.models[index - 1].section !== modelData.section
                Text {
                    visible: parent.newSection
                    text: modelData.section
                    leftPadding: 10
                    topPadding: index === 0 ? 4 : 10
                    bottomPadding: 4
                    font.family: Theme.font
                    font.pixelSize: Theme.caption
                    font.weight: Font.DemiBold
                    color: Theme.textTertiary
                }
                Rectangle {
                    width: col.width
                    height: 30
                    radius: 8
                    color: area.pressed ? Theme.press : (area.containsMouse ? Theme.hover : "transparent")
                    Text {
                        anchors { left: parent.left; leftMargin: 10; right: check.left; rightMargin: 8; verticalCenter: parent.verticalCenter }
                        text: modelData.label
                        elide: Text.ElideRight
                        font.family: Theme.font
                        font.pixelSize: Theme.body
                        font.weight: modelData.current ? Font.DemiBold : Font.Normal
                        color: modelData.current ? Theme.textPrimary : Theme.textSecondary
                    }
                    Glyph {
                        id: check
                        anchors { right: parent.right; rightMargin: 10; verticalCenter: parent.verticalCenter }
                        visible: modelData.current
                        name: "check"
                        size: 12
                        color: Theme.starlight
                    }
                    MouseArea {
                        id: area
                        anchors.fill: parent
                        hoverEnabled: true
                        cursorShape: Qt.PointingHandCursor
                        onClicked: m.picked(modelData.provider, modelData.model)
                    }
                }
            }
        }
        Divider { width: col.width; visible: m.models.length > 0 }
        Rectangle {
            width: col.width
            height: 30
            radius: 8
            color: moreArea.containsMouse ? Theme.hover : "transparent"
            Row {
                anchors { left: parent.left; leftMargin: 10; verticalCenter: parent.verticalCenter }
                spacing: 8
                Glyph { name: "settings"; size: 12; color: Theme.textTertiary; anchors.verticalCenter: parent.verticalCenter }
                Text {
                    text: "All models…"
                    font.family: Theme.font
                    font.pixelSize: Theme.body
                    color: Theme.textSecondary
                    anchors.verticalCenter: parent.verticalCenter
                }
            }
            MouseArea { id: moreArea; anchors.fill: parent; hoverEnabled: true; onClicked: m.more() }
        }
    }
}
