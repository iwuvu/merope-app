import QtQuick
import QtQuick.Window
import QtQuick.Effects
import "components"
import "island"

// The island (merope/ui/island.py drives it as `Peek`): HeyClicky's notch peek panel (findings/9-island.md) in
// Merope's night sky. A transparent 820-wide envelope window at the top of the notch's monitor; the input mask
// follows the drawn panel, so everything else stays click-through.
//   open   the panel grows out of the 60x8 notch on the IslandOpen spring (0.48 s, 0.76); content fades in after
//          0.06 s while scaling from 0.6 on the IslandContent spring (0.42, 0.86); the pane fades in (0.15 s)
//          once the panel is taller than 36
//   close  content out in 0.16 s, the panel folds back into the notch on IslandClose (0.40, 0.86), then hides
//   tabs   the panel resizes on IslandContent; tab bodies crossfade in 0.18 s; the capsule slides (0.28, 0.86)
// One clock `t` (seconds since the motion started), so every frame is a pure function of time (preview frames).
Window {
    id: win
    title: "Merope island"
    flags: Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint
    color: "transparent"
    visible: false
    width: 820 + railW
    height: 760

    Binding { target: Theme; property: "reducedMotion"; value: Merope.reducedMotion }

    // ------------------------------------------------------------------ recovered geometry (NotchPeekLayout)
    readonly property real topGap: 4            // IslandTopGap
    readonly property real notchW: 60
    readonly property real notchH: 8
    readonly property real headerTop: 4         // HeaderRowTopPadding
    readonly property real headerH: 30          // HeaderRowHeight
    readonly property real bodyTop: 38          // body margin top
    readonly property real sideInset: 18        // (536 - 500) / 2
    readonly property real bottomInset: 12      // BottomPadding
    readonly property real topBand: 36          // TopBandHeight
    readonly property real fadeH: 56            // BlackToGreyFadeHeight
    readonly property real corner: 18           // CardCornerRadius of a live event (the peek)

    readonly property string tab: Peek.tab
    readonly property var leftTabs: [
        { id: "home", title: "Home", star: true },
        { id: "chat", title: "Chat", icon: "chat" }
    ]
    readonly property var rightTabs: [
        { id: "settings", title: "Settings", icon: "settings" }
    ]
    // HeyClicky's three tabs in the header row. Jobs, Memory, Integrations and Help still open here when asked
    // for (running-job rows, the Apps pill, peek("jobs"), the window); they just have no tab of their own.
    // One island size for every tab, so switching tabs never makes it jump (it used to be 536 wide for Chat,
    // 820 for Jobs/Settings, and Home sized to its content). Pages lay out inside it.
    // Compact like HeyClicky (v1.5.7): Home is as small as what it shows; Chat and the light pages are narrow; only
    // Settings and Jobs (two columns) get the wide size.
    readonly property int islandW: 720
    readonly property int islandH: 600
    readonly property int narrowW: 560
    readonly property int narrowH: 540
    readonly property int homeW: 536
    readonly property int railW: 0     // no side rail: the tabs sit in the header row, like HeyClicky
    function sizeFor(id) {
        var room = win.height - topGap - 14
        if (id === "home")
            return Qt.size(homeW, Math.round(Math.max(150, Math.min(homeTab.preferredHeight + bodyTop + 2, room))))
        var wide = id === "settings" || id === "jobs"
        return Qt.size((wide ? islandW : narrowW) + railW,
                       Math.round(Math.max(160, Math.min(wide ? islandH : narrowH, room))))
    }
    function tabItem(id) {
        for (var i = 0; i < body.children.length; i++)
            if (body.children[i].objectName === "islandTab-" + id) return body.children[i]
        return null
    }
    function retarget() {
        if (!shown) return
        var s = sizeFor(tab)
        if (Math.abs(s.width - toW) > 1 || Math.abs(s.height - toH) > 2) start("resize", s.width, s.height)
    }

    // ------------------------------------------------------------------ the clock and the springs
    property real t: 0
    property string motion: ""                   // "open" | "close" | "resize"
    property bool manual: false                  // preview: t is set from outside
    property real fromW: notchW
    property real fromH: notchH
    property real toW: notchW
    property real toH: notchH
    readonly property bool shown: motion === "open" || motion === "resize"

    function clamp01(x) { return Math.max(0, Math.min(1, x)) }
    function easeOut(x) { return 1 - Math.pow(1 - x, 3) }
    // SwiftUI spring (response, dampingFraction) toward 1, closed form
    function springAt(s, sec) {
        if (sec <= 0) return 0
        var w = 2 * Math.PI / s.response, z = s.dampingFraction
        if (z >= 1) return 1 - Math.exp(-w * sec) * (1 + w * sec)
        var wd = w * Math.sqrt(1 - z * z)
        return 1 - Math.exp(-z * w * sec) * (Math.cos(wd * sec) + z * w / wd * Math.sin(wd * sec))
    }
    function settle(s) { return Math.min(2, 6.9 / (s.dampingFraction * 2 * Math.PI / s.response)) }   // WinUI
    readonly property var spec: motion === "close" ? Theme.springs.islandClose
                              : motion === "resize" ? Theme.springs.islandContent : Theme.springs.islandOpen
    readonly property real k: Theme.reducedMotion ? clamp01(t / 0.12) : springAt(spec, t)
    readonly property real panelW: Math.max(1, fromW + (toW - fromW) * k)
    readonly property real panelH: Math.max(1, fromH + (toH - fromH) * k)
    readonly property real radius: panelH <= 33 ? panelH / 2 : Math.min(corner, panelH / 2)
    // content: in after 0.06 s, scaled from 0.6; out in 0.16 s
    readonly property real contentOpacity: motion === "close" ? 1 - clamp01(t / 0.16)
                                         : motion === "open" ? easeOut(clamp01((t - 0.06) / 0.2)) : 1
    readonly property real contentScale: motion === "open" && !Theme.reducedMotion
                                         ? 0.6 + 0.4 * springAt(Theme.springs.islandContent, t - 0.06) : 1
    property real paneOpacity: panelH > topBand ? 1 : 0
    Behavior on paneOpacity { NumberAnimation { duration: Theme.dur(150); easing.type: Easing.BezierSpline; easing.bezierCurve: Theme.easeOut } }

    function start(m, w, h) {
        var cw = panelW, ch = panelH
        if (m === "open") { cw = notchW; ch = notchH }
        anim.stop()
        motion = m   // first: contentW/H follow toW/H except while closing
        fromW = cw; fromH = ch; toW = w; toH = h
        t = 0
        var len = Theme.reducedMotion ? 0.14 : settle(spec) + 0.05
        anim.to = len
        anim.duration = len * 1000
        if (!manual) anim.start()
    }
    function openMotion() { var s = sizeFor(tab); start("open", s.width, s.height) }
    function closeMotion() { start("close", notchW, notchH) }
    onTabChanged: retarget()
    onHeightChanged: retarget()
    // the last open size: content keeps its layout while the panel folds away
    property real contentW: 536
    property real contentH: 468
    onToWChanged: if (motion !== "close") contentW = toW
    onToHChanged: if (motion !== "close") contentH = toH

    NumberAnimation {
        id: anim
        target: win
        property: "t"
        from: 0
        easing.type: Easing.Linear
        onFinished: if (win.motion === "close") Peek.closed()
    }
    Connections {
        target: Peek
        function onPlay(m) { if (m === "open") win.openMotion(); else win.closeMotion() }
    }

    // keep the input mask on the drawn island (also tells the controller where the panel is, for hover)
    readonly property rect panelRect: Qt.rect(Math.round((width - panelW) / 2), topGap, Math.ceil(panelW), Math.ceil(panelH))
    onPanelRectChanged: Peek.setPanelRect(panelRect.x, panelRect.y, panelRect.width, panelRect.height)

    Shortcut { sequences: ["Esc"]; enabled: Peek.isOpen && !menu.visible; onActivated: Peek.escapePressed() }
    Shortcut { sequence: "Ctrl+Tab"; enabled: Peek.isOpen; onActivated: switcher.cycle(1) }
    Shortcut { sequence: "Ctrl+Shift+Tab"; enabled: Peek.isOpen; onActivated: switcher.cycle(-1) }

    // ------------------------------------------------------------------ the island
    Item {
        id: panel
        objectName: "islandPanel"
        x: win.panelRect.x
        y: win.topGap
        width: win.panelW
        height: win.panelH

        // a soft shadow under the island (inside the mask padding)
        RectangularShadow {
            anchors.fill: parent
            radius: win.radius
            offset: Qt.vector2d(0, 3)
            blur: 10
            spread: 0
            color: Qt.rgba(0.0, 0.01, 0.05, 0.55 * win.paneOpacity)
            visible: win.panelH > 12
        }

        // the sky: night band, the pane fading in below it, faint stars and a nebula glow; masked to the shape
        Item {
            id: sky
            anchors.fill: parent
            layer.enabled: true
            layer.effect: MultiEffect {
                maskEnabled: true
                maskSource: shapeMask
                maskThresholdMin: 0.5
                maskSpreadAtMin: 1.0
            }
            Rectangle { anchors.fill: parent; color: Theme.night }
            Rectangle {   // pane: night for the top band, then a 56-high ramp into indigo
                anchors.fill: parent
                opacity: win.paneOpacity
                gradient: Gradient {
                    GradientStop { position: 0; color: Theme.night }
                    GradientStop { position: Math.min(0.98, (win.topBand + 4) / Math.max(1, panel.height)); color: Theme.night }
                    GradientStop { position: Math.min(0.99, (win.topBand + 4 + win.fadeH) / Math.max(1, panel.height)); color: "#111113" }
                    GradientStop { position: 1; color: "#0E0E10" }
                }
            }
            Starfield {
                anchors.fill: parent
                strength: 0.42
                density: 0.7
                twinkles: 3
                seed: 1435
                opacity: win.panelH > 30 ? 1 : 0
            }
            // nebula glow at the bottom-right corner (HeyClicky NotchCornerGlow, in violet and cyan light)
            Glow { cx: panel.width - 40; cy: panel.height + 10; r: 230; tint: Theme.violet; strength: 0.16 * win.paneOpacity }
            Glow { cx: panel.width + 10; cy: panel.height - 30; r: 150; tint: Theme.cyan; strength: 0.09 * win.paneOpacity }
            Glow { cx: 30; cy: -20; r: 160; tint: Theme.starlight; strength: 0.05 * win.paneOpacity }
        }
        Rectangle {
            id: shapeMask
            anchors.fill: parent
            radius: win.radius
            visible: false
            layer.enabled: true
            color: "black"
        }
        // hairline + the lit top edge
        Rectangle {
            anchors.fill: parent
            radius: win.radius
            color: "transparent"
            border.width: 1
            border.color: Qt.alpha(Theme.starlight, win.panelH > 16 ? 0.16 : 0.24)
        }
        Rectangle {
            anchors { left: parent.left; right: parent.right; top: parent.top; leftMargin: win.radius + 6; rightMargin: win.radius + 6 }
            anchors.topMargin: 1
            height: 1
            opacity: win.paneOpacity
            gradient: Gradient {
                orientation: Gradient.Horizontal
                GradientStop { position: 0; color: Qt.alpha(Theme.starlight, 0) }
                GradientStop { position: 0.5; color: Qt.alpha(Theme.starCore, 0.32) }
                GradientStop { position: 1; color: Qt.alpha(Theme.starlight, 0) }
            }
        }

        // a press anywhere on the island pins a hover-opened island (it then behaves like a click-open)
        MouseArea {
            anchors.fill: parent
            onPressed: (mouse) => { mouse.accepted = false; Peek.pin(); win.requestActivate() }
        }

        // ---------------------------------------------------------------- content
        Item {   // clips the content to the growing panel
            anchors.fill: parent
            anchors.margins: 1
            clip: true
        Item {
            id: content
            objectName: "islandContent"
            width: win.contentW
            height: win.contentH
            x: (panel.width - width) / 2 - 1
            y: -1
            opacity: win.contentOpacity
            visible: opacity > 0.01
            scale: win.contentScale
            transformOrigin: Item.Top

            TabSwitcher {
                id: switcher
                objectName: "islandTabs"
                anchors { left: parent.left; right: parent.right; top: parent.top; leftMargin: 12; rightMargin: 12; topMargin: win.headerTop }
                height: win.headerH
                current: win.tab
                leftTabs: win.leftTabs
                rightTabs: win.rightTabs
                onPicked: (id) => Peek.showTab(id)
                onFold: Peek.foldToWindow()
                pill: ModelPill {
                    id: pill
                    label: Peek.modelLabel
                    paused: Peek.paused
                    open: menu.visible
                    onClicked: {
                        if (Peek.paused) { Peek.resume(); return }
                        menu.visible = !menu.visible
                    }
                }
            }

            // tab bodies: Home and Integrations use the 500 content column (18 insets); pages bring their own padding,
            // so they get the full panel width
            Column {
                id: rail
                objectName: "islandRail"
                visible: win.railW > 0
                anchors { left: parent.left; top: parent.top; topMargin: win.bodyTop; leftMargin: 10 }
                width: win.railW - 16
                spacing: 2
                Repeater {
                    model: win.leftTabs.concat(win.rightTabs)
                    delegate: Rectangle {
                        required property var modelData
                        width: rail.width; height: 34; radius: 10
                        color: win.tab === modelData.id ? Qt.alpha(Theme.starlight, 0.14)
                               : (ma.containsMouse ? Qt.alpha(Theme.starlight, 0.07) : "transparent")
                        IslandTabButton {
                            id: btn
                            anchors { left: parent.left; leftMargin: 4; verticalCenter: parent.verticalCenter }
                            tabId: modelData.id; title: modelData.title; iconName: modelData.icon || ""
                            star: !!modelData.star; selected: win.tab === modelData.id
                            enabled: false
                        }
                        Text {
                            anchors { left: btn.right; leftMargin: 6; verticalCenter: parent.verticalCenter; right: parent.right }
                            text: modelData.title; elide: Text.ElideRight
                            font.family: Theme.font; font.pixelSize: 13
                            font.weight: win.tab === modelData.id ? Font.DemiBold : Font.Normal
                            color: Qt.alpha(Theme.starCore, win.tab === modelData.id ? 0.95 : 0.7)
                        }
                        MouseArea { id: ma; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
                                    onClicked: Peek.showTab(modelData.id) }
                    }
                }
            }

            Item {
                id: body
                objectName: "islandBody"
                anchors { fill: parent; topMargin: win.bodyTop; leftMargin: win.railW; rightMargin: 2; bottomMargin: 2 }

                HomeTab {
                    id: homeTab
                    objectName: "islandTab-home"
                    anchors { fill: parent; leftMargin: win.sideInset - 2; rightMargin: win.sideInset - 2; bottomMargin: -2 }
                    active: win.tab === "home"
                    onPreferredHeightChanged: Qt.callLater(win.retarget)
                }
                PageTab { objectName: "islandTab-chat"; anchors.fill: parent; pageId: "chat"; active: win.tab === "chat" }
                PageTab {
                    objectName: "islandTab-jobs"; anchors.fill: parent; pageId: "jobs"; active: win.tab === "jobs"
                    onIslandWidthChanged: Qt.callLater(win.retarget)
                }
                PageTab {
                    objectName: "islandTab-memory"; anchors.fill: parent; pageId: "memory"; active: win.tab === "memory"
                    onIslandWidthChanged: Qt.callLater(win.retarget)
                }
                IntegrationsTab {
                    objectName: "islandTab-integrations"
                    anchors { fill: parent; leftMargin: win.sideInset - 2; rightMargin: win.sideInset - 2; bottomMargin: win.bottomInset }
                    active: win.tab === "integrations"
                }
                PageTab { objectName: "islandTab-settings"; anchors.fill: parent; pageId: "settings"; active: win.tab === "settings" }
                PageTab { objectName: "islandTab-help"; anchors.fill: parent; pageId: "help"; active: win.tab === "help" }
            }

            // the model quick switch, over everything
            MouseArea {
                anchors.fill: parent
                visible: menu.visible
                onPressed: menu.visible = false
            }
            ModelMenu {
                id: menu
                objectName: "islandModelMenu"
                visible: false
                z: 5
                x: Math.min(parent.width - width - 12, Math.max(12, pill.mapToItem(content, 0, 0).x + pill.width - width))
                y: win.headerTop + win.headerH + 4
                models: Peek.models
                onPicked: (provider, model) => { menu.visible = false; Peek.pickModel(provider, model) }
                onMore: { menu.visible = false; Peek.showTabWith("settings", { sub: "models" }) }
            }
        }
        }
    }

    Connections {
        target: Peek
        function onChanged() { if (!Peek.isOpen) menu.visible = false }
    }
    ToastHost {
        id: toasts
        x: panel.x
        y: panel.y
        width: panel.width
        height: panel.height
        z: 10
    }
    Connections {
        target: Merope
        function onToastRequested(text, tone) { if (Peek.isOpen) toasts.show(text, tone) }
    }
}
