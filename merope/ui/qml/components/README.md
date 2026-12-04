# Merope QML components

Import in a page: `import ".."` (for the `Theme` singleton) and `import "../components"` (from `pages/` or
`settings/`). Files in `qml/` itself use `import "components"`. Every page must derive from `Page`.
Context objects available everywhere: `Merope` (AppBridge), `Config`, `Consents`, `Pages` (see `merope/ui/bridge.py`).

See every component rendered: `python -m merope.ui.preview --page gallery --size 1200x1400 --shot g.png`
(`qml/preview/Gallery.qml`).

Names that differ from the brief (to avoid shadowing Qt types): **SettingRow** (=Row), **StarSwitch** (=Switch),
**InputField** (=TextInput), **SearchBox** (=SearchField, which Qt 6.10 Controls also defines).

## Theme (singleton, `qml/Theme.qml`)
Palette (`night indigo indigo2 starlight starCore violet cyan gold mist ink paper.*`), surfaces
(`sidebar ground sunken card cardHover raised selected hover press borderSubtle border borderStrong focusRing`),
text (`textPrimary textSecondary textTertiary textDisabled`), tones (`success danger warning info`, `tone(name)`),
geometry (`headerHeight 44 sidebarWidth 244 settingsListWidth 224 radius 12 radiusSmall 8 inset 8 rowMinHeight 56
rowPadH 14 rowPadV 13 pagePadding contentMaxWidth controlHeight`), spacing `xxs..xxxl` (2..32), fonts (`font
fontDisplay fontSmall fontHand fontMono fontIcons`, sizes `caption 11 small 12 body 13 bodyLarge 14 heading 15
title 22 display 28`), icons (`icons`, `icon(name)`: Segoe Fluent glyphs), motion (`reducedMotion`, durations
`instant fast base slow page`, `dur(ms)`, bezier curves `expressive easeInOut easeOut easeIn drawer fold` for
`Easing.BezierSpline`, `springs.<open|close|content|textInputOpen|control|islandOpen|islandClose|islandContent|
windowFlight|bubble|ring|dock>` = `{response, dampingFraction, spring, damping, mass, epsilon}` ready for
`SpringAnimation { spring: Theme.springs.open.spring; damping: Theme.springs.open.damping }`, `droplet` timings).
Always gate animations with `!Theme.reducedMotion` / `Theme.dur()`.

## Frame
| component | purpose | key properties | signals |
|---|---|---|---|
| Page | base for every page / settings sub-page | `backend` (QObject or null), `args` (open_page kwargs), `pageId`, `title`, `opened(args)` | `openedWith(args)` |
| TitleBar | 44-high drag strip + caption buttons | `window`, `title`, `showMaximize`, default content = leading slot | `closeClicked()` |
| CaptionButtons | min / max-restore / close | `window`, `showMinimize`, `showMaximize` | `closeClicked()` |
| ResizeEdges | frameless resize handles | `window`, `thickness`, `corner` | |
| Sidebar | left column: brand, nav, slot, status footer | `pages`, `currentId`, `badges {id: text}`, `window`, `status`, `stateDetail`, `paused`, `hotkey`, default content = slot under nav | `navigate(id)` |
| SidebarItem | nav row (36 high) | `text`, `icon`, `selected`, `badge`, `badgeTone` | `clicked()` |
| PageHeader | title + subtitle + chip; actions inside | `title`, `subtitle`, `chip`, `chipTone` | |
| ScrollPage | scrolling page body, centred column | `maxWidth`, `padding`, `topPadding`, `spacing`; children stack | |
| Group | heading + card of rows | `title`, `footer`; rows inside | |
| SettingRow | 56-min row: icon, title, subtitle, trailing controls inside | `title`, `subtitle`, `icon`, `clickable`, `showDivider` (auto in a Group) | `clicked()` |
| ToggleRow | SettingRow + StarSwitch | `checked` + SettingRow props | `toggled(bool)` |
| Divider | hairline | `vertical`, `inset`, `strong` | |
| Card | raised surface | `padding`, `tone`, `hoverable`; children inside | `clicked()` |

