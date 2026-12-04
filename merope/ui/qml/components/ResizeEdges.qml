import QtQuick
import QtQuick.Window

// Invisible resize handles around a frameless window (window.startSystemResize). Disabled when maximised.
//   ResizeEdges { anchors.fill: parent; window: root }
Item {
    id: edges
    property var window: null
    property int thickness: 6
    property int corner: 12
    readonly property bool active: window !== null && window.visibility !== Window.Maximized
                                   && window.visibility !== Window.FullScreen
    z: 1000

    component Handle: MouseArea {
        property int edgesFlags: 0
        enabled: edges.active
        hoverEnabled: edges.active
        acceptedButtons: Qt.LeftButton
        onPressed: if (edges.window) edges.window.startSystemResize(edgesFlags)
    }

    Handle { edgesFlags: Qt.LeftEdge; cursorShape: Qt.SizeHorCursor; x: 0; y: edges.corner; width: edges.thickness; height: edges.height - 2 * edges.corner }
    Handle { edgesFlags: Qt.RightEdge; cursorShape: Qt.SizeHorCursor; x: edges.width - edges.thickness; y: edges.corner; width: edges.thickness; height: edges.height - 2 * edges.corner }
    Handle { edgesFlags: Qt.TopEdge; cursorShape: Qt.SizeVerCursor; x: edges.corner; y: 0; width: edges.width - 2 * edges.corner; height: edges.thickness - 2 }
    Handle { edgesFlags: Qt.BottomEdge; cursorShape: Qt.SizeVerCursor; x: edges.corner; y: edges.height - edges.thickness; width: edges.width - 2 * edges.corner; height: edges.thickness }
    Handle { edgesFlags: Qt.TopEdge | Qt.LeftEdge; cursorShape: Qt.SizeFDiagCursor; x: 0; y: 0; width: edges.corner; height: edges.corner }
    Handle { edgesFlags: Qt.TopEdge | Qt.RightEdge; cursorShape: Qt.SizeBDiagCursor; x: edges.width - edges.corner; y: 0; width: edges.corner; height: edges.corner }
    Handle { edgesFlags: Qt.BottomEdge | Qt.LeftEdge; cursorShape: Qt.SizeBDiagCursor; x: 0; y: edges.height - edges.corner; width: edges.corner; height: edges.corner }
    Handle { edgesFlags: Qt.BottomEdge | Qt.RightEdge; cursorShape: Qt.SizeFDiagCursor; x: edges.width - edges.corner; y: edges.height - edges.corner; width: edges.corner; height: edges.corner }
}
