import QtQuick

// Search input with a magnifier and a clear button (named SearchBox: Qt 6.10 Controls has its own SearchField).
// text / placeholderText / onAccepted / onTextEdited as on TextField. Signal cleared(). Esc clears.
InputField {
    id: box
    signal cleared()
    leadingIcon: "search"
    placeholderText: "Search"
    trailingSpace: text !== "" ? 22 : 0
    // claim Esc before the window's Esc shortcut (Main.qml hides the window) while there is text to clear
    Keys.onShortcutOverride: (event) => { if (event.key === Qt.Key_Escape && box.text !== "") event.accepted = true }
    Keys.onEscapePressed: (event) => {
        if (box.text !== "") { box.clear(); box.cleared(); event.accepted = true } else event.accepted = false
    }
    IconButton {
        visible: box.text !== ""
        iconName: "close"
        size: 24
        tip: "Clear"
        anchors { right: parent.right; rightMargin: 5; verticalCenter: parent.verticalCenter }
        onClicked: { box.clear(); box.cleared(); box.forceActiveFocus() }
    }
}
