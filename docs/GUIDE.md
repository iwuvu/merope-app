# The Merope guide

Everything you need, in the order you'll need it. It takes 5 minutes to read and 20 minutes to set up (mostly waiting).

- [1. Install](#1-install)
- [2. Connect your Claude account](#2-connect-your-claude-account)
- [3. Your first minute](#3-your-first-minute)
- [4. Everyday use](#4-everyday-use)
- [5. Talk from your phone (Telegram)](#5-talk-from-your-phone-telegram)
- [6. Two computers, one chat](#6-two-computers-one-chat)
- [7. Updates and older versions](#7-updates-and-older-versions)
- [8. If something's off](#8-if-somethings-off)

---

## 1. Install

| Windows 10/11 | macOS 12+ |
|---|---|
| Run **Merope_Setup.exe** | Unzip **Merope-macOS.zip**, drag **Merope.app** to Applications |
| Merope's setup window opens: click **Install** | Right-click Merope.app › **Open** › **Open** (first time only) |
| Wait 10–20 min (Python, voice, ears, Claude Code) | Merope's setup window opens: click **Install**, then wait 10–20 min |

There's no console or Terminal on either system, and no admin password. Everything goes into Merope's own folder.

> **Updates key (optional, in the setup window).** The repository is private, so a packaged Merope needs a read-only GitHub key to fetch updates. Create a [fine-grained token](https://github.com/settings/personal-access-tokens/new) with Repository access set to *iwuvu/Merope* and Contents set to *Read-only*, then paste it in. You can skip this and add it later in **Settings › Updates**.

## 2. Connect your Claude account

Merope thinks with **your Claude plan** (Pro or Max), through Claude Code. The setup window does this with you:

1. **Claude Code** is installed for you. Otherwise get it from [claude.com/claude-code](https://claude.com/claude-code).
2. Click **Sign in to Claude**. Your browser opens; sign in with the account that has your plan.
3. The window moves on by itself when you're signed in.

To change it later, go to **Settings › Models › Account**: *Sign in* / *Sign out*. That page shows which plan she's using.

**No Claude plan?** Pick another brain in **Settings › Models**: an Anthropic API key, OpenAI, Gemini (it has a free tier), OpenRouter, or Ollama on your own computer.

## 3. Your first minute

When Merope starts for the first time, a short welcome tour opens. Every step can be skipped.

1. **Colour.** Pick your star's colour.
2. **Microphone.** Say a few words; the bars move when she hears you.
3. **Speakers.** She plays a line. If you can't hear it, check your volume or pick another voice in **Settings › Voice**.
4. **Say hi.** Hold **Right Ctrl** (Mac: **Right Option**), say *"hi"*, then let go. Watch the screen: she writes **hi!** and points at your clock. That's how she shows you things.
5. **Show her something.** Hold the key, trace over something with your mouse, and ask about it.
6. **Phone (optional).** Set up Telegram (section 5).

The Mac asks for four permissions the first time: **Microphone, Accessibility, Screen Recording, Input Monitoring**. Allow them, then quit and reopen Merope once.

## 4. Everyday use

| Do this | Like this |
|---|---|
| Ask about the screen | Hold the key: *"what's this error?"*, *"summarize this page"* |
| Get it explained | *"explain how a heart valve works"*: she draws while she talks |
| Have it done | *"rename these files by date"*, *"set up a Python project here"*: she plans, does it, checks, and shows each step on the right |
| Background jobs | *"research the best budget headphones"*: a sister takes it and tells you when she's done |
| Remember | *"remember that I like short answers"* |
| Reminders | *"remind me at 6 to call Mum"* |
| Stop | **Esc** stops anything, including her hands on the mouse |
| Type instead | Open her window (click the star) and type |

**The family.** Merope has six sisters and their father, Atlas. Each has her own skill: Maia writes, Electra researches, Alcyone plans, Taygete shops, Celaeno does data and code, and Asterope does the web. Talk to one by name: *"Electra, find me three papers on…"*.

## 5. Talk from your phone (Telegram)

You can ask what's on your screen, give tasks, and approve her steps from anywhere. Set it up in **Settings › Telegram**; it takes about 2 minutes:

1. **Create a bot.** The button opens @BotFather in Telegram. Send `/newbot`, type any name, then a username ending in `bot`. BotFather replies with a **token** (a long line like `123456:ABC…`). Copy it.
2. **Paste the token** into Merope.
3. **Connect.** Merope checks the token and gives the bot its name, description and menu.
4. **Open the chat** and tap **Start**. This pairs the bot with *you*: nobody else ever gets answers.

Then just write to her:

- *"what's on my screen?"*, or `/screen` for a screenshot
- *"clean up my Downloads folder"*: she starts the task and messages you when it's done
- **voice notes** work too
- when she needs your OK, you get **Allow / Deny** buttons. The first answer, from your phone or the PC, wins.
- `/jobs` shows what she's doing, `/stop` stops it, and `/update` checks for a new version

**Managing bots.** In **Settings › Telegram › Manage** you can:
- **Switch bot**: change to another saved bot. It's the same Merope, with the same memories, in a new chat.
- **Disconnect**: stop listening. **Reconnect** starts again.
- **Forget this bot**: remove its token from this computer. The bot itself stays in Telegram; delete it with `/deletebot` in @BotFather if you like.

Her memory belongs to Merope, not to the bot, so a new bot remembers everything.

## 6. Two computers, one chat

Each computer runs its own Merope, and **each needs its own bot**: Telegram only lets one program read a bot.

1. Set up a bot on each computer (section 5). In **This computer's name**, call them e.g. `win` and `mac`.
2. On one of them, click **Add to a group** and create a group (e.g. *My Meropes*). Do the same from the other computer into the same group.
3. In @BotFather, send `/setprivacy`, pick each bot, and choose **Disable**, so they can read the group.

In the group:

| You write | Who answers |
|---|---|
| `win: what's open?` | only the Windows Merope |
| `mac: play some music` | only the Mac |
| `both: are you awake?` | both |
| a reply to one of their messages | that one |
| anything else | the one you named last |

Each answer starts with 🪟 or 🍎.

## 7. Updates and older versions

- Merope **updates herself** every half hour. She downloads the new version, then restarts when you're not talking to her. Running jobs carry on afterwards.
- After an update she tells you what's new, out loud and on Telegram.
- Say *"check for updates"* or *"update yourself"* at any time.
- **Go back:** **Settings › Updates › Go back**, or say *"go back to the previous version"*. She keeps her last 5 versions on your computer. Automatic updates pause until you say *"update yourself"*.
- Every version ever released stays on the [Releases](https://github.com/iwuvu/Merope/releases) page. Nothing is overwritten.

## 8. If something's off

| Problem | Fix |
|---|---|
| She can't hear me | **Settings › Microphone**: pick your mic. Bluetooth earbuds sound worse while the mic is open; a wired or USB mic is better. |
| I can't hear her | **Settings › Voice**: test the voice, or try the *Online (free)* voices |
| "No model is set up" | **Settings › Models**: sign in to Claude, or add a key |
| Mac: she can't see or click | **System Settings › Privacy & Security**: turn on Merope under Screen Recording / Accessibility / Input Monitoring, then reopen her |
| Telegram doesn't answer | **Settings › Telegram** shows the status. "Another program is reading this bot" means each computer needs its own bot. |
| Updates don't come (installed copy) | **Settings › Updates**: paste the GitHub key, then **Check now** |
| Anything else | **Help › Checks** looks at everything and points at the fix |
