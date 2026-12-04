# Merope: brand

## The idea: Merope is a star

Merope (23 Tauri) is a real star, one of the Seven Sisters of the Pleiades, about 440 light-years away. It is a
blue-white B6 star, roughly 14 000 K, several hundred times brighter than the Sun. It sits inside its own cloud:
the Merope Nebula (NGC 1435, Tempel's Nebula), a blue *reflection* nebula. The nebula makes no light of its own;
it glows because it reflects Merope's light.

That is the product. **Merope does not have a face; it has light.** It is the bright point that sits next to your
cursor, and the glow it casts on your screen (ink, rings, notes) is its reflection nebula: light it lends to the
things you are looking at.

In the myth, Merope is the sister who married a mortal (Sisyphus), so she shines a little dimmer than the others,
hidden by her own veil. We keep that: Merope is modest and close to you, not a mascot that shouts.

## Personality

- **Bright, small, near.** A pinpoint, not a character. It never covers your work.
- **Lively when working, calm at rest.** At rest it twinkles slowly. When it starts or finishes something it
  *hops*, a quick squash-and-stretch jump, and leaves stardust. It shows joy in motion, never in words.
- **Precise.** It points at the real control and circles the real thing. The sparkle is decoration; the place it
  points at is the point.
- **Quiet voice.** Plain, short sentences. No exclamation marks, no "Great question".
- **Belongs to the night sky.** Every surface Merope owns (notch, bubbles, pills, charts, card title bands) is a
  piece of night sky with a few faint stars. Everything else (your apps, your page) is the daylight it visits.

## Palette

| token | hex | use |
|---|---|---|
| Night | `#090C24` | ground: the notch island, chart panels, deepest shadows |
| Indigo | `#151A44` | raised night surfaces: bubbles, pills, card title bands |
| Indigo 2 | `#232A66` | lit edge of an indigo surface, gradient tops |
| **Starlight** | `#9DB8FF` | **primary**: the star's light, ink, ring outlines. The colour of a B6 star |
| Star core | `#F4F8FF` | the white-hot centre of every star; the filament inside ink; text on night |
| Nebula violet | `#8B6CFF` | accent: the outer veil (glow falloff, chart bar bases, thinking glow) |
| Nebula cyan | `#52D6FF` | accent: the bright wisps (listening glow, line-chart fill, some stardust) |
| Gold | `#FFC95C` | **highlights only**: the chosen button, the best value, the gold click burst, the model's highlight wash |
| Highlighter | `#FFB52E` | the user's own highlighter trail (gold pushed deep enough to read on white) |
| Mist | `#C9D6F5` | secondary text on night |
| Ink | `#1C1E24` | text on paper |

Rules: starlight is the only "brand blue". Gold is earned: at most one gold thing on screen at a time, and it
always means *this one*. Violet and cyan only appear as light (gradients, glows, particles), never as flat fills
or text. The user's colour (`overlay.color`) replaces starlight in the star and the ink; the night and the gold
stay.

Paper (dock cards, notes) is warm or cool *vellum*, never pure white: ice `#EEF3FF`, vellum `#FFF4DC`, lilac
`#ECE6FF`, sea-glass `#E2F5F2`, blush `#FBE9F0`, dusk `#DDE8FF`, parchment `#F5ECD8`; notes use butter `#FFE9A8`.

## The mark

A **four-point sparkle with four short diagonal rays**. Every edge is a concave curve, so it reads as light, not
as a geometric star. Fill: a radial gradient from white core to star core to starlight. Behind it: a soft round
bloom of starlight fading through nebula violet. Sometimes it shows **diffraction spikes**: thin horizontal and
vertical lines (plus faint diagonals) that flash for half a second, the way a bright star does in a telescope.

- Cursor: 16 DIP (the footprint of HeyClicky's triangle, so the recovered flight timings fit).
- Icon: the sparkle on a night tile with a cyan-to-violet bloom, a few faint pinpoints, one bright sibling
  top-right and one gold sibling bottom-left (two of the Seven Sisters). Files: `merope/assets/`.
- Never: a five-point "cartoon" star, an outline-only star, a face, a sparkle emoji.

## Type

- UI: **Segoe UI Variable** (Text for 11-13 px, DemiBold for titles). It is native on Windows 11 and stays out of
  the way.
- Merope's hand (notes, on-screen text marks): **Ink Free**, falling back to Segoe Print. Only for things Merope
  "writes"; never for UI chrome.
- Numbers in charts: Segoe UI Variable, compact (1.2k, 3.4M).

## Motion

Physics first: everything moves on springs or eased curves. Nothing pops in without a reason. All HeyClicky
timings (follow spring 0.2/0.6, flights 0.6-1.4 s on an arc, ring springs 0.42/0.78, notch springs, dock fan) are
kept; Merope adds:

| moment | motion |
|---|---|
| at rest | **twinkle**: scale ±6 % over 2.7 s with a faster 0.77 s flicker, brightness 90-100 %; a diffraction glint every 3.5-8 s (0.55 s) |
| starts or finishes something | **hop**, 0.35 s: squash (wide, short), leap ~9 DIP with vertical stretch, land with a second squash, settle. Squash is anchored at the bottom tip. A small stardust puff on landing. Triggers: flight start, landing, the first spoken line of a turn, a job done or needing you, shake-to-detach |
| flying | a **stardust trail**: glitter left every 5 DIP, drifting and fading in ~0.5-1 s |
| listening | the star **breathes** with your voice: size and bloom follow the mic level |
| thinking | **the Pleiades**: Merope shrinks a little at the centre while her six sisters circle her on a tilted ellipse, nearer stars brighter and bigger |
| speaking | a soft 0.9 s pulse; words appear in a night bubble |
| drawing | the pen tip sprinkles glitter; ink is starlight with a white filament and a soft glow |
| click ring | the dashed ring springs in with a ring of stardust; a tiny star orbits the outline; a click releases a gold burst |
| buttons, notes | appear with a hop; a pressed button dips, turns gold and bursts |

Stardust: at most 250 live motes, cached sprites, no blurs per frame. When nothing moves, nothing repaints.

## Sound

Earcons are **glass bells tuned to B major pentatonic** (B, C#, D#, F#, G#), because Merope is a B star. Soft
3 ms attack, natural decay, a gentle low-pass, peak about -19 dBFS, always under 0.6 s. Shape carries the
meaning: rising = opening/arriving (agent-launch, skill-up, question), falling = closing (agent-close,
skill-down), a repeated note = attention (agent-needs-you), a little shower of high bells = reveal. No melodies,
no voices, no whooshes. The pencil scratch under ink stays a dry, quiet texture.

## Do / don't

Do
- Keep the star small and close. Let the marks carry the message.
- Use night surfaces for everything Merope owns, so its UI reads as one sky across apps and light/dark themes.
- Spend gold on exactly one thing at a time.
- Hop for events the user cares about (started, landed, done), not for every frame of work.
- Keep motion quick (0.3-0.6 s) and stop it when idle.

Don't
- Don't draw a face, eyes or a mascot body. Merope is light.
- Don't use flat violet or cyan blocks, neon gradients across whole panels, or rainbow glitter.
- Don't sprinkle stardust on text the user is reading, or keep particles alive at rest.
- Don't make sounds longer than a breath, louder than a notification, or in a different key.
- Don't use the red #FF4C4C of HeyClicky or any HeyClicky asset; only its recovered numbers.
