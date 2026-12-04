import QtQuick
import QtQuick.Layouts
import ".."
import "../components"

// Settings > Voice: Kokoro voice tiles (applied live, merope/ui/voices.py), speed, captions, sounds, output.
// Backend: merope/ui/settings_backend.py VoiceBackend (voices, outputs, testSound, previewVoice).
Page {
    id: page
    readonly property var vb: page.backend
    readonly property string voice: (Config.revision, Config.get("tts.kokoro_voice", "af_heart"))
    readonly property string engine: (Config.revision, Config.get("tts.engine", "auto"))
    readonly property string edgeVoice: (Config.revision, Config.get("tts.edge_voice", "en-US-AvaMultilingualNeural"))
    readonly property string elevenVoice: (Config.revision, Config.get("tts.eleven_voice", ""))
    readonly property string elevenModel: (Config.revision, Config.get("tts.eleven_model", "eleven_flash_v2_5"))
    // Microsoft Edge online voices (free, no key, needs the internet; Kokoro speaks when offline)
    readonly property var edgeVoices: [
        { id: "en-US-AvaMultilingualNeural", name: "Ava", traits: "warm, bright · speaks many languages", tag: "Female · American" },
        { id: "en-US-EmmaMultilingualNeural", name: "Emma", traits: "clear, friendly · many languages", tag: "Female · American" },
        { id: "en-US-AndrewMultilingualNeural", name: "Andrew", traits: "calm, natural · many languages", tag: "Male · American" },
        { id: "en-US-BrianMultilingualNeural", name: "Brian", traits: "relaxed, easy · many languages", tag: "Male · American" },
        { id: "en-GB-SoniaNeural", name: "Sonia", traits: "crisp, composed", tag: "Female · British" },
        { id: "en-GB-LibbyNeural", name: "Libby", traits: "light, lively", tag: "Female · British" },
        { id: "en-GB-RyanNeural", name: "Ryan", traits: "steady, warm", tag: "Male · British" },
        { id: "en-AU-NatashaNeural", name: "Natasha", traits: "bright, open", tag: "Female · Australian" }
    ]
    property string accent: "American"
    property string startEngine: ""
    Component.onCompleted: startEngine = engine
    onVbChanged: { var v = (page.vb ? page.vb.voices : []).find(x => x.id === voice); if (v) accent = v.accent }
    property bool showAll: false
    readonly property var inAccent: (page.vb ? page.vb.voices : []).filter(v => v.accent === page.accent)
    readonly property var shown: page.showAll ? page.inAccent
                                              : page.inAccent.filter(v => v.recommended || v.id === page.voice)
    readonly property var current: (page.vb ? page.vb.voices : []).find(v => v.id === page.voice) || ({ name: page.voice })

    ScrollPage {
        anchors.fill: parent
        padding: 28
        spacing: Theme.xxl

        PageHeader {
            width: parent.width
            title: "Voice"
            subtitle: "How Merope sounds, and what it shows while it talks"
            chip: page.current.name || ""
            chipTone: "accent"
        }

        Column {
            width: parent.width
            spacing: Theme.sm
            Item {
                width: parent.width
                height: 28
                Text {
                    text: "Voice"
                    leftPadding: 4
                    anchors.verticalCenter: parent.verticalCenter
                    font.family: Theme.font
                    font.pixelSize: Theme.small
                    font.weight: Font.DemiBold
                    color: Theme.textTertiary
                }
                SegmentedControl {
                    anchors { right: parent.right; verticalCenter: parent.verticalCenter }
                    small: true
                    options: ["American", "British"]
                    value: page.accent
                    onPicked: (v) => page.accent = v
                }
            }
            Grid {
                id: grid
                width: parent.width
                columns: width > 640 ? 4 : 3
                spacing: 10
                readonly property real cell: (width - (columns - 1) * spacing) / columns
                Repeater {
                    model: page.shown
                    Tile {
                        required property var modelData
                        width: grid.cell
                        title: modelData.name
                        subtitle: modelData.traits
                        selected: modelData.id === page.voice
                        onClicked: {
                            Config.set("tts.kokoro_voice", modelData.id)
                            if (page.vb) page.vb.previewVoice(modelData.id)
                        }
                        Text {
                            text: modelData.gender + " · " + modelData.accent
                            font.family: Theme.font
                            font.pixelSize: Theme.caption
                            color: Theme.textDisabled
                        }
                    }
                }
            }
            PillButton {
                visible: page.inAccent.length > page.shown.length || page.showAll
                text: page.showAll ? "Fewer voices" : "All " + page.inAccent.length + " " + page.accent + " voices"
                iconName: page.showAll ? "chevronLeft" : "chevronDown"
                small: true
                onClicked: page.showAll = !page.showAll
            }
            Text {
                width: parent.width
                leftPadding: 4
                wrapMode: Text.WordWrap
                visible: page.vb !== null && !page.vb.kokoroReady
                text: "The Kokoro voices aren't loaded, so Merope speaks with the Windows voice. Put kokoro-v1.0.onnx and voices-v1.0.bin in the models folder, then restart."
                font.family: Theme.font
                font.pixelSize: Theme.small
                color: Theme.gold
            }
        }

        Group {
            title: "Speaking"
            SettingRow {
                icon: "play"
                title: "Speed"
                subtitle: "How fast Merope talks"
                GelSlider {
                    anchors.verticalCenter: parent.verticalCenter
                    width: 220
                    from: 0.75; to: 1.5; stepSize: 0.05
                    value: Number((Config.revision, Config.get("tts.speed", 1.0)))
                    valueText: Number(value).toFixed(2) + "×"
                    onMoved: Config.set("tts.speed", Math.round(value * 100) / 100)
                }
            }
            SettingRow {
                icon: "volume"
                title: "Voice volume"
                subtitle: "How loud Merope speaks, apart from your system volume"
                GelSlider {
                    anchors.verticalCenter: parent.verticalCenter
                    width: 220
                    from: 0; to: 1.5; stepSize: 0.05
                    value: Number((Config.revision, Config.get("tts.volume", 1.0)))
                    valueText: Math.round(value * 100) + "%"
                    onMoved: Config.set("tts.volume", Math.round(value * 100) / 100)
                }
            }
            ToggleRow {
                icon: "chat"
                title: "Captions while Merope talks"
                subtitle: "Show what it says at the bottom of your screen, word by word"
                checked: (Config.revision, Config.get("overlay.captions", true)) === true
                onToggled: (on) => Config.set("overlay.captions", on)
            }
            ToggleRow {
                icon: "mic"
                title: "Stop when I talk over her"
                subtitle: "Start talking while Merope speaks and she stops to listen. Off by itself with a Bluetooth headset's mic"
                checked: (Config.revision, Config.get("voice.barge_in", true)) === true
                onToggled: (on) => Config.set("voice.barge_in", on)
            }
            ToggleRow {
                icon: "chat"
                title: "A quick \"mm\" while she thinks"
                subtitle: "When an answer takes a moment, she says \"okay\" or \"hmm, let me see\" in her own voice first"
                checked: (Config.revision, Config.get("voice.first_sound", true)) === true
                onToggled: (on) => Config.set("voice.first_sound", on)
            }
            ToggleRow {
                icon: "mic"
                title: "Little \"mhm\"s while I talk"
                subtitle: "In your long pauses (open mic, or a long hold of the key) she quietly says \"mhm\", at most every 8 seconds. Best with headphones"
                checked: (Config.revision, Config.get("voice.backchannels", false)) === true
                onToggled: (on) => Config.set("voice.backchannels", on)
            }
            ToggleRow {
                icon: "keyboard"
                title: "Tap to talk"
                subtitle: "Tap the talk key once to start and again to send; she also sends when you stop talking. Holding still works"
                checked: (Config.revision, Config.get("voice.tap_to_talk", true)) === true
                onToggled: (on) => Config.set("voice.tap_to_talk", on)
            }
            SettingRow {
                icon: "settings"
                title: "Voice engine"
                subtitle: page.vb && page.vb.engineDesc !== "" ? "Now: " + page.vb.engineDesc : "Kokoro sounds natural. Windows works without the voice files"
                Chip { anchors.verticalCenter: parent.verticalCenter; visible: page.engine !== page.startEngine; text: "Restart to apply"; small: true; tone: "gold" }
                SegmentedControl {
                    anchors.verticalCenter: parent.verticalCenter
                    small: true
                    options: [{ value: "auto", label: "Auto" }, { value: "kokoro", label: "Kokoro" }, { value: "edge", label: "Online (free)" }, { value: "eleven", label: "ElevenLabs" }, { value: "sapi", label: "Windows" }]
                    value: page.engine
                    onPicked: (v) => Config.set("tts.engine", v)
                }
            }
        }

        Column {
            width: parent.width
            spacing: Theme.sm
            visible: page.engine === "edge"
            Text {
                text: "Online voice"
                leftPadding: 4
                font.family: Theme.font
                font.pixelSize: Theme.small
                font.weight: Font.DemiBold
                color: Theme.textTertiary
            }
            Grid {
                id: egrid
                width: parent.width
                columns: width > 640 ? 4 : 3
                spacing: 10
                readonly property real cell: (width - (columns - 1) * spacing) / columns
                Repeater {
                    model: page.edgeVoices
                    Tile {
                        required property var modelData
                        width: egrid.cell
                        title: modelData.name
                        subtitle: modelData.traits
                        selected: modelData.id === page.edgeVoice
                        onClicked: Config.set("tts.edge_voice", modelData.id)
                        Text {
                            text: modelData.tag
                            font.family: Theme.font
                            font.pixelSize: Theme.caption
                            color: Theme.textDisabled
                        }
                    }
                }
            }
            Text {
                width: parent.width
                leftPadding: 4
                wrapMode: Text.WordWrap
                text: "Free Microsoft Edge voices over the internet, no account needed. The first line can take a second longer than Kokoro; when you're offline Merope speaks with Kokoro. The text of each line is sent to Microsoft to be spoken."
                font.family: Theme.font
                font.pixelSize: Theme.small
                color: Theme.textTertiary
            }
        }

        Column {
            objectName: "elevenSection"
            width: parent.width
            spacing: Theme.sm
            visible: page.engine === "eleven"
            onVisibleChanged: if (visible && page.vb && page.vb.elevenVoices.length === 0 && page.vb.elevenHasKey) page.vb.refreshEleven()
            Text {
                text: "ElevenLabs"
                leftPadding: 4
                font.family: Theme.font
                font.pixelSize: Theme.small
                font.weight: Font.DemiBold
                color: Theme.textTertiary
            }
            SettingRow {
                icon: "settings"
                title: "API keys"
                subtitle: "One key, or several accounts separated by spaces. When one runs out, the next one speaks"
                SecretField {
                    objectName: "elevenKey"
                    width: 280
                    placeholderText: "sk_..."
                    text: Merope.secretGet("elevenlabs")
                    onEditingFinished: { Merope.secretSet("elevenlabs", text); if (page.vb) page.vb.refreshEleven() }
                }
            }
            SettingRow {
                icon: "settings"
                title: "Model"
                subtitle: "Fast answers quickest. Expressive acts out [laughs], [whispers] and other cues"
                SegmentedControl {
                    anchors.verticalCenter: parent.verticalCenter
                    small: true
                    options: [{ value: "eleven_flash_v2_5", label: "Fast" }, { value: "eleven_multilingual_v2", label: "Rich" }, { value: "eleven_v3", label: "Expressive" }]
                    value: page.elevenModel
                    onPicked: (v) => Config.set("tts.eleven_model", v)
                }
            }
            Text {
                width: parent.width
                leftPadding: 4
                wrapMode: Text.WordWrap
                visible: text !== ""
                text: !page.vb ? "" : page.vb.elevenBusy ? "Loading your voices..." : page.vb.elevenError !== "" ? page.vb.elevenError : page.vb.elevenUsage
                font.family: Theme.font
                font.pixelSize: Theme.small
                color: page.vb && page.vb.elevenError !== "" ? Theme.danger : Theme.textTertiary
            }
            Grid {
                id: lgrid
                width: parent.width
                columns: width > 640 ? 4 : 3
                spacing: 10
                readonly property real cell: (width - (columns - 1) * spacing) / columns
                Repeater {
                    model: page.vb ? page.vb.elevenVoices : []
                    Tile {
                        required property var modelData
                        width: lgrid.cell
                        title: modelData.name
                        subtitle: modelData.traits
                        selected: modelData.id === page.elevenVoice
                        onClicked: { Config.set("tts.eleven_voice", modelData.id); page.vb.previewEleven(modelData.id) }
                        Text {
                            text: modelData.tag
                            font.family: Theme.font
                            font.pixelSize: Theme.caption
                            color: Theme.textDisabled
                        }
                    }
                }
            }
            Text {
                width: parent.width
                leftPadding: 4
                wrapMode: Text.WordWrap
                text: "Your own ElevenLabs account (elevenlabs.io > Developers > API keys). Keys are stored encrypted on this computer. The text of each line is sent to ElevenLabs. If every key is out of characters or you're offline, Merope speaks with the free voice."
                font.family: Theme.font
                font.pixelSize: Theme.small
                color: Theme.textTertiary
            }
        }

        Group {
            title: "Sounds"
            advanced: true
            ToggleRow {
                icon: "edit"
                title: "Drawing sounds"
                subtitle: "A soft pencil sound while Merope draws on your screen"
                checked: (Config.revision, Config.get("overlay.pen_sounds", true)) === true
                onToggled: (on) => Config.set("overlay.pen_sounds", on)
            }
            ToggleRow {
                icon: "bolt"
                title: "Chimes"
                subtitle: "Short bells when a job starts, finishes or needs you"
                checked: (Config.revision, Config.get("overlay.earcons", true)) === true
                onToggled: (on) => Config.set("overlay.earcons", on)
            }
            SettingRow {
                icon: "volume"
                title: "Sound volume"
                subtitle: "Drawing sounds and chimes"
                GelSlider {
                    anchors.verticalCenter: parent.verticalCenter
                    width: 220
                    from: 0; to: 1.5; stepSize: 0.05
                    value: Number((Config.revision, Config.get("overlay.volume", 1.0)))
                    valueText: Math.round(value * 100) + "%"
                    onMoved: Config.set("overlay.volume", Math.round(value * 100) / 100)
                }
            }
        }

        Group {
            title: "Output"
            advanced: true
            SettingRow {
                icon: "volume"
                title: "Speaker"
                subtitle: "Where Merope's voice plays"
                MenuPicker {
                    anchors.verticalCenter: parent.verticalCenter
                    implicitWidth: 260
                    options: page.vb ? page.vb.outputs : []
                    value: (Config.revision, Config.get("audio.output_device", ""))
                    onPicked: (v) => Config.set("audio.output_device", v)
                }
                IconButton {
                    anchors.verticalCenter: parent.verticalCenter
                    iconName: "refresh"; tip: "Look for devices again"; size: 28
                    onClicked: if (page.vb) page.vb.refresh()
                }
            }
            ToggleRow {
                icon: "link"
                title: "Sounds use the same speaker"
                subtitle: "Off plays drawing sounds and chimes on the Windows default"
                checked: (Config.revision, Config.get("overlay.sounds_follow_output", false)) === true
                onToggled: (on) => Config.set("overlay.sounds_follow_output", on)
            }
            SettingRow {
                icon: "play"
                title: "Play a test sound"
                subtitle: "A chime, then a line in the chosen voice"
                GelButton {
                    anchors.verticalCenter: parent.verticalCenter
                    text: "Play"
                    small: true
                    variant: "secondary"
                    iconName: "play"
                    onClicked: if (page.vb) page.vb.testSound()
                }
            }
        }
    }
}
