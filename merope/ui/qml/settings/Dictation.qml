import QtQuick
import QtQuick.Layouts
import ".."
import "../components"

// Settings > Dictation: clean-up pass, field context, live transcript, learned corrections, your own words (up to
// 200, newest first, sent to Whisper as vocabulary), language.
// Config: dictation.cleanup, dictation.context, dictation.live, dictation.learn, dictation.words,
// stt.language (shared with push-to-talk; null = detect).
Page {
    id: page
    readonly property int maxWords: 200
    readonly property var words: { var w = (Config.revision, Config.get("dictation.words", [])); return w ? Array.from(w) : [] }
    readonly property string hotkey: (Merope.hotkeys, Merope.hotkey("dictation"))
    property string addError: ""

    function addWords(text) {
        var list = page.words.slice()
        var added = 0
        String(text).split(/[,;\n]/).map(s => s.trim()).filter(s => s.length > 0).forEach(s => {
            if (list.length >= page.maxWords) return
            if (!list.some(x => x.toLowerCase() === s.toLowerCase())) { list.unshift(s.slice(0, 40)); added++ }
        })
        if (list.length >= page.maxWords && added === 0 && String(text).trim() !== "")
            page.addError = "That's the most it keeps: " + page.maxWords + " words."
        else page.addError = ""
        Config.set("dictation.words", list)
    }
    function removeWord(w) { Config.set("dictation.words", page.words.filter(x => x !== w)) }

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
            title: "Dictation"
            subtitle: "Hold a key, speak, let go, and your words are typed where your cursor is"
            chip: page.hotkey !== "" ? "Hold " + page.prettyKey(page.hotkey) : "No key"
        }

        Group {
            title: "How it works"
            SettingRow {
                icon: "keyboard"
                title: "Dictation key"
                subtitle: "Hold to dictate. Double-tap for hands-free, Esc stops"
                KeyCaps { anchors.verticalCenter: parent.verticalCenter; keys: page.hotkey; small: true }
                GelButton {
                    anchors.verticalCenter: parent.verticalCenter
                    text: "Change"; small: true; variant: "ghost"
                    onClicked: Merope.openPage("settings/shortcuts")
                }
            }
            ToggleRow {
                icon: "edit"
                title: "Clean up what I say"
                subtitle: "Fixes punctuation and capitals and drops filler words like um. Uses your model"
                checked: (Config.revision, Config.get("dictation.cleanup", true)) === true
                onToggled: (on) => Config.set("dictation.cleanup", on)
            }
            ToggleRow {
                icon: "eye"
                title: "Fit the text to where it goes"
                subtitle: "Clean-up also sees the app, the site and a little of the text before your cursor, with emails and numbers hidden. Never password fields"
                enabled: (Config.revision, Config.get("dictation.cleanup", true)) === true
                checked: (Config.revision, Config.get("dictation.context", true)) === true
                onToggled: (on) => Config.set("dictation.context", on)
            }
            ToggleRow {
                icon: "chat"
                title: "Show my words as I speak"
                subtitle: "A small live transcript beside the cursor while you dictate. Runs on this computer"
                checked: (Config.revision, Config.get("dictation.live", true)) === true
                onToggled: (on) => Config.set("dictation.live", on)
            }
            ToggleRow {
                icon: "memory"
                title: "Learn from my fixes"
                subtitle: "When you correct a word Merope typed, she remembers your spelling. Learned words appear below"
                checked: (Config.revision, Config.get("dictation.learn", true)) === true
                onToggled: (on) => Config.set("dictation.learn", on)
            }
            SettingRow {
                icon: "globe"
                title: "Language"
                subtitle: "Detect works for most people. Pick one if Merope mishears you. Also used when you talk to it"
                MenuPicker {
                    anchors.verticalCenter: parent.verticalCenter
                    implicitWidth: 170
                    options: [{ value: "", label: "Detect" }, { value: "en", label: "English" }, { value: "es", label: "Spanish" },
                              { value: "fr", label: "French" }, { value: "de", label: "German" }, { value: "it", label: "Italian" },
                              { value: "pt", label: "Portuguese" }, { value: "nl", label: "Dutch" }, { value: "pl", label: "Polish" },
                              { value: "ja", label: "Japanese" }, { value: "zh", label: "Chinese" }, { value: "ko", label: "Korean" },
                              { value: "hi", label: "Hindi" }]
                    value: (Config.revision, Config.get("stt.language", null)) || ""
                    onPicked: (v) => Config.set("stt.language", v === "" ? null : v)
                }
            }
        }

        Group {
            title: "Your words"
            footer: "Names, product words and jargon Merope should spell your way, newest first, with the ones she learned from your fixes. " + page.words.length + " of " + page.maxWords + "."
            Item {
                width: parent.width
                implicitHeight: col.implicitHeight + 28
                Column {
                    id: col
                    anchors { left: parent.left; right: parent.right; top: parent.top; margins: Theme.rowPadH }
                    spacing: 12
                    Row {
                        spacing: Theme.sm
                        width: parent.width
                        InputField {
                            id: wordField
                            width: parent.width - addBtn.width - Theme.sm
                            placeholderText: "Add a word, or several separated by commas"
                            leadingIcon: "add"
                            error: page.addError
                            enabled: page.words.length < page.maxWords
                            onAccepted: { page.addWords(text); text = "" }
                        }
                        GelButton {
                            id: addBtn
                            text: "Add"
                            small: false
                            variant: "secondary"
                            enabled: wordField.text.trim() !== "" && page.words.length < page.maxWords
                            onClicked: { page.addWords(wordField.text); wordField.text = "" }
                        }
                    }
                    Flow {
                        width: parent.width
                        spacing: 6
                        topPadding: page.addError !== "" ? 10 : 0
                        Repeater {
                            model: page.words
                            PillButton {
                                required property var modelData
                                text: modelData
                                iconName: "close"
                                small: true
                                Accessible.name: "Remove " + modelData
                                onClicked: page.removeWord(modelData)
                            }
                        }
                        Text {
                            visible: page.words.length === 0
                            text: "No words yet. Try your name, your company, or a word Merope keeps getting wrong."
                            font.family: Theme.font
                            font.pixelSize: Theme.small
                            color: Theme.textTertiary
                        }
                    }
                }
            }
        }
    }
}