## Buttons and inputs
| component | purpose | key properties | signals |
|---|---|---|---|
| GelButton | gel button | `text`, `variant` primary/secondary/danger/gold/ghost, `small`, `iconName`, `busy`, `enabled` | `clicked()` |
| PillButton | quiet pill (suggestions, filters) | `text`, `iconName`, `checkable/checked`, `accent`, `small` | `clicked()` |
| IconButton | square icon button | `iconName`, `tip`, `size`, `iconColor` | `clicked()` |
| Chip | status pill | `text`, `tone`, `icon`, `dot`, `pulse`, `small` | |
| StarSwitch | switch | `checked` (Controls Switch) | `toggled()` |
| MenuPicker | dropdown | `options` (strings or `{value,label}`), `value` | `picked(value)` |
| SegmentedControl | segmented choice | `options`, `value`, `small` | `picked(value)` |
| InputField | text field (TextField) | `text`, `placeholderText`, `leadingIcon`, `mono`, `error`, `trailingSpace` | `accepted`, `editingFinished`, `textEdited` |
| SearchBox | search field, Esc/clear button | InputField props | `cleared()` (+ TextField signals) |
| SecretField | password/API key with reveal | InputField props, `revealed` | TextField signals |
| KeyCaps | keycaps for a combo | `keys` ("ctrl+shift+a" or array), `small`, `lit` | |
| KeyRecorder | record a hotkey (UI only) | `value`, `defaultValue`, `conflict`, `recording`, `placeholder`; `start()` | `recorded(combo)`, `cancelled()`, `resetRequested()` |
| GelSlider | slider | Slider props, `valueText`, `showValue` | `moved()` |

Combo strings use the `keyboard` library's names (`right ctrl`, `ctrl+shift+m`, `f8`, `windows`).

## Cards and feedback
| component | purpose | key properties | signals |
|---|---|---|---|
| Tile | selectable tile (voices, swatches) | `title`, `subtitle`, `icon`, `selected`, `accent`; extra content inside | `clicked()` |
| Alert | inline notice | `tone` info/success/warning/danger, `title`, `text`, `actionText`, `dismissible` | `action()`, `dismissed()` |
| EmptyState | calm empty state | `title`, `text`, `icon` (empty = twinkling star), `markSize`; content inside (centred) | |
| Skeleton | shimmer placeholder | `lines`, `lineHeight`, `lineGap`, `radius` | |
| Toast | one toast pill | `text`, `tone`, `actionText` | `action()`, `dismissed()` |
| ToastHost | toast stack (Main has one; use `Merope.toast(text, tone)`) | `show(text, tone, timeoutMs)` | |
| LevelBars | mic level bars | `level` 0..1 raw, `count`, `barWidth`, `gap`, `maxHeight`, `color`, `active` | |
| ProgressDots | step dots | `count`, `current`, `interactive` | `clicked(index)` |

## Brand
| component | purpose | key properties |
|---|---|---|
| StarMark | the sparkle (Shape from `Merope.starPath`) with bloom | `size`, `color`, `twinkle`, `bloom` |
| Starfield | tiled faint stars + a few slow twinkles (sidebar/backgrounds only) | `seed`, `density`, `tile`, `strength`, `twinkles` |
| Stardust | particles; runs only while something is alive | `color`, `flow` (rising twinkles), `trail` + `trailX`/`trailY`/`trailRate` (glitter behind a moving point), `maxMotes`; `burst(count, x, y)` |

Images: `image://merope/star/<hex>/<px>`, `image://merope/icon/<px>`, `image://merope/sprite/<hex>/<0|1>`,
`image://merope/starfield/<px>/<seed>[/<density>]`.

## IntegrationsList
Click-to-connect apps (PLUGINS.md "Integrations"): `IntegrationsList { width: parent.width; backend:
Pages.backend("integrations-catalog") }`. Props `columns` (0 = by width), `showSearch`, `showHeadings`,
`maxAvailable`; signal `connectedApp(id)` after a key was accepted.

## SchemaPage
Renders `app.add_settings_page(..., schema=[...])`. Row format: PLUGINS.md "Settings schema". Props: `schema`,
`backend`, `title`, `subtitle`, `showHeader`.
