import QtQuick
import QtQuick.Layouts
import ".."
import "../components"

// Settings > Shortcuts: a KeyRecorder per registered hotkey (merope/ui/keys_backend.py). Changes bind at once.
Page {
    id: page
    readonly property var kb: page.backend
    readonly property var items: page.kb ? page.kb.items : []
    readonly property string ptt: (page.items.find(i => i.name === "push_to_talk") || { value: "" }).value
    readonly property bool lonePtt: ["ctrl", "left ctrl", "right ctrl", "alt", "left alt", "right alt", "shift",
                                     "left shift", "right shift", "windows", "left windows", "right windows",
                                     "right option", "left option", "option", "right cmd", "left cmd", "cmd",
                                     "right control", "left control", "control", "fn"].indexOf(page.ptt) >= 0

    function prettyKey(k) {
        return String(k || "").split("+").map(p => p.split(" ").map(w => /^f\d+$/.test(w) ? w.toUpperCase()
                                                   : w.charAt(0).toUpperCase() + w.slice(1)).join(" ")).join(" + ")
    }
    ScrollPage {
        anchors.fill: parent
        padding: 28
        spacing: Theme.xxl

        PageHeader {
            width: parent.width
            title: "Shortcuts"
            subtitle: "The keys you hold and press. They work in every app"
            chip: page.ptt !== "" ? "Hold " + page.prettyKey(page.ptt) + " to talk" : ""
            chipTone: "accent"
            GelButton {
                visible: page.kb !== null && page.kb.customized
                text: "Reset to defaults"
                small: true
                variant: "secondary"
                iconName: "refresh"
                onClicked: page.kb.resetAll()
            }
        }

        Group {
            title: "Keys"
            footer: "Click a shortcut, press the new keys, then let go. A single key like Ctrl works too. Esc cancels."
            Repeater {
                model: page.items
                SettingRow {
                    id: row
                    required property var modelData
                    required property int index
                    property string conflict: ""
                    showDivider: index > 0
                    icon: modelData.name === "push_to_talk" ? "mic" : modelData.name === "stop" ? "stop"
                        : modelData.name === "dictation" ? "dictation" : "keyboard"
                    title: modelData.title
                    subtitle: modelData.subtitle
                    KeyRecorder {
                        anchors.verticalCenter: parent.verticalCenter
                        width: 210
                        value: row.modelData.value
                        defaultValue: row.modelData["default"]
                        conflict: row.conflict
                        onRecorded: (combo) => { row.conflict = page.kb ? page.kb.assign(row.modelData.name, combo) : "" }
                        onCancelled: row.conflict = ""
                        onResetRequested: { row.conflict = ""; if (page.kb) page.kb.reset(row.modelData.name) }
                    }
                }
            }
        }

        Group {
            title: "Push to talk"
            footer: page.lonePtt ? "Ctrl is also used for shortcuts like Ctrl+C, so Merope only starts listening after you hold it alone for a moment. Quick taps, Ctrl+key and Ctrl+click are left alone."
                                 : "Applies when push to talk is a single key like Ctrl."
            SettingRow {
                icon: "clock"
                title: "Hold before listening"
                subtitle: "How long the key must be held on its own"
                enabled: page.lonePtt
                GelSlider {
                    anchors.verticalCenter: parent.verticalCenter
                    width: 220
                    from: 0.1; to: 0.6; stepSize: 0.05
                    value: Number((Config.revision, Config.get("ptt_hold_delay_s", 0.2)))
                    valueText: Math.round(value * 1000) + " ms"
                    onMoved: Config.set("ptt_hold_delay_s", Math.round(value * 100) / 100)
                }
            }
        }
    }
}
