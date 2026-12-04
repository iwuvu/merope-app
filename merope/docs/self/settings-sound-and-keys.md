# Settings: voice, companions, microphone, dictation, keys, cursor

Rows of the Voice, Companions, Microphone, Dictation, Shortcuts, Cursor and Calling pages, with their config key
and default. (The other pages: settings and settings-jobs-and-privacy.)

## Voice

Where: Settings › Voice & listening › Voice [settings/voice]

- **Voice** (top): a list of Kokoro voices by accent with gender and traits; click one to use it. "All N …
  voices" / "Fewer voices" toggles the full list. `tts.kokoro_voice`, default `af_heart`. If the Kokoro files are
  missing, a note says I'm using the Windows voice: put kokoro-v1.0.onnx and voices-v1.0.bin in the models folder
  and restart.

Speaking
- **Speed**: how fast I talk, 0.75 to 1.5. `tts.speed`, default 1.0.
- **Voice volume**: 0 to 1.5. `tts.volume`, default 1.0.
- **Captions while Merope talks**: what I say appears word by word at the bottom of the screen. To turn captions
  off, switch this off. `overlay.captions`, default on.
- **Stop when I talk over her**: start talking while I speak and I stop to listen. `voice.barge_in`, default on
  (off by itself with a Bluetooth headset's mic).
- **A quick "mm" while she thinks**: `voice.first_sound`, default on.
- **Little "mhm"s while I talk**: in your long pauses, at most every 8 s. `voice.backchannels`, default off.
- **Tap to talk**: tap the talk key once to start, again to send; I also send when you stop talking.
  `voice.tap_to_talk`, default on.
- **Voice engine**: Auto, Kokoro (natural) or Windows (works without the voice files); ElevenLabs and Edge voices
  when set up. `tts.engine`, default `auto`. "Restart to apply" when changed.

Sounds
- **Drawing sounds**: a soft pencil sound while I draw. `overlay.pen_sounds`, default on.
- **Chimes**: short bells when a job starts, finishes or needs you (and on approval cards).
  `overlay.earcons`, default on.
- **Sound volume**: drawing sounds and chimes, 0 to 1.5. `overlay.volume`, default 1.0.

Output
- **Speaker**: where my voice plays. `audio.output_device`, default "" (the Windows default).
- **Sounds use the same speaker**: off plays drawing sounds and chimes on the Windows default.
  `overlay.sounds_follow_output`, default off.
- **Play a test sound**: **Play** plays a chime, then a line in the chosen voice.

## Companions

Where: Settings › Voice & listening › Companions [settings/companions]

Who you talk to ("Say "Atlas, ...", "talk to Merope" or "both of you" to switch by voice")
- **Answering now**: Merope | Atlas | Both. `companions.active`, default `merope`.
- One card per companion (name, role, blurb) with a voice picker and **Hear <name>**. Merope's voice is the one on
  the Voice page; Atlas's is the code agent's voice (Settings › Helpers & routines › Agents), default am_michael.

Personality
- **Banter**: how often the one who isn't answering chimes in: Off, Low, Normal (at most one aside per 8 / 4
  turns). Never when you're busy or serious. `companions.banter`, default `low`.
- **Match my mood**: serious and brief when you are, lighter when you joke. `companions.mood_adapt`, default on.
- **Your mood right now**: what we read from how you talk (fades after about 25 minutes). Display only.

Speaking up on their own
- **Let them start a conversation**: one of us says something light or useful now and then, only 08:30-22:00,
  while you're at the PC but not typing. `companions.chatter`, default on.
- **How often**: Rarely (every 1.5-3 h), Sometimes (every 45-90 min), Often (every 25-45 min).
  `companions.chatter_every`, default `normal` (Sometimes).
- **Quiet time**: **Quiet for 1 hour** / **Talk again**. While quiet: no chatter, asides or morning ideas; answers
  still come when you ask. Saved in data/companions.json.

## Microphone

Where: Settings › Voice & listening › Microphone [settings/microphone]

