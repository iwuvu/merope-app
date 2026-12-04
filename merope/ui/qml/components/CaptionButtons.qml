import QtQuick
import QtQuick.Window
import ".."

// Minimise / maximise-restore / close for a frameless window (46 x header height each, Windows layout).
// window: the Window. close hides (Merope keeps running) unless you handle closeClicked yourself.
Row {
    id: caps
    property var window: null
    property bool showMinimize: true
    property bool showMaximize: true
    readonly property bool maximized: window !== null && window.visibility === Window.Maximized
    signal closeClicked()
    height: Theme.headerHeight

    component CapButton: Rectangle {
        id: btn
        property string glyph: ""
        property bool danger: false
        property string tip: ""
        signal activated()
        width: 46
        height: caps.height
        color: area.pressed ? (danger ? Theme.dangerDeep : Theme.press) : area.containsMouse ? (danger ? Qt.alpha(Theme.dangerDeep, 0.85) : Theme.hover) : "transparent"
        Behavior on color { ColorAnimation { duration: Theme.dur(Theme.instant) } }
        Accessible.role: Accessible.Button
        Accessible.name: tip
        Glyph {
            anchors.centerIn: parent
            name: btn.glyph
            size: 10
            color: area.containsMouse ? Theme.textPrimary : Theme.textTertiary
        }
        MouseArea {
            id: area
            anchors.fill: parent
            hoverEnabled: true
            onClicked: btn.activated()
        }
    }

    CapButton {
        visible: caps.showMinimize
        glyph: "minimize"
        tip: "Minimize"
        onActivated: if (caps.window) caps.window.showMinimized()
    }
    CapButton {
        visible: caps.showMaximize
        glyph: caps.maximized ? "restore" : "maximize"
        tip: caps.maximized ? "Restore" : "Maximize"
        onActivated: if (caps.window) (caps.maximized ? caps.window.showNormal() : caps.window.showMaximized())
    }
    CapButton {
        glyph: "close"
        tip: "Close"
        danger: true
        onActivated: caps.closeClicked()
    }
}
