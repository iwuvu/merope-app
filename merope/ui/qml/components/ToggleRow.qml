import QtQuick

// SettingRow with a StarSwitch. Clicking anywhere on the row toggles. Signal toggled(bool checked).
//   ToggleRow { title: "Drawing sounds"; checked: Config.revision, Config.get("overlay.pen_sounds", true)
//               onToggled: (on) => Config.set("overlay.pen_sounds", on) }
SettingRow {
    id: row
    property bool checked: false
    signal toggled(bool checked)
    clickable: true
    onClicked: { sw.toggle(); row.toggled(sw.checked) }
    Binding { target: sw; property: "checked"; value: row.checked }
    StarSwitch {
        id: sw
        onToggled: row.toggled(sw.checked)
    }
}
