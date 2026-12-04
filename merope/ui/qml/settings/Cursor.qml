import QtQuick
import QtQuick.Layouts
import ".."
import "../components"

// Settings > Cursor: the star's colour (also the drawing colour), how drawings fade, and the floating star's
// behaviour. Every value is an overlay.* key, applied live by app.apply_settings() -> the fx process.
Page {
    id: page
    readonly property string color: String((Config.revision, Config.get("overlay.color", "#9DB8FF"))).toUpperCase()
    readonly property var swatches: [
        { hex: "#9DB8FF", name: "Starlight" }, { hex: "#52D6FF", name: "Cyan" }, { hex: "#B49CFF", name: "Nebula" },
        { hex: "#FFC95C", name: "Gold" }, { hex: "#FF9EC4", name: "Rose" }, { hex: "#6FE0B0", name: "Aurora" },
        { hex: "#F4F8FF", name: "Moon" }
    ]
    readonly property bool custom: !page.swatches.some(s => s.hex === page.color)
    readonly property var current: page.swatches.find(s => s.hex === page.color) || { name: "Custom" }

    ScrollPage {
        anchors.fill: parent
        padding: 28
        spacing: Theme.xxl

        PageHeader {
            width: parent.width
            title: "Cursor"
            subtitle: "Merope's star, its colour and the marks it draws"
            chip: page.current.name
            chipTone: "accent"
        }

        Group {
            title: "Colour"
            footer: "The star and everything it draws use this colour. Starlight is Merope's own."
            Item {
                width: parent.width
                implicitHeight: 146
                Row {
                    id: sw
                    anchors { left: parent.left; leftMargin: Theme.rowPadH + 2; top: parent.top; topMargin: 16 }
                    spacing: 14
                    Repeater {
                        model: page.swatches
                        Column {
                            id: cell
                            required property var modelData
                            readonly property bool chosen: modelData.hex === page.color
                            spacing: 8
                            Rectangle {
                                width: 52; height: 52; radius: 26
                                gradient: Gradient {
                                    GradientStop { position: 0; color: Qt.alpha(cell.modelData.hex, cell.chosen ? 0.30 : ma.containsMouse ? 0.22 : 0.16) }
                                    GradientStop { position: 1; color: Qt.alpha(cell.modelData.hex, cell.chosen ? 0.10 : 0.04) }
                                }
                                border.width: cell.chosen ? 2 : 1
                                border.color: cell.chosen ? cell.modelData.hex : (ma.containsMouse ? Theme.borderStrong : Theme.border)
                                scale: ma.pressed ? 0.95 : 1
                                Behavior on scale { NumberAnimation { duration: Theme.dur(Theme.instant) } }
                                StarMark { anchors.centerIn: parent; size: 26; color: cell.modelData.hex; twinkle: cell.chosen }
                                MouseArea {
                                    id: ma
                                    anchors.fill: parent
                                    hoverEnabled: true
                                    cursorShape: Qt.PointingHandCursor
                                    onClicked: Config.set("overlay.color", cell.modelData.hex)
                                }
                                Accessible.role: Accessible.RadioButton
                                Accessible.name: cell.modelData.name
                                Accessible.checked: cell.chosen
                            }
                            Text {
                                anchors.horizontalCenter: parent.horizontalCenter
                                text: cell.modelData.name
                                font.family: Theme.font
                                font.pixelSize: Theme.caption
                                font.weight: cell.chosen ? Font.DemiBold : Font.Normal
                                color: cell.chosen ? Theme.textPrimary : Theme.textTertiary
                            }
                        }
                    }
                }
                Row {
                    anchors { left: parent.left; leftMargin: Theme.rowPadH + 2; top: sw.bottom; topMargin: 6 }
                    spacing: 10
                    Text {
                        anchors.verticalCenter: parent.verticalCenter
                        text: "Custom"
                        font.family: Theme.font
                        font.pixelSize: Theme.small
                        color: page.custom ? Theme.textPrimary : Theme.textTertiary
                    }
                    Rectangle {
                        anchors.verticalCenter: parent.verticalCenter
                        width: 18; height: 18; radius: 9
                        color: /^#[0-9A-F]{6}$/.test(hexField.text.toUpperCase()) ? hexField.text : page.color
                        border.width: 1
                        border.color: Theme.borderStrong
                    }
                    InputField {
                        id: hexField
                        width: 110
                        mono: true
                        text: page.color
                        placeholderText: "#9DB8FF"
                        validator: RegularExpressionValidator { regularExpression: /#?[0-9A-Fa-f]{0,6}/ }
                        onEditingFinished: {
                            var t = text.trim().toUpperCase()
                            if (t.charAt(0) !== "#") t = "#" + t
                            if (/^#[0-9A-F]{6}$/.test(t)) Config.set("overlay.color", t)
                            else text = page.color
                        }
                    }
                }
            }
        }

        Group {
            title: "Drawings"
            advanced: true
            SettingRow {
                icon: "clock"
                title: "Clear drawings after"
                subtitle: "Marks fade this long after Merope stops talking"
                GelSlider {
                    anchors.verticalCenter: parent.verticalCenter
                    width: 220
                    from: 4; to: 60; stepSize: 1
                    value: Number((Config.revision, Config.get("overlay.clear_after_s", 12)))
                    valueText: Math.round(value) + " s"
                    onMoved: Config.set("overlay.clear_after_s", Math.round(value))
                }
            }
            ToggleRow {
                icon: "cursor"
                title: "Snap to real controls"
                subtitle: "When Merope points at a button or field, the ring lands on the real one"
                checked: (Config.revision, Config.get("vision.snap_to_controls", true)) === true
                onToggled: (on) => Config.set("vision.snap_to_controls", on)
            }
            ToggleRow {
                icon: "edit"
                title: "Handwritten notes"
                subtitle: "Write labels and sticky notes in Ink Free instead of Segoe UI"
                checked: (Config.revision, Config.get("overlay.hand_font", false)) === true
                onToggled: (on) => Config.set("overlay.hand_font", on)
            }
            ToggleRow {
                icon: "edit"
                title: "Starlight ink"
                subtitle: "Glowing lines, star corners and a colour per target, instead of the clean pen"
                checked: (Config.revision, Config.get("overlay.ink_style", "clean")) === "starlight"
                onToggled: (on) => Config.set("overlay.ink_style", on ? "starlight" : "clean")
            }
        }

        Group {
            title: "The floating star"
            ToggleRow {
                icon: "eyeOff"
                title: "Hide the floating cursor"
                subtitle: "The star only appears when Merope points at something"
                checked: (Config.revision, Config.get("overlay.hide_cursor", false)) === true
                onToggled: (on) => Config.set("overlay.hide_cursor", on)
            }
            ToggleRow {
                icon: "chat"
                title: "Show updates beside the cursor"
                subtitle: "A short note next to the star when a job finishes or needs you"
                checked: (Config.revision, Config.get("overlay.cursor_updates", true)) === true
                onToggled: (on) => Config.set("overlay.cursor_updates", on)
            }
            ToggleRow {
                icon: "bolt"
                title: "Shake to detach"
                subtitle: "Shake the mouse and the star lets go for a few seconds"
                checked: (Config.revision, Config.get("overlay.shake_detach", true)) === true
                onToggled: (on) => Config.set("overlay.shake_detach", on)
            }
            ToggleRow {
                icon: "color"
                title: "Screen highlight"
                subtitle: "While you hold the talk key, moving the pointer paints a highlight for Merope to look at"
                checked: (Config.revision, Config.get("overlay.highlight", true)) === true
                onToggled: (on) => Config.set("overlay.highlight", on)
            }
        }
    }
}
