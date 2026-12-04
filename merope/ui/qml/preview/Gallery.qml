import QtQuick
import ".."
import "../components"

// Component gallery (preview harness only: python -m merope.ui.preview --page gallery).
Page {
    id: page
    ScrollPage {
        anchors.fill: parent
        maxWidth: 900
        spacing: 20
        PageHeader {
            width: parent.width
            title: "Components"
            subtitle: "Every building block in one place"
            chip: "Preview"
            chipTone: "accent"
            GelButton { text: "Action"; small: true; variant: "secondary"; iconName: "add" }
        }
        Card {
            width: parent.width
            implicitHeight: buttons.implicitHeight + 2 * padding
            Column {
                id: buttons
                width: parent.width
                spacing: 14
                Row {
                    spacing: 10
                    GelButton { text: "Save and use" }
                    GelButton { text: "Test"; variant: "secondary" }
                    GelButton { text: "Remove"; variant: "danger" }
                    GelButton { text: "Chosen"; variant: "gold" }
                    GelButton { text: "Cancel"; variant: "ghost" }
                    GelButton { text: "Busy"; busy: true }
                    GelButton { text: "Disabled"; enabled: false }
                }
                Row {
                    spacing: 8
                    PillButton { text: "What's on my screen?"; iconName: "bolt" }
                    PillButton { text: "Selected"; checked: true; checkable: true }
                    PillButton { text: "Small"; small: true }
                    IconButton { iconName: "copy"; tip: "Copy" }
                    IconButton { iconName: "more"; tip: "More" }
                }
                Row {
                    spacing: 8
                    Chip { text: "Working"; tone: "success"; dot: true; pulse: true }
                    Chip { text: "Needs you"; tone: "gold"; dot: true }
                    Chip { text: "Queued"; tone: "accent" }
                    Chip { text: "Failed"; tone: "danger"; icon: "error" }
                    Chip { text: "Stopped" }
                    Chip { text: "small"; small: true; tone: "violet" }
                }
            }
        }
        Group {
            title: "Controls"
            footer: "Rows are 56 high with 14/13 padding, like HeyClicky's settings."
            ToggleRow { title: "A toggle row"; subtitle: "Clicking the row toggles"; checked: true; icon: "bolt" }
            SettingRow {
                title: "Menu picker"
                subtitle: "A dropdown"
                MenuPicker { options: [{ value: "auto", label: "Automatic" }, "kokoro", "sapi"]; value: "auto" }
            }
            SettingRow {
                title: "Segmented"
                SegmentedControl { options: ["Auto", "Always", "Off"]; value: "Always" }
            }
            SettingRow {
                title: "Slider"
                GelSlider { from: 0.75; to: 1.5; value: 1.1; stepSize: 0.05; valueText: value.toFixed(2) + "x" }
            }
            SettingRow {
                title: "Shortcut"
                subtitle: "KeyRecorder with a conflict"
                KeyRecorder { width: 190; value: "ctrl+shift+m"; defaultValue: "right ctrl"; conflict: "Already used by Dictation" }
            }
        }
        Row {
            width: parent.width
            spacing: 12
            SearchBox { width: (parent.width - 24) / 3; text: "kokoro" }
            InputField { width: (parent.width - 24) / 3; placeholderText: "Model name"; leadingIcon: "model" }
            SecretField { width: (parent.width - 24) / 3; text: "sk-secret-key" }
        }
        Row {
            spacing: 12
            Tile { width: 200; title: "Heart"; subtitle: "Warm, steady"; icon: "volume"; selected: true }
            Tile { width: 200; title: "Starlight"; subtitle: "Default colour"; accent: Theme.starlight }
            Tile { width: 200; title: "Gold"; subtitle: "A swatch"; accent: Theme.gold }
        }
        Alert { tone: "info"; title: "Heads up"; text: "Merope's windows are hidden from screen recordings."; actionText: "Change" }
        Alert { tone: "warning"; text: "Another app is using the microphone."; dismissible: true }
        Alert { tone: "danger"; title: "Couldn't reach Ollama"; text: "Start Ollama, then try again."; actionText: "Start Ollama" }
        Alert { tone: "success"; text: "Saved." }
        Card {
            width: parent.width
            implicitHeight: misc.implicitHeight + 2 * padding
            Row {
                id: misc
                spacing: 28
                Column {
                    spacing: 8
                    Skeleton { width: 220; lines: 3 }
                }
                LevelBars { level: 0.35; anchors.verticalCenter: parent.verticalCenter }
                LevelBars { level: 0.8; barWidth: 4; gap: 4; maxHeight: 40; anchors.verticalCenter: parent.verticalCenter }
                ProgressDots { count: 6; current: 2; anchors.verticalCenter: parent.verticalCenter }
                KeyCaps { keys: "ctrl+shift+a"; anchors.verticalCenter: parent.verticalCenter }
                KeyCaps { keys: "right ctrl"; lit: true; anchors.verticalCenter: parent.verticalCenter }
                StarMark { size: 16; anchors.verticalCenter: parent.verticalCenter }
                StarMark { size: 40; anchors.verticalCenter: parent.verticalCenter }
            }
        }
        Toast { text: "Copied"; tone: "success" }
        Rectangle {
            width: parent.width
            height: 120
            radius: Theme.radius
            color: Theme.sidebar
            clip: true
            Starfield { anchors.fill: parent }
            Text {
                anchors.centerIn: parent
                text: "Starfield"
                font.family: Theme.fontHand
                font.pixelSize: 22
                color: Theme.starlight
            }
        }
    }
}
