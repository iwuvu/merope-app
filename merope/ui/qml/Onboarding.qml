import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Window
import "components"

// The welcome tour (merope/ui/onboarding.py is `Tour`): a 500-wide night panel with a 416-wide stage.
// Each step waits for the real event (Python decides when a step has passed); Back and Skip always work, Skip
// asks first, Esc asks to skip. Frameless, always on top so it stays beside what the user is trying.
Window {
    id: win
    title: "Welcome to Merope"
    flags: Qt.Window | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint
    width: 500
    height: 600
    visible: false
    color: Theme.ground

    readonly property var step: Tour.step
    readonly property string sid: Tour.stepId
    readonly property bool waits: !!step.waits
    readonly property bool passed: Tour.passed
    readonly property bool finale: sid === "finale"
    readonly property color starColor: (Config.revision, Config.get("overlay.color", "#9DB8FF"))
    readonly property string pttKeys: step.keys || (Merope.hotkeys["push_to_talk"] || "right ctrl")
    property bool confirming: false

    Binding { target: Theme; property: "reducedMotion"; value: Merope.reducedMotion }

    function askSkip() {
        if (finale) Tour.finish()
        else confirming = true
    }
    function primary() {
        if (finale) Tour.finish()
        else if (waits && !passed) Tour.later()
        else Tour.next()
    }

    // a user closing this window asks "skip the tour?"; a quit (Dock, menu, logout) is never held up by it
    onClosing: (close) => { if (Merope.quitting) return; close.accepted = false; win.askSkip() }
    onVisibleChanged: if (!visible) confirming = false
    Shortcut { sequence: "Esc"; onActivated: win.confirming ? (win.confirming = false) : win.askSkip() }

    Connections {
        target: Tour
        function onStepEntered(id) {
            stageLoader.active = false
            stageLoader.active = true
            textBlock.enter()
        }
    }

    // ================================================================== header (drag strip)
    Item {
        id: header
        anchors { left: parent.left; right: parent.right; top: parent.top }
        height: Theme.headerHeight
        MouseArea {
            anchors.fill: parent
            onPressed: win.startSystemMove()
        }
        Row {
            anchors { left: parent.left; leftMargin: 18; verticalCenter: parent.verticalCenter }
            spacing: 8
            StarMark { size: 14; color: win.starColor; twinkle: win.visible; anchors.verticalCenter: parent.verticalCenter }
            Text {
                text: "Welcome to Merope"
                font.family: Theme.font
                font.pixelSize: Theme.small
                font.weight: Font.DemiBold
                color: Theme.textTertiary
                anchors.verticalCenter: parent.verticalCenter
            }
        }
        Row {
            anchors { right: parent.right; rightMargin: 8; verticalCenter: parent.verticalCenter }
            spacing: 6
            Text {
                text: "Step " + (Tour.index + 1) + " of " + Tour.count
                font.family: Theme.font
                font.pixelSize: Theme.small
                color: Theme.textTertiary
                anchors.verticalCenter: parent.verticalCenter
            }
            IconButton {
                iconName: "close"
                tip: "Close the tour"
                size: 30
                onClicked: win.askSkip()
            }
        }
    }

    // ================================================================== the stage
    Rectangle {
        id: stage
        x: 42
        y: header.height + 6
        width: 416
        height: 232
        radius: Theme.radiusLarge
        clip: true
        gradient: Gradient {
            GradientStop { position: 0; color: Theme.night }
            GradientStop { position: 1; color: "#10153A" }
        }
        border.width: 1
        border.color: Theme.borderSubtle
        Starfield { anchors.fill: parent; anchors.margins: 1; seed: 11; strength: 0.6; twinkles: 5 }
        Loader {
            id: stageLoader
            anchors.fill: parent
            sourceComponent: ({ welcome: welcomeStage, permissions: permsStage, account: accountStage, color: colorStage, mic: micStage, speaker: speakerStage,
                                say_hi: talkStage, show_me: showStage, drive: driveStage, type: typeStage,
                                dictation: dictationStage, finale: finaleStage })[win.sid] || welcomeStage
            opacity: 0
            property real slide: 0
            transform: Translate { x: stageLoader.slide }
            onLoaded: stageIn.restart()
            ParallelAnimation {
                id: stageIn
                NumberAnimation { target: stageLoader; property: "opacity"; from: 0; to: 1; duration: Theme.dur(Theme.slow); easing.type: Easing.OutCubic }
                NumberAnimation { target: stageLoader; property: "slide"; from: Theme.reducedMotion ? 0 : 14; to: 0; duration: Theme.dur(Theme.slow); easing.type: Easing.BezierSpline; easing.bezierCurve: Theme.expressive }
            }
        }
        GelButton {   // "Show me": she does it on the real screen (cursor, clicks, drawing), not only here
            visible: Tour.canDemo
            anchors { right: parent.right; top: parent.top; margins: 10 }
            small: true
            variant: Tour.demoOn ? "secondary" : "gold"
            iconName: Tour.demoOn ? "stop" : "cursor"
            text: Tour.demoOn ? "Stop" : "Show me"
            onClicked: Tour.showMe()
        }
    }

    // ================================================================== words
    Column {
        id: textBlock
        x: 42
        width: 416
        anchors.top: stage.bottom
        anchors.topMargin: 22
        spacing: 8
        opacity: 1
        function enter() { textIn.restart() }
        NumberAnimation { id: textIn; target: textBlock; property: "opacity"; from: 0; to: 1; duration: Theme.dur(Theme.base); easing.type: Easing.OutCubic }

        Text {
            width: parent.width
            text: win.step.title || ""
            wrapMode: Text.WordWrap
            font.family: Theme.fontDisplay
            font.pixelSize: Theme.title
            font.weight: Font.DemiBold
            color: Theme.textPrimary
        }
        Text {
            width: parent.width
            text: win.step.body || ""
            wrapMode: Text.WordWrap
            lineHeight: 1.22
            font.family: Theme.font
            font.pixelSize: Theme.bodyLarge
            color: Theme.textSecondary
        }
        Flow {   // finale: four things to try (each ends the tour and asks Merope)
            objectName: "finaleIdeas"
            visible: win.finale
            width: parent.width
            spacing: 8
            topPadding: 4
            Repeater {
                model: win.finale ? Tour.finaleIdeas : []
                PillButton {
                    required property var modelData
                    text: modelData
                    small: true
                    iconName: "chat"
                    onClicked: Tour.tryIdea(modelData)
                }
            }
        }
        Item { width: 1; height: 2 }
        Row {   // live status: what Merope is doing / what passed
            id: statusRow
            visible: Tour.status !== ""
            spacing: 8
            width: parent.width
            readonly property color toneColor: Tour.statusTone === "success" ? Theme.success
                : Tour.statusTone === "warning" ? Theme.gold : Theme.starlight
            Rectangle {
                id: statusDot
                width: 7; height: 7; radius: 3.5
                anchors.verticalCenter: statusText.verticalCenter
                color: statusRow.toneColor
                SequentialAnimation on opacity {
                    running: Tour.statusTone === "active" && win.visible && !Theme.reducedMotion
                    loops: Animation.Infinite
                    onRunningChanged: if (!running) statusDot.opacity = 1
                    NumberAnimation { to: 0.3; duration: 650; easing.type: Easing.InOutSine }
                    NumberAnimation { to: 1; duration: 650; easing.type: Easing.InOutSine }
                }
            }
            Text {
                id: statusText
                width: parent.width - 15 - (fixLink.visible ? fixLink.width + 8 : 0)
                text: Tour.status
                wrapMode: Text.WordWrap
                font.family: Theme.font
                font.pixelSize: Theme.body
                font.weight: Font.Medium
                color: Tour.statusTone === "waiting" ? Theme.textTertiary : statusRow.toneColor
            }
            Text {
                id: fixLink
                readonly property string target: Tour.phase === "error" ? "models"
                    : (win.sid === "mic" && Tour.statusTone === "warning") ? "microphone"
                    : win.sid === "phone" ? "telegram" : ""
                visible: target !== ""
                text: win.sid === "phone" ? "Set it up now" : "Open settings"
                font.family: Theme.font
                font.pixelSize: Theme.body
                font.underline: fixArea.containsMouse
                color: Theme.starlight
                MouseArea {
                    id: fixArea
                    anchors.fill: parent
                    hoverEnabled: true
                    cursorShape: Qt.PointingHandCursor
                    onClicked: Tour.openSettings(fixLink.target)
                }
            }
        }
    }

    // ================================================================== footer
    ProgressDots {
        anchors { horizontalCenter: parent.horizontalCenter; bottom: buttons.top; bottomMargin: 18 }
        count: Tour.count
        current: Tour.index
        interactive: true
        onClicked: (i) => { if (i < Tour.index) Tour.jump(i) }
    }
    Item {
        id: buttons
        anchors { left: parent.left; right: parent.right; bottom: parent.bottom; leftMargin: 30; rightMargin: 30; bottomMargin: 22 }
        height: Theme.controlHeight
        GelButton {
            anchors.left: parent.left
            text: win.finale ? "Open Help" : "Skip tour"
            variant: win.finale ? "secondary" : "ghost"
            onClicked: win.finale ? Tour.openHelp() : (win.confirming = true)
        }
        Row {
            anchors.right: parent.right
            spacing: 8
            GelButton {
                visible: Tour.index > 0
                text: "Back"
                variant: "ghost"
                iconName: "chevronLeft"
                onClicked: Tour.back()
            }
            GelButton {
                id: nextButton
                text: win.waits && !win.passed ? "Do this later" : (win.step.nextLabel || "Continue")
                variant: win.waits && !win.passed ? "secondary" : (win.waits ? "gold" : "primary")
                onClicked: win.primary()
            }
        }
    }

    // ================================================================== skip confirmation
    Rectangle {
        anchors.fill: parent
        color: Theme.scrim
        visible: opacity > 0
        opacity: win.confirming ? 1 : 0
        Behavior on opacity { NumberAnimation { duration: Theme.dur(Theme.fast) } }
        MouseArea { anchors.fill: parent; onClicked: win.confirming = false }
        Rectangle {
            id: confirmCard
            anchors.centerIn: parent
            width: 420
            height: confirmCol.implicitHeight + 40
            radius: Theme.radius
            color: Theme.raised
            border.width: 1
            border.color: Theme.border
            scale: win.confirming ? 1 : 0.96
            Behavior on scale { NumberAnimation { duration: Theme.dur(Theme.base); easing.type: Easing.OutCubic } }
            MouseArea { anchors.fill: parent }
            Column {
                id: confirmCol
                x: 20; y: 20
                width: parent.width - 40
                spacing: 8
                Text {
                    text: "Skip the tour?"
                    font.family: Theme.fontDisplay
                    font.pixelSize: 17
                    font.weight: Font.DemiBold
                    color: Theme.textPrimary
                }
                Text {
                    width: parent.width
                    text: "You can replay it from Help, and Merope will remind you once later today. Or jump straight in:"
                    wrapMode: Text.WordWrap
                    font.family: Theme.font
                    font.pixelSize: Theme.body
                    color: Theme.textSecondary
                }
                Flow {   // seven ideas: each skips the tour and asks Merope
                    objectName: "skipIdeas"
                    width: parent.width
                    spacing: 6
                    topPadding: 6
                    Repeater {
                        model: win.confirming ? Tour.skipIdeas : []
                        PillButton {
                            required property var modelData
                            text: modelData
                            small: true
                            onClicked: { win.confirming = false; Tour.tryIdea(modelData) }
                        }
                    }
                }
                Item { width: 1; height: 8 }
                Row {
                    anchors.right: parent.right
                    spacing: 8
                    GelButton { text: "Keep going"; variant: "secondary"; onClicked: win.confirming = false }
                    GelButton { text: "Skip"; variant: "primary"; onClicked: { win.confirming = false; Tour.skip() } }
                }
            }
        }
    }

    // ================================================================== stage pieces
    // A star that shows what Merope is doing: breathes while listening, the Pleiades orbit while thinking,
    // a soft pulse while answering, a hop and a puff of stardust when the step passes.
    component LiveStar: Item {
        id: live
        property string phase: ""
        property bool done: false
        property color tint: Theme.starlight
        property real size: 44
        property real breath: 0
        property real orbit: 0
        property real lift: 0
        width: size * 3
        height: size * 2.4
        readonly property bool thinking: phase === "thinking"
        Rectangle {   // listening glow
            anchors.centerIn: core
            width: live.size * 2.1
            height: width
            radius: width / 2
            color: Qt.alpha(Theme.cyan, 0.10 + 0.12 * live.breath)
            opacity: live.phase === "listening" || live.phase === "tracing" ? 1 : 0
            scale: 0.85 + 0.25 * live.breath
            Behavior on opacity { NumberAnimation { duration: Theme.dur(Theme.base) } }
        }
        StarMark {
            id: core
            anchors.centerIn: parent
            anchors.verticalCenterOffset: -live.lift
            size: live.size
            color: live.tint
            twinkle: live.phase === "" || live.done
            scale: live.thinking ? 0.8 : 1 + (live.phase === "listening" || live.phase === "tracing" ? 0.22 : live.phase === "answering" ? 0.07 : 0) * live.breath
            Behavior on scale { enabled: !Theme.reducedMotion; NumberAnimation { duration: 160 } }
        }
        Repeater {   // the six sisters
            model: 6
            Rectangle {
                required property int index
                readonly property real a: live.orbit + index * Math.PI / 3
                readonly property real depth: (Math.sin(a) + 1) / 2
                width: 3 + 3 * depth
                height: width
                radius: width / 2
                color: Theme.starCore
                x: core.x + core.width / 2 + Math.cos(a) * live.size * 0.95 - width / 2
                y: core.y + core.height / 2 + Math.sin(a) * live.size * 0.36 - height / 2
                opacity: live.thinking ? 0.35 + 0.65 * depth : 0
                z: depth > 0.5 ? 1 : -1
                Behavior on opacity { NumberAnimation { duration: Theme.dur(Theme.base) } }
            }
        }
        Stardust { id: puff; anchors.fill: parent; color: live.tint }
        onDoneChanged: if (done) { puff.burst(30); hop.restart() }
        SequentialAnimation {
            id: hop
            NumberAnimation { target: live; property: "lift"; to: 9; duration: Theme.reducedMotion ? 0 : 150; easing.type: Easing.OutQuad }
            NumberAnimation { target: live; property: "lift"; to: 0; duration: Theme.reducedMotion ? 0 : 200; easing.type: Easing.OutBounce }
        }
        SequentialAnimation on breath {
            running: (live.phase === "listening" || live.phase === "tracing" || live.phase === "answering") && live.visible && !Theme.reducedMotion
            loops: Animation.Infinite
            NumberAnimation { to: 1; duration: 640; easing.type: Easing.InOutSine }
            NumberAnimation { to: 0; duration: 640; easing.type: Easing.InOutSine }
        }
        NumberAnimation on orbit {
            running: live.thinking && live.visible && !Theme.reducedMotion
            from: 0; to: 2 * Math.PI; duration: 2600
            loops: Animation.Infinite
        }
    }

    component Caption: Text {
        font.family: Theme.font
        font.pixelSize: Theme.small
        color: Theme.textTertiary
        horizontalAlignment: Text.AlignHCenter
    }

    component Hand: Text {   // Merope's handwriting (Ink Free): only for things Merope "writes"
        font.family: Theme.fontHand
        font.pixelSize: 17
        color: Theme.starlight
    }

    // A small piece of daylight (an app window) for the stage illustrations.
    component MockWindow: Rectangle {
        width: 300
        height: 132
        radius: 10
        color: Theme.paper.ice
        border.width: 1
        border.color: Qt.rgba(0, 0, 0, 0.12)
        Rectangle {
            anchors { left: parent.left; right: parent.right; top: parent.top }
            height: 20
            radius: 10
            color: "#DCE4F7"
            Rectangle {
                anchors { left: parent.left; right: parent.right; bottom: parent.bottom }
                height: 10
                color: parent.color
            }
            Row {
                x: 10; anchors.verticalCenter: parent.verticalCenter; spacing: 5
                Repeater { model: 3; Rectangle { width: 7; height: 7; radius: 3.5; color: "#B9C3DC" } }
            }
        }
    }

    // ---------------------------------------------------------------- permissions (first run on a device)
    Component {
        id: permsStage
        Item {
            Column {
                anchors { left: parent.left; right: parent.right; top: parent.top; margins: 12 }
                spacing: 4
                Repeater {
                    model: Tour.perms
                    Rectangle {
                        required property var modelData
                        width: parent.width
                        height: Tour.perms.length > 2 ? 38 : 52
                        radius: Theme.radius
                        color: modelData.granted ? Qt.alpha(win.starColor, 0.10) : Qt.rgba(1, 1, 1, 0.04)
                        border.width: 1
                        border.color: modelData.granted ? Qt.alpha(win.starColor, 0.45) : Theme.borderSubtle
                        Behavior on color { ColorAnimation { duration: Theme.dur(Theme.base) } }
                        Rectangle {
                            id: tick
                            width: 18; height: 18; radius: 9
                            anchors { left: parent.left; leftMargin: 10; verticalCenter: parent.verticalCenter }
                            color: modelData.granted ? win.starColor : "transparent"
                            border.width: 1.5
                            border.color: modelData.granted ? win.starColor : Theme.textTertiary
                            Text {
                                anchors.centerIn: parent
                                visible: modelData.granted
                                text: "\u2713"
                                color: Theme.night
                                font.pixelSize: 12
                                font.bold: true
                            }
                        }
                        Column {
                            anchors { left: tick.right; leftMargin: 10; right: btns.left; rightMargin: 8; verticalCenter: parent.verticalCenter }
                            Text {
                                text: modelData.name
                                font.family: Theme.font; font.pixelSize: Theme.body; font.weight: Font.DemiBold
                                color: Theme.textPrimary
                            }
                            Text {
                                width: parent.width
                                text: modelData.why
                                elide: Text.ElideRight
                                font.family: Theme.font; font.pixelSize: Theme.caption
                                color: Theme.textTertiary
                            }
                        }
                        Row {
                            id: btns
                            anchors { right: parent.right; rightMargin: 6; verticalCenter: parent.verticalCenter }
                            spacing: 4
                            visible: !modelData.granted
                            GelButton { small: true; text: "Grant"; variant: "primary"; onClicked: Tour.grantPermission(modelData.id) }
                            GelButton { small: true; text: "Settings"; variant: "ghost"; onClicked: Tour.openPane(modelData.id) }
                        }
                    }
                }
            }
            GelButton {
                visible: Tour.needsRestart
                anchors { horizontalCenter: parent.horizontalCenter; bottom: parent.bottom; bottomMargin: 8 }
                small: true
                variant: "gold"
                iconName: "refresh"
                text: "Restart Merope"
                onClicked: Tour.restartNow()
            }
        }
    }

    // ---------------------------------------------------------------- account: Claude or ChatGPT
    Component {
        id: accountStage
        Item {
            readonly property var acc: Tour.account
            Column {
                anchors { left: parent.left; right: parent.right; top: parent.top; margins: 14 }
                spacing: 8
                Repeater {
                    model: acc.rows || []
                    Rectangle {
                        required property var modelData
                        readonly property bool picked: acc.choice === modelData.kind
                        width: parent.width
                        height: 62
                        radius: Theme.radiusLarge
                        color: picked ? Qt.alpha(win.starColor, 0.12) : Qt.rgba(1, 1, 1, 0.04)
                        border.width: picked ? 1.5 : 1
                        border.color: picked ? win.starColor : Theme.borderSubtle
                        Behavior on color { ColorAnimation { duration: Theme.dur(Theme.fast) } }
                        MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: Tour.chooseProvider(modelData.kind) }
                        Column {
                            anchors { left: parent.left; leftMargin: 14; right: accState.left; rightMargin: 8; verticalCenter: parent.verticalCenter }
                            spacing: 2
                            Text {
                                text: modelData.label + "  ·  " + modelData.sub
                                font.family: Theme.font; font.pixelSize: Theme.body; font.weight: Font.DemiBold
                                color: Theme.textPrimary
                            }
                            Text {
                                width: parent.width
                                text: modelData.detail || ""
                                elide: Text.ElideRight
                                font.family: Theme.font; font.pixelSize: Theme.caption
                                color: modelData.signedIn ? win.starColor : Theme.textTertiary
                            }
                        }
                        Text {
                            id: accState
                            anchors { right: parent.right; rightMargin: 14; verticalCenter: parent.verticalCenter }
                            text: modelData.checking ? "" : modelData.signedIn ? "Signed in \u2713" : (modelData.installed ? "Installed" : "Not installed")
                            font.family: Theme.font; font.pixelSize: Theme.caption
                            color: modelData.signedIn ? win.starColor : Theme.textTertiary
                        }
                    }
                }
            }
            GelButton {
                anchors { horizontalCenter: parent.horizontalCenter; bottom: parent.bottom; bottomMargin: 12 }
                visible: !acc.signedIn
                variant: "gold"
                busy: Tour.phase === "signing"
                text: Tour.phase === "signing" ? "Waiting for your browser…"
                      : "Sign in with " + (acc.choice === "codex_cli" ? "ChatGPT" : "Claude")
                onClicked: Tour.signIn()
            }
        }
    }

    // ---------------------------------------------------------------- 1 welcome
    Component {
        id: welcomeStage
        Item {
            id: ws
            property real k: 0      // 0 = star in the middle, 1 = home in the notch
            Rectangle {     // the screen
                id: screen
                anchors.centerIn: parent
                anchors.verticalCenterOffset: 6
                width: 312; height: 176; radius: 12
                color: Qt.rgba(0.02, 0.03, 0.1, 0.35)
                border.width: 1
                border.color: Theme.border
                Rectangle {   // the notch
                    id: notch
                    anchors.horizontalCenter: parent.horizontalCenter
                    y: -1
                    width: 58; height: 12; radius: 6
                    color: Theme.night
                    border.width: 1
                    border.color: Qt.alpha(win.starColor, 0.35 + 0.4 * ws.k)
                }
                Hand {
                    color: win.starColor
                    text: "I live up here"
                    anchors { left: notch.right; leftMargin: 14; top: notch.bottom; topMargin: 4 }
                    opacity: ws.k >= 1 ? 1 : 0
                    rotation: -3
                    Behavior on opacity { NumberAnimation { duration: Theme.dur(400) } }
                }
                Column {
                    anchors.centerIn: parent
                    anchors.verticalCenterOffset: 26
                    spacing: 4
                    opacity: 1 - ws.k
                    Repeater { model: [180, 220, 150]; Rectangle { required property var modelData; width: modelData; height: 6; radius: 3; color: Qt.rgba(0.62, 0.72, 1, 0.08); anchors.horizontalCenter: parent.horizontalCenter } }
                }
            }
            StarMark {
                id: star
                readonly property point home: Qt.point(screen.x + screen.width / 2, screen.y + 5)
                readonly property point start: Qt.point(ws.width / 2, ws.height / 2 - 8)
                size: 52 - 42 * ws.k
                x: start.x + (home.x - start.x) * ws.k - width / 2
                y: start.y + (home.y - start.y) * ws.k - 34 * Math.sin(Math.PI * ws.k) * 0.3 - height / 2
                color: win.starColor
                twinkle: true
            }
            SequentialAnimation {
                running: true
                PauseAnimation { duration: Theme.reducedMotion ? 0 : 900 }
                NumberAnimation { target: ws; property: "k"; to: 1; duration: Theme.dur(1000); easing.type: Easing.BezierSpline; easing.bezierCurve: Theme.expressive }
            }
        }
    }

    // ---------------------------------------------------------------- 2 colour
    Component {
        id: colorStage
        Item {
            id: cs
            property string hovered: ""
            readonly property string current: String(win.starColor).toUpperCase()
            function nameOf(hex) {
                var s = Tour.swatches.find(x => x.hex.toUpperCase() === String(hex).toUpperCase())
                return s ? s.name : "Your colour"
            }
            Item {
                id: hatch
                width: 120; height: 120
                anchors.horizontalCenter: parent.horizontalCenter
                y: 14
                StarMark {
                    id: big
                    anchors.centerIn: parent
                    size: 62
                    color: win.starColor
                    twinkle: true
                }
                Stardust { id: hatchDust; anchors.fill: parent; anchors.margins: -40; color: win.starColor }
            }
            SequentialAnimation {
                id: hatchAnim
                NumberAnimation { target: big; property: "scale"; to: 0.25; duration: Theme.reducedMotion ? 0 : 110; easing.type: Easing.InQuad }
                ScriptAction { script: hatchDust.burst(34) }
                NumberAnimation { target: big; property: "scale"; to: 1.16; duration: Theme.reducedMotion ? 0 : 220; easing.type: Easing.OutBack }
                NumberAnimation { target: big; property: "scale"; to: 1.0; duration: Theme.reducedMotion ? 0 : 180; easing.type: Easing.OutCubic }
                ScriptAction {
                    script: {
                        var p = big.mapToGlobal(big.width / 2, big.height / 2)
                        Tour.flyFrom(p.x, p.y)
                    }
                }
            }
            Text {
                anchors.horizontalCenter: parent.horizontalCenter
                y: 140
                text: cs.nameOf(cs.hovered || cs.current)
                font.family: Theme.font
                font.pixelSize: Theme.body
                font.weight: Font.DemiBold
                color: Theme.textSecondary
            }
            Row {
                anchors.horizontalCenter: parent.horizontalCenter
                y: 170
                spacing: 14
                Repeater {
                    model: Tour.swatches
                    Item {
                        id: sw
                        required property var modelData
                        readonly property bool selected: cs.current === modelData.hex.toUpperCase()
                        width: 36; height: 36
                        Accessible.role: Accessible.RadioButton
                        Accessible.name: modelData.name
                        Rectangle {   // selection ring
                            anchors.centerIn: parent
                            width: 36; height: 36; radius: 18
                            color: "transparent"
                            border.width: 2
                            border.color: Qt.alpha(Theme.starCore, sw.selected ? 0.9 : (swArea.containsMouse ? 0.35 : 0))
                            Behavior on border.color { ColorAnimation { duration: Theme.dur(Theme.fast) } }
                        }
                        Rectangle {
                            anchors.centerIn: parent
                            width: 26; height: 26; radius: 13
                            color: sw.modelData.hex
                            scale: swArea.pressed ? 0.9 : (swArea.containsMouse ? 1.06 : 1)
                            Behavior on scale { NumberAnimation { duration: Theme.dur(Theme.instant) } }
                            Rectangle {   // a glint
                                x: 6; y: 5; width: 8; height: 5; radius: 3
                                color: Qt.rgba(1, 1, 1, 0.45)
                            }
                        }
                        MouseArea {
                            id: swArea
                            anchors.fill: parent
                            hoverEnabled: true
                            cursorShape: Qt.PointingHandCursor
                            onEntered: cs.hovered = sw.modelData.hex
                            onExited: if (cs.hovered === sw.modelData.hex) cs.hovered = ""
                            onClicked: { Tour.pickColor(sw.modelData.hex); hatchAnim.restart() }
                        }
                    }
                }
            }
        }
    }

    // ---------------------------------------------------------------- 3 microphone
    Component {
        id: micStage
        Item {
            id: micRoot
            readonly property bool ok: Tour.passed
            Repeater {    // a soft glow that answers the voice (three faint discs, no blur)
                model: 3
                Rectangle {
                    required property int index
                    anchors.centerIn: bars
                    width: 120 + index * 44
                    height: width
                    radius: width / 2
                    color: Qt.alpha(Theme.cyan, (0.025 + 0.07 * Math.min(1, Tour.level * 10)) * (1 - index * 0.3))
                    Behavior on color { ColorAnimation { duration: 90 } }
                }
            }
            LevelBars {
                id: bars
                anchors.centerIn: parent
                anchors.verticalCenterOffset: -6
                level: Tour.level
                count: 9
                barWidth: 10
                gap: 8
                maxHeight: 112
                color: micRoot.ok ? Theme.success : win.starColor
                active: win.visible
                Behavior on color { ColorAnimation { duration: Theme.dur(Theme.slow) } }
            }
            Row {
                anchors { horizontalCenter: parent.horizontalCenter; bottom: parent.bottom; bottomMargin: 16 }
                spacing: 6
                Glyph { name: micRoot.ok ? "check" : "mic"; size: 14; color: micRoot.ok ? Theme.success : Theme.textTertiary }
                Caption { text: micRoot.ok ? "Heard you" : "Say something like “Hello Merope”" }
            }
        }
    }

    // ---------------------------------------------------------------- 4 speakers
    Component {
        id: speakerStage
        Item {
            id: spk
            readonly property string ph: Tour.phase
            Item {
                id: speakerIcon
                width: 90; height: 90
                anchors.horizontalCenter: parent.horizontalCenter
                y: 34
                Repeater {   // sound rings while it plays
                    model: 3
                    Rectangle {
                        id: ring
                        required property int index
                        anchors.centerIn: parent
                        width: 84; height: 84; radius: 42
                        color: "transparent"
                        border.width: 1.5
                        border.color: win.starColor
                        opacity: 0
                        SequentialAnimation {
                            running: spk.ph === "playing" && !Theme.reducedMotion
                            loops: Animation.Infinite
                            onRunningChanged: if (!running) { ring.opacity = 0; ring.scale = 1 }
                            PauseAnimation { duration: ring.index * 420 }
                            ParallelAnimation {
                                NumberAnimation { target: ring; property: "scale"; from: 1; to: 1.9; duration: 1260; easing.type: Easing.OutCubic }
                                NumberAnimation { target: ring; property: "opacity"; from: 0.55; to: 0; duration: 1260 }
                            }
                        }
                    }
                }
                Rectangle {
                    anchors.fill: parent
                    radius: 45
                    color: Theme.indigo2
                    border.width: 1
                    border.color: Qt.alpha(win.starColor, 0.5)
                    Glyph { anchors.centerIn: parent; name: "volume"; size: 32; color: win.starColor }
                }
            }
            Row {
                anchors { horizontalCenter: parent.horizontalCenter; bottom: parent.bottom; bottomMargin: 26 }
                spacing: 8
                GelButton {
                    visible: spk.ph === "" || spk.ph === "playing"
                    text: spk.ph === "playing" ? "Playing" : "Play the test line"
                    iconName: "play"
                    busy: spk.ph === "playing"
                    enabled: spk.ph === ""
                    onClicked: Tour.playTest()
                }
                GelButton {
                    visible: spk.ph !== "" && spk.ph !== "playing"
                    text: "I heard it"
                    variant: "primary"
                    onClicked: Tour.heard(true)
                }
                GelButton {
                    visible: spk.ph !== "" && spk.ph !== "playing"
                    text: "Not really"
                    variant: "secondary"
                    onClicked: Tour.heard(false)
                }
                GelButton {
                    visible: spk.ph !== "" && spk.ph !== "playing"
                    text: "Play again"
                    variant: "ghost"
                    small: true
                    anchors.verticalCenter: parent.verticalCenter
                    onClicked: Tour.playTest()
                }
            }
        }
    }

    // ---------------------------------------------------------------- 5 say hi
    Component {
        id: talkStage
        Item {
            Column {
                anchors.horizontalCenter: parent.horizontalCenter
                y: 22
                spacing: 6
                KeyCaps {
                    anchors.horizontalCenter: parent.horizontalCenter
                    keys: win.pttKeys
                    lit: Tour.phase === "listening"
                }
                Caption { anchors.horizontalCenter: parent.horizontalCenter; text: "hold, talk, let go" }
            }
            LiveStar {
                anchors.horizontalCenter: parent.horizontalCenter
                y: 84
                size: 46
                tint: win.starColor
                phase: Tour.phase
                done: Tour.passed
            }
        }
    }

    // ---------------------------------------------------------------- 6 show me (hold the key + move the cursor)
    Component {
        id: showStage
        Item {
            id: ss
            property real k: 0
            MockWindow {
                id: page
                anchors.horizontalCenter: parent.horizontalCenter
                y: 62
                Column {
                    x: 18; y: 34; spacing: 12
                    Rectangle { width: 210; height: 7; radius: 3.5; color: "#C3CCE2" }
                    Item {
                        width: 240; height: 14
                        Rectangle {   // the user's highlighter trail
                            y: -1
                            width: 6 + 196 * ss.k
                            height: 16
                            radius: 8
                            color: Qt.alpha(Theme.highlighter, 0.55)
                        }
                        Rectangle { y: 3; width: 196; height: 7; radius: 3.5; color: "#7F8AA8" }
                    }
                    Rectangle { width: 170; height: 7; radius: 3.5; color: "#C3CCE2" }
                }
                Glyph {
                    name: "cursor"
                    size: 18
                    color: Theme.ink
                    x: 18 + 6 + 196 * ss.k - 2
                    y: 34 + 19 + 6
                }
            }
            Column {
                anchors.horizontalCenter: parent.horizontalCenter
                y: 16
                spacing: 4
                KeyCaps {
                    anchors.horizontalCenter: parent.horizontalCenter
                    keys: win.pttKeys
                    lit: Tour.phase === "listening" || Tour.phase === "tracing"
                }
                Caption { anchors.horizontalCenter: parent.horizontalCenter; text: "keep holding, move over it, ask" }
            }
            LiveStar {
                x: page.x + page.width - 34
                y: page.y - 26
                size: 18
                tint: win.starColor
                phase: Tour.phase
                done: Tour.passed
            }
            SequentialAnimation {
                running: win.visible && !Theme.reducedMotion
                loops: Animation.Infinite
                NumberAnimation { target: ss; property: "k"; from: 0; to: 1; duration: 1800; easing.type: Easing.InOutSine }
                PauseAnimation { duration: 1400 }
                NumberAnimation { target: ss; property: "k"; to: 0; duration: 300 }
                PauseAnimation { duration: 500 }
            }
            Component.onCompleted: if (Theme.reducedMotion) k = 1
        }
    }

    // ---------------------------------------------------------------- 7 drive
    Component {
        id: driveStage
        Item {
            id: ds
            property real k: 0
            MockWindow {
                id: mockApp
                anchors.horizontalCenter: parent.horizontalCenter
                y: 22
                height: 140
                Rectangle {
                    id: field
                    x: 18; y: 36; width: 264; height: 26; radius: 6
                    color: "white"
                    border.width: 1
                    border.color: "#C3CCE2"
                    Text {
                        x: 9
                        anchors.verticalCenter: parent.verticalCenter
                        text: "Milk, bread, lemons".slice(0, Math.max(0, Math.round((ds.k - 0.35) / 0.4 * 19)))
                        font.family: Theme.font
                        font.pixelSize: Theme.small
                        color: Theme.ink
                    }
                }
                Rectangle {
                    id: saveButton
                    x: 192; y: 92; width: 90; height: 28; radius: 14
                    color: ds.k > 0.88 ? Theme.gold : "#DCE4F7"
                    border.width: 1
                    border.color: "#B9C3DC"
                    Behavior on color { ColorAnimation { duration: 160 } }
                    Text { anchors.centerIn: parent; text: "Save"; font.family: Theme.font; font.pixelSize: Theme.small; font.weight: Font.DemiBold; color: Theme.ink }
                }
                StarMark {   // Merope's cursor, gliding from the field to the button
                    readonly property real kk: Math.min(1, Math.max(0, (ds.k - 0.72) / 0.18))
                    size: 16
                    color: win.starColor
                    x: (field.x + 40) + (saveButton.x + 50 - field.x - 40) * kk
                    y: (field.y + 18) + (saveButton.y + 18 - field.y - 18) * kk - 18 * Math.sin(Math.PI * kk)
                }
            }
            Row {
                anchors { horizontalCenter: parent.horizontalCenter; bottom: parent.bottom; bottomMargin: 18 }
                spacing: 8
                KeyCaps { keys: win.step.keys || "esc"; anchors.verticalCenter: parent.verticalCenter }
                Text {
                    text: "takes control back"
                    font.family: Theme.font
                    font.pixelSize: Theme.body
                    color: Theme.textSecondary
                    anchors.verticalCenter: parent.verticalCenter
                }
            }
            NumberAnimation on k {
                running: win.visible && !Theme.reducedMotion
                from: 0; to: 1.15; duration: 4200
                loops: Animation.Infinite
            }
            Component.onCompleted: if (Theme.reducedMotion) k = 1
        }
    }

    // ---------------------------------------------------------------- 8 type
    Component {
        id: typeStage
        Item {
            id: typeRoot
            readonly property string ph: Tour.phase
            Row {
                id: composer
                anchors.horizontalCenter: parent.horizontalCenter
                y: 30
                spacing: 8
                InputField {
                    id: ask
                    width: 300
                    placeholderText: "Ask Merope…"
                    leadingIcon: "chat"
                    enabled: typeRoot.ph !== "thinking" && typeRoot.ph !== "answering"
                    onAccepted: { Tour.sendTyped(text); text = "" }
                    Component.onCompleted: forceActiveFocus()
                }
                GelButton {
                    text: "Send"
                    iconName: "send"
                    enabled: ask.text.trim() !== "" && ask.enabled
                    onClicked: { Tour.sendTyped(ask.text); ask.text = "" }
                }
            }
            Row {
                anchors.horizontalCenter: parent.horizontalCenter
                anchors.top: composer.bottom
                anchors.topMargin: 12
                spacing: 6
                visible: typeRoot.ph === "" && !Tour.passed
                Repeater {
                    model: ["What can you do?", "What's on my screen?"]
                    PillButton {
                        required property var modelData
                        text: modelData
                        small: true
                        onClicked: Tour.sendTyped(modelData)
                    }
                }
            }
            Row {   // Merope's answer
                anchors { left: composer.left; top: composer.bottom; topMargin: 16 }
                spacing: 8
                visible: typeRoot.ph === "thinking" || Tour.reply !== ""
                StarMark { size: 22; color: win.starColor; twinkle: true }
                Rectangle {
                    width: Math.min(330, Math.max(56, replyText.implicitWidth + 26))
                    height: Math.min(120, replyText.implicitHeight + 18)
                    radius: 14
                    color: Theme.indigo
                    border.width: 1
                    border.color: Theme.borderSubtle
                    clip: true
                    Text {
                        id: replyText
                        x: 13; y: 9
                        width: Math.min(304, implicitWidth)
                        text: Tour.reply
                        visible: text !== ""
                        wrapMode: Text.WordWrap
                        elide: Text.ElideRight
                        maximumLineCount: 5
                        font.family: Theme.font
                        font.pixelSize: Theme.body
                        color: Theme.textPrimary
                    }
                    Row {   // typing dots
                        anchors.centerIn: parent
                        spacing: 5
                        visible: Tour.reply === ""
                        Repeater {
                            model: 3
                            Rectangle {
                                id: dot
                                required property int index
                                width: 6; height: 6; radius: 3
                                color: Theme.mist
                                opacity: 0.35
                                SequentialAnimation on opacity {
                                    running: Tour.reply === "" && win.visible && !Theme.reducedMotion
                                    loops: Animation.Infinite
                                    PauseAnimation { duration: dot.index * 160 }
                                    NumberAnimation { to: 1; duration: 300 }
                                    NumberAnimation { to: 0.35; duration: 300 }
                                    PauseAnimation { duration: (2 - dot.index) * 160 }
                                }
                            }
                        }
                    }
                }
            }
        }
    }

    // ---------------------------------------------------------------- 9 dictation
    Component {
        id: dictationStage
        Item {
            Row {
                anchors.horizontalCenter: parent.horizontalCenter
                y: 22
                spacing: 8
                KeyCaps { keys: win.step.keys || "f8"; anchors.verticalCenter: parent.verticalCenter }
                Text {
                    text: "hold and talk, here or in any app"
                    font.family: Theme.font
                    font.pixelSize: Theme.body
                    color: Theme.textSecondary
                    anchors.verticalCenter: parent.verticalCenter
                }
            }
            Rectangle {
                anchors.horizontalCenter: parent.horizontalCenter
                y: 64
                width: 340; height: 128
                radius: Theme.radiusSmall
                color: Theme.sunken
                border.width: 1
                border.color: area.activeFocus ? Theme.focusRing : Theme.border
                Behavior on border.color { ColorAnimation { duration: Theme.dur(Theme.fast) } }
                ScrollView {
                    anchors.fill: parent
                    anchors.margins: 2
                    TextArea {
                        id: area
                        objectName: "dictationField"
                        placeholderText: "Click here, then hold the key and talk"
                        placeholderTextColor: Theme.textDisabled
                        wrapMode: TextArea.Wrap
                        font.family: Theme.font
                        font.pixelSize: Theme.bodyLarge
                        color: Theme.textPrimary
                        selectionColor: Qt.alpha(Theme.starlight, 0.35)
                        background: null
                        onTextChanged: Tour.dictationChanged(text)
                        Component.onCompleted: forceActiveFocus()
                    }
                }
                Glyph {
                    anchors { right: parent.right; bottom: parent.bottom; margins: 10 }
                    name: Tour.passed ? "check" : "dictation"
                    size: 14
                    color: Tour.passed ? Theme.success : Theme.textTertiary
                }
            }
        }
    }

    // ---------------------------------------------------------------- 10 finale
    Component {
        id: finaleStage
        Item {
            Stardust {
                id: fin
                anchors.fill: parent
                color: win.starColor
                flow: win.visible
            }
            StarMark {
                id: finStar
                anchors.centerIn: parent
                anchors.verticalCenterOffset: -22
                size: 70
                color: win.starColor
                twinkle: true
            }
            Row {
                anchors { horizontalCenter: parent.horizontalCenter; bottom: parent.bottom; bottomMargin: 22 }
                spacing: 18
                Repeater {
                    model: [{ k: Merope.hotkeys["push_to_talk"] || "right ctrl", t: "talk" },
                            { k: Merope.hotkeys["dictation"] || "", t: "dictate" },
                            { k: Merope.hotkeys["stop"] || "esc", t: "stop" }].filter(x => x.k !== "")
                    Row {
                        required property var modelData
                        spacing: 6
                        KeyCaps { keys: modelData.k; small: true; anchors.verticalCenter: parent.verticalCenter }
                        Caption { text: modelData.t; anchors.verticalCenter: parent.verticalCenter }
                    }
                }
            }
            Timer { interval: 240; running: true; onTriggered: fin.burst(60, finStar.x + finStar.width / 2, finStar.y + finStar.height / 2) }
        }
    }
}
