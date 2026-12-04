import QtQuick
import QtQuick.Window
import "components"

// The launch droplet (merope/ui/droplet.py drives it as `Launch`): a transparent, click-through window laid over
// the notch and the main window. One timeline `t` (ms) so every frame is a pure function of time:
//   open   0-90 cover (notch -> 224x46 droplet, ease-out), 60-310 fold (droplet -> small window, Bezier
//          0.55,0,0.3,1), 250-1200 flight on the window-flight spring (0.5 s, 0.74) to the window rect; at 600
//          the window starts its 0.3 s fade-in and the droplet fades out with it
//   close  the same timeline backwards at 60 % speed, into the notch
//   star   a small star arcs from the tour panel to the notch, leaving stardust (onboarding colour step)
Window {
    id: win
    title: "Merope launch"
    flags: Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.WindowTransparentForInput
           | Qt.WindowDoesNotAcceptFocus
    color: "transparent"
    visible: false
    width: 400
    height: 300

    Binding { target: Theme; property: "reducedMotion"; value: Merope.reducedMotion }

    readonly property var spec: Theme.droplet
    readonly property real openEnd: 950           // the droplet is gone by here (flight settles under the window)
    readonly property real revealAt: 600
    readonly property real flightStart: 250
    readonly property real flightLen: 950
    readonly property real starLen: 900
    property string mode: Launch.mode
    property rect a: Launch.fromRect
    property rect b: Launch.toRect
    property color tint: Launch.tint
    property real t: 0
    property bool manual: false                    // preview: t is set from outside
    property bool revealed: false
    property bool landedSent: false

    // ------------------------------------------------------------------ curves
    function clamp01(x) { return Math.max(0, Math.min(1, x)) }
    function easeOut(x) { return 1 - Math.pow(1 - x, 3) }
    function cubicBezier(x1, y1, x2, y2, x) {          // CSS-style cubic-bezier(x1,y1,x2,y2) at x
        var lo = 0, hi = 1, u = x
        for (var i = 0; i < 24; i++) {
            u = (lo + hi) / 2
            var bx = 3 * (1 - u) * (1 - u) * u * x1 + 3 * (1 - u) * u * u * x2 + u * u * u
            if (bx < x) lo = u; else hi = u
        }
        return 3 * (1 - u) * (1 - u) * u * y1 + 3 * (1 - u) * u * u * y2 + u * u * u
    }
    function fold(x) { return cubicBezier(Theme.fold[0], Theme.fold[1], Theme.fold[2], Theme.fold[3], x) }
    function spring(sec) {                              // damped spring toward 1 (response 0.5 s, damping 0.74)
        var s = Theme.springs.windowFlight
        var w = 2 * Math.PI / s.response, z = s.dampingFraction, wd = w * Math.sqrt(1 - z * z)
        if (sec <= 0) return 0
        return 1 - Math.exp(-z * w * sec) * (Math.cos(wd * sec) + z * w / wd * Math.sin(wd * sec))
    }
    function lerp(p, q, k) { return p + (q - p) * k }
    function lerpRect(r, s, k) { return Qt.rect(lerp(r.x, s.x, k), lerp(r.y, s.y, k), lerp(r.width, s.width, k), lerp(r.height, s.height, k)) }

    // ------------------------------------------------------------------ geometry of the open/close timeline
    readonly property rect notch: mode === "close" ? b : a
    readonly property rect target: mode === "close" ? a : b
    readonly property rect dropRect: Qt.rect(notch.x + notch.width / 2 - spec.width / 2, notch.y, spec.width, spec.height)
    readonly property rect miniRect: {
        var mw = 188, mh = Math.max(72, Math.min(150, mw * target.height / Math.max(1, target.width)))
        return Qt.rect(notch.x + notch.width / 2 - mw / 2, notch.y + 10, mw, mh)
    }
    readonly property real kCover: easeOut(clamp01(t / spec.cover))
    readonly property real kFold: fold(clamp01((t - spec.foldDelay) / spec.fold))
    readonly property real kFlight: spring((t - flightStart) / 1000)
    readonly property rect shape: {
        var r = lerpRect(notch, dropRect, kCover)
        r = lerpRect(r, miniRect, kFold)
        return t > flightStart ? lerpRect(r, target, kFlight) : r
    }
    readonly property real shapeRadius: {
        var r = lerp(notch.height / 2, spec.height / 2, kCover)
        r = lerp(r, 12, kFold)
        return lerp(r, spec.windowCorner, clamp01((t - flightStart) / 300))
    }
    readonly property real shapeOpacity: Math.min(kCover * 1.4, 1) * (1 - clamp01((t - revealAt) / 300))

    // ------------------------------------------------------------------ star flight
    readonly property real kStar: cubicBezier(0.42, 0, 0.22, 1, clamp01(t / starLen))
    readonly property point starFrom: Qt.point(a.x + a.width / 2, a.y + a.height / 2)
    readonly property point starTo: Qt.point(b.x + b.width / 2, b.y + b.height / 2)
    readonly property point starCtl: Qt.point(lerp(starFrom.x, starTo.x, 0.15) + (starTo.x > starFrom.x ? -60 : 60),
                                              lerp(starFrom.y, starTo.y, 0.75))
    readonly property point starPos: {
        var k = kStar, u = 1 - k
        return Qt.point(u * u * starFrom.x + 2 * u * k * starCtl.x + k * k * starTo.x,
                        u * u * starFrom.y + 2 * u * k * starCtl.y + k * k * starTo.y)
    }

    // ------------------------------------------------------------------ playback
    function start(m) {
        revealed = false
        landedSent = false
        dust.trail = false
        anim.stop()
        if (m === "close") {
            t = openEnd
            anim.from = openEnd; anim.to = 0; anim.duration = openEnd * 0.6
        } else if (m === "star") {
            t = 0
            anim.from = 0; anim.to = starLen + 520; anim.duration = starLen + 520
        } else {
            t = 0
            anim.from = 0; anim.to = openEnd; anim.duration = openEnd
        }
        if (!manual) anim.start()
    }
    onTChanged: {
        if (mode === "open" && !revealed && t >= revealAt) { revealed = true; Launch.reveal() }
        if (mode === "star") {
            dust.trail = t > 30 && t < starLen - 20
            if (!landedSent && t >= starLen) {
                landedSent = true
                dust.burst(26, starTo.x, starTo.y)
                Launch.landed()
            }
        } else {
            dust.trail = t > flightStart + 20 && t < revealAt + 120 && mode !== ""
        }
    }
    NumberAnimation {
        id: anim
        target: win
        property: "t"
        easing.type: Easing.Linear
        onFinished: { dust.trail = false; Launch.finished(win.mode) }
    }
    Connections {
        target: Launch
        function onPlay(m) { win.start(m) }
    }

    Stardust {
        id: dust
        anchors.fill: parent
        color: win.mode === "star" ? win.tint : Theme.starlight
        trailX: win.mode === "star" ? win.starPos.x : win.shape.x + win.shape.width / 2
        trailY: win.mode === "star" ? win.starPos.y : win.shape.y + win.shape.height / 2
        trailRate: win.mode === "star" ? 90 : 70
    }

    // ------------------------------------------------------------------ the droplet
    Item {
        id: drop
        visible: win.mode === "open" || win.mode === "close"
        x: win.shape.x
        y: win.shape.y
        width: Math.max(1, win.shape.width)
        height: Math.max(1, win.shape.height)
        opacity: win.shapeOpacity

        Repeater {  // soft shadow: 14 rings, 2.2 apart, dropped 7
            model: 14
            Rectangle {
                required property int index
                x: -index * 2.2
                y: -index * 2.2 + 7
                width: drop.width + index * 4.4
                height: drop.height + index * 4.4
                radius: win.shapeRadius + index * 2.2
                color: Qt.rgba(0.01, 0.015, 0.06, 0.05 * (1 - index / 14))
            }
        }
        Rectangle {
            id: body
            anchors.fill: parent
            radius: win.shapeRadius
            clip: true
            gradient: Gradient {
                GradientStop { position: 0; color: Theme.indigo2 }
                GradientStop { position: 0.45; color: Theme.indigo }
                GradientStop { position: 1; color: Theme.night }
            }
            border.width: 1
            border.color: Qt.alpha(Theme.starlight, 0.42)
            Starfield {
                anchors.fill: parent
                anchors.margins: 1
                strength: 0.7
                twinkles: 3
                seed: 7
                visible: drop.width > 40
            }
            Rectangle {  // the lit top edge
                anchors { left: parent.left; right: parent.right; top: parent.top; margins: Math.min(win.shapeRadius, 14) }
                anchors.topMargin: 1
                height: 1
                gradient: Gradient {
                    orientation: Gradient.Horizontal
                    GradientStop { position: 0; color: Qt.alpha(Theme.starlight, 0) }
                    GradientStop { position: 0.5; color: Qt.alpha(Theme.starCore, 0.55) }
                    GradientStop { position: 1; color: Qt.alpha(Theme.starlight, 0) }
                }
            }
        }
        StarMark {
            anchors.centerIn: parent
            size: 18
            color: Theme.starlight
            opacity: 1 - 0.85 * win.kFold
            bloom: 0.8
        }
    }

    // ------------------------------------------------------------------ the star (colour step)
    StarMark {
        visible: win.mode === "star" && win.t < win.starLen + 40
        size: 22 - 10 * win.kStar
        x: win.starPos.x - width / 2
        y: win.starPos.y - height / 2
        color: win.tint
        bloom: 1
        opacity: win.t > win.starLen ? 0 : 1
    }
}
