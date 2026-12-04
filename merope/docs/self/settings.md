# Settings

Open Settings from the sidebar, the island's Settings tab, Ctrl+, in the window, or the tray menu. Each sub-page
below has a page id: `settings/<id>` opens it. Changes save on their own (to config.json, after a moment) and most
apply at once; a gold "Restart" chip means that one needs Merope restarted.

## All settings pages

| Page | Page id | What it's for | Details in |
|---|---|---|---|
| General | settings/general | Startup, proactive help, display | this file |
| Island & window | settings/appearance | What the notch opens | this file |
| Models | settings/models | Which AI answers, screenshots, speech recognition | this file |
| Voice | settings/voice | Voice, speed, captions, sounds, speaker | settings-sound-and-keys |
| Companions | settings/companions | Merope and Atlas, banter, chatter, quiet | settings-sound-and-keys |
| Microphone | settings/microphone | Which mic, live test | settings-sound-and-keys |
| Dictation | settings/dictation | F8 typing by voice, word list, language | settings-sound-and-keys |
| Shortcuts | settings/shortcuts | Talk, stop and dictation keys | settings-sound-and-keys |
| Cursor | settings/cursor | Star colour, drawings, the floating star | settings-sound-and-keys |
| Calling (being built) | settings/calling | Calling us by name | settings-sound-and-keys |
| Agents | settings/agents | Background jobs and the Pleiades agents | settings-jobs-and-privacy |
| Routines | settings/routines | Jobs on a schedule | settings-jobs-and-privacy |
| Integrations | settings/integrations | Connected apps and custom connectors | settings-jobs-and-privacy |
| HeyClicky updates | settings/heyclicky | The HeyClicky watch | settings-jobs-and-privacy |
| Privacy & permissions | settings/privacy | Permission mode, audit, what's kept | settings-jobs-and-privacy |
| About | settings/about | Versions, models, log | settings-jobs-and-privacy |

Privacy & permissions and About always stay last.

## General

Where: Settings › General [settings/general]

Startup
- **Launch at login**: start Merope when you sign in to Windows (a "Merope" entry under HKCU Run that runs the
  project's pythonw and logs to data\merope.log). Not a config key; read from the registry. Off until you turn it on.
- **Pause listening**: ignore the talk key until you turn it off (same as the tray's Pause listening). Not saved;
  starts unpaused.
- **Replay the welcome tour**: button **Replay**; the steps: colour, mic, speakers, talking, typing, dictation.

Proactive
- **Morning greeting**: once a day, on your first moment at the PC. `proactive.morning`, default on.
- **Suggest next steps**: up to three follow-up pills after each answer. `chat.next_steps`, default on.
- **Calendar feed**: a private iCal (.ics) link; I speak 2 minutes before each meeting. `proactive.ics_url`,
  default empty.
- **Idle check-in**: after this many idle minutes ("Need a hand with anything?"); 0 turns it off.
  `proactive.checkin_minutes`, default 0 (off).

Display
- **Show in screen recordings**: my windows are hidden from screenshots and recordings unless this is on.
  `ui.capturable`, default on (my own screenshots for the model still hide me).
- **Show in taskbar**: a taskbar button while the window is open. `ui.show_in_taskbar`, default on.
- **Reduce motion**: fades instead of springs and flights. `ui.reduce_motion`, default off.

## Island & window

Where: Settings › Island & window [settings/appearance]

The notch
- **Clicking the notch or the tray star opens**: Island (hangs from the notch with every tab) or Window (the full
  Merope window). `ui.surface`, default `island`.
- **Open the island when the pointer rests on the notch**: after 0.45 s; it folds 0.35 s after the pointer
  leaves. `ui.island_hover`, default on.
- **Try it**: button **Show the island**. Esc or a click elsewhere folds it.

## Models

Where: Settings › Models [settings/models]

Provider
- **Answers come from**: the provider (Claude subscription (Claude Code), Local (Ollama), Rented GPU / custom
  server, OpenRouter, OpenAI, Google Gemini, Anthropic (Claude API), ChatGPT subscription (Codex CLI)). Says "In
  use now" or "Not in use yet. Save and use switches to it". Config `provider`; this PC uses "Claude subscription
  (Claude Code)". A short note under it explains cost and setup.
- **Base URL**: for OpenAI-compatible servers (Ollama, custom). `providers.<name>.base_url`; Ollama default
  `http://localhost:11434/v1`.
- **Model**: a name, or pick from the list; **Fetch** lists models the server offers. For the Claude
  subscription: Haiku (quickest), Sonnet (default), Opus (most capable). `providers.<name>.model`.
- **Effort**: for Claude; "Low keeps spoken answers quick". Default low.
- **API key**: for paid APIs, with **Test**. Keys are encrypted with Windows DPAPI in secrets.bin, readable only by
  your Windows account. Optional for local servers.
- **Save and use** (or **In use**): saves the form and switches to it. "Unsaved changes" shows until you do.

Seeing your screen ("Screenshots never include Merope's own windows")
- **Screenshots**: Full (with every question), Lean (only when your words point at the screen), Never.
  `vision.mode`, default `full`.
- **Screenshot width**: 768 to 1920 px, for models that point in pixels. `vision.width_pixels`, default 1024.
- **Grid screenshot width**: for models that point on a 0-1000 grid (Ollama, OpenRouter, custom servers).
  `vision.width_grid`, default 1280.
- **Image quality**: JPEG quality. `capture.jpeg_quality`, default 80.

Speech recognition ("Whisper runs on this PC. Changes here apply after Merope restarts.")
- **Recognition model**: large-v3-turbo (accurate and fast on a GPU), large-v3, medium, small (suits a CPU),
  base. `stt.model`, default `large-v3-turbo`. Restart needed.
- **Runs on**: Auto (GPU when it can), GPU, CPU. `stt.device`, default `auto`. Restart needed.

The speech language is on the Dictation page (`stt.language`).

## Settings that have no row

Kept in config.json and changed by voice, by other pages or by hand:
- `hotkeys.push_to_talk` (default `ctrl`), `hotkeys.stop` (`esc`), `hotkeys.dictation` (`f8`): Settings ›
  Shortcuts writes them.
- `ptt_hold_delay_s` (0.2): Shortcuts › Hold before listening.
- `permissions.overrides`: the "Always ask me first for" switches, and voice rules like "ask me first for deletes".
- `tools.always_allow.<tool>`: what you chose "Always allow" for.
- `page_reader.max_chars` (4000), `page_reader.deadline_ms` (400), `proactive.morning_window` (05:00-11:30),
  `proactive.lead_minutes` (2), `proactive.respect_focus_assist` (true), `overlay.scroll_follow` (true),
  `overlay.multi_color` (true), `jobs.connections`, `jobs.cast`, `routines`, `disabled_plugins`, `onboarding_done`.
