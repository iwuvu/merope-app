# Troubleshooting

When something about me doesn't work, start with Help › Troubleshooting › **Run checks**: one row per check, each
with a fix button. The sections below are the common problems, what causes them and the fix. My log is
data\run.log (or data\merope.log when I started at sign-in); About › Open log opens it.

Where: Help › Troubleshooting › Run checks [help]
Where: Settings › About [settings/about]

## She doesn't hear me (the talk key does nothing)

- Listening is paused: the tray says "Pause listening" is on, or Settings › General › Pause listening. Turn it off.
- The key is held together with another key (Ctrl+C), or let go too early. Hold the talk key alone for a moment
  (0.2 s, Settings › Shortcuts › Hold before listening), or tap it once (tap to talk) and talk.
- Mac: Input Monitoring is missing, so macOS hides key presses from me. I show a card with a button to the right
  page of System Settings; allow Merope (or the Python that runs her), then restart me.
- Another app grabs the same key. Pick a different one in Settings › Shortcuts › Push to talk (on a Mac a single
  key such as Right Option).

Where: Settings › Shortcuts › Push to talk [settings/shortcuts]

## She hears me wrong, or hears nothing

- The wrong microphone: Settings › Voice & listening › Microphone, pick it and watch the live test bar move.
- Windows privacy blocks the mic: Settings › Privacy & security › Microphone › let desktop apps use it. Mac: the
  microphone card's button opens the right page.
- Names and accents: add a free Groq key in Settings › General › Models › Speech recognition (Whisper large-v3 in
  the cloud), or pick a bigger local model (restart needed). Names you confirmed before are given to the recogniser.
- Tap to talk stops too early or too late: it sends after about 1.6 s of quiet; holding the key is the fallback.

Where: Settings › Voice & listening › Microphone [settings/microphone]
Where: Settings › General › Models › Speech recognition [settings/models]

## She doesn't speak, or the voice sounds wrong

- Kokoro's voice files are missing: Settings › Voice & listening › Voice › Voice engine shows it; the Windows voice
  works without them. ElevenLabs keys that ran out are skipped for 6 hours, then Edge, then Kokoro speak.
- Sound goes to the wrong device: pick the speaker in Settings › Voice & listening › Voice.
- She stops mid-sentence: "Stop when I talk over her" is on and the mic hears the speakers. Use headphones or turn
  it off (it is off by itself with Bluetooth hands-free mics).

Where: Settings › Voice & listening › Voice [settings/voice]

## "You're on the desktop wallpaper" (Mac) or she can't see the screen

macOS gives an app without Screen Recording permission screenshots of only the wallpaper and the menu bar. Allow
Screen Recording for Merope (or the Python that runs her) in System Settings › Privacy & Security › Screen
Recording, then restart me. On Windows, Screenshots set to Never (Settings › General › Models) also means I can't
see.

## She can't click or type for me

- Mac: Accessibility permission is missing; the card's button opens the right page.
- The app is on the never-list (terminals, script editors, password managers, system settings, my own window): I
  hand that step to you with a "Your turn" card on purpose.
- A sign-in, captcha or verification code screen: also handed to you; I carry on once it's gone.
- I'm going round in circles: after 3 identical tries I stop and ask "I'll show you", "Try a different way" or
  "Stop".
- Permission mode Ask first means a card before every drive. Settings › Privacy & approvals.

Where: Settings › Privacy & approvals [settings/privacy]

## A job or routine didn't start or got stuck

- Claude Code isn't installed or signed in: Settings › Helpers & routines › Agents shows "Not found". Install it,
  sign in with your Claude plan, restart me.
- It waits for your OK: a live approval card ("Maia wants to use …") is open, maybe behind a window, or on your
  phone. No answer in 10 minutes means no.
- A routine is Off, paused after 3 failures, paused because nobody opened its last 3 results ("Keep running?"), or
  its watch saw nothing new. Settings › Helpers & routines › Routines shows which.
- Details of a failed job: open it in Jobs; its folder has .merope\stderr-1.txt.

Where: Jobs [jobs]
Where: Settings › Helpers & routines › Routines [settings/routines]

## An app connection fails

- **Needs sign-in**, **Token expired** or **Sign in again for Docs & Sheets**: press **Sign in again** on its row.
- Google says an API "has not been used" or "is disabled": enable that API (Gmail, Calendar, Drive, Docs, Sheets)
  in your own Google Cloud project, then try again.
- Google sign-in stops after 7 days: your OAuth consent screen is still in Testing; set it to In production.
- A Docs or Sheets change says "Nothing was written": each change needs your OK for exactly that content, once.
  Jobs running with "Background jobs get full access too" can't write to Docs or Sheets, because nobody approves.

Where: Settings › Connections › Integrations [settings/integrations]

## Telegram doesn't answer

The bot is paired with one Telegram account only (the one that pressed Start); others are ignored. Check Settings ›
Connections › Telegram: the status line, the active bot, and that I'm running on the PC (the bot is read from this
computer). Approvals reach the phone only when "Approve helpers from my phone when I'm away" is on.

Where: Settings › Connections › Telegram [settings/telegram]

## She is slow, or uses CPU when idle

- The first answer after a model switch starts a new Claude Code process (about a second).
- Screenshots Full sends a picture with every question; Lean sends one only when your words point at the screen.
- Reduce motion (Settings › General) lowers animation work. Idle CPU should be about 0%; if not, the "by source"
  lines in data\merope-fx.log say what keeps painting.

Where: Settings › General [settings/general]

## Reporting a bug

Help › Something not right › **Report a bug** copies the end of my log and the versions. A crash writes where it
happened to data\crash.log.

Where: Help › Something not right [help]
