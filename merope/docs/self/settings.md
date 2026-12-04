# Settings

Open Settings from the sidebar, the island's Settings tab, Ctrl+, in the window, or the tray menu's Settings….
Settings has 8 sections on the left; a section with several pages shows them as tabs at the top. Every row has one
plain sentence under it, and rarely used groups fold under **More options** (click to open; search opens them for
you). Each page below has a page id: `settings/<id>` opens it, and a section id opens its first page
(`settings/listening` opens Voice). Changes save on their own (to config.json, after a moment) and most apply at
once; a gold "Restart" chip means that one needs Merope restarted.

## All settings sections and pages

| Section (id) | Page | Page id | What it's for | Details in |
|---|---|---|---|---|
| General (general) | General | settings/general | Startup, proactive help, display | this file |
| | Models | settings/models | Which AI answers, screenshots, speech recognition | this file |
| | Updates | settings/updates | New versions, going back | this file |
| Voice & listening (listening) | Voice | settings/voice | Voice, speed, captions, sounds, speaker | settings-sound-and-keys |
| | Companions | settings/companions | Merope and Atlas, banter, chatter, quiet | settings-sound-and-keys |
| | Microphone | settings/microphone | Which mic, live test | settings-sound-and-keys |
| | Calling | settings/calling | Calling us by name | settings-sound-and-keys |
| | Dictation | settings/dictation | F8 typing by voice, word list, language | settings-sound-and-keys |
| Look & cursor (look) | Cursor | settings/cursor | Star colour, drawings, the floating star | settings-sound-and-keys |
| | Island & window | settings/appearance | What the notch opens | this file |
| Helpers & routines (helpers) | Agents | settings/agents | Background jobs and the Pleiades agents | settings-jobs-and-privacy |
| | Where agents work | settings/boxes | Pair a Linux box; sisters work there instead of on your screen | agent-computers |
| | Routines | settings/routines | Jobs on a schedule | settings-jobs-and-privacy |
| Connections (connections) | Integrations | settings/integrations | Connected apps and custom connectors | settings-jobs-and-privacy |
| | Telegram | settings/telegram | Talk to Merope from your phone | this file |
| Privacy & approvals (privacy) | Privacy & approvals | settings/privacy | Permission mode, audit, what's kept | settings-jobs-and-privacy |
| Shortcuts (shortcuts) | Shortcuts | settings/shortcuts | Talk, stop, dictation and Ask Merope keys | settings-sound-and-keys |
| About (about) | About | settings/about | Versions, models, log | settings-jobs-and-privacy |
| | HeyClicky updates | settings/heyclicky | The HeyClicky watch | settings-jobs-and-privacy |

A plugin's own page gets a section of its own, just before Privacy & approvals. Old names still work as page ids
(`settings/permissions` opens Privacy & approvals, `settings/island` opens Island & window).

## Ask Merope from anywhere

Press Ctrl+Alt+Space on Windows (Option+Space on a Mac) in any app: a small bar floats at the top of the screen.
Type and press Enter; it goes to me like the chat box, and the bar hides. Esc closes it. Change the key in
Settings › Shortcuts › Ask Merope. The tray's "Ask Merope…" opens the same bar.

Where: Settings › Shortcuts › Ask Merope [settings/shortcuts]

## Permissions, only when needed

I don't ask for every permission when you start. I ask the first time something needs one, with one sentence
saying why and a button that opens the right page of your system settings: the microphone the first time you hold
the talk key, Screen Recording (Mac) the first time I need to look at your screen, Accessibility (Mac) the first
time I need to click or type for you, Input Monitoring (Mac) when the talk key can't be heard. Each card shows once
per session; Settings › Privacy & approvals and Help › checks list them all.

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

## Updates

Where: Settings › General › Updates [settings/updates]

- **Update myself automatically**: new versions install on their own (from the public release feed; each download
  is checked against its sha256).
- **Look for a new version**, **Load a downloaded update**, **Go back to the previous version**.

## Telegram

Where: Settings › Connections › Telegram [settings/telegram]

Talk to me from your phone through your own Telegram bot (no server; this PC reads the bot).
1. **Make Merope's bot** (@BotFather), 2. **Paste the token**, 3. **Connect**, 4. **Open the chat** and press Start:
   that Telegram account becomes the only one I answer.
- Text or a voice note is a quiet turn; /screen, /jobs, /stop, /update, /help.
- **Tell me when a task finishes or needs me** (`telegram.notify`, on).
- **Approve helpers from my phone when I'm away** (`telegram.approvals`, off): a helper's question also comes to
  Telegram: reply 1 to allow, 2 to deny, within 10 minutes. The first answer, PC or phone, wins.
- **Two computers**: each Merope has her own bot and name tag ("win:", "mac:"); put both bots in one group.

## Island & window

Where: Settings › Look & cursor › Island & window [settings/appearance]

The notch
- **Clicking the notch or the tray star opens**: Island (hangs from the notch with every tab) or Window (the full
  Merope window). `ui.surface`, default `island`.
- **Open the island when the pointer rests on the notch**: after 0.45 s; it folds 0.35 s after the pointer
  leaves. `ui.island_hover`, default on.
- **Try it**: button **Show the island**. Esc or a click elsewhere folds it.

## Models

Where: Settings › General › Models [settings/models]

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
- `hotkeys.push_to_talk` (default `right ctrl`), `hotkeys.stop` (`esc`), `hotkeys.dictation` (`f8`),
  `hotkeys.quick_ask` (`ctrl+alt+space`, Mac `option+space`): Settings › Shortcuts writes them.
- `proactive.brief` (true), `proactive.brief_after` ("06:00"): the morning brief. `jobs.live_approval` (true).
- `voice.tap_to_talk`, `voice.barge_in`, `voice.first_sound`, `voice.backchannels`: rows on the Voice page.
- `ptt_hold_delay_s` (0.2): Shortcuts › Hold before listening.
- `permissions.overrides`: the "Always ask me first for" switches, and voice rules like "ask me first for deletes".
- `tools.always_allow.<tool>`: what you chose "Always allow" for.
- `page_reader.max_chars` (4000), `page_reader.deadline_ms` (400), `proactive.morning_window` (05:00-11:30),
  `proactive.lead_minutes` (2), `proactive.respect_focus_assist` (true), `overlay.scroll_follow` (true),
  `overlay.multi_color` (true), `jobs.connections`, `jobs.cast`, `routines`, `disabled_plugins`, `onboarding_done`.
