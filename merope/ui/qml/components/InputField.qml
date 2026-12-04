import QtQuick
import QtQuick.Controls.Basic
import ".."

// Single-line text input (the brief's "TextInput"; named InputField so it doesn't shadow QtQuick's TextInput).
// A TextField: use text, placeholderText, echoMode, onAccepted, onTextEdited. Extras:
// leadingIcon: Theme.icons name drawn on the left; mono: monospace; error: red outline + message below.
TextField {
    id: field
    property string leadingIcon: ""
    property bool mono: false
    property string error: ""
    property int trailingSpace: 0      // room kept on the right for overlay buttons (SearchBox, SecretField)
    implicitHeight: Theme.controlHeight + 2
    implicitWidth: 240
    leftPadding: leadingIcon !== "" ? 34 : 12
    rightPadding: 12 + trailingSpace
    topPadding: 0
    bottomPadding: 0
    verticalAlignment: TextInput.AlignVCenter
    font.family: mono ? Theme.fontMono : Theme.font
    font.pixelSize: Theme.body
    color: Theme.textPrimary
    placeholderTextColor: Theme.textDisabled
    selectionColor: Qt.alpha(Theme.starlight, 0.35)
    selectedTextColor: Theme.textPrimary
    selectByMouse: true
    hoverEnabled: true
    opacity: enabled ? 1 : 0.5
    background: Rectangle {
        radius: Theme.radiusSmall
        color: Theme.sunken
        border.width: field.activeFocus ? 1.5 : 1
        border.color: field.error !== "" ? Theme.danger
                    : field.activeFocus ? Qt.alpha(Theme.starlight, 0.75)
                    : field.hovered ? Theme.borderStrong : Theme.border
        Behavior on border.color { ColorAnimation { duration: Theme.dur(Theme.fast) } }
        Glyph {
            visible: field.leadingIcon !== ""
            name: field.leadingIcon
            size: 13
            color: field.activeFocus ? Theme.starlight : Theme.textTertiary
            anchors { left: parent.left; leftMargin: 12; verticalCenter: parent.verticalCenter }
        }
        Text {
            visible: field.error !== ""
            text: field.error
            anchors { left: parent.left; top: parent.bottom; topMargin: 4; leftMargin: 2 }
            font.family: Theme.font
            font.pixelSize: Theme.caption
            color: Theme.danger
        }
    }
}
