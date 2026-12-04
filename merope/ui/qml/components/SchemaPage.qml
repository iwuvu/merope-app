import QtQuick
import ".."

// Renders a declarative settings page (app.add_settings_page(..., schema=[...]); format in PLUGINS.md).
// schema: list of groups {title, footer, advanced, rows: [...]} or a flat list of rows (one untitled group);
// "advanced": true folds a group under "More options".
// Row types (all bound to Config by "key"): toggle, choice, number, slider, text, secret, keys, button, info.
// backend: QObject whose slots `button` rows can call by name. showHeader: title/subtitle at the top.
ScrollPage {
    id: page
    property var schema: []
    property QtObject backend: null
    property string title: ""
    property string subtitle: ""
    property bool showHeader: true
    readonly property var groups: {
        var s = schema || []
        if (s.length > 0 && s[0].rows !== undefined) return s
        return s.length > 0 ? [{ title: "", rows: s }] : []
    }

    function value(row) {
        var _ = Config.revision
        if (row.key === undefined) return undefined
        var v = Config.get(row.key)
        return v === undefined || v === null ? row["default"] : v
    }
    function rowEnabled(row) {
        if (row.enabled_if === undefined) return true
        var _ = Config.revision
        var neg = String(row.enabled_if).charAt(0) === "!"
        var v = Config.get(neg ? String(row.enabled_if).slice(1) : row.enabled_if)
        return neg ? !v : !!v
    }
    // backend-backed values: {"get": "slotName", "set": "slotName"} (re-read whenever Config.revision bumps)
    function callGet(name) {
        var _ = Config.revision
        return page.backend && typeof page.backend[name] === "function" ? !!page.backend[name]() : false
    }
    function callSet(name, v) {
        if (page.backend && typeof page.backend[name] === "function") page.backend[name](v)
    }
    function run(action) {
        if (!action) return
        var a = String(action)
        if (a.indexOf("page:") === 0) Merope.openPage(a.slice(5))
        else if (a.indexOf("ask:") === 0) Merope.ask(a.slice(4))
        else if (a.indexOf("url:") === 0) Merope.openUrl(a.slice(4))
        else if (a.indexOf("path:") === 0) Merope.openPath(a.slice(5))
        else if (a === "replayTour") Merope.replayTour()
        else if (page.backend && typeof page.backend[a] === "function") page.backend[a]()
        else console.log("SchemaPage: no action " + a)
    }

    PageHeader {
        visible: page.showHeader && page.title !== ""
        width: parent.width
        title: page.title
        subtitle: page.subtitle
    }

    Repeater {
        model: page.groups
        Group {
            id: grp
            required property var modelData
            title: modelData.title || ""
            footer: modelData.footer || ""
            advanced: modelData.advanced === true
            Repeater {
                model: grp.modelData.rows || []
                Loader {
                    id: rowLoader
                    required property var modelData
                    required property int index
                    width: parent ? parent.width : 0
                    enabled: page.rowEnabled(modelData)
                    sourceComponent: ({ toggle: toggleRow, choice: choiceRow, number: numberRow, slider: sliderRow,
                                        text: textRow, secret: secretRow, keys: keysRow, button: buttonRow,
                                        info: infoRow })[modelData.type] || infoRow
                    onLoaded: {
                        item.r = modelData
                        item.showDivider = index > 0
                    }
                }
            }
        }
    }

    Component {
        id: toggleRow
        ToggleRow {
            property var r: ({})
            title: r.title || ""
            subtitle: r.subtitle || ""
            icon: r.icon || ""
            checked: r.get !== undefined ? page.callGet(r.get) : !!page.value(r)
            onToggled: (on) => r.set !== undefined ? page.callSet(r.set, on) : Config.set(r.key, on)
        }
    }
    Component {
        id: choiceRow
        SettingRow {
            id: cr
            property var r: ({})
            title: r.title || ""
            subtitle: r.subtitle || ""
            icon: r.icon || ""
            Loader {
                sourceComponent: cr.r.style === "segmented" ? segPicker : menuPicker
                Component {
                    id: menuPicker
                    MenuPicker {
                        options: cr.r.options || []
                        value: page.value(cr.r)
                        onPicked: (v) => Config.set(cr.r.key, v)
                    }
                }
                Component {
                    id: segPicker
                    SegmentedControl {
                        options: cr.r.options || []
                        value: page.value(cr.r)
                        small: true
                        onPicked: (v) => Config.set(cr.r.key, v)
                    }
                }
            }
        }
    }
    Component {
        id: numberRow
        SettingRow {
            id: nr
            property var r: ({})
            title: r.title || ""
            subtitle: r.subtitle || ""
            icon: r.icon || ""
            InputField {
                id: num
                width: 80
                horizontalAlignment: TextInput.AlignRight
                text: String(page.value(nr.r) === undefined ? "" : page.value(nr.r))
                validator: DoubleValidator {
                    bottom: nr.r.min !== undefined ? nr.r.min : -1e9
                    top: nr.r.max !== undefined ? nr.r.max : 1e9
                }
                onEditingFinished: if (acceptableInput) Config.set(nr.r.key, Number(text))
            }
            Text {
                visible: !!nr.r.suffix
                text: nr.r.suffix || ""
                height: num.height
                verticalAlignment: Text.AlignVCenter
                font.family: Theme.font
                font.pixelSize: Theme.small
                color: Theme.textTertiary
            }
        }
    }
    Component {
        id: sliderRow
        SettingRow {
            id: sr
            property var r: ({})
            title: r.title || ""
            subtitle: r.subtitle || ""
            icon: r.icon || ""
            GelSlider {
                width: 220
                from: sr.r.min !== undefined ? sr.r.min : 0
                to: sr.r.max !== undefined ? sr.r.max : 1
                stepSize: sr.r.step !== undefined ? sr.r.step : 0
                value: Number(page.value(sr.r) || 0)
                valueText: (stepSize > 0 && stepSize < 1 ? Number(value).toFixed(2) : Math.round(value)) + (sr.r.suffix || "")
                onMoved: Config.set(sr.r.key, value)
            }
        }
    }
    Component {
        id: textRow
        SettingRow {
            id: tr
            property var r: ({})
            title: r.title || ""
            subtitle: r.subtitle || ""
            icon: r.icon || ""
            InputField {
                width: tr.r.width || 260
                placeholderText: tr.r.placeholder || ""
                text: String(page.value(tr.r) || "")
                onEditingFinished: Config.set(tr.r.key, text)
            }
        }
    }
    Component {
        id: secretRow
        SettingRow {
            id: xr
            property var r: ({})
            title: r.title || ""
            subtitle: r.subtitle || ""
            icon: r.icon || ""
            SecretField {
                width: xr.r.width || 260
                placeholderText: xr.r.placeholder || ""
                text: xr.r.secret ? Merope.secretGet(xr.r.secret) : String(page.value(xr.r) || "")
                onEditingFinished: xr.r.secret ? Merope.secretSet(xr.r.secret, text) : Config.set(xr.r.key, text)
            }
        }
    }
    Component {
        id: keysRow
        SettingRow {
            id: kr
            property var r: ({})
            property string conflict: ""
            title: r.title || ""
            subtitle: r.subtitle || ""
            icon: r.icon || ""
            KeyRecorder {
                width: 190
                value: Merope.hotkeys[kr.r.hotkey] || ""
                defaultValue: Merope.hotkeyDefault(kr.r.hotkey)
                conflict: kr.conflict
                onRecorded: (combo) => {
                    var hk = Merope.hotkeys
                    for (var name in hk) {
                        if (name !== kr.r.hotkey && hk[name] === combo) {
                            kr.conflict = "Already used by " + Merope.hotkeyTitle(name)
                            return
                        }
                    }
                    kr.conflict = ""
                    Config.set("hotkeys." + kr.r.hotkey, combo)
                }
                onCancelled: kr.conflict = ""
                onResetRequested: { kr.conflict = ""; Config.set("hotkeys." + kr.r.hotkey, Merope.hotkeyDefault(kr.r.hotkey)) }
            }
        }
    }
    Component {
        id: buttonRow
        SettingRow {
            id: br
            property var r: ({})
            title: r.title || ""
            subtitle: r.subtitle || ""
            icon: r.icon || ""
            GelButton {
                text: br.r.label || "Open"
                variant: br.r.variant || "secondary"
                small: true
                onClicked: page.run(br.r.action)
            }
        }
    }
    Component {
        id: infoRow
        Item {
            id: ir
            property var r: ({})
            width: parent ? parent.width : 0
            implicitHeight: info.implicitHeight + 2 * Theme.rowPadV
            property bool showDivider: false
            Divider { visible: ir.showDivider; inset: Theme.rowPadH; width: parent.width - 2 * Theme.rowPadH }
            Text {
                id: info
                anchors { left: parent.left; right: parent.right; verticalCenter: parent.verticalCenter; leftMargin: Theme.rowPadH; rightMargin: Theme.rowPadH }
                text: (ir.r.key ? String(page.value(ir.r) || "") : "") || ir.r.text || ir.r.title || ""
                wrapMode: Text.WordWrap
                font.family: Theme.font
                font.pixelSize: Theme.small
                lineHeight: 1.15
                color: ir.r.tone ? Theme.tone(ir.r.tone) : Theme.textTertiary
            }
        }
    }
}
