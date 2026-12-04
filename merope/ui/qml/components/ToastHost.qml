import QtQuick
import ".."

// Stacks toasts bottom-centre. show(text, tone, timeoutMs) — Main.qml routes Merope.toastRequested here.
// At most 3 at once; each slides up with the content spring and fades out.
Item {
    id: host
    property int maxToasts: 3
    function show(text, tone, timeout) {
        if (!text) return
        if (toasts.count >= maxToasts) toasts.remove(0)
        toasts.append({ text: String(text), tone: tone || "info", timeout: timeout || 3200, uid: Date.now() + Math.random() })
    }
    ListModel { id: toasts }
    Column {
        anchors.horizontalCenter: parent.horizontalCenter
        anchors.bottom: parent.bottom
        anchors.bottomMargin: 22
        spacing: 8
        Repeater {
            model: toasts
            Toast {
                id: t
                required property int index
                required text
                required tone
                required property int timeout
                anchors.horizontalCenter: parent ? parent.horizontalCenter : undefined
                opacity: 0
                property real lift: 12
                transform: Translate { y: t.lift }
                Component.onCompleted: { opacity = 1; lift = 0 }
                Behavior on opacity { NumberAnimation { duration: Theme.dur(Theme.base) } }
                Behavior on lift { SpringAnimation { spring: Theme.springs.content.spring; damping: Theme.springs.content.damping; epsilon: 0.2 } enabled: !Theme.reducedMotion }
                onDismissed: toasts.remove(t.index)
                Timer {
                    running: true
                    interval: t.timeout
                    onTriggered: if (t.index >= 0 && t.index < toasts.count) toasts.remove(t.index)
                }
            }
        }
    }
}
