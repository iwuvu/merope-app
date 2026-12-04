import QtQuick
import QtQuick.Controls.Basic
import ".."

// A dropdown. model: ["a", "b"] or [{value: "a", label: "Auto"}, ...]. value: the selected value.
// Signal picked(var value) after the user chooses (value is not changed for you; bind it to your source).
ComboBox {
    id: control
    property var value
    property var options: []
    signal picked(var value)
    readonly property var items: (options || []).map(o => (o !== null && typeof o === "object")
                                                      ? { value: o.value, label: String(o.label !== undefined ? o.label : o.value) }
                                                      : { value: o, label: String(o) })
    model: items
    textRole: "label"
    valueRole: "value"
    currentIndex: Math.max(0, items.findIndex(o => o.value === value))
    implicitHeight: Theme.controlHeight
    implicitWidth: Math.max(140, Math.min(320, contentItem.implicitWidth + 44))
    hoverEnabled: true
    font.family: Theme.font
    font.pixelSize: Theme.body
    onActivated: (index) => control.picked(items[index].value)
    opacity: enabled ? 1 : 0.5
    background: Rectangle {
        radius: Theme.radiusSmall
        color: control.pressed ? Theme.raised : (control.hovered ? "#161B47" : Theme.sunken)
        border.width: 1
        border.color: control.visualFocus || control.popup.visible ? Qt.alpha(Theme.starlight, 0.7)
                    : control.hovered ? Theme.borderStrong : Theme.border
    }
    contentItem: Text {
        leftPadding: 12
        rightPadding: 30
        text: control.displayText
        font: control.font
        color: Theme.textPrimary
        verticalAlignment: Text.AlignVCenter
        elide: Text.ElideRight
    }
    indicator: Glyph {
        name: "chevronDown"
        size: 10
        x: control.width - width - 12
        y: (control.height - height) / 2
        color: Theme.textTertiary
        rotation: control.popup.visible ? 180 : 0
        Behavior on rotation { NumberAnimation { duration: Theme.dur(Theme.fast) } }
    }
    delegate: ItemDelegate {
        id: del
        required property int index
        required property var modelData
        width: ListView.view ? ListView.view.width : 200
        height: 32
        highlighted: control.highlightedIndex === index
        contentItem: Row {
            spacing: 8
            leftPadding: 4
            Glyph {
                name: "check"
                size: 11
                color: Theme.starlight
                opacity: del.index === control.currentIndex ? 1 : 0
                anchors.verticalCenter: parent.verticalCenter
            }
            Text {
                text: del.modelData.label
                font.family: Theme.font
                font.pixelSize: Theme.body
                color: Theme.textPrimary
                anchors.verticalCenter: parent.verticalCenter
            }
        }
        background: Rectangle {
            radius: 6
            anchors.fill: parent
            anchors.leftMargin: 4
            anchors.rightMargin: 4
            color: del.highlighted ? Theme.hover : "transparent"
        }
    }
    popup: Popup {
        y: control.height + 4
        width: Math.max(control.width, 180)
        implicitHeight: Math.min(contentItem.implicitHeight + 8, 320)
        padding: 4
        contentItem: ListView {
            clip: true
            implicitHeight: contentHeight
            model: control.popup.visible ? control.delegateModel : null
            currentIndex: control.highlightedIndex
            ScrollIndicator.vertical: ScrollIndicator {}
        }
        background: Rectangle {
            radius: Theme.radiusSmall + 2
            color: Theme.raised
            border.width: 1
            border.color: Theme.border
        }
        enter: Transition {
            NumberAnimation { property: "opacity"; from: 0; to: 1; duration: Theme.dur(Theme.fast) }
            NumberAnimation { property: "scale"; from: 0.97; to: 1; duration: Theme.dur(Theme.fast); easing.type: Easing.OutCubic }
        }
        exit: Transition { NumberAnimation { property: "opacity"; to: 0; duration: Theme.dur(Theme.instant) } }
    }
}
