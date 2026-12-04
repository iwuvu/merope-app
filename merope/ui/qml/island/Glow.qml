import QtQuick
import QtQuick.Shapes

// A soft radial pool of light centred at (cx, cy) in the parent: tint at `strength`, fading to nothing at r.
Shape {
    id: g
    property real cx: 0
    property real cy: 0
    property real r: 100
    property color tint: "white"
    property real strength: 0.1
    x: cx - r
    y: cy - r
    width: 2 * r
    height: 2 * r
    visible: strength > 0.002
    preferredRendererType: Shape.GeometryRenderer
    ShapePath {
        strokeColor: "transparent"
        fillGradient: RadialGradient {
            centerX: g.r; centerY: g.r; focalX: g.r; focalY: g.r
            centerRadius: g.r; focalRadius: 0
            GradientStop { position: 0.0; color: Qt.alpha(g.tint, g.strength) }
            GradientStop { position: 0.35; color: Qt.alpha(g.tint, g.strength * 0.55) }
            GradientStop { position: 0.7; color: Qt.alpha(g.tint, g.strength * 0.16) }
            GradientStop { position: 1.0; color: Qt.alpha(g.tint, 0) }
        }
        PathAngleArc { centerX: g.r; centerY: g.r; radiusX: g.r; radiusY: g.r; startAngle: 0; sweepAngle: 360 }
    }
}
