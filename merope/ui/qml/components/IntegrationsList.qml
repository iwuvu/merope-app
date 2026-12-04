import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import ".."

// Click-to-connect apps (merope/ui/integrations_backend.py IntegrationsBackend; get it with
// Pages.backend("integrations-catalog")). Search, CONNECTED rows (status chip, account, Test, Disconnect, Sign in
// again) and AVAILABLE tiles (monogram, name, category, description, Connect; spinner + step while the browser
// sign-in runs; errors inline). Token apps open a paste-a-key dialog.
//   IntegrationsList { width: parent.width; backend: Pages.backend("integrations-catalog") }
// columns: tiles per row (0 = from the width). showSearch / showHeadings: hide parts when embedding (island).
Column {
    id: list
    property var backend: null
    property int columns: 0
    property bool showSearch: true
    property bool showHeadings: true
    property int maxAvailable: -1           // >= 0 limits the tiles shown (e.g. a compact island view)
    property string confirming: ""          // id whose Disconnect waits for confirmation
    readonly property int cols: columns > 0 ? columns : (width >= 760 ? 3 : width >= 470 ? 2 : 1)
    readonly property int onCount: backend ? backend.connected.count : 0
    readonly property int offCount: backend ? backend.available.count : 0
    readonly property bool narrow: width < 520
    readonly property bool searching: backend ? backend.query.trim() !== "" : false
    signal connectedApp(string id)
    spacing: Theme.lg

    function connect(id) {
        if (!list.backend) return
        const r = list.backend.connectApp(id)
        if (r.needsToken) keyDialog.openFor(id)
        else if (r.needsSetup) setupDialog.openFor(id)
        else if (r.needsGoogle) googleDialog.openFor(id)
    }
    function findRow(id) {
        if (!list.backend) return null
        const r = list.rowFor(list.backend.connected, id)
        if (r) return r
        const all = list.backend.availableIn("")
        for (let i = 0; i < all.length; i++) if (all[i].id === id) return all[i]
        return null
    }
    function rowFor(model, id) {
        for (let i = 0; i < model.count; i++) { const r = model.get(i); if (r.id === id) return r }
        return null
    }

    component SectionTitle: Text {
        leftPadding: 4
        font.family: Theme.font
        font.pixelSize: Theme.caption
        font.weight: Font.DemiBold
        font.letterSpacing: 1.1
        color: Theme.textTertiary
    }

    // Monogram tile: the app's initials on a night-tinted colour (no third-party logos).
    component Monogram: Rectangle {
        id: mono
        property string letters: "?"
        property color tint: Theme.indigo2
        property int size: 36
        width: size; height: size
        radius: Math.round(size * 0.26)
        gradient: Gradient {
            GradientStop { position: 0; color: Qt.lighter(mono.tint, 1.25) }
            GradientStop { position: 1; color: Qt.darker(mono.tint, 1.35) }
        }
        border.width: 1
        border.color: Qt.rgba(1, 1, 1, 0.14)
        Rectangle {   // top sheen
            anchors { left: parent.left; right: parent.right; top: parent.top; margins: 1 }
            height: parent.height * 0.45
            radius: parent.radius - 1
            color: Qt.rgba(1, 1, 1, 0.07)
        }
        Text {
            anchors.centerIn: parent
            text: mono.letters
            font.family: Theme.fontDisplay
            font.pixelSize: mono.letters.length > 1 ? Math.round(mono.size * 0.36) : Math.round(mono.size * 0.44)
            font.weight: Font.DemiBold
            font.letterSpacing: 0.3
            color: Theme.starCore
        }
    }

    // The app's real logo (Simple Icons, CC0) on its brand colour, a glyph for generic apps (mail, folder), else the
    // monogram tile.
    component AppIcon: Item {
        id: ai
        property string letters: "?"
        property color tint: Theme.indigo2
        property string icon: ""
        property string glyph: ""
        property int size: 36
        width: size; height: size
        Monogram { visible: ai.icon === "" && ai.glyph === ""; letters: ai.letters; tint: ai.tint; size: ai.size }
        Rectangle {
            visible: ai.icon !== "" || ai.glyph !== ""
            anchors.fill: parent
            radius: Math.round(ai.size * 0.26)
            color: ai.glyph !== "" ? Theme.indigo2 : ai.tint
            border.width: 1
            border.color: Qt.rgba(1, 1, 1, 0.16)
            Rectangle {   // soft top sheen, like the gel buttons
                anchors { left: parent.left; right: parent.right; top: parent.top; margins: 1 }
                height: parent.height * 0.45
                radius: parent.radius - 1
                color: Qt.rgba(1, 1, 1, 0.08)
            }
            Image {
                visible: ai.icon !== ""
                anchors.centerIn: parent
                width: Math.round(ai.size * 0.56); height: width
                sourceSize: Qt.size(width * 2, height * 2)
                source: ai.icon
                smooth: true
                fillMode: Image.PreserveAspectFit
            }
            Glyph {
                visible: ai.glyph !== "" && ai.icon === ""
                anchors.centerIn: parent
                name: ai.glyph
                size: Math.round(ai.size * 0.5)
                color: Theme.starCore
            }
        }
    }

    // A small starlight arc that spins while something is in progress.
    component Spinner: Item {
        id: sp
        property int size: 16
        property color color: Theme.starlight
        width: size; height: size
        Canvas {
            id: arc
            anchors.fill: parent
            onPaint: {
                const c = getContext("2d")
                c.reset()
                c.lineWidth = 2
                c.lineCap = "round"
                c.strokeStyle = Qt.rgba(sp.color.r, sp.color.g, sp.color.b, 0.22)
                c.beginPath(); c.arc(width / 2, height / 2, width / 2 - 1.5, 0, 2 * Math.PI); c.stroke()
                c.strokeStyle = sp.color
                c.beginPath(); c.arc(width / 2, height / 2, width / 2 - 1.5, -Math.PI / 2, Math.PI * 0.55); c.stroke()
            }
            RotationAnimator on rotation {
                running: sp.visible && !Theme.reducedMotion
                from: 0; to: 360; duration: 900; loops: Animation.Infinite
            }
        }
    }

    // Test / Disconnect (with inline confirmation) / Sign in again for one connected row.
    component RowActions: Row {
        id: rowa
        property var m: ({})
        property bool confirm: false
        property bool bad: false
        spacing: Theme.sm
        GelButton {
            visible: !rowa.confirm && rowa.bad && rowa.m.auth !== "none"
            text: rowa.m.auth === "token" ? "Update key" : "Sign in again"
            small: true
            onClicked: rowa.m.auth === "token" ? keyDialog.openFor(rowa.m.id) : list.connect(rowa.m.id)
        }
        GelButton {
            visible: !rowa.confirm && !(list.narrow && rowa.bad && rowa.m.auth !== "none")
            text: "Test"; small: true; variant: "secondary"
            busy: rowa.m.busy
            onClicked: list.backend.test(rowa.m.id)
        }
        GelButton {
            visible: !rowa.confirm
            text: "Disconnect"; small: true; variant: "ghost"
            onClicked: list.confirming = rowa.m.id
        }
        Text {
            visible: rowa.confirm
            anchors.verticalCenter: parent.verticalCenter
            text: list.narrow ? "Sure?" : "Disconnect " + rowa.m.name + "?"
            font.family: Theme.font; font.pixelSize: Theme.small; color: Theme.textSecondary
        }
        GelButton {
            visible: rowa.confirm
            text: "Disconnect"; small: true; variant: "danger"
            onClicked: { list.confirming = ""; list.backend.disconnectApp(rowa.m.id) }
        }
        GelButton {
            visible: rowa.confirm
            text: "Keep"; small: true; variant: "ghost"
            onClicked: list.confirming = ""
        }
    }

    SearchBox {
        id: search
        visible: list.showSearch
        width: parent.width
        placeholderText: "Search integrations"
        onTextChanged: if (list.backend) list.backend.search(text)
    }

    // ------------------------------------------------------------------ CONNECTED
    Column {
        width: parent.width
        spacing: Theme.sm
        visible: list.onCount > 0 || !list.searching
        SectionTitle { visible: list.showHeadings; text: "CONNECTED" + (list.onCount > 0 ? "  ·  " + list.onCount : "") }
        Group {
            visible: list.onCount > 0
            Repeater {
                model: list.backend ? list.backend.connected : null
                delegate: Item {
                    id: crow
                    required property var model
                    required property int index
                    readonly property bool confirm: list.confirming === crow.model.id
                    readonly property bool bad: crow.model.status !== "connected"
                    width: parent ? parent.width : 400
                    implicitHeight: Math.max(Theme.rowMinHeight, Math.max(info.implicitHeight, wideActions.visible ? wideActions.height : 0) + 2 * Theme.rowPadV)
                    Divider { visible: crow.index > 0; anchors.top: parent.top; inset: Theme.rowPadH; width: parent.width - 2 * Theme.rowPadH }
                    AppIcon {
                        id: cmono
                        x: Theme.rowPadH; y: Theme.rowPadV
                        letters: crow.model.monogram; tint: crow.model.color; size: 34
                        icon: crow.model.icon; glyph: crow.model.glyph
                    }
                    Column {
                        id: info
                        x: cmono.x + cmono.width + Theme.md
                        y: Theme.rowPadV
                        width: crow.width - x - Theme.rowPadH - (wideActions.visible ? wideActions.width + Theme.md : 0)
                        spacing: 3
                        Row {
                            spacing: Theme.sm
                            width: parent.width
                            Text {
                                id: cname
                                width: Math.min(implicitWidth, parent.width - cchip.width - Theme.sm)
                                elide: Text.ElideRight
                                text: crow.model.name
                                font.family: Theme.font; font.pixelSize: Theme.bodyLarge; font.weight: Font.DemiBold
                                color: Theme.textPrimary
                                anchors.verticalCenter: parent.verticalCenter
                            }
                            Chip { id: cchip; text: crow.model.statusLabel; tone: crow.model.tone; dot: true; small: true; anchors.verticalCenter: parent.verticalCenter }
                        }
                        Text {
                            width: parent.width
                            text: [crow.model.account, crow.model.detail].filter(s => s && s !== "").join("  ·  ") || crow.model.description
                            elide: Text.ElideRight
                            font.family: Theme.font; font.pixelSize: Theme.small; color: Theme.textTertiary
                        }
                        Text {
                            visible: crow.model.error !== ""
                            width: parent.width
                            text: crow.model.error
                            wrapMode: Text.WordWrap
                            font.family: Theme.font; font.pixelSize: Theme.small; color: Theme.danger
                        }
                        Item { visible: list.narrow; width: 1; height: 4 }
                        RowActions { visible: list.narrow; m: crow.model; confirm: crow.confirm; bad: crow.bad }
                    }
                    RowActions {
                        id: wideActions
                        visible: !list.narrow
                        anchors { right: parent.right; rightMargin: Theme.rowPadH; verticalCenter: parent.verticalCenter }
                        m: crow.model; confirm: crow.confirm; bad: crow.bad
                    }
                }
            }
        }
        Text {
            visible: list.onCount === 0
            width: parent.width
            leftPadding: 4
            wrapMode: Text.WordWrap
            text: "Nothing connected yet. Pick an app below and sign in; your background jobs can then use it."
            font.family: Theme.font; font.pixelSize: Theme.body; color: Theme.textTertiary
        }
    }

    // ------------------------------------------------------------------ AVAILABLE
    Column {
        width: parent.width
        spacing: Theme.sm
        SectionTitle { visible: list.showHeadings; text: "AVAILABLE INTEGRATIONS  ·  " + list.offCount }
        Repeater {
            model: list.backend ? (list.backend.revision, (list.searching || list.maxAvailable >= 0 || !list.showHeadings
                                   ? [""] : list.backend.categories)) : []
            delegate: Column {
                id: group
                required property var modelData
                width: parent ? parent.width : 400
                spacing: Theme.sm
                topPadding: group.modelData !== "" ? Theme.sm : 0
                Text {
                    visible: group.modelData !== ""
                    leftPadding: 4
                    text: group.modelData
                    font.family: Theme.font; font.pixelSize: Theme.small; font.weight: Font.DemiBold
                    color: Theme.textSecondary
                }
                Flow {
                    id: grid
                    width: parent.width
                    spacing: Theme.md
                    readonly property real tileW: Math.floor((width - (list.cols - 1) * spacing) / list.cols)
                    Repeater {
                        model: list.backend ? (list.backend.revision, list.backend.availableIn(group.modelData)) : []
                        delegate: Rectangle {
                            id: tile
                            required property var modelData
                            required property int index
                            readonly property var m: tile.modelData
                            readonly property bool connecting: tile.m.status === "connecting"
                            readonly property bool hovered: hover.hovered
                            visible: list.maxAvailable < 0 || tile.index < list.maxAvailable
                            width: grid.tileW
                            height: 140
                            radius: Theme.radius
                            color: tile.connecting ? Theme.selected : (tile.hovered ? Theme.cardHover : Theme.card)
                            border.width: tile.connecting ? 1.5 : 1
                            border.color: tile.connecting ? Qt.alpha(Theme.starlight, 0.6)
                                          : tile.m.error !== "" ? Qt.alpha(Theme.danger, 0.55)
                                          : (tile.hovered ? Theme.border : Theme.borderSubtle)
                            Behavior on color { ColorAnimation { duration: Theme.dur(Theme.fast) } }
                            HoverHandler { id: hover }
                            Accessible.role: Accessible.Grouping
                            Accessible.name: tile.m.name + ". " + tile.m.description

                            Column {
                                anchors { left: parent.left; right: parent.right; top: parent.top; margins: 14 }
                                spacing: 10
                                RowLayout {
                                    width: parent.width
                                    spacing: 10
                                    AppIcon { letters: tile.m.monogram; tint: tile.m.color; icon: tile.m.icon; glyph: tile.m.glyph }
                                    ColumnLayout {
                                        Layout.fillWidth: true
                                        spacing: 1
                                        Text {
                                            Layout.fillWidth: true
                                            text: tile.m.name
                                            elide: Text.ElideRight
                                            font.family: Theme.font; font.pixelSize: Theme.bodyLarge; font.weight: Font.DemiBold
                                            color: Theme.textPrimary
                                        }
                                        Text {
                                            Layout.fillWidth: true
                                            text: tile.m.auth === "token" ? "API key"
                                                  : tile.m.auth === "google" || (tile.m.auth === "setup" && (tile.m.fields || []).some(f => f.secret)) ? "On this PC · your own sign-in"
                                                  : tile.m.auth === "setup" ? "Runs on this PC"
                                                  : tile.m.auth === "none" ? "No sign-in needed" : "Sign in with your account"
                                            elide: Text.ElideRight
                                            font.family: Theme.font; font.pixelSize: Theme.caption; color: Theme.textTertiary
                                        }
                                    }
                                }
                                Text {
                                    width: parent.width
                                    text: tile.m.error !== "" && !tile.connecting ? tile.m.error : tile.m.description
                                    wrapMode: Text.WordWrap
                                    maximumLineCount: 2
                                    elide: Text.ElideRight
                                    font.family: Theme.font; font.pixelSize: Theme.small
                                    color: tile.m.error !== "" && !tile.connecting ? Theme.danger : Theme.textSecondary
                                    lineHeight: 1.1
                                }
                            }
                            RowLayout {
                                anchors { left: parent.left; right: parent.right; bottom: parent.bottom; margins: 12; leftMargin: 14 }
                                spacing: 8
                                Spinner { visible: tile.connecting; size: 14 }
                                Text {
                                    Layout.fillWidth: true
                                    visible: tile.connecting
                                    text: tile.m.step || "Connecting…"
                                    elide: Text.ElideRight
                                    font.family: Theme.font; font.pixelSize: Theme.small; color: Theme.starlight
                                }
                                Item { Layout.fillWidth: true; visible: !tile.connecting }
                                GelButton {
                                    visible: !tile.connecting && tile.hovered
                                    text: "Docs"; small: true; variant: "ghost"
                                    onClicked: list.backend.openDocs(tile.m.id)
                                }
                                GelButton {
                                    visible: tile.connecting
                                    text: "Cancel"; small: true; variant: "ghost"
                                    onClicked: list.backend.cancel(tile.m.id)
                                }
                                GelButton {
                                    visible: !tile.connecting
                                    text: tile.m.error !== "" ? "Try again" : "Connect"
                                    iconName: tile.m.error !== "" ? "refresh" : "link"
                                    small: true
                                    variant: tile.hovered || tile.m.error !== "" ? "primary" : "secondary"
                                    onClicked: list.connect(tile.m.id)
                                }
                            }
                        }
                    }
                }
            }
        }
        Text {
            visible: list.offCount === 0
            width: parent.width
            leftPadding: 4
            wrapMode: Text.WordWrap
            text: list.searching ? (list.onCount > 0 ? "Nothing else matches." : "No integration matches “" + list.backend.query.trim() + "”. You can add any MCP server as a custom connector.")
                                 : "Every app in the catalog is connected."
            font.family: Theme.font; font.pixelSize: Theme.body; color: Theme.textTertiary
        }
    }

    // ------------------------------------------------------------------ setup form (email, folder, ...)
    Popup {
        id: setupDialog
        property string appId: ""
        property var app: ({})
        property string error: ""
        property var values: ({})
        function openFor(id) {
            const r = list.findRow(id)
            if (!r) return
            setupDialog.appId = id
            setupDialog.app = r
            setupDialog.error = ""
            setupDialog.values = ({})
            setupDialog.open()
        }
        function submit() {
            const r = list.backend.connectSetup(setupDialog.appId, setupDialog.values)
            if (r.ok) { setupDialog.close(); list.connectedApp(setupDialog.appId) }
            else setupDialog.error = r.message
        }
        parent: Overlay.overlay
        anchors.centerIn: parent
        width: Math.min(480, (parent ? parent.width : 520) - 48)
        modal: true
        focus: true
        padding: 22
        closePolicy: Popup.CloseOnEscape | Popup.CloseOnPressOutside
        Overlay.modal: Rectangle { color: Qt.rgba(0.02, 0.03, 0.1, 0.55) }
        background: Rectangle { radius: Theme.radius + 2; color: Theme.raised; border.width: 1; border.color: Theme.border }
        contentItem: Column {
            spacing: Theme.md
            RowLayout {
                width: parent.width
                spacing: 12
                AppIcon { letters: setupDialog.app.monogram || "?"; tint: setupDialog.app.color || Theme.indigo2
                          icon: setupDialog.app.icon || ""; glyph: setupDialog.app.glyph || ""; size: 40 }
                Column {
                    Layout.fillWidth: true
                    spacing: 2
                    Text { text: "Connect " + (setupDialog.app.name || ""); font.family: Theme.fontDisplay
                           font.pixelSize: Theme.heading; font.weight: Font.DemiBold; color: Theme.textPrimary }
                    Text { width: parent.width; wrapMode: Text.WordWrap; font.family: Theme.font; font.pixelSize: Theme.small
                           color: Theme.textTertiary
                           text: "It runs on this PC. Passwords are stored encrypted for your Windows account only." }
                }
            }
            Repeater {
                model: setupDialog.app.fields || []
                delegate: Column {
                    id: fld
                    required property var modelData
                    width: parent ? parent.width : 400
                    spacing: 4
                    Text { text: fld.modelData.label; font.family: Theme.font; font.pixelSize: Theme.small
                           font.weight: Font.DemiBold; color: Theme.textSecondary }
                    RowLayout {
                        width: parent.width
                        spacing: Theme.sm
                        Loader {
                            Layout.fillWidth: true
                            sourceComponent: fld.modelData.secret ? secretComp : plainComp
                        }
                        GelButton {
                            visible: !!fld.modelData.folder
                            text: "Browse"; small: true; variant: "secondary"
                            onClicked: {
                                const f = list.backend.pickFolder()
                                if (f !== "") { const v = Object.assign({}, setupDialog.values); v[fld.modelData.key] = f
                                                setupDialog.values = v }
                            }
                        }
                    }
                    Text { visible: !!fld.modelData.hint; width: parent.width; wrapMode: Text.WordWrap
                           text: fld.modelData.hint || ""; font.family: Theme.font; font.pixelSize: Theme.caption
                           color: Theme.textTertiary }
                    Component {
                        id: plainComp
                        InputField {
                            placeholderText: fld.modelData.placeholder || ""
                            text: setupDialog.values[fld.modelData.key] || ""
                            onTextEdited: { const v = Object.assign({}, setupDialog.values); v[fld.modelData.key] = text
                                            setupDialog.values = v; setupDialog.error = "" }
                        }
                    }
                    Component {
                        id: secretComp
                        SecretField {
                            placeholderText: fld.modelData.placeholder || ""
                            onTextEdited: { const v = Object.assign({}, setupDialog.values); v[fld.modelData.key] = text
                                            setupDialog.values = v; setupDialog.error = "" }
                        }
                    }
                }
            }
            Text { visible: setupDialog.error !== ""; width: parent.width; text: setupDialog.error; wrapMode: Text.WordWrap
                   font.family: Theme.font; font.pixelSize: Theme.small; color: Theme.danger }
            RowLayout {
                width: parent.width
                spacing: Theme.sm
                GelButton { text: "How to"; iconName: "open"; small: true; variant: "ghost"
                            onClicked: list.backend.openDocs(setupDialog.appId) }
                Item { Layout.fillWidth: true }
                GelButton { text: "Cancel"; variant: "ghost"; onClicked: setupDialog.close() }
                GelButton { text: "Connect"; onClicked: setupDialog.submit() }
            }
        }
    }

    // ------------------------------------------------------------------ Google: your own OAuth client, once
    // a Dialog (not a Popup): only Dialog has the footer its buttons sit in
    Dialog {
        id: googleDialog
        property string appId: ""
        property var app: ({})
        property string error: ""
        function openFor(id) {
            const r = list.findRow(id)
            if (!r) return
            googleDialog.appId = id
            googleDialog.app = r
            googleDialog.error = ""
            gid.text = ""
            gsecret.text = ""
            googleDialog.open()
        }
        function submit() {
            const r = list.backend.connectGoogle(googleDialog.appId, gid.text, gsecret.text)
            if (r.ok) googleDialog.close()
            else googleDialog.error = r.message
        }
        parent: Overlay.overlay
        anchors.centerIn: parent
        width: Math.min(540, (parent ? parent.width : 580) - 48)
        modal: true
        focus: true
        padding: 22
        height: Math.min(implicitHeight, (parent ? parent.height : 700) - 48)
        bottomPadding: 0
        footer: Item {
          implicitHeight: gfoot.implicitHeight + 22
          RowLayout {
            id: gfoot
            anchors { left: parent.left; right: parent.right; bottom: parent.bottom; leftMargin: 22; rightMargin: 22; bottomMargin: 18 }
            spacing: Theme.sm
            GelButton { text: "Open Google Cloud console"; iconName: "open"; small: true; variant: "ghost"
                        onClicked: list.backend.openDocs(googleDialog.appId) }
            Item { Layout.fillWidth: true }
            GelButton { text: "Cancel"; variant: "ghost"; onClicked: googleDialog.close() }
            GelButton { text: "Sign in with Google"; enabled: gid.text.trim() !== "" && gsecret.text.trim() !== ""
                        onClicked: googleDialog.submit() }
          }
        }
        closePolicy: Popup.CloseOnEscape | Popup.CloseOnPressOutside
        Overlay.modal: Rectangle { color: Qt.rgba(0.02, 0.03, 0.1, 0.55) }
        background: Rectangle { radius: Theme.radius + 2; color: Theme.raised; border.width: 1; border.color: Theme.border }
        contentItem: Flickable {
          id: gflick
          implicitHeight: gcol.height
          clip: true
          contentWidth: width
          contentHeight: gcol.height
          boundsBehavior: Flickable.StopAtBounds
          ScrollBar.vertical: ScrollBar { policy: gflick.contentHeight > gflick.height ? ScrollBar.AsNeeded : ScrollBar.AlwaysOff }
          Column {
            id: gcol
            width: gflick.width
            spacing: Theme.md
            RowLayout {
                width: parent.width
                spacing: 12
                AppIcon { letters: "G"; tint: googleDialog.app.color || "#EA4335"; icon: googleDialog.app.icon || ""; size: 40 }
                Column {
                    Layout.fillWidth: true
                    spacing: 2
                    Text { text: "Connect your Google account"; font.family: Theme.fontDisplay; font.pixelSize: Theme.heading
                           font.weight: Font.DemiBold; color: Theme.textPrimary }
                    Text { width: parent.width; wrapMode: Text.WordWrap; font.family: Theme.font; font.pixelSize: Theme.small
                           color: Theme.textTertiary
                           text: "Gmail, Calendar and Drive through your own Google app, so it's yours whichever Claude account Merope uses. One-time setup, about 5 minutes." }
                }
            }
            Repeater {
                model: googleDialog.app.setupSteps || []
                delegate: Row {
                    id: stepRow
                    required property var modelData
                    required property int index
                    width: parent ? parent.width : 400
                    spacing: 10
                    Rectangle { width: 22; height: 22; radius: 11; color: Theme.indigo2
                        Text { anchors.centerIn: parent; text: stepRow.index + 1; color: Theme.starCore
                               font.family: Theme.font; font.pixelSize: Theme.caption; font.weight: Font.Bold } }
                    Text { width: stepRow.width - 32; wrapMode: Text.WordWrap; text: stepRow.modelData
                           font.family: Theme.font; font.pixelSize: Theme.small; color: Theme.textSecondary }
                }
            }
            InputField { id: gid; width: parent.width; placeholderText: "Client ID (…apps.googleusercontent.com)"
                         onTextEdited: googleDialog.error = "" }
            SecretField { id: gsecret; width: parent.width; placeholderText: "Client secret"
                          onTextEdited: googleDialog.error = "" }
            Text { visible: googleDialog.error !== ""; width: parent.width; text: googleDialog.error; wrapMode: Text.WordWrap
                   font.family: Theme.font; font.pixelSize: Theme.small; color: Theme.danger }
        }
          }
    }

    // ------------------------------------------------------------------ paste-a-key dialog
    Popup {
        id: keyDialog
        property string appId: ""
        property var app: ({})
        property string error: ""
        function openFor(id) {
            const r = list.rowFor(list.backend.available, id) || list.rowFor(list.backend.connected, id)
            if (!r) return
            keyDialog.appId = id
            keyDialog.app = r
            keyDialog.error = ""
            keyField.text = ""
            keyDialog.open()
            Qt.callLater(() => keyField.forceActiveFocus())
        }
        function submit() {
            const r = list.backend.connectToken(keyDialog.appId, keyField.text)
            if (r.ok) { keyDialog.close(); list.connectedApp(keyDialog.appId) }
            else keyDialog.error = r.message
        }
        parent: Overlay.overlay
        anchors.centerIn: parent
        width: Math.min(440, (parent ? parent.width : 480) - 48)
        modal: true
        focus: true
        padding: 22
        closePolicy: Popup.CloseOnEscape | Popup.CloseOnPressOutside
        Overlay.modal: Rectangle { color: Qt.rgba(0.02, 0.03, 0.1, 0.55) }
        enter: Transition { NumberAnimation { property: "opacity"; from: 0; to: 1; duration: Theme.dur(Theme.fast) } }
        exit: Transition { NumberAnimation { property: "opacity"; from: 1; to: 0; duration: Theme.dur(Theme.fast) } }
        background: Rectangle {
            radius: Theme.radius + 2
            color: Theme.raised
            border.width: 1
            border.color: Theme.border
        }
        contentItem: Column {
            spacing: Theme.md
            RowLayout {
                width: parent.width
                spacing: 12
                Monogram { letters: keyDialog.app.monogram || "?"; tint: keyDialog.app.color || Theme.indigo2; size: 40 }
                Column {
                    Layout.fillWidth: true
                    spacing: 2
                    Text {
                        text: "Connect " + (keyDialog.app.name || "")
                        font.family: Theme.fontDisplay; font.pixelSize: Theme.heading; font.weight: Font.DemiBold
                        color: Theme.textPrimary
                    }
                    Text {
                        width: parent.width
                        text: "Paste an API key. It is stored encrypted on this PC."
                        wrapMode: Text.WordWrap
                        font.family: Theme.font; font.pixelSize: Theme.small; color: Theme.textTertiary
                    }
                }
            }
            Text {
                visible: (keyDialog.app.token_hint || "") !== ""
                width: parent.width
                text: keyDialog.app.token_hint || ""
                wrapMode: Text.WordWrap
                font.family: Theme.font; font.pixelSize: Theme.small; color: Theme.textSecondary
            }
            SecretField {
                id: keyField
                width: parent.width
                placeholderText: "Paste the key"
                error: keyDialog.error
                onAccepted: keyDialog.submit()
                onTextEdited: keyDialog.error = ""
            }
            Text {
                visible: keyDialog.error !== ""
                width: parent.width
                text: keyDialog.error
                wrapMode: Text.WordWrap
                font.family: Theme.font; font.pixelSize: Theme.small; color: Theme.danger
            }
            RowLayout {
                width: parent.width
                spacing: Theme.sm
                GelButton {
                    text: "Get a key"; iconName: "open"; small: true; variant: "ghost"
                    onClicked: list.backend.openTokenPage(keyDialog.appId)
                }
                Item { Layout.fillWidth: true }
                GelButton { text: "Cancel"; variant: "ghost"; onClicked: keyDialog.close() }
                GelButton { text: "Connect"; enabled: keyField.text.trim() !== ""; onClicked: keyDialog.submit() }
            }
        }
    }
}
