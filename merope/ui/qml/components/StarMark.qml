import QtQuick
import QtQuick.Shapes
import ".."

// Merope's mark: the four-point sparkle from brand.sparkle_path (Merope.starPath, SVG, R=8 around 0,0) with a
// radial body gradient and a soft bloom. size: footprint in px. color: the star's light (starlight default).
// twinkle: the resting twinkle (scale +-6 % over 2.7 s); off when reduced motion or invisible. bloom: 0..1.
Item {
    id: mark
    property real size: 22
    property color color: Theme.starlight
    property bool twinkle: false
    property real bloom: 1.0
    readonly property string starPath: (typeof Merope !== "undefined" && Merope.starPath) ? Merope.starPath
        : "M 0 -8 Q 0.4 -0.4 8 0 Q 0.4 0.4 0 8 Q -0.4 0.4 -8 0 Q -0.4 -0.4 0 -8 Z"
    // the R=8 path scaled to `size` and moved into the item's box (absolute coordinates, so map every number)
    readonly property string scaledPath: starPath.replace(/-?\d+(\.\d+)?/g,
                                                          m => (parseFloat(m) * size / 16 + size / 2).toFixed(3))
    implicitWidth: size
    implicitHeight: size

    // bloom behind the star (starlight fading through nebula violet)
    Shape {
        anchors.centerIn: parent
        width: mark.size * 2.2
        height: width
        opacity: mark.bloom
        visible: mark.bloom > 0
        preferredRendererType: Shape.GeometryRenderer
        ShapePath {
            strokeColor: "transparent"
            fillGradient: RadialGradient {
                centerX: mark.size * 1.1; centerY: mark.size * 1.1
                focalX: centerX; focalY: centerY
                centerRadius: mark.size * 1.1
                focalRadius: 0
                GradientStop { position: 0.0; color: Qt.alpha(mark.color, 0.42) }
                GradientStop { position: 0.3; color: Qt.alpha(mark.color, 0.16) }
                GradientStop { position: 0.62; color: Qt.alpha(Theme.violet, 0.07) }
                GradientStop { position: 1.0; color: Qt.alpha(Theme.violet, 0.0) }
            }
            PathAngleArc { centerX: mark.size * 1.1; centerY: mark.size * 1.1; radiusX: mark.size * 1.1; radiusY: mark.size * 1.1; startAngle: 0; sweepAngle: 360 }
        }
    }
    Item {
        id: body
        anchors.centerIn: parent
        width: mark.size
        height: mark.size
        Shape {
            id: starShape
            anchors.fill: parent
            preferredRendererType: Shape.GeometryRenderer
            // multisampled layer = smooth edges (the curve renderer drops out of later offscreen grabs)
            layer.enabled: true
            layer.samples: 8
            layer.smooth: true
            ShapePath {
                strokeColor: "transparent"
                fillGradient: RadialGradient {
                    centerX: mark.size / 2; centerY: mark.size / 2; focalX: centerX; focalY: centerY
                    centerRadius: mark.size / 2; focalRadius: 0
                    GradientStop { position: 0.0; color: "#FFFFFF" }
                    GradientStop { position: 0.3; color: Theme.starCore }
                    GradientStop { position: 1.0; color: Qt.tint(mark.color, Qt.alpha(Theme.starCore, 0.25)) }
                }
                PathSvg { path: mark.scaledPath }
            }
        }
        SequentialAnimation on scale {
            running: mark.twinkle && mark.visible && !Theme.reducedMotion
            loops: Animation.Infinite
            NumberAnimation { to: 1.06; duration: 1350; easing.type: Easing.InOutSine }
            NumberAnimation { to: 0.95; duration: 1350; easing.type: Easing.InOutSine }
        }
        SequentialAnimation on opacity {
            running: mark.twinkle && mark.visible && !Theme.reducedMotion
            loops: Animation.Infinite
            NumberAnimation { to: 0.9; duration: 385; easing.type: Easing.InOutSine }
            NumberAnimation { to: 1.0; duration: 385; easing.type: Easing.InOutSine }
        }
    }
}
