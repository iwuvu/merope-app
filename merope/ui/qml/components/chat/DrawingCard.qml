import QtQuick
import "../.."
import ".."

// A drawing kept in the chat: the turn's screenshot (a ~480 px thumbnail) with the marks Merope drew on it,
// redrawn in Merope's ink (starlight with a white filament, gold highlight wash, butter notes, night pills).
// marks are on the 0-1000 grid of the screenshot. Without an image the marks sit on a piece of night sky.
// Used small in a reply (clickable: opened()) and large in Chat's viewer.
Item {
    id: card
    property url source: ""
    property var marks: []
    property real aspect: 16 / 9          // image width / height
    property bool interactive: true
    property real radius: 10
    property color ink: Theme.starlight
    signal opened()

    implicitWidth: 300
    implicitHeight: Math.round(width / Math.max(0.3, aspect))

    Rectangle {  // night ground (shows while the image loads, or when there is none)
        anchors.fill: parent
        radius: card.radius
        color: Theme.night
        border.width: 1
        border.color: hover.hovered && card.interactive ? Theme.borderStrong : Theme.border
    }
    Canvas {
        id: ink
        anchors.fill: parent
        anchors.margins: 1
        renderStrategy: Canvas.Cooperative
        readonly property string src: card.source.toString()
        onWidthChanged: requestPaint()
        onHeightChanged: requestPaint()
        onVisibleChanged: if (visible) requestPaint()
        Connections { target: card; function onVisibleChanged() { if (card.visible) ink.requestPaint() } }
        onSrcChanged: if (src !== "") loadImage(src); else requestPaint()
        onImageLoaded: requestPaint()
        Component.onCompleted: { if (src !== "") loadImage(src); loadPhotos() }
        Connections { target: card; function onMarksChanged() { ink.loadPhotos(); ink.requestPaint() } }
        function loadPhotos() {   // real photos (merope/photos.py): file URLs the chat backend added
            var ms = card.marks || []
            for (var i = 0; i < ms.length; ++i)
                if (ms[i].type === "photo" && ms[i].url && !isImageLoaded(ms[i].url)) loadImage(ms[i].url)
        }

        // Context2D only takes installed family names ("Segoe UI Variable Text" is a style, not a family)
        readonly property string handFont: pick([Theme.fontHand, "Segoe Print", "Segoe UI"])
        readonly property string uiFont: pick(["Segoe UI Variable", "Segoe UI"])
        function pick(names) {
            var have = Qt.fontFamilies()
            for (var i = 0; i < names.length; ++i)
                if (have.indexOf(names[i]) >= 0) return names[i]
            return "sans-serif"
        }
        function px(v) { return v / 1000 * width }
        function py(v) { return v / 1000 * height }
        // starlight stroke with a soft glow and a white filament (BRAND.md: ink)
        function stroke(ctx, path, w) {
            var s = Math.max(0.6, width / 480)
            ctx.lineCap = "round"; ctx.lineJoin = "round"
            ctx.strokeStyle = Qt.rgba(card.ink.r, card.ink.g, card.ink.b, 0.28); ctx.lineWidth = (w + 4) * s
            path(); ctx.stroke()
            ctx.strokeStyle = card.ink; ctx.lineWidth = w * s
            path(); ctx.stroke()
            ctx.strokeStyle = Qt.rgba(0.96, 0.97, 1, 0.85); ctx.lineWidth = Math.max(0.6, w * 0.35 * s)
            path(); ctx.stroke()
        }
        function label(ctx, x, y, t, size, color, halo) {
            ctx.font = "600 " + Math.round(size) + "px '" + handFont + "'"
            if (halo) {  // a night halo so starlight text reads on a light page
                ctx.lineJoin = "round"
                ctx.strokeStyle = Qt.rgba(0.035, 0.047, 0.14, 0.75)
                ctx.lineWidth = Math.max(1.5, size * 0.22)
                ctx.strokeText(t, x, y)
            }
            ctx.fillStyle = color
            ctx.fillText(t, x, y)
        }
        onPaint: {
            var ctx = getContext("2d")
            ctx.reset()
            if (src !== "" && isImageLoaded(src)) {  // the screenshot, rounded, dimmed a little so the ink reads
                var rr = card.radius - 1
                ctx.save()
                ctx.beginPath(); ctx.roundedRect(0, 0, width, height, rr, rr); ctx.clip()
                ctx.drawImage(src, 0, 0, width, height)
                ctx.fillStyle = Qt.rgba(0.035, 0.047, 0.14, 0.16)
                ctx.fillRect(0, 0, width, height)
                ctx.restore()
            }
            var ms = card.marks || []
            var s = Math.max(0.6, width / 480)
            for (var i = 0; i < ms.length; ++i) {
                var m = ms[i]
                var t = m.type
                if (t === "ring") {
                    var cx = px(m.x), cy = py(m.y), r = Math.max(5 * s, px(m.r || 30))
                    stroke(ctx, function() { ctx.beginPath(); ctx.ellipse(cx - r, cy - r, 2 * r, 2 * r) }, 2.2)
                } else if (t === "box" || t === "highlight") {
                    var bx = px(m.x), by = py(m.y), bw = px(m.w || 60), bh = py(m.h || 30)
                    if (t === "highlight") {
                        ctx.fillStyle = Qt.rgba(1, 0.79, 0.36, 0.32)  // gold wash
                        ctx.fillRect(bx, by, bw, bh)
                    } else {
                        stroke(ctx, function() { ctx.beginPath(); ctx.roundedRect(bx, by, bw, bh, 4 * s, 4 * s) }, 2)
                    }
                } else if (t === "arrow") {
                    var x1 = px(m.x1), y1 = py(m.y1), x2 = px(m.x2), y2 = py(m.y2)
                    var a = Math.atan2(y2 - y1, x2 - x1), h = 9 * s
                    stroke(ctx, function() {
                        ctx.beginPath(); ctx.moveTo(x1, y1); ctx.lineTo(x2, y2)
                        ctx.moveTo(x2 - h * Math.cos(a - 0.5), y2 - h * Math.sin(a - 0.5)); ctx.lineTo(x2, y2)
                        ctx.lineTo(x2 - h * Math.cos(a + 0.5), y2 - h * Math.sin(a + 0.5))
                    }, 2.2)
                } else if (t === "point" || t === "target") {
                    var fx = px(m.x), fy = py(m.y)
                    if (m.frame && m.frame.length === 4) {
                        var fr = m.frame
                        stroke(ctx, function() { ctx.beginPath(); ctx.roundedRect(px(fr[0]), py(fr[1]), px(fr[2]), py(fr[3]), 5 * s, 5 * s) }, 1.8)
                    }
                    var g = ctx.createRadialGradient(fx, fy, 0, fx, fy, 9 * s)
                    g.addColorStop(0, Qt.rgba(0.96, 0.97, 1, 1))
                    g.addColorStop(0.35, card.ink)
                    g.addColorStop(1, Qt.rgba(card.ink.r, card.ink.g, card.ink.b, 0))
                    ctx.fillStyle = g
                    ctx.beginPath(); ctx.ellipse(fx - 9 * s, fy - 9 * s, 18 * s, 18 * s); ctx.fill()
                } else if (t === "text") {
                    label(ctx, px(m.x), py(m.y), m.text || "", Math.max(11, 13 * s), card.ink, true)
                } else if (t === "note") {
                    var nx = px(m.x), ny = py(m.y), nt = m.text || ""
                    ctx.font = "600 " + Math.round(10 * s) + "px '" + handFont + "'"
                    var nw = Math.min(width * 0.45, ctx.measureText(nt).width + 12 * s), nh = 20 * s
                    ctx.fillStyle = "#FFE9A8"   // butter
                    ctx.fillRect(nx, ny, nw, nh)
                    label(ctx, nx + 6 * s, ny + 14 * s, nt, 10 * s, Theme.ink)
                } else if (t === "button") {
                    var bt = m.text || "OK"
                    ctx.font = "600 " + Math.round(10 * s) + "px '" + uiFont + "'"
                    var pw = ctx.measureText(bt).width + 16 * s, ph = 18 * s
                    var qx = px(m.x) - pw / 2, qy = py(m.y) - ph / 2
                    ctx.fillStyle = Theme.indigo
                    ctx.strokeStyle = Qt.rgba(card.ink.r, card.ink.g, card.ink.b, 0.6); ctx.lineWidth = 1
                    ctx.beginPath(); ctx.roundedRect(qx, qy, pw, ph, ph / 2, ph / 2); ctx.fill(); ctx.stroke()
                    ctx.fillStyle = Theme.starCore
                    ctx.fillText(bt, qx + 8 * s, qy + ph * 0.68)
                } else if (t === "photo") {
                    var phx = px(m.x), phy = py(m.y), phw = px(m.w || 300), phh = py(m.h || 300)
                    ctx.save()
                    ctx.beginPath(); ctx.roundedRect(phx, phy, phw, phh, 5 * s, 5 * s); ctx.clip()
                    ctx.fillStyle = Qt.rgba(0.067, 0.067, 0.075, 0.95)
                    ctx.fillRect(phx, phy, phw, phh)
                    if (m.url && isImageLoaded(m.url))
                        ctx.drawImage(m.url, phx + 2 * s, phy + 2 * s, phw - 4 * s, Math.max(4, phh - 14 * s))
                    ctx.restore()
                } else if (t === "chart") {
                    var chx = px(m.x), chy = py(m.y), chw = px(m.w || 260), chh = py(m.h || 200)
                    ctx.fillStyle = Qt.rgba(0.035, 0.047, 0.14, 0.85)
                    ctx.beginPath(); ctx.roundedRect(chx, chy, chw, chh, 6 * s, 6 * s); ctx.fill()
                    label(ctx, chx + 6 * s, chy + 14 * s, m.text || "chart", 10 * s, Theme.mist)
                } else if (t === "paper") {   // her paper card (merope/fx_paper.py): a small dark card, its title
                    var pax = px(m.x !== undefined ? m.x : 640), pay = py(m.y !== undefined ? m.y : 140)
                    var paw = px(m.w || 190), pah = py(m.h || 260)
                    ctx.fillStyle = Qt.rgba(0.067, 0.067, 0.075, 0.96)
                    ctx.strokeStyle = Qt.rgba(1, 1, 1, 0.08); ctx.lineWidth = 1
                    ctx.beginPath(); ctx.roundedRect(pax, pay, paw, pah, 6 * s, 6 * s); ctx.fill(); ctx.stroke()
                    label(ctx, pax + 6 * s, pay + 14 * s, m.text || "notes", 10 * s, Theme.mist)
                }
            }
        }
    }

    HoverHandler { id: hover; enabled: card.interactive; cursorShape: Qt.PointingHandCursor }
    TapHandler { enabled: card.interactive; onTapped: card.opened() }
}
