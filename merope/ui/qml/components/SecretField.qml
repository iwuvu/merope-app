import QtQuick

// Password / API key input with a reveal toggle (eye). `revealed` shows the text. Same API as InputField.
InputField {
    id: field
    property bool revealed: false
    echoMode: revealed ? TextInput.Normal : TextInput.Password
    passwordCharacter: "•"
    mono: revealed
    trailingSpace: 24
    inputMethodHints: Qt.ImhSensitiveData | Qt.ImhNoPredictiveText | Qt.ImhNoAutoUppercase
    IconButton {
        iconName: field.revealed ? "eyeOff" : "eye"
        tip: field.revealed ? "Hide" : "Show"
        size: 26
        anchors { right: parent.right; rightMargin: 4; verticalCenter: parent.verticalCenter }
        onClicked: field.revealed = !field.revealed
    }
}
