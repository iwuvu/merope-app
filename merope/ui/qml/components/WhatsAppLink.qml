import QtQuick
import QtQuick.Controls.Basic
import ".."

// WhatsApp as a linked device (merope/ui/wa_link_backend.py, Pages.backend("whatsapp-link")): Link WhatsApp shows a
// QR to scan from the phone (Linked devices), then Linked / Not linked and Unlink. Unlinked, Merope keeps using
// WhatsApp on screen.
//   WhatsAppLink { width: parent.width; backend: Pages.backend("whatsapp-link") }
Card {
    id: wa
    property var backend: null
    property bool confirming: false
    readonly property string st: backend ? backend.state : "off"
    readonly property bool linked: st === "linked"
    tone: linked ? "accent" : ""
    height: col.implicitHeight + 2 * padding

    Column {
        id: col
        width: wa.width - 2 * wa.padding
        spacing: Theme.sm

        Row {
            width: parent.width
            spacing: Theme.sm
            Rectangle {
                width: 36; height: 36
                radius: 9
                color: "#25D366"
                anchors.verticalCenter: parent.verticalCenter
                Glyph { anchors.centerIn: parent; name: "chat"; size: 18; color: "white" }
            }
            Column {
                width: parent.width - 36 - Theme.sm - actions.width - Theme.sm
                anchors.verticalCenter: parent.verticalCenter
                spacing: 2
                Row {
                    spacing: Theme.sm
                    Text {
                        text: "WhatsApp"
                        font.family: Theme.font; font.pixelSize: Theme.body; font.weight: Font.DemiBold
                        color: Theme.textPrimary
                    }
                    Chip {
                        small: true; dot: true
                        text: wa.linked ? "Linked" : wa.st === "needs_qr" ? "Waiting for scan"
                              : wa.st === "error" ? "Not linked" : (wa.backend && wa.backend.busy) ? "Setting up" : "Not linked"
                        tone: wa.linked ? "success" : wa.st === "error" ? "danger" : wa.st === "needs_qr" ? "info" : "neutral"
                    }
                }
                Text {
                    width: parent.width
                    wrapMode: Text.WordWrap
                    text: wa.backend ? wa.backend.message : ""
                    font.family: Theme.font; font.pixelSize: Theme.small
                    color: wa.st === "error" ? Theme.danger : Theme.textTertiary
                }
            }
            Row {
                id: actions
                spacing: Theme.xs
                anchors.verticalCenter: parent.verticalCenter
                GelButton {
                    visible: !wa.linked && wa.st !== "needs_qr"
                    text: "Link WhatsApp"; small: true
                    busy: wa.backend ? wa.backend.busy : false
                    enabled: !!wa.backend && !wa.backend.busy
                    onClicked: wa.backend.link()
                }
                GelButton {
                    visible: wa.linked && !wa.confirming
                    text: "Unlink"; small: true; variant: "secondary"
                    onClicked: wa.confirming = true
                }
                GelButton {
                    visible: wa.linked && wa.confirming
                    text: "Unlink this PC"; small: true; variant: "danger"
                    onClicked: { wa.confirming = false; wa.backend.unlink() }
                }
                GelButton {
                    visible: (wa.linked && wa.confirming) || wa.st === "needs_qr"
                    text: "Cancel"; small: true; variant: "ghost"
                    onClicked: { if (wa.st === "needs_qr") wa.backend.unlink(); wa.confirming = false }
                }
            }
        }

        // the QR (a fresh one every ~20 s; the page polls while it waits)
        Rectangle {
            visible: wa.st === "needs_qr" && !!wa.backend && wa.backend.qr !== ""
            anchors.horizontalCenter: parent.horizontalCenter
            width: 232; height: 232
            radius: Theme.radiusSmall
            color: "white"
            Image {
                anchors.centerIn: parent
                width: 216; height: 216
                source: wa.backend ? wa.backend.qr : ""
                smooth: false
                cache: false
                fillMode: Image.PreserveAspectFit
            }
        }
        Text {
            visible: wa.st === "needs_qr"
            width: parent.width
            horizontalAlignment: Text.AlignHCenter
            wrapMode: Text.WordWrap
            text: "Everything stays on this computer: only WhatsApp itself is contacted."
            font.family: Theme.font; font.pixelSize: Theme.caption
            color: Theme.textTertiary
        }
    }
}
