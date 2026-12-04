# The notch and the island

The notch is the small night bar at the top of the screen. The island is the panel that drops down from it.

## The notch

A 60 x 8 night bar centred at the top of the monitor. It shows my state: idle, listening (a soft glow), thinking
(my six sisters circle me), speaking, error. While a job works, the idle bar shows a green working sweep.

- **Click** the notch (or the tray star): opens the island (default) or the full window, depending on
  "Clicking the notch or the tray star opens". A second click folds the island again.
- **Rest the pointer** on it for 0.45 s: the island opens without taking focus, and folds 0.35 s after the
  pointer leaves (a held mouse button keeps it open). Turn this off with "Open the island when the pointer rests
  on the notch".
- **The dock**: when the pointer is over the notch and there are cards, recent answer cards and job cards fan
  out under it. Clicking an answer card opens Chat; clicking a job card opens Jobs with that job selected.
- **Clear pill**: a small "Clear" pill under the notch, shown only while something is drawn (hidden while the dock
  is open). Click it to erase every mark.
- **Next-step pills**: after a spoken answer, up to three follow-up questions appear as pills under the notch.
- Captions of what I say appear at the bottom of the screen, not at the notch.

Where: Settings › Look & cursor › Island & window › The notch [settings/appearance]

## The tray star

The star icon in the tray (the menu bar on a Mac). Left-click opens me (island or window). The menu is short:
**Ask Merope…** (the floating ask bar, with its shortcut), up to 5 **recent chats and jobs** (a dot when one has
something new for you, "working…" while a helper works on it; click one to open it), **Open Merope**,
**Settings…** and **Quit**. Pause listening is in Settings › General › Startup, Listen for names in
Settings › Voice & listening › Calling, Help in the window's sidebar, and the tour in Help or Settings › General.

## The island

A 536-wide night panel hanging from the notch, with a capsule tab bar. Left tabs: **Home** (the star),
**Chat**, **Jobs**, **Memory**, **Integrations**. Then the **model pill**. Right tabs: **Settings**, **Help**.
At the far right, **Open in a window** folds the island into the full Merope window (with the droplet flight).

- It closes on Esc, a click elsewhere, when another window takes focus, or a second notch click.
- It remembers the last tab for about 90 s.
- Chat, Jobs, Memory, Settings and Help are the same pages as in the window (see the-window).
- While the island is open, opening a page (for example "settings/voice") shows it in the island: the Settings
  tab on that sub-page ("settings/integrations" goes to the Integrations tab). When it is closed, a page opened
  by me or a plugin opens in the full window instead; a notch or tray click opens the island.

Where: Island (the window page closest to it is Chat) [chat]

## Home tab

What's happening now:
- A greeting (Good morning / afternoon / evening) and a status line: "Listening…", "Thinking…", "2 jobs running ·
  1 needs you", "Listening is paused", or "Hold Ctrl to talk, or type to me".
- **Running now**: up to 3 live jobs with their agent and state; click one to open it in Jobs.
- **Up next**: today's task ideas ("Electra could …") with a **Do it** button, and next-step pills from the last
  answer (click to ask).
- **Last answer**: your last question and my answer; click to open Chat.
- **Recent chats**: the last 3 conversations; click to reopen one in Chat.
- When nothing is going on: "Nothing running. Ask me anything, or start a job." with buttons **New chat**,
  **Start a job** (opens Jobs with the new-job form; only when jobs are available) and **Open window**.
- At the bottom: a "Hold Ctrl to talk" hint (or "Listening paused") and the **Apps pill** ("Connect apps" or
  "3 connected"), which opens the Integrations tab.

Where: Island › Home tab [chat]

## Model pill

The pill in the middle of the tab bar shows the model answering now ("Sonnet", "Haiku", "qwen3-vl:8b-instruct").
Click it for a menu: the Claude subscription models (Haiku, Sonnet, Opus) and the other providers you have set up,
with a check on the current one. Picking one switches at once (a toast says "Using Sonnet"). **All models…**
opens Settings › General › Models.

When listening is paused the pill says **Paused**; clicking it resumes listening.

Where: Island › model pill (in the window: Settings › General › Models) [settings/models]

## Integrations tab

"Connect your apps": search, CONNECTED apps with status chips (Connected, Needs sign-in, Token expired, Error)
and AVAILABLE apps as tiles. Click a tile to sign in in your browser. The same list is at the top of
Settings › Connections › Integrations, where custom connectors live too.

Where: Island › Integrations tab [settings/integrations]
