pragma Singleton
import QtQuick

// Merope design tokens: BRAND.md palette + HeyClicky geometry and motion (findings/7-ui-constants.md).
QtObject {
    id: theme

    // ---------------------------------------------------------------- brand palette (BRAND.md)
    readonly property color night: "#09090B"
    readonly property color indigo: "#18181B"
    readonly property color indigo2: "#27272A"
    readonly property color starlight: "#9DB8FF"
    readonly property color starCore: "#F4F8FF"
    readonly property color violet: "#8B6CFF"      // light only: glows, gradients, particles
    readonly property color cyan: "#52D6FF"        // light only
    readonly property color gold: "#FFC95C"        // one gold thing at a time
    readonly property color highlighter: "#FFB52E"
    readonly property color mist: "#C9D6F5"
    readonly property color ink: "#1C1E24"
    readonly property var paper: ({ ice: "#EEF3FF", vellum: "#FFF4DC", lilac: "#ECE6FF", seaGlass: "#E2F5F2",
                                    blush: "#FBE9F0", dusk: "#DDE8FF", parchment: "#F5ECD8", butter: "#FFE9A8" })

    // ---------------------------------------------------------------- surfaces (night sky, darkest to lightest)
    readonly property color sidebar: "#09090B"     // sidebar ground (carries the starfield)
    readonly property color ground: "#0C0C0E"      // content background
    readonly property color sunken: "#070708"      // inputs, code boxes (inset into a card)
    readonly property color card: "#111113"        // groups, cards
    readonly property color cardHover: "#161618"
    readonly property color raised: "#1A1A1D"      // popups, menus, toasts, selected rows
    readonly property color selected: "#202024"
    readonly property color hover: Qt.rgba(1, 1, 1, 0.05)
    readonly property color press: Qt.rgba(1, 1, 1, 0.09)
    readonly property color borderSubtle: Qt.rgba(1, 1, 1, 0.07)
    readonly property color border: Qt.rgba(1, 1, 1, 0.11)
    readonly property color borderStrong: Qt.rgba(1, 1, 1, 0.2)
    readonly property color focusRing: Qt.rgba(0.62, 0.72, 1.0, 0.55)
    readonly property color scrim: Qt.rgba(0, 0, 0, 0.6)

    // ---------------------------------------------------------------- text
    readonly property color textPrimary: starCore
    readonly property color textSecondary: mist
    readonly property color textTertiary: "#8B8B94"
    readonly property color textDisabled: "#52525B"
    readonly property color textOnLight: ink
    readonly property color accent: starlight

    // ---------------------------------------------------------------- status tones
    readonly property color success: "#5FD3A2"
    readonly property color danger: "#F07A6C"
    readonly property color dangerDeep: "#D9543D"
    readonly property color warning: gold
    readonly property color info: starlight

    // ---------------------------------------------------------------- the flat bubble (one style everywhere)
    // Solid fill, 1 px hairline, radius 10; no gradients, no glow, no drop shadows. (Python: brand.py BUBBLE_*.)
    readonly property color bubbleFill: "#111113"
    readonly property color bubbleFillOverlay: Qt.rgba(0x11 / 255, 0x11 / 255, 0x13 / 255, 0.96)   // over other apps
    readonly property color bubbleBorder: Qt.rgba(1, 1, 1, 0.10)
    readonly property int bubbleRadius: 10
    readonly property color bubbleText: "#E9E9EC"

    function tone(name) {
        switch (name) {
        case "accent": case "info": return starlight
        case "gold": case "warning": return gold
        case "success": return success
        case "danger": case "error": return danger
        case "violet": return violet
        default: return mist
        }
    }

    // ---------------------------------------------------------------- geometry (HeyClicky window)
    readonly property int headerHeight: 44
    readonly property int sidebarWidth: 244
    readonly property int settingsListWidth: 224
    readonly property int radius: 12
    readonly property int radiusSmall: 8
    readonly property int radiusLarge: 16
    readonly property int inset: 8
    readonly property int rowMinHeight: 56
    readonly property int rowPadH: 14
    readonly property int rowPadV: 13
    readonly property int pagePadding: 32
    readonly property int contentMaxWidth: 760
    readonly property int controlHeight: 32
    readonly property int controlHeightSmall: 26
    // spacing scale (DS.Xxs..Xxxl)
    readonly property int xxs: 2
    readonly property int xs: 4
    readonly property int sm: 8
    readonly property int md: 12
    readonly property int lg: 16
    readonly property int xl: 20
    readonly property int xxl: 24
    readonly property int xxxl: 32

    // ---------------------------------------------------------------- type
    readonly property string font: "Segoe UI Variable Text"
    readonly property string fontDisplay: "Segoe UI Variable Display"
    readonly property string fontSmall: "Segoe UI Variable Small"
    readonly property string fontHand: "Ink Free"
    readonly property string fontMono: "Cascadia Mono"
    // Segoe Fluent Icons on Windows; elsewhere (macOS) the bundled Fluent System Icons (MIT, fonts/, loaded by
    // merope/ui/__init__.py) with its own code points (fluentIcons). No icon font at all: Glyph draws nothing.
    readonly property bool hasSegoe: Qt.fontFamilies().indexOf("Segoe Fluent Icons") >= 0
    readonly property string fontIcons: hasSegoe ? "Segoe Fluent Icons" : "FluentSystemIcons-Regular"
    readonly property bool hasIcons: hasSegoe || Qt.fontFamilies().indexOf("FluentSystemIcons-Regular") >= 0
    readonly property int caption: 11
    readonly property int small: 12
    readonly property int body: 13
    readonly property int bodyLarge: 14
    readonly property int heading: 15
    readonly property int title: 22
    readonly property int display: 28

    // Segoe Fluent Icons glyphs by name (Glyph { name: "settings" })
    readonly property var icons: ({
        chat: "", jobs: "", memory: "", settings: "", help: "",
        search: "", close: "", minimize: "", maximize: "", restore: "",
        add: "", delete: "", copy: "", folder: "", open: "", more: "",
        chevronDown: "", chevronRight: "", chevronLeft: "", check: "", cancel: "",
        info: "", warning: "", error: "", success: "", eye: "", eyeOff: "",
        lock: "", mic: "", volume: "", keyboard: "", play: "", stop: "",
        pause: "", refresh: "", history: "", send: "", edit: "", link: "",
        color: "", cursor: "", shield: "", person: "", power: "", bolt: "",
        bug: "", plug: "", clock: "", calendar: "", globe: "", model: "",
        dictation: "", routine: "", agents: "", privacy: "", about: "", mail: ""
    })
    readonly property var fluentIcons: ({
        chat: "\uF286", jobs: "\uEC92", memory: "\uF1EE", settings: "\uF6A9", help: "\uF63D", search: "\uF68F", close: "\uF369", minimize: "\uEBD0", maximize: "\uE7EB", restore: "\uEB96", add: "\uF109", delete: "\uF34C", copy: "\uF32B", folder: "\uF418", open: "\uF582", more: "\uE824", chevronDown: "\uF2A3", chevronRight: "\uF2B0", chevronLeft: "\uF2AA", check: "\uF294", cancel: "\uF36D", info: "\uF4A3", warning: "\uF869", error: "\uF3F1", success: "\uF298", eye: "\uE5F2", eyeOff: "\uE5F5", lock: "\uE78F", mic: "\uE7F9", volume: "\uEB42", keyboard: "\uF4B8", play: "\uF605", stop: "\uF72A", pause: "\uF5A1", refresh: "\uF13D", history: "\uF47E", send: "\uF699", edit: "\uF3DD", link: "\uF4E4", color: "\uF2F5", cursor: "\uE443", shield: "\uF6BE", person: "\uF5BD", power: "\uF60E", bolt: "\uE618", bug: "\uE206", plug: "\uE999", clock: "\uF2DD", calendar: "\uE24E", globe: "\uF45A", model: "\uEB33", dictation: "\uE814", routine: "\uF171", agents: "\uF5B8", privacy: "\uF502", about: "\uF4A3", mail: "\uF506"
    })
    function icon(name) {
        if (!name) return ""
        var table = hasSegoe ? icons : fluentIcons
        return table[name] !== undefined ? table[name] : (hasSegoe && name.length <= 2 ? name : "")
    }

    // ---------------------------------------------------------------- motion
    property bool reducedMotion: false        // bound to Merope.reducedMotion by Main.qml
    readonly property int instant: 90
    readonly property int fast: 140
    readonly property int base: 200
    readonly property int slow: 320
    readonly property int page: 260
    function dur(ms) { return reducedMotion ? Math.min(ms, 120) : ms }
    // Easing.BezierSpline curves (App.Design easings)
    readonly property var expressive: [0.23, 1, 0.32, 1, 1, 1]
    readonly property var easeInOut: [0.42, 0, 0.58, 1, 1, 1]
    readonly property var easeOut: [0, 0, 0.58, 1, 1, 1]
    readonly property var easeIn: [0.42, 0, 1, 1, 1, 1]
    readonly property var drawer: [0.32, 0.72, 0, 1, 1, 1]
    readonly property var fold: [0.55, 0, 0.3, 1, 1, 1]

    // SwiftUI-style springs (response s, damping fraction) mapped to SpringAnimation:
    // QML steps v += spring*diff - damping*v every 16 ms, so spring = k*0.016, damping = c*0.016.
    function mkSpring(response, dampingFraction) {
        var w = 2 * Math.PI / response
        return { response: response, dampingFraction: dampingFraction,
                 spring: w * w * 0.016, damping: 2 * dampingFraction * w * 0.016, mass: 1.0, epsilon: 0.005 }
    }
    readonly property var springs: ({
        open: mkSpring(0.42, 0.82), close: mkSpring(0.45, 1.0), content: mkSpring(0.34, 0.86),
        textInputOpen: mkSpring(0.20, 0.90), control: mkSpring(0.18, 0.84), islandOpen: mkSpring(0.48, 0.76),
        islandClose: mkSpring(0.40, 0.86), islandContent: mkSpring(0.42, 0.86), windowFlight: mkSpring(0.5, 0.74),
        bubble: mkSpring(0.4, 0.6), ring: mkSpring(0.42, 0.78), dock: mkSpring(0.36, 0.86)
    })
    // Droplet open animation (BRAND/HeyClicky): 224x46, cover 0.09 s, fold 0.25 s after 0.06 s, reveal 0.3 s
    readonly property var droplet: ({ width: 224, height: 46, cover: 90, foldDelay: 60, fold: 250, reveal: 300,
                                      reducedFade: 120, windowCorner: 8 })
}
