import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import ".."
import "../components"

// Settings > Integrations: apps your background jobs can use. Top: the click-to-connect catalog
// (components/IntegrationsList.qml over Pages.backend("integrations-catalog"): search, CONNECTED, AVAILABLE, MCP
// OAuth sign-in in the browser). Below: custom connectors (merope/ui/jobs_backend.py IntegrationsBackend over config
// jobs.connections): a switch each, remove (inline confirmation), and Add custom connector (remote URL or a command
// on this PC; the token goes to secrets.bin with DPAPI).
Page {
    id: page
    readonly property var ib: page.backend
    readonly property var cat: Pages.backend("integrations-catalog")
    readonly property string q: ""
    readonly property int dep: page.cat ? page.cat.connectedTotal : 0   // re-evaluate filters when apps connect
    readonly property int customCount: page.countShown(page.ib ? page.ib.connected : null, page.dep + (page.ib ? page.ib.connected.count : 0))
                                       + page.countShown(page.ib ? page.ib.available : null, page.dep + (page.ib ? page.ib.available.count : 0))
    readonly property int onCount: ib ? ib.connected.count : 0
    readonly property int offCount: ib ? ib.available.count : 0
    property bool adding: false
    property string kind: "http"
    property var errors: ({})

    function matches(m) {
        if (page.cat && page.cat.isIntegration(m.name)) return false
        if (page.q === "") return true
        return (m.name + " " + m.target + " " + m.kind + " " + (m.note || "")).toLowerCase().indexOf(page.q) >= 0
    }
    function countShown(m, q) {   // q is passed so the binding re-runs on search
        if (!m) return 0
        var n = 0
        for (var i = 0; i < m.count; i++) if (page.matches(m.get(i))) n++
        return n
    }
    function openForm() {
        page.adding = true
        page.errors = {}
        Qt.callLater(() => nameField.forceActiveFocus())
    }
    function submit() {
        if (!page.ib) return
        const r = page.ib.add({ name: nameField.text, kind: page.kind, target: targetField.text, token: tokenField.text,
                                headers: page.kind === "http" ? pairsArea.text : "", env: page.kind === "stdio" ? pairsArea.text : "" })
        page.errors = r.errors || {}
        if (r.ok) {
            nameField.text = ""; targetField.text = ""; tokenField.text = ""; pairsArea.text = ""
            page.adding = false
        }
    }
    function glyphFor(m) { return m.browser ? "globe" : (m.type === "http" ? "link" : "plug") }

    component NightArea: TextArea {
        id: area
        property string error: ""
        wrapMode: TextEdit.Wrap
        font.family: Theme.fontMono
        font.pixelSize: Theme.small
        color: Theme.textPrimary
        placeholderTextColor: Theme.textDisabled
        selectionColor: Qt.alpha(Theme.starlight, 0.35)
        selectedTextColor: Theme.textPrimary
        selectByMouse: true
        leftPadding: 12; rightPadding: 12; topPadding: 9; bottomPadding: 9
        background: Rectangle {
            radius: Theme.radiusSmall
            color: Theme.sunken
            border.width: area.activeFocus ? 1.5 : 1
            border.color: area.error !== "" ? Theme.danger : area.activeFocus ? Qt.alpha(Theme.starlight, 0.75) : (area.hovered ? Theme.borderStrong : Theme.border)
        }
    }
    component FieldLabel: Text {
        font.family: Theme.font
        font.pixelSize: Theme.small
        font.weight: Font.DemiBold
        color: Theme.textTertiary
    }
    component ErrorText: Text {
        visible: text !== ""
        font.family: Theme.font
        font.pixelSize: Theme.small
        color: Theme.danger
        wrapMode: Text.WordWrap
    }
    component SectionTitle: Text {
        leftPadding: 4
        font.family: Theme.font
        font.pixelSize: Theme.caption
        font.weight: Font.DemiBold
        font.letterSpacing: 1.1
        color: Theme.textTertiary
    }

    component ConnectorRow: SettingRow {
        id: row
        required property var model
        property bool confirm: false
        visible: page.dep >= 0 && page.matches(model)
        icon: page.glyphFor(model)
        title: model.title
        subtitle: (model.note !== "" ? model.note + "\n" : "") + model.kind + "  ·  " + model.target
                  + (model.headers !== "" ? "  ·  headers: " + model.headers : "") + (model.env !== "" ? "  ·  env: " + model.env : "")
        Chip {
            visible: row.model.hasToken && !row.confirm
            anchors.verticalCenter: parent.verticalCenter
            text: "Token"; icon: "lock"; small: true
        }
        Chip {
            visible: row.model.browser && page.ib !== null && !page.ib.npxFound && !row.confirm
            anchors.verticalCenter: parent.verticalCenter
            text: "Needs Node.js"; tone: "gold"; small: true
        }
        IconButton {
            visible: !row.confirm
            anchors.verticalCenter: parent.verticalCenter
            iconName: "delete"; tip: "Remove"; size: 28
            onClicked: row.confirm = true
        }
        StarSwitch {
            visible: !row.confirm
            anchors.verticalCenter: parent.verticalCenter
            checked: row.model.enabled
            onToggled: page.ib.setEnabled(row.model.name, checked)
        }
        Text {
            visible: row.confirm
            anchors.verticalCenter: parent.verticalCenter
            text: "Remove " + row.model.name + "?"
            font.family: Theme.font; font.pixelSize: Theme.small; color: Theme.textSecondary
        }
        GelButton {
            visible: row.confirm
            anchors.verticalCenter: parent.verticalCenter
            text: "Remove"; small: true; variant: "danger"
            onClicked: page.ib.remove(row.model.name)
        }
        GelButton {
            visible: row.confirm
            anchors.verticalCenter: parent.verticalCenter
            text: "Keep"; small: true; variant: "ghost"
            onClicked: row.confirm = false
        }
    }

    ScrollPage {
        anchors.fill: parent
        padding: 28
        topPadding: 8
        spacing: Theme.xl

        PageHeader {
            width: parent.width
            title: "Integrations"
            subtitle: "Apps and tools your background jobs can use"
            GelButton {
                text: "Add custom connector"; iconName: "add"; small: true
                variant: page.adding ? "secondary" : "primary"
                onClicked: page.adding ? (page.adding = false) : page.openForm()
            }
        }

        // ---- add custom connector
        Card {
            visible: page.adding
            width: parent.width
            tone: "accent"
            implicitHeight: form.implicitHeight + 2 * padding
            Column {
                id: form
                width: parent.width
                spacing: Theme.md
                Text {
                    text: "Add a custom connector"
                    font.family: Theme.fontDisplay
                    font.pixelSize: Theme.heading
                    font.weight: Font.DemiBold
                    color: Theme.textPrimary
                }
                Text {
                    width: parent.width
                    wrapMode: Text.WordWrap
                    text: "Any MCP server works: a remote one by its URL, or one that runs on this PC as a command."
                    font.family: Theme.font; font.pixelSize: Theme.small; color: Theme.textTertiary
                }
                SegmentedControl {
                    options: [{ value: "http", label: "Remote server (URL)" }, { value: "stdio", label: "Command on this PC" }]
                    value: page.kind
                    onPicked: (v) => { page.kind = v; page.errors = {} }
                }
                RowLayout {
                    width: parent.width
                    spacing: Theme.md
                    Column {
                        Layout.preferredWidth: 180
                        spacing: 6
                        FieldLabel { text: "Name" }
                        InputField {
                            id: nameField
                            width: parent.width
                            placeholderText: page.kind === "http" ? "gmail" : "notes"
                            maximumLength: 40
                            onTextEdited: page.errors = {}
                        }
                    }
                    Column {
                        Layout.fillWidth: true
                        spacing: 6
                        FieldLabel { text: page.kind === "http" ? "Server URL" : "Command" }
                        InputField {
                            id: targetField
                            width: parent.width
                            mono: true
                            placeholderText: page.kind === "http" ? "https://mcp.example.com/mcp" : "npx -y @modelcontextprotocol/server-filesystem C:\\Notes"
                            onTextEdited: page.errors = {}
                            onAccepted: page.submit()
                        }
                    }
                }
                ErrorText { width: parent.width; text: page.errors.name || page.errors.target || "" }
                Column {
                    width: parent.width
                    spacing: 6
                    FieldLabel { text: page.kind === "http" ? "API token (optional, sent as Authorization: Bearer)" : "API token (optional, given to the command as API_TOKEN)" }
                    SecretField { id: tokenField; width: parent.width; placeholderText: "Stored encrypted on this PC with Windows DPAPI" }
                }
                Column {
                    width: parent.width
                    spacing: 6
                    FieldLabel { text: page.kind === "http" ? "Extra headers (optional, one Name: value per line)" : "Environment variables (optional, one NAME=value per line)" }
                    NightArea {
                        id: pairsArea
                        width: parent.width
                        height: Math.max(54, Math.min(110, implicitHeight))
                        error: page.errors.headers || page.errors.env || ""
                        placeholderText: page.kind === "http" ? "X-Workspace: my-team" : "NOTES_DIR=C:\\Notes"
                        onTextChanged: if (page.errors.headers || page.errors.env) page.errors = {}
                    }
                    ErrorText { width: parent.width; text: page.errors.headers || page.errors.env || "" }
                }
                RowLayout {
                    width: parent.width
                    spacing: Theme.sm
                    Text {
                        Layout.fillWidth: true
                        text: "Headers and variables are saved in config.json as plain text. Keep secrets in the token field."
                        wrapMode: Text.WordWrap
                        font.family: Theme.font; font.pixelSize: Theme.small; color: Theme.textTertiary
                    }
                    GelButton { text: "Cancel"; variant: "ghost"; onClicked: page.adding = false }
                    GelButton { text: "Add connector"; onClicked: page.submit() }
                }
            }
        }

        // ---- WhatsApp as a linked device (merope/ui/wa_link_backend.py)
        WhatsAppLink {
            width: parent.width
            backend: Pages.backend("whatsapp-link")
        }

        // ---- click-to-connect apps (merope/ui/integrations_backend.py)
        IntegrationsList {
            id: apps
            width: parent.width
            backend: page.cat
        }

        // ---- custom connectors (jobs.connections entries that aren't catalog apps)
        Column {
            width: parent.width
            spacing: Theme.sm
            SectionTitle { text: "CUSTOM CONNECTORS" }
            Group {
                visible: page.customCount > 0
                Repeater {
                    model: page.ib ? page.ib.connected : null
                    delegate: ConnectorRow {}
                }
                Repeater {
                    model: page.ib ? page.ib.available : null
                    delegate: ConnectorRow {}
                }
            }
            Text {
                visible: page.customCount === 0
                width: parent.width
                leftPadding: 4
                wrapMode: Text.WordWrap
                text: "Any MCP server works: add one by its URL or as a command on this PC."
                font.family: Theme.font; font.pixelSize: Theme.body; color: Theme.textTertiary
            }
        }

        Alert {
            tone: "info"
            title: "Don't see your app?"
            text: "Any app with an MCP server can be added as a custom connector (its URL and a token, or a command on this PC). Every sign-in here is yours: it's stored encrypted on this PC for your Windows account, and works whichever Claude account Merope uses."
        }
    }
}