- A warning card when another app is using the microphone ("Teams is using the microphone").
- **Microphone**: which input I listen to for talking and dictation. `audio.input_device`, default "" (the
  Windows default; the row shows "Now: …").
- **Test**: **Start the test**, then say something; level bars move. **Stop** ends it. Nothing is saved or sent.

## Dictation

Where: Settings › Voice & listening › Dictation [settings/dictation]

How it works
- **Dictation key**: hold to dictate, double-tap for hands-free, Esc stops. **Change** opens Shortcuts.
  `hotkeys.dictation`, default `f8`.
- **Clean up what I say**: fixes punctuation and capitals and drops filler words, using your model.
  `dictation.cleanup`, default on.
- **Language**: Detect, English, Spanish, French, German, Italian, Portuguese, Dutch, Polish, Japanese, Chinese,
  Korean, Hindi. Also used when you talk to me. `stt.language`, default null (Detect).

Your words
- Add names, product words and jargon to spell your way (several at once with commas; up to 50); remove with the
  x on each chip. `dictation.words`, default empty.

## Shortcuts

Where: Settings › Shortcuts [settings/shortcuts]

- Header chip "Hold Right Ctrl to talk" (it names your key); **Reset to defaults** appears once you changed a key.
- Keys (click, press the new keys, let go; a single key like Ctrl works; Esc cancels; a key another shortcut
  uses is refused):
  - **Push to talk**: hold, talk, let go; move the pointer while holding to highlight. `hotkeys.push_to_talk`,
    default `right ctrl` (`ctrl` = either Ctrl).
  - **Stop**: stop talking, clear the drawings, stop the turn. `hotkeys.stop`, default `esc`.
  - **Dictation**: `hotkeys.dictation`, default `f8`.
  - **Ask Merope**: opens the Ask bar from any app. `hotkeys.quick_ask`, default `ctrl+alt+space` (Mac:
    `option+space`).
  - On a Mac shortcuts are single keys, and the talk key is Right Option (`mac_ptt_key`).
- Push to talk › **Hold before listening**: how long Ctrl must be held alone before I listen, 0.1 to 0.6 s.
  `ptt_hold_delay_s`, default 0.2.

## Cursor

Where: Settings › Look & cursor › Cursor [settings/cursor]

Colour ("The star and everything it draws use this colour")
- Swatches: Starlight #9DB8FF (my own), Cyan #52D6FF, Nebula #B49CFF, Gold #FFC95C, Rose #FF9EC4, Aurora #6FE0B0,
  Moon #F4F8FF, or **Custom** with a #RRGGBB field. `overlay.color`, default #9DB8FF.

Drawings
- **Clear drawings after**: marks fade this long after I stop talking, 4 to 60 s. `overlay.clear_after_s`,
  default 12.
- **Snap to real controls**: rings land on the real button or field. `vision.snap_to_controls`, default on.
- **Handwritten notes**: labels and sticky notes in Ink Free instead of Segoe UI. `overlay.hand_font`, default off.

The floating star
- **Hide the floating cursor**: the star only appears when I point at something. `overlay.hide_cursor`, default
  off.
- **Show updates beside the cursor**: a short note next to the star when a job finishes or needs you.
  `overlay.cursor_updates`, default on.
- **Shake to detach**: shake the mouse and the star lets go for a few seconds. `overlay.shake_detach`, default on.
- **Screen highlight**: while you hold the talk key, moving the pointer paints a highlight for me to look at.
  `overlay.highlight`, default on.

Scroll following and per-target colours have no row: `overlay.scroll_follow` and `overlay.multi_color`, both on.

## Calling (being built)

<!-- refresh: calling. From builder X's plan; re-check against merope/wake.py and the real page when it lands. -->
Where: Settings › Voice & listening › Calling [settings/calling]

Planned rows: on/off; the names we answer to (from Companions); follow-up window length (`wake.follow_s`, default
10 s); sensitivity Relaxed / Balanced / Strict; wake chime; pause in calls / full screen; "Test: say a name" with
a live score and reasons. Learned corrections and a loudness baseline go to data/wake.json. If this page isn't in
your Settings list yet, the feature hasn't landed.
