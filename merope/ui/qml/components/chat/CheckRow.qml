import QtQuick
import QtQuick.Layouts
import "../.."
import ".."

// One Doctor check: state badge, title, what it found, a fix button (and a progress bar while a fix runs).
// status: idle | running | ok | warn | fail | skip. Signal fixClicked().
Item {
    id: row
    property string title: ""
    property string subtitle: ""
    property string status: "idle"
    property string detail: ""
    property string fixLabel: ""
    property real progress: -1
    property bool busy: false
    property bool showDivider: true
    signal fixClicked()
    readonly property color toneColor: status === "ok" ? Theme.success : status === "warn" ? Theme.gold
        : status === "fail" ? Theme.danger : Theme.textTertiary
    width: parent ? parent.width : 500
    implicitHeight: Math.max(Theme.rowMinHeight, lay.implicitHeight + 2 * Theme.rowPadV)

    Divider { visible: row.showDivider; anchors.top: parent.top; inset: Theme.rowPadH; width: parent.width - 2 * Theme.rowPadH }

    RowLayout {
        id: lay
        anchors { fill: parent; leftMargin: Theme.rowPadH; rightMargin: Theme.rowPadH; topMargin: Theme.rowPadV; bottomMargin: Theme.rowPadV }
        spacing: Theme.md
        Item {  // status badge
            Layout.preferredWidth: 26
            Layout.preferredHeight: 26
            Layout.alignment: Qt.AlignTop
            Rectangle {
                anchors.fill: parent
                radius: 13
                color: row.status === "idle" || row.status === "skip" || row.status === "running"
                       ? Qt.rgba(0.62, 0.72, 1, 0.07) : Qt.alpha(row.toneColor, 0.14)
                border.width: 1
                border.color: row.status === "idle" || row.status === "skip" || row.status === "running"
                              ? Theme.borderSubtle : Qt.alpha(row.toneColor, 0.35)
            }
            Glyph {
                visible: row.status !== "running" && !row.busy
                anchors.centerIn: parent
                size: 12
                name: row.status === "ok" ? "check" : row.status === "warn" ? "warning" : row.status === "fail" ? "cancel"
                    : row.status === "skip" ? "" : ""
                text: row.status === "skip" ? "–" : row.status === "idle" ? "·" : Theme.icon(name)
                font.family: row.status === "skip" || row.status === "idle" ? Theme.font : Theme.fontIcons
                color: row.toneColor
            }
            Item {  // spinner: a small orbiting star
                visible: row.status === "running" || row.busy
                anchors.fill: parent
                RotationAnimation on rotation {
                    running: (row.status === "running" || row.busy) && !Theme.reducedMotion
                    from: 0; to: 360; duration: 1100; loops: Animation.Infinite
                }
                Rectangle { width: 5; height: 5; radius: 2.5; color: Theme.starlight; x: parent.width / 2 - 2.5; y: 2 }
                Rectangle { width: 3; height: 3; radius: 1.5; color: Qt.alpha(Theme.starlight, 0.45); x: parent.width - 7; y: parent.height / 2 }
            }
        }
        ColumnLayout {
            Layout.fillWidth: true
            spacing: 2
            Text {
                text: row.title
                Layout.fillWidth: true
                font.family: Theme.font
                font.pixelSize: Theme.bodyLarge
                color: Theme.textPrimary
                elide: Text.ElideRight
            }
            Text {
                text: row.detail !== "" ? row.detail : row.subtitle
                Layout.fillWidth: true
                wrapMode: Text.WordWrap
                font.family: Theme.font
                font.pixelSize: Theme.small
                color: row.detail !== "" && (row.status === "fail") ? Qt.lighter(Theme.danger, 1.1)
                     : row.detail !== "" && row.status === "warn" ? Theme.gold : Theme.textTertiary
            }
            Rectangle {  // fix progress (downloads)
                visible: row.busy && row.progress >= 0
                Layout.fillWidth: true
                Layout.topMargin: 6
                height: 4
                radius: 2
                color: Theme.sunken
                Rectangle {
                    width: parent.width * Math.max(0, Math.min(1, row.progress))
                    height: parent.height
                    radius: 2
                    gradient: Gradient {
                        orientation: Gradient.Horizontal
                        GradientStop { position: 0; color: Qt.alpha(Theme.violet, 0.8) }
                        GradientStop { position: 1; color: Theme.starlight }
                    }
                    Behavior on width { NumberAnimation { duration: Theme.dur(Theme.base) } }
                }
            }
        }
        GelButton {
            visible: row.fixLabel !== "" && (row.status === "fail" || row.status === "warn")
            enabled: !row.busy
            text: row.fixLabel
            variant: "secondary"
            small: true
            Layout.alignment: Qt.AlignVCenter
            onClicked: row.fixClicked()
        }
    }
}
