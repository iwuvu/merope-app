import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Window
import "components"

// "Sign in to Claude": one window for every sign-in (welcome tour, Settings > Models, an expired login).
// `Login` (merope/ui/login_backend.py) runs `claude auth login` with pipes: the browser opens, the user pastes the
// code here. "Use Terminal instead" (and the automatic fallback) runs the same login in a visible Terminal.
Window {
    id: win
    title: "Sign in to Claude"
    flags: Qt.Window | Qt.WindowStaysOnTopHint
    width: 480
    height: col.implicitHeight + 40
    minimumWidth: 480
    visible: false
    color: Theme.card

    readonly property var s: Login.snap
    readonly property string st: s.state || "idle"
    readonly property bool working: st === "starting" || st === "verifying"

    Binding { target: Theme; property: "reducedMotion"; value: Merope.reducedMotion }
    onClosing: (close) => { if (Merope.quitting) return; close.accepted = false; Login.later() }
    onVisibleChanged: if (visible && codeField.visible) codeField.forceActiveFocus()
    Shortcut { sequence: "Esc"; onActivated: Login.later() }

    Column {
        id: col
        x: 24
        y: 20
        width: parent.width - 48
        spacing: 14

        Row {
            spacing: 10
            StarMark { size: 18; twinkle: win.visible; anchors.verticalCenter: parent.verticalCenter }
            Text {
                text: win.st === "done" ? "Signed in" : "Sign in to " + (win.s.label || "Claude")
                font.family: Theme.font
                font.pixelSize: Theme.heading + 3
                font.weight: Font.DemiBold
                color: Theme.textPrimary
                anchors.verticalCenter: parent.verticalCenter
            }
        }

        Text {
            width: parent.width
            wrapMode: Text.WordWrap
            font.family: Theme.font
            font.pixelSize: Theme.body
            lineHeight: 1.2
            color: Theme.textSecondary
            text: ({
                starting: "Starting Claude Code…",
                waiting_code: "1. Your browser opened claude.ai: approve Merope there.\n2. Copy the code it shows and paste it below.",
                verifying: "Checking the code with Claude…",
                terminal: "A Terminal window opened with the sign-in. Approve in your browser, paste the code into the Terminal and press Return. This window moves on by itself.",
                done: (win.s.detail || "Signed in") + ". Merope answers with your plan now.",
                failed: "The sign-in didn't finish.",
                timeout: "The sign-in took too long and was stopped.",
                cancelled: "Sign-in cancelled.",
                idle: "Merope answers with your Claude plan. Sign in once on this device."
            })[win.st] || ""
        }

        Row {   // the link, in case the browser didn't open
            visible: win.st === "waiting_code" && !!win.s.url
            spacing: 8
            GelButton { small: true; variant: "secondary"; iconName: "open"; text: "Open the sign-in page"; onClicked: Login.openLink() }
            GelButton { small: true; variant: "ghost"; iconName: "copy"; text: "Copy link"; onClicked: Login.copyLink() }
        }

        Row {
            visible: win.st === "waiting_code" || win.st === "verifying"
            spacing: 8
            width: parent.width
            InputField {
                id: codeField
                width: parent.width - signBtn.width - 8
                placeholderText: "Paste the code from your browser"
                echoMode: TextInput.Password       // a sign-in code is a secret: never shown, never stored
                enabled: win.st === "waiting_code"
                onAccepted: if (text.trim() !== "") { Login.submit(text); text = "" }
            }
            GelButton {
                id: signBtn
                text: win.st === "verifying" ? "Checking" : "Sign in"
                variant: "gold"
                busy: win.st === "verifying"
                enabled: win.st === "waiting_code" && codeField.text.trim() !== ""
                onClicked: { Login.submit(codeField.text); codeField.text = "" }
            }
        }

        Alert {
            width: parent.width
            visible: (win.st === "failed" || win.st === "timeout") && (win.s.error || "") !== ""
            tone: "danger"
            text: win.s.error || ""
        }

        Text {
            visible: win.st === "terminal" && (win.s.fallback || "") !== ""
            width: parent.width
            wrapMode: Text.WordWrap
            font.family: Theme.font
            font.pixelSize: Theme.small
            color: Theme.textTertiary
            text: "Using Terminal because " + (win.s.fallback || "") + "."
        }

        Item {
            width: parent.width
            height: Theme.controlHeight
            GelButton {
                anchors.left: parent.left
                visible: win.st !== "terminal" && win.st !== "done"
                variant: "ghost"
                small: true
                text: "Use Terminal instead"
                onClicked: Login.useTerminal()
            }
            Row {
                anchors.right: parent.right
                spacing: 8
                GelButton {
                    visible: win.st === "failed" || win.st === "timeout" || win.st === "cancelled" || win.st === "idle"
                    text: "Try again"
                    variant: "primary"
                    onClicked: Login.retry()
                }
                GelButton {
                    text: win.st === "done" ? "Close" : "Sign in later"
                    variant: win.st === "done" ? "primary" : "ghost"
                    busy: win.working && false
                    onClicked: Login.later()
                }
            }
        }
    }
}
