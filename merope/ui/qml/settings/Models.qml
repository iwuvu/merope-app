import QtQuick
import QtQuick.Layouts
import ".."
import "../components"

// Settings > Models: which AI answers (merope/ui/providers_backend.py) + vision and speech-recognition options.
// The provider picker follows the live provider, also after a voice switch ("use opus"), unless the user is
// in the middle of editing another preset.
Page {
    id: page
    readonly property var pb: page.backend
    property string selected: ""
    property var form: ({})
    property bool dirty: false
    property string statusText: ""
    property string statusTone: "info"
    property var fetchedModels: []
    property var acct: ({})       // accounts.status() for subscription providers
    readonly property var current: page.pb ? page.pb.current : ({})
    readonly property bool isCurrent: page.selected === page.current.name

    function load(name) {
        if (!page.pb) return
        page.selected = name
        page.form = page.pb.load(name)
        page.fetchedModels = []
        page.dirty = false
        page.statusText = ""
        page.acct = ({})
        if (page.form.hasAccount) page.pb.checkAccount(name)
        modelField.text = page.form.model || ""
        baseField.text = page.form.baseUrl || ""
        keyField.text = page.form.key || ""
    }
    function values() {
        return { model: modelField.text, baseUrl: baseField.text, effort: page.form.effort || "", key: keyField.text }
    }
    onPbChanged: if (page.pb) load(page.pb.current.name)

    Connections {
        target: page.pb
        function onCurrentChanged() { if (!page.dirty) page.load(page.pb.current.name) }
        function onStatus(text, tone) { page.statusText = text; page.statusTone = tone }
        function onFetched(name, models) { if (name === page.selected) page.fetchedModels = models }
        function onAccount(name, st) { if (name === page.selected) page.acct = st }
    }

    ScrollPage {
        anchors.fill: parent
        padding: 28
        spacing: Theme.xxl

        PageHeader {
            width: parent.width
            title: "Models"
            subtitle: "Which AI answers you, and how it sees your screen"
            chip: page.current.name ? (page.current.model ? page.current.model : page.current.name) : ""
            chipTone: "accent"
        }

        Group {
            title: "Provider"
            footer: page.form.keyEditable ? "Keys are encrypted with Windows DPAPI in secrets.bin, readable only by your Windows account." : ""
            SettingRow {
                icon: "model"
                title: "Answers come from"
                subtitle: page.isCurrent ? "In use now" : "Not in use yet. Save and use switches to it"
                MenuPicker {
                    anchors.verticalCenter: parent.verticalCenter
                    implicitWidth: 270
                    options: page.pb ? page.pb.presets : []
                    value: page.selected
                    onPicked: (v) => page.load(v)
                }
            }
            Item {
                width: parent.width
                implicitHeight: noteText.implicitHeight + 54
                visible: (page.form.note || "") !== ""
                Divider { anchors.top: parent.top; inset: Theme.rowPadH; width: parent.width - 2 * Theme.rowPadH }
                Column {
                    anchors { left: parent.left; right: parent.right; verticalCenter: parent.verticalCenter; leftMargin: Theme.rowPadH + 44; rightMargin: Theme.rowPadH }
                    spacing: 6
                    Chip { text: page.form.kindLabel || ""; small: true }
                    Text {
                        id: noteText
                        width: parent.width
                        text: (page.form.note || "").replace(/`([^`]+)`/g, "$1")
                        wrapMode: Text.WordWrap
                        font.family: Theme.font
                        font.pixelSize: Theme.small
                        lineHeight: 1.18
                        color: Theme.textTertiary
                    }
                }
            }
            SettingRow {
                visible: page.form.hasAccount === true
                icon: "lock"
                title: "Account"
                subtitle: page.acct.detail ? page.acct.detail : "Checking…"
                Chip {
                    anchors.verticalCenter: parent.verticalCenter
                    visible: page.acct.kind !== undefined
                    text: page.acct.signedIn ? "Signed in" : page.acct.installed ? "Signed out" : "Not installed"
                    tone: page.acct.signedIn ? "success" : "warning"
                    dot: true
                    small: true
                }
                GelButton {
                    anchors.verticalCenter: parent.verticalCenter
                    visible: page.acct.kind !== undefined
                    small: true
                    text: page.acct.signedIn ? "Sign out" : (page.acct.installed || !page.acct.canInstall) ? "Sign in" : "Install and sign in"
                    variant: page.acct.signedIn ? "secondary" : "primary"
                    busy: page.pb && (page.pb.busy === "signin" || page.pb.busy === "signout")
                    onClicked: page.acct.signedIn ? page.pb.signOut(page.selected) : page.pb.signIn(page.selected)
                }
            }
            SettingRow {
                visible: page.form.baseEditable === true
                icon: "link"
                title: "Base URL"
                subtitle: "The server's OpenAI-compatible /v1 address"
                InputField {
                    id: baseField
                    anchors.verticalCenter: parent.verticalCenter
                    width: 300
                    mono: true
                    onTextEdited: page.dirty = true
                }
            }
            SettingRow {
                icon: "model"
                title: "Model"
                subtitle: page.form.staticModels ? "Haiku is quickest, Opus the most capable" : "Type a name, or Fetch the list"
                InputField {
                    id: modelField
                    anchors.verticalCenter: parent.verticalCenter
                    width: 230
                    mono: true
                    placeholderText: "model name"
                    onTextEdited: page.dirty = true
                }
                GelButton {
                    visible: page.form.staticModels !== true
                    anchors.verticalCenter: parent.verticalCenter
                    text: "Fetch"
                    small: true
                    variant: "secondary"
                    busy: page.pb && page.pb.busy === "fetch"
                    onClicked: page.pb.fetch(page.selected, page.values())
                }
            }
            Item {
                visible: page.fetchedModels.length > 0 || page.form.staticModels === true
                width: parent.width
                implicitHeight: flow.implicitHeight + 20
                Flow {
                    id: flow
                    anchors { left: parent.left; right: parent.right; top: parent.top; topMargin: 0; leftMargin: Theme.rowPadH + 42; rightMargin: Theme.rowPadH }
                    spacing: 6
                    Repeater {
                        model: page.fetchedModels.length > 0 ? page.fetchedModels.slice(0, 40)
                                                             : (page.form.staticModels ? ["haiku", "sonnet", "opus"] : [])
                        PillButton {
                            required property var modelData
                            text: modelData
                            small: true
                            checkable: true
                            checked: modelField.text === modelData
                            onClicked: { modelField.text = modelData; page.dirty = true }
                        }
                    }
                }
            }
            SettingRow {
                visible: (page.form.efforts || []).length > 0
                icon: "bolt"
                title: "Effort"
                subtitle: "Low keeps spoken answers quick"
                SegmentedControl {
                    anchors.verticalCenter: parent.verticalCenter
                    small: true
                    options: page.form.efforts || []
                    value: page.form.effort || ""
                    onPicked: (v) => { var f = Object.assign({}, page.form); f.effort = v; page.form = f; page.dirty = true }
                }
            }
            SettingRow {
                visible: page.form.keyEditable === true
                icon: "lock"
                title: "API key"
                subtitle: page.form.needsKey ? (keyField.text !== "" ? "Stored on this PC" : "Needed for this provider") : "Optional"
                SecretField {
                    id: keyField
                    anchors.verticalCenter: parent.verticalCenter
                    width: 270
                    placeholderText: "Paste your key"
                    onTextEdited: page.dirty = true
                }
            }
            Item {
                width: parent.width
                implicitHeight: 60
                Divider { anchors.top: parent.top; inset: Theme.rowPadH; width: parent.width - 2 * Theme.rowPadH }
                Row {
                    anchors { right: parent.right; rightMargin: Theme.rowPadH; verticalCenter: parent.verticalCenter }
                    spacing: Theme.sm
                    GelButton {
                        text: "Test"
                        variant: "secondary"
                        iconName: "play"
                        busy: page.pb && page.pb.busy === "test"
                        onClicked: page.pb.test(page.selected, page.values())
                    }
                    GelButton {
                        text: page.isCurrent && !page.dirty ? "In use" : "Save and use"
                        enabled: !(page.isCurrent && !page.dirty)
                        onClicked: { page.pb.save(page.selected, page.values()); page.dirty = false }
                    }
                }
                Text {
                    anchors { left: parent.left; leftMargin: Theme.rowPadH + 2; verticalCenter: parent.verticalCenter }
                    text: page.dirty ? "Unsaved changes" : ""
                    font.family: Theme.font
                    font.pixelSize: Theme.small
                    color: Theme.gold
                }
            }
        }

        Alert {
            visible: page.statusText !== ""
            tone: page.statusTone === "danger" ? "danger" : page.statusTone === "success" ? "success" : "info"
            text: page.statusText
            dismissible: true
            onDismissed: page.statusText = ""
        }

        Group {
            title: "Seeing your screen"
            advanced: true
            footer: "Screenshots never include Merope's own windows."
            SettingRow {
                icon: "eye"
                title: "Screenshots"
                subtitle: "Full sends a screenshot with every question. Lean only when your words point at the screen"
                SegmentedControl {
                    anchors.verticalCenter: parent.verticalCenter
                    small: true
                    options: [{ value: "full", label: "Full" }, { value: "lean", label: "Lean" }, { value: "text", label: "Never" }]
                    value: (Config.revision, Config.get("vision.mode", "full"))
                    onPicked: (v) => Config.set("vision.mode", v)
                }
            }
            SettingRow {
                icon: "search"
                title: "Screenshot width"
                subtitle: "Wider is sharper and slower. Used by models that point in pixels"
                MenuPicker {
                    anchors.verticalCenter: parent.verticalCenter
                    implicitWidth: 120
                    options: [768, 1024, 1280, 1536, 1920].map(v => ({ value: v, label: v + " px" }))
                    value: Number((Config.revision, Config.get("vision.width_pixels", 1024)))
                    onPicked: (v) => Config.set("vision.width_pixels", v)
                }
            }
            SettingRow {
                icon: "search"
                title: "Grid screenshot width"
                subtitle: "For models that point on a 0 to 1000 grid (Ollama, OpenRouter, custom servers)"
                MenuPicker {
                    anchors.verticalCenter: parent.verticalCenter
                    implicitWidth: 120
                    options: [768, 1024, 1280, 1536, 1920].map(v => ({ value: v, label: v + " px" }))
                    value: Number((Config.revision, Config.get("vision.width_grid", 1280)))
                    onPicked: (v) => Config.set("vision.width_grid", v)
                }
            }
            SettingRow {
                icon: "color"
                title: "Image quality"
                subtitle: "JPEG quality of each screenshot"
                GelSlider {
                    anchors.verticalCenter: parent.verticalCenter
                    width: 200
                    from: 50; to: 95; stepSize: 5
                    value: Number((Config.revision, Config.get("capture.jpeg_quality", 80)))
                    valueText: Math.round(value) + "%"
                    onMoved: Config.set("capture.jpeg_quality", Math.round(value))
                }
            }
        }

        Group {
            title: "Speech recognition"
            advanced: true
            footer: "Cloud engines hear names and accents better; your voice is sent to that service only when its key "
                    + "is set. If one fails or runs out, the next one is used, and Whisper on this PC always answers last."
            SettingRow {
                icon: "mic"
                title: "Engine"
                subtitle: "Auto: the first cloud engine with a key, then this PC"
                SegmentedControl {
                    anchors.verticalCenter: parent.verticalCenter
                    small: true
                    options: [{ value: "auto", label: "Auto" }, { value: "groq", label: "Groq" },
                              { value: "elevenlabs", label: "ElevenLabs" }, { value: "openai", label: "OpenAI" },
                              { value: "local", label: "This PC" }]
                    value: (Config.revision, Config.get("stt.engine", "auto"))
                    onPicked: (v) => Config.set("stt.engine", v)
                }
            }
            SettingRow {
                icon: "lock"
                title: "Groq key (free)"
                subtitle: "Whisper large-v3 in the cloud, free: sign up at console.groq.com, then API Keys"
                SecretField {
                    objectName: "groqKey"
                    anchors.verticalCenter: parent.verticalCenter
                    width: 270
                    placeholderText: "gsk_..."
                    text: Merope.secretGet("groq")
                    onEditingFinished: Merope.secretSet("groq", text)
                }
            }
            SettingRow {
                icon: "lock"
                title: "OpenAI key"
                subtitle: "gpt-4o-transcribe (paid). ElevenLabs Scribe uses your key from Settings, Voice"
                SecretField {
                    objectName: "openaiSttKey"
                    anchors.verticalCenter: parent.verticalCenter
                    width: 270
                    placeholderText: "sk-..."
                    text: Merope.secretGet("openai")
                    onEditingFinished: Merope.secretSet("openai", text)
                }
            }
            SettingRow {
                icon: "mic"
                title: "Model on this PC"
                subtitle: "large-v3-turbo is accurate and fast on a GPU. small suits a CPU. Needs a restart"
                Chip { anchors.verticalCenter: parent.verticalCenter; text: "Restart"; small: true; tone: "gold"; visible: page.sttChanged }
                MenuPicker {
                    anchors.verticalCenter: parent.verticalCenter
                    implicitWidth: 170
                    options: ["large-v3-turbo", "large-v3", "medium", "small", "base"]
                    value: (Config.revision, Config.get("stt.model", "large-v3-turbo"))
                    onPicked: (v) => { Config.set("stt.model", v); page.sttChanged = true }
                }
            }
            SettingRow {
                icon: "bolt"
                title: "Runs on"
                subtitle: "Auto uses the graphics card when it can"
                SegmentedControl {
                    anchors.verticalCenter: parent.verticalCenter
                    small: true
                    options: [{ value: "auto", label: "Auto" }, { value: "cuda", label: "GPU" }, { value: "cpu", label: "CPU" }]
                    value: (Config.revision, Config.get("stt.device", "auto"))
                    onPicked: (v) => { Config.set("stt.device", v); page.sttChanged = true }
                }
            }
        }
    }
    property bool sttChanged: false
}
