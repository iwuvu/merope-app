import QtQuick
import ".."

// Segmented choice with a sliding highlight. options: ["a", "b"] or [{value, label}]. value: selected value.
// Signal picked(var value) when the user picks (bind value to your source).
Rectangle {
    id: seg
    property var options: []
    property var value
    property bool small: false
    signal picked(var value)
    readonly property var items: (options || []).map(o => (o !== null && typeof o === "object")
                                                      ? { value: o.value, label: String(o.label !== undefined ? o.label : o.value) }
                                                      : { value: o, label: String(o) })
    readonly property int current: items.findIndex(o => o.value === value)
    implicitHeight: small ? 28 : Theme.controlHeight
    implicitWidth: rowItem.implicitWidth + 6
    radius: Theme.radiusSmall + 1
    color: Theme.sunken
    border.width: 1
    border.color: Theme.border
    Rectangle {
        id: knob
        property Item target: seg.current >= 0 && cells.count > seg.current ? cells.itemAt(seg.current) : null
        visible: target !== null
        x: target ? rowItem.x + target.x : 3
        width: target ? target.width : 0
        y: 3
        height: parent.height - 6
        radius: Theme.radiusSmall - 1
        gradient: Gradient {
            GradientStop { position: 0; color: "#2E2E33" }
            GradientStop { position: 1; color: "#232327" }
        }
        border.width: 1
        border.color: Qt.alpha(Theme.starlight, 0.35)
        Behavior on x { SpringAnimation { spring: Theme.springs.control.spring; damping: Theme.springs.control.damping; epsilon: 0.25 } enabled: !Theme.reducedMotion }
        Behavior on width { SpringAnimation { spring: Theme.springs.control.spring; damping: Theme.springs.control.damping; epsilon: 0.25 } enabled: !Theme.reducedMotion }
    }
    Row {
        id: rowItem
        x: 3
        anchors.verticalCenter: parent.verticalCenter
        Repeater {
            id: cells
            model: seg.items
            Item {
                id: cell
                required property var modelData
                required property int index
                width: lbl.implicitWidth + (seg.small ? 20 : 28)
                height: seg.height - 6
                Text {
                    id: lbl
                    anchors.centerIn: parent
                    text: cell.modelData.label
                    font.family: Theme.font
                    font.pixelSize: seg.small ? Theme.small : Theme.body
                    font.weight: cell.index === seg.current ? Font.DemiBold : Font.Normal
                    color: cell.index === seg.current ? Theme.textPrimary : (ma.containsMouse ? Theme.textSecondary : Theme.textTertiary)
                }
                MouseArea {
                    id: ma
                    anchors.fill: parent
                    hoverEnabled: true
                    cursorShape: Qt.PointingHandCursor
                    onClicked: seg.picked(cell.modelData.value)
                }
            }
        }
    }
}
