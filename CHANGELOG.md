# What's new in Merope

Plain-language notes on what changed. Newest first. "In progress" items are being built right now and will move into a release when they're done and tested.

---

## v1.7.0 · Dec 4, 2026: She learns, proves her work, and gets her own computers

**New**
- **Learned skills run without the AI.** A task she learned from you replays step by step, checking each step before it acts, and only calls the AI from a step that fails. Faster, cheaper and the same every time.
- **A weekly skill tidy you approve.** She suggests merging look-alike skills, retiring unused ones, repairing a skill that failed twice, and making slow ones faster; you say yes or no to each, on the Memory page or by voice.
- **She offers to learn.** After you take over a task that looks repeatable, she asks once: "Want me to learn that so I can do it next time?"
- **Dictation that fits the field.** Your words are tidied to suit where you're typing (an email, a chat, code or a search box). She never types into or reads password and one-time-code fields, learns your spelling when you fix her words, and shows your words beside the cursor as you speak.
- **Her journal and mood.** She keeps a short private journal of each day (Memory page, or "what did you write in your journal today?") and a quiet mood that follows how the day is going.
- **Jobs prove they're done.** Every job gets a "done when" goal. She only marks it Done when there's proof (a file, a receipt, a link, a quoted line); otherwise it says "Needs a look" with the reason, and you can retry or mark it done yourself.
- **No double sends after a crash.** Every message, post, payment or upload is written down before and after it happens. If she was cut off mid-send, she asks "I may already have sent this, send it again?" instead of repeating it. This covers voice commands too.
- **Loud failures with a fix.** A failed routine, a signed-out helper or a watch that stopped gives one clear card with a Fix button (Sign in, Retry, Pause, Resume), never a silent failure.
- **Skills check themselves.** A learned skill says what to check after it runs; after two failed checks in a row it's benched and she offers to repair it.
- **Agent computers (Linux).** Pair one or more Linux boxes and your sisters do web and research jobs there instead of on your PC. Watch the box's screen or take over for a login, and if a box is down she asks before running the job on this PC.
- **Everything is in the command palette.** Every new feature has an action you can search for, with plain step words in the status pill.

**Fixed**
- A sister's line could crash a whole turn on a missing setting.
- **Bluetooth headsets no longer go silent.** Listening for her name kept your headset's mic open, which switches Bluetooth headsets to call mode and mutes everything else (your videos too). She now never holds a Bluetooth mic open in the background: name listening uses your PC or webcam mic, or pauses with a note if the headset is your only mic.
- **Chat failed with "The filename or extension is too long".** Her instructions outgrew the Windows command-line limit; they now go through a file.
- **A crash about a minute after start.** Two parts of her could open the mic at the same time; one stream was lost and later crashed her. Fixed.
- **Her face showed as grey dots, and windows looked wrong.** The face engine is allowed in the new windows, each view fits its window, the voice orb sits in a dark round frame, and clicking the island or a sister opens the chat.
- **The Mac release failed to sign.** The launcher inside the app is now signed too.

---

## v1.6.4 · Dec 4, 2026: Her own browser, and the Mac knows her name

**New**
- **Her own browser.** Merope browses in her own marked Chrome or Edge window with her own pointer, so your browser, your sign-ins and your mouse stay yours. Sign in once in her window when she asks.
- **Optional Chrome extension.** If you want her in your own browser, the extension keeps her tabs in a cyan "Merope" group, after a one-time pairing code.

**Fixed**
- **Mac: she's "Merope", not "Python 3.12".** macOS lists her by name in Privacy settings. Without Screen Recording she tells you so, opens the setting and offers Quit & Reopen, instead of describing your wallpaper.
- **Mac: Help checks each permission** (Microphone, Screen Recording, Accessibility, Automation, Input Monitoring) with a Fix button.

---

## v1.6.3 · Dec 4, 2026: Merope comes alive

**New**
- **A living face.** Merope is now a small glowing orb with eyes that listens, thinks, talks, hops when she needs you, and ticks when she's done. Her sisters are the same face in their own colours, in a dock under hers (names on hover). It runs in her new window shell, which now ships with her; the old windows stay as a backup.
- **A narrow chat and a voice view.** Messages from each sister carry her face, approvals show as one card (Allow once, Always, Deny), and a soft voice orb moves with her voice and yours.
- **Meeting notes.** "Take notes of this meeting" asks you first, then keeps rolling notes of your mic and the call in your meetings folder. Call her by name for a quiet answer. Esc no longer stops the notes; "stop notes" does.
- **3D models you can handle.** Turn, flick and zoom them, and click a part to have her explain it. Her notes become a card you can drag, pin, copy or save, and it stays with its window.
- **Google Docs and Sheets.** She reads, writes and fills them in with your own Google sign-in, and shows you exactly what she'll write first.
- **She can answer questions about herself** and open the right settings page.

**Safer**
- **Safer updates.** This PC gets new versions first on a beta channel; a bad update rolls itself back; she never restarts during a call, a task or an approval; and a crash sends one line to your phone.
- Risky features can be switched off without a new version.

---

## v1.6.2 · Dec 4, 2026: The sisters work as a team, and she remembers better

**New**
- **Sisters work as a team.** A sister can hand parts of a job to her sisters and finish with all their results. "Make me a team for X" shows a plan you can change, start or undo. Each sister keeps a diary you can open from the dock.
- **Better memory.** A short profile she always knows, plus a dated log she recalls only when it matters. A nightly tidy suggests merges and fixes for you to approve ("walk me through them"), every change can be undone, and you can bring memories over from another assistant.
- **Real photos in answers**, free Wikimedia photos with credit, and a **Replay** button on drawn answers that plays them again in her voice.
- **Opt-in: work inside apps' own pages.** WhatsApp, Teams and Discord can be driven through their own page instead of the screen. Off by default; she asks before reopening an app.

**Safer**
- Text from other people, sites and sisters reaches a sister marked as information, never as orders, with secrets removed.

---

## v1.6.1 · Dec 4, 2026: Simpler, safer, and she knows when to talk

**New**
- **Simpler, like Grok Bot.** Settings are now 8 sections, each row with one plain sentence and the rest under "More options". The tray is short: Ask Merope, your last chats and jobs, Open, Settings, Quit. Permissions are asked only when a feature first needs them, with one reason and a button to the right settings page. Status reads like a person ("Looking around", "Typing", "Waiting for you").
- **Ask Merope bar.** Ctrl+Alt+Space (Option+Space on a Mac) opens a small bar from any app.
- **Tap to talk.** Tap the talk key (or the chat's mic) and she sends when you stop talking. Holding still works.
- **She sounds alive.** A quick "mm" or "okay" in her own voice while she thinks, optional "mhm"s while you talk, and a more natural way of speaking.
- **Smarter routines.** "Every weekday at 8", time zones, one catch-up run after sleep, routines that wake only when a page, file, folder, inbox or command changes, a "Keep running?" question for routines nobody reads, and a short morning "what needs you" brief.
- **Walkthroughs move when you click.** Click where she points and the next step comes by itself.

**Safer**
- She never drives terminals, password managers or system settings; she asks you to do that one step.
- Sign-in, captcha and code screens are handed to you and never sent to the AI.
- If she's going round in circles she stops and asks: "I'll show you", "Try a different way" or "Stop".

---

## v1.6.0 · Dec 4, 2026: Show her once, she learns it; helpers ask while they work

**New**
- **Show her once and she learns it.** Say "watch me" (or "let me show you"), do the task, then say done or press Esc. She writes it up as a skill with blanks for the parts that change, asks before saving, keeps every earlier version so you can roll back, and does it herself next time.
- **Helpers ask while they work.** A sister's risky step now shows its exact command on a card: Allow once, Always, or Deny. No answer in 10 minutes means no. Wiping a drive, formatting, diskpart or deleting system registry keys is never allowed, and a command she can't fully read always asks you.
- **Approve from your phone.** Turn on Settings → Telegram → approvals, and when you're away the card comes to Telegram: reply 1 to allow, 2 to deny.
- **"On it" now, the answer later.** When a sister takes a job you hear a quick "Electra's on the flight prices" and a soft tone. The result comes later as a short aside, and it's never lost, even after a restart.
- **Talk over her and she stops.** Start speaking while she talks and she stops to listen, and knows which part you didn't hear. Settings → Voice → "Stop when I talk over her" (off by itself with Bluetooth hands-free mics).
- **New tones** for task sent, result arriving, needs you, and error.

**Fixed**
- **WhatsApp sends that actually send.** On screen she now presses Enter (never the Send button), closes the reminder popup that stole focus, and only says "sent" when she sees your message in the chat. Each approval works once, for exactly the text you saw. She offers once a day to link WhatsApp, which works far better than the screen.

---

## v1.5.19 · Dec 4, 2026: Take over any task, and she never just stops

**New**
- **Take over during app tasks too.** While Merope works in an app (WhatsApp, files, mail…), grab the mouse or keyboard and she pauses. The border says "You're leading — I'm watching". After you've been still for about 4 seconds, she saves what you showed her and carries on from where you left off. If you opened the right chat yourself, she uses it, remembers the name, and goes on to send (still asking your OK first).
- **"I'll show you" on every question.** When she asks something, you can pick "I'll show you", do it yourself, and she learns from it.

**Fixed**
- **She doesn't give up halfway.** A chat she can't find, several chats that match, or a step she couldn't see now gets a question instead of an end. Only "no" or "stop" ends a task. She never sends a message twice.

---

## v1.5.18 · Dec 4, 2026: Hears you better, free in the cloud

**New**
- **Cloud speech recognition, with a free option.** In Settings → Models → Speech recognition, add a free Groq key from console.groq.com → API Keys. Merope then hears you with Whisper large-v3 in the cloud, the bigger model, which handles names and accents better.
  - ElevenLabs Scribe (your ElevenLabs key) and OpenAI gpt-4o-transcribe also work.
  - If one fails or runs out, the next one is used, and the model on this PC always answers last.
  - Your voice goes to a service only when you've added its key.
- **She hears the names you use.** Names you confirmed before (like Alwarith) and the sisters' names are given to the recogniser as hints. A close miss ("Lwarth") is put back to the right name.

**Fixed**
- **Crash reports.** If Merope ever closes by itself, she now writes where it happened to `data/crash.log`, so the cause can be found and fixed.

---

## v1.5.17 · Dec 4, 2026: "Lwarth" finds الوارث

**Fixed**
- **Names heard without their "A" are found.** Speech-to-text often drops the "A" of "Al" ("Lwarth" for Alwarith). Merope now reads a leading L before a consonant as "Al-". She searches WhatsApp for "الو" instead of just "ل", which matched far too many chats and stalled the search.

---

## v1.5.16 · Dec 4, 2026: The mic comes back on its own

**Fixed**
- **Talking to Merope gave pure silence after earbuds connected.** If your earbuds or mic connected after Merope started, she kept listening to a device list from before. Every recording was silent until you restarted her. Now, when a recording comes back completely silent, she reloads the sound devices and reopens the mic, so your next try works.

---

## v1.5.15 · Dec 4, 2026: Chat with helpers, WhatsApp by link, and she gets better with every task

**New**
- **Helpers in the top-right corner.** Running helpers show as a tidy list: her colour, her name and what she's doing.
  - Click one to see her latest messages and reply to her.
  - If she has a question, answer it with one click.
  - Finished helpers stay a little while, so you can still talk to them.
- **WhatsApp by link, no clicking.** In Settings → Integrations → WhatsApp, press Link WhatsApp. Then on your phone go to WhatsApp → Linked devices → Link a device, and scan the code.
  - From then on, messages and files go straight through WhatsApp.
  - If the link is off, she uses the WhatsApp app on screen as before.
  - She still asks before sending, and asks "Do you mean …?" for names she isn't sure of.
- **She gets faster at tasks she repeats.** Each task climbs from clicking on screen to the app's own controls, then a connector, then a direct API. She asks you once before switching to the faster way, and drops back a level after two failures in a row.
- **She learns from every task and builds on it.**
  - After each task she keeps a few general lessons, like "WhatsApp: Arabic names need an Arabic search". That includes tasks she did herself, tasks done through an API, and steps you showed her by taking over the mouse.
  - Before the next task she reads the lessons that fit, so she starts ahead.
  - Lessons that keep coming up become part of that app's skill.
  - Lessons are kept separately for Windows and for the Mac.
- **She offers to build a faster way.** After a new task done by clicking, she asks once whether to build a faster route: your connected apps, a connector, a website's API, or a recorded click workflow. If you say no, she won't ask about it again for a month.
- **She notices when you've finished or solved something.** She can tell from your words ("done", "got it", "خلصت"), from words on screen like Correct, Sent or Saved, from task results, and from study notes. She logs it and tidies up that task's drawings.

**Better**
- **Tidier drawings.**
  - A walkthrough shows one step at a time and keeps only the small step numbers.
  - An explanation keeps at most 3 beats on screen, or about a third of the screen. Older beats fade away.
- **One flat look.** Bubbles, captions and chat messages are now plain and flat: no glow, no shadow.
- **No suggestions.** She no longer suggests next steps or morning job ideas. You can turn them back on in Settings.

**Not yet tried on a Mac:** the helper chat panel, the WhatsApp link install, reading words on screen to notice when you're done, and the faster-route switch. They're built for the Mac and tested here with stand-ins.

---

## v1.5.14 · Dec 4, 2026: You can see her working, take over and teach her, and she reaches for your apps first

**New**
- **A glowing border while she works.** When Merope uses your computer, a soft border frames the window she's in. A small pill at the top shows the step and "Esc to stop". Works on Windows and Mac.
- **Her cursor says what she's doing,** in a few words ("Searching chats for Alwarith", "Typing the message").
- **Take over and teach her.** Grab the mouse or keyboard any time while she works:
  - She pauses straight away and watches what you do.
  - She carries on from where you left it, 4 seconds after you stop.
  - She remembers the steps you showed her for next time.
  - Password fields are never recorded.
  - Turn it off with `drive.learn_from_takeover: false`.
- **Your connected apps and APIs come first, without you naming them.**
  - For every request she sees which connected tools fit (your MCP connectors, learned website APIs, and app links like WhatsApp or Telegram) and calls them directly instead of clicking around the screen.
  - Searching and reading happen at once. Sending, changing or deleting always asks you first.

**Not yet tried on a Mac:** the border's placement, the take-over watcher and the Mac app links. They're built for the Mac and tested here with stand-ins.

---

## v1.5.13 · Dec 4, 2026: She asks instead of giving up

**New**
- **Merope asks you when she isn't sure, then carries on.** If a name, a choice or a step is unclear, she doesn't drop the task. She shows a small question card and says the question out loud: "Do you mean الوارث?". Answer by clicking a choice, typing, or holding your talk key and saying it ("yes", "the second one", or the right name). She waits as long as you need, and Esc cancels.
- **Names match across Arabic and English.** "Alwarith", "Al Warith" and "alwareth" all find a chat saved as "الوارث". The same goes for Yousef / يوسف and Khalid / خالد. When the match is only by sound, she asks once. After you confirm, she remembers it and doesn't ask again.
- **WhatsApp never just stops on a name.** If she can't find a chat, she asks what it's saved as. If several chats match, she asks which one. She can also search for a name in Arabic letters when you said it in English.

**Better**
- **APIs and the computer's own tools come first.** For a task she now tries, in this order:
  1. a connected app;
  2. a recipe that uses the app's named buttons;
  3. Windows' or macOS's own commands (PowerShell, AppleScript, opening links);
  4. the browser;
  5. clicking on screen.
  Plain shell scripts are the last resort.

---

## v1.5.12 · Dec 4, 2026: Marks land on the words

**New**
- **Merope reads the words on your screen,** using the reader built into Windows (and Apple Vision on a Mac). There's nothing extra to download or sign up for, and nothing leaves your computer. It reads a whole screen in about a fifth of a second.
- **Circles, boxes, highlights, underlines and arrows land on the exact words she names.** She says which words she means, finds them on screen (a misread letter is fine), and fits the mark to their real size. If the same word appears twice, she picks the one nearest to where she was pointing. For a paragraph she names its first and last words and the mark covers the block. This follows Poinky's MarkSnapper.
- If the words aren't on screen, the mark is drawn where she pointed, as before. Turn it off in config with `vision.snap_to_text: false`.

**Note**
- This update installs the screen reader packages on its first start. That takes a few seconds.

## v1.5.11 · Dec 4, 2026: Round ovals that fit

**Changed**
- **Circling something is now one round, hand-scribbled oval sized to the thing.** A button gets a small oval, a long line of text a long thin one, and a block a big one. Before, a circle was sized by the longer side and boxes were rectangles, so marks came out far too big or too small. This works like Poinky's pen.
- **Ovals snap onto what they name.** Merope now says which visible text or control she means ("find"). The oval moves onto the real control with that name, and doesn't if the name doesn't match. This is how HeyClicky snaps to controls.

**Coming next**
- Reading the words on screen (OCR), so ovals also snap onto plain text on web pages and documents, not only controls. This needs a small Windows package that I'm waiting on permission to install.

## v1.5.10 · Dec 4, 2026: Near-black

**Changed**
- **Merope's windows are near-black now, like HeyClicky's,** instead of deep indigo. This applies to the island, the window, Settings, the overlay's bubbles and cards, and the "Connected" page. The starlight accents and the stars stay. This follows Merope's design rule (#09090B / #111113).

## v1.5.9 · Dec 4, 2026: A sister takes notes while you revise

**New**
- **Ask for a note-taker while you study.** Say something like "Asterope, note this revision session with me: the questions, where I fall, and a trick to remember." A sister (Asterope unless you name another) follows along by herself. After every question she notes:
  - the question and its answer,
  - where you slipped,
  - the point to remember, with a trick when there's a good one.
- **Ask her for more any time.** "Note that", "I got this one wrong" or "remember this trick" adds it now. "Screenshot this question" keeps a picture of the question in the note.
- **"We're done"** saves the note and opens it. Notes are kept in Merope's `data
otes` folder, one folder per session. If Merope restarts mid-session, the note carries on.
- This works like HeyClicky's live notes, except the note follows your live conversation instead of a background job.

## v1.5.8 · Dec 4, 2026: ElevenLabs voices, with several accounts

**New**
- **Merope can speak with ElevenLabs.** Go to Settings > Voice > Voice engine > **ElevenLabs**, paste your API key (elevenlabs.io > Developers > API keys), and pick a voice from your account. Clicking a voice plays a short sample. Then restart Merope once to switch engines.
- **Several accounts, so you don't run out.** Paste more than one key, separated by spaces. When one account runs out of characters, the next one speaks. The page shows how many characters you've used across all of them this month.
- **Three models:** Fast (the quickest), Rich, and Expressive. Expressive acts out cues like [laughs] or [whispers].
- **Drawings still land on the word.** ElevenLabs sends the timing of every word, the same as the free voice.
- **She never goes silent.** If every key is out of characters, or you're offline, that line is spoken with the free voice instead.

## v1.5.7 · Dec 4, 2026: No more empty island

**Fixed**
- **The island no longer opens as a big empty box.** Home is now only as tall as what it shows: the greeting, anything running and ideas. With nothing going on, it's a small card.
- **The island is smaller overall.** Chat, Memory, Help and Integrations open narrow (560 wide). Only Settings and Jobs, which have two columns, open wider (720).

## v1.5.6 · Dec 4, 2026: A smaller island

**Changed**
- **The island is compact now, like HeyClicky's.** It has three tabs in its top row: Home, Chat and Settings. The side list of seven tabs is gone. Jobs, Memory, Integrations and Help still open when you need them: from a running job on Home, the Apps button, or the window.
- **Home is quieter.** It shows the greeting, what's running, ideas and the talk hint. The last answer and recent chats are in Chat and the window instead.
- The notch hint now just says "Hold Right Ctrl to talk".

## v1.5.5 · Dec 4, 2026: 3D figures point at their parts

**New**
- **A 3D figure can now light up the part Merope is talking about.** When she says "the aorta", that part glows and the rest of the figure fades back. When she moves on, the highlight moves with her.
- **She can also move the camera onto a part by its name** and zoom in, so you see it up close. You can still drag to turn the figure and scroll to zoom.

## v1.5.4 · Dec 4, 2026: A clean pen

**Changed**
- **Circles, boxes, arrows and highlights look clean now**, on Windows and Mac. One crisp pen line in your overlay colour with a faint shadow, so it reads on light and dark pages. Circles are a smooth hand loop, boxes are a plain outline, arrows are one smooth bend, and highlights are a soft yellow marker with rounded corners. Gone are the glow, the white core, the dashed guides and star corners on boxes, the ragged gold highlight edge, and the different colour for every target. This follows the on-screen pen of Poinky, an open-source Clicky-style Mac app.
- Prefer the old look? Settings > Cursor > **Starlight ink** brings it back.

---

## v1.5.3 · Dec 4, 2026: Drawings land on the word

**Changed**
- **Merope draws each thing the moment she says its word.** Each drawing now names the word it goes with, and her voice reports when every word is spoken. So when she says "the kidney filters blood into the bladder", the kidney appears on "kidney" and the arrow on "bladder", not both at the start of the sentence. Each piece grows until the next named word.
- **Drawings speed up as well as slow down** to fit the words they go with, up to 2.5x faster than her natural pen.
- **A drawing never falls behind her voice.** If earlier pieces are still waiting to be drawn when the next word comes, they hurry so the new one isn't delayed. Before, a big drawing on a short sentence pushed every later drawing further behind.
- A drawing that arrives after its sentence has started is fitted to what's left of the sentence, instead of being drawn all at once.

**Fixed**
- A broken drawing instruction from the model is never read aloud.

Compared with five open-source Clicky-style apps (findings/15): none of them times drawings to the word; the best one, Poinky, times them to the sentence.

---

## v1.5.2 · Dec 4, 2026: Updates with no GitHub key; the white box is gone

**Changed**
- **Merope updates herself with no GitHub account or key.** Every release is also published to a public page, github.com/iwuvu/merope-releases, with the Windows and Mac downloads and a small update package. Every half hour she checks that page, downloads the update, checks it isn't damaged (a damaged download is never installed), and installs it. On a Mac it loads the next time you open her, or right away with Settings > Updates > Restart now.
- The Mac setup window no longer asks for a GitHub key, and Settings > Updates no longer shows one.

**Fixed**
- **A blank white box in the middle of the screen (Windows).** It was Merope's "Sign in to Claude" window: she creates it hidden at startup, and Windows 11 can leave a never-shown window on screen as an empty box. It now waits off-screen until it's needed, like the welcome and permission windows already do.
- **Her cursor and overlay drew nothing since v1.4.9.** A typo made the overlay's paint counter call itself forever, so every paint failed (thousands of errors in the log). Fixed.

---

## v1.5.1 · Dec 4, 2026: Mac push-to-talk keeps listening; a better Settings search

**Fixed (Mac)**
- **Push-to-talk hears you again.** On macOS 26.5, macOS said a held Option key wasn't held, so Merope stopped listening the moment the hold delay ran out. She now trusts the key presses she sees herself, and keeps listening until you let go.
- **The shortcut recorder asks macOS which modifier keys are down,** with their side (Right Option, Left Command), so a held key is never forgotten or left stuck.
- **Mac shortcuts are one key each** (like Right Option or F5), because the Mac key watcher can't watch combinations. Picking a combination, or a key it can't watch, now says so instead of saving a shortcut that never works.
- Settings > Shortcuts knows the Mac names (Option, Command, Control, Fn) when it explains hold-to-talk.

**Changed**
- **Settings search, rebuilt.** It finds settings by any word, inside words and with small typos, ranks the best match first, and lands on the exact row. Plugins can add their own entries with app.add_settings_search. Esc clears the box before it closes the window. Chat search is unchanged.

---

## v1.5.0 · Dec 4, 2026: search Settings and chats; Mac shortcuts record the right keys

**New**
- **Search Settings.** A search box at the top of Settings (Ctrl+F, or ⌘F on a Mac; Esc clears). Type "push", "microphone", "voice", "launch at login" or "github key" and the matching settings show up as you type. Click one (or use the arrow keys and Enter) to open its page, scroll to the setting and flash it.
- **Search chats.** A "Search chats" box above your conversations in the sidebar (Ctrl+F / ⌘F on the Chat page). It searches every message in every conversation; click a result to open that conversation at that message.

**Fixed (Mac)**
- **Settings > Shortcuts records Mac keys correctly.** Right Option now records as Right Option (not plain "alt"), Command as Command, Control as Control, and Option+letter no longer records the accented letter. The key caps show ⌥ Option, ⌘ Command and ⌃ Control instead of Windows names.
- **A recorded push-to-talk key works right away.** Record Right Option and only Right Option starts talking (Left Option doesn't). Every "Hold … to talk" hint (island, welcome tour, notch, Help) shows the live key.
- **The recorder gets your key presses** even when Settings was opened from the island.
- Fixed a layout loop in the chat view that logged warnings.

---

## v1.4.9 · Dec 4, 2026: Mac fixes: no crash typing, windows come to the front, clicks pass through

**Fixed (Mac)**
- **No more crash when typing in her chat.** While you typed, Merope asked macOS which text box had focus. When that box was her own, macOS answered inside her process on a background thread, and that crashed her (SIGSEGV in Qt's accessibility code). She now never asks the accessibility system about herself: when she's the frontmost app, or her own window is under the point, those checks are skipped.
- **Windows opened from the island come to the front.** The old "bring to front" call does nothing on macOS 14 and later, so Settings or chat could open behind the app you were using. Merope now uses the new call and brings every visible window forward.
- **Clicks over other apps and over the island work again.** On a Mac, a window that accepts clicks takes them over its whole frame, including its see-through parts, so clicks in large areas didn't reach the apps below. The notch, task cards and buttons now accept clicks only while the pointer is over their visible shape.
- **Quitting no longer brings the overlay back.** It was restarted up to 3 times while Merope was shutting down. Now an overlay that leaves during shutdown, or quits on purpose, stays closed.
- The overlay's idle line in data/merope-fx.log now lists ticks and paints per window and why the star kept animating, so the remaining idle repaint on the Mac can be traced.

---

## v1.4.8 · Dec 4, 2026: sign in to Claude inside Merope

**Fixed**
- **Claude sign-in finishes now.** Claude Code asks for a code from the browser after you approve, and the old hidden sign-in could never receive it. Merope's own sign-in window now opens the browser, shows a "Paste the code from your browser" field and a Sign in button, checks the result, and shows Claude's own error with Try again if it fails. The code is never saved or logged.
- **Same window everywhere:** the Mac setup window (after installing, before Start Merope), the welcome tour, Settings > Models, and a new "Sign in to Claude again" button when a chat turn fails because the sign-in ended or expired. "Sign in later" always lets Merope start.
- **Terminal as a backup only:** if Claude Code can't start, prints no link, or you click "Use Terminal instead", the same sign-in opens in a Terminal window and Merope moves on as soon as you're signed in. It gives up after 10 minutes with a clear message.
- **Installing over an old copy is a real update.** Both installers read the installed VERSION, say "Updating vA → vB" (and warn before going back to an older one), replace the program code exactly and keep your settings, memory and chats. On Windows, Python packages added by the new version are now installed during the install too (before, an installed-over copy could miss them).

---

## v1.4.7 · Dec 4, 2026: an idle Merope costs nothing

**Fixed**
- **No more Mac-wide lag while she's idle.** Her overlay (the star, the island, the drawing layer) used to repaint 60 to 125 times a second forever, keeping the Mac's window server busy and making clicks slow everywhere. Now it only animates while she talks, points or draws, then rests: idle CPU went from ~2.7% to 0.0% on a Windows test PC (it was ~19% on your Mac), with no repaints at all. The full-screen drawing layer is hidden when nothing is drawn.
- **She no longer relaunches by herself on a Mac.** Her self-update restarted her in the background after every update. On a Mac the new version now loads the next time you open her (or when you say "restart yourself"). Quit stays quit.
- Every 30 s the overlay writes one line to data/merope-fx.log with how many timers run and how much it painted, so a regression shows up.

---

## v1.4.6 · Dec 4, 2026: the Mac app opens again

**Fixed**
- **"The application Merope can't be opened."** Since v1.4.3 the Mac app's launcher and setup script were saved with Windows line endings, which macOS can't run. They're fixed, kept that way by the repository, and every release now checks it before building.

---

## v1.4.5 · Dec 4, 2026: install over, uninstall cleanly

**New**
- **Open a new Merope.app and it installs over the old one.** No deleting first: her code is replaced and your settings, memory, chats, Python and models stay. No "Repair?" question for the same version either.
- **Uninstall Merope** in Settings › General › About (Mac: removes the app, her files, the login item and her permissions; you can keep your chats. Windows: runs the uninstaller). The About row shows the version you're on.

**Fixed**
- **Opening the app no longer brings back the old version.** If she updated on disk but was still running the old code, opening Merope.app restarts her on the new code instead of showing the old window.

---

## v1.4.4 · Dec 4, 2026: ready on the first launch

**New**
- **Permissions first.** On a new device the welcome tour starts by asking for every permission she needs (on a Mac: Accessibility, Screen Recording, Input Monitoring, Microphone), each with a Grant button and an Open Settings button, ticking green as you grant them. When macOS needs a restart to apply one, a Restart Merope button brings you straight back to the same step.
- **Connect your AI.** Next, pick Claude or ChatGPT and sign in. She installs Claude Code (or Codex) if it's missing, opens your browser to log in, and switches to that plan by herself. The "ask her" steps tell you to sign in first instead of failing.
- **Show me.** Tour steps have a Show me button: she really moves the cursor, shows her clicks and draws on your screen, then puts the cursor back. She never clicks or types into your apps during a demo.

**Fixed**
- **Icons on a Mac.** Settings and every page now show their icons on macOS (Microsoft's open Fluent icon font is bundled; Windows keeps its own).
- **Claude Code found after install.** She looks in the usual install folders too, so a fresh Claude Code install works without a restart of your Mac.

---

## v1.4.3 · Dec 3, 2026: steadier on a Mac

**Fixed**
- **No more frozen window while her ears load.** The speech model loads in the background; typing works at once, and holding the talk key says "still loading" until she's ready.
- **No surprise 480 MB download on first start.** The Mac setup now downloads the exact speech model the app uses.
- **Quit means quit.** Quitting from the Dock or the menu is no longer cancelled by the welcome tour or other windows, and a pending update can't bring her back afterwards.
- **The overlay can't trap your mouse.** If the overlay ever stalls, it lets clicks through within about 2 seconds; if it crashes, she restarts it and writes why to data/merope-fx.log.
- **Opened from Downloads?** She now asks you to move her to Applications first, and launch-at-login follows the app if it moves.

---

## v1.4.2 · Dec 3, 2026: the right key on a Mac

**Fixed**
- On a Mac, the tour, the island and Help now say **Right Option** for talking to Merope. Mac keyboards have no Right Ctrl, and Right Option is the key she has always listened for there.

---

## v1.4.1 · Dec 3, 2026: she finds free connectors herself

**New**
- **Free connectors, found by her.** Before clicking through an app, Merope now checks her local list of free connectors (MCP servers) and free public APIs for that app. If a free one that runs on your computer is ready, she asks you once (on the PC or with Allow / Deny on Telegram), adds it, and every job uses it from then on.
- **Ask her yourself:** "find a free connector for Notion" or "is there a free API for weather?", in chat or on Telegram.
- **The list keeps itself fresh.** Once a day, in the background, she refreshes it from the free public lists (awesome-mcp-servers, the official MCP registry, public-apis). Nothing paid, nothing hosted, no sign-up.

**Good to know**
- She only adds connectors that run on your own computer and have a known install command; anything hosted is never added by itself.
- Some connectors need a key or a sign-in for their app; she gives you the page that says how.

---

## v1.4.0 · Dec 3, 2026: she takes the surest route, and shows you every step

**New**
- **The Halo.** A soft light around the window Merope is working in, and a small pill on top showing the route (T1–T4), the step in plain words, and **Esc / Stop**. Risky steps wait for your one-click OK in the pill.
- **Surest route first.** Every task tries the app's API, then an MCP server, then the accessibility tree, and only then vision with the mouse. After she has done something twice the slow way, she offers to save a faster route, and keeps it once you say yes.
- **Checks before and after every click.** Before acting she makes sure the text box has text *and* the button is really Send (not the microphone). After acting she checks the screen actually changed.
- **She yields to you.** If you touch the mouse or keyboard while she's working, she pauses and gives control back. Esc stops her.
- **Command palette** (Ctrl/Cmd+Shift+K) with **Search Free MCPs & APIs**: free local servers and no-key public APIs for any app, with the install command, from a local index refreshed daily.
- **Accessibility driver (munim-computer-use).** She can click and fill controls by name in the background, without taking your mouse. Your per-app allow / ask / block rules apply, and "ask" shows up as a one-click OK in the Halo. Palette: **Run Accessibility Action**.
- **Desktop recorder (OpenAdapt).** Show her a task once. She trims the wasted clicks, finds shortcuts, and saves it as a skill that runs without AI tokens. Palette: **Record Desktop Skill** (run again to stop; Esc throws the recording away).
- **Human-like cursor.** When she does need the mouse, it moves on natural curves, not straight jumps.

**Known gaps**
- On Windows, OpenAdapt's "serve recordings as MCP tools" does not work yet (it needs a Mac/Linux-only module). Merope's own saved skill is used instead.
- The new Halo shell is built and tested but not yet packaged in the downloads; this release's download is still the familiar app plus the new engine underneath.

---

## v1.3.1 · Dec 3, 2026: a steadier island

**Changed**
- The island keeps one size on every tab, so clicking Home, Chat, Jobs or Settings no longer makes it jump.
- Chat in the island sits on the same night sky as the other tabs, with new messages right above the box you type in.

---

## v1.3.0 · Dec 3, 2026: talk to her from your phone, and a guided first start

**New**
- **Telegram.** Talk to Merope from your phone: ask what's on your screen, get a screenshot (`/screen`), give her tasks, and send voice notes. When she needs your OK, you get **Allow / Deny** buttons; the first answer, from your phone or the PC, wins. When a task finishes or needs you, she messages you.
- **A 2-minute setup** in Settings › Telegram: create a bot, paste its token, Connect (she names the bot and sets its menu), then tap Start. Only you get answers.
- **Two computers, one chat.** Put your Windows and Mac Meropes in one group and write "win: …", "mac: …" or "both: …".
- **Manage bots.** Switch to another saved bot, disconnect, reconnect, or forget one. Her memory belongs to Merope, not the bot, so a new bot remembers everything.
- **A guided first start.** When you first say hi, she writes "hi!" next to your cursor and points at your clock, so you see right away how she shows you things. The tour ends with an optional phone setup.
- **Settings › Updates.** Turn automatic updates on or off, check now, add the GitHub key, or **go back** to an earlier version. She keeps her last 5.
- **"I just updated."** After an update she tells you what's new, out loud and on Telegram.
- **The Merope guide** (`docs/GUIDE.md`): install, connecting your Claude account, your first minute, everyday use, the phone, two computers, updates, and fixes.

**Changed**
- Every release keeps its own download page forever; a release is never replaced.

---

## v1.2.0 · Dec 3, 2026: easy setup, and she updates herself

**New**
- **Setup windows, no consoles.** On Windows, `Merope_Setup.exe` installs her and Merope's own setup window does the rest. On a Mac, Merope.app opens a native setup window. Each shows the steps with a progress bar (Python, building blocks, voice, speech recognition, Claude Code), signs you in to Claude in the browser, and asks about starting at login. No Terminal, cmd, admin password or Homebrew.
- **She brings her own Python.** Setup uses uv to fetch Python 3.12 just for Merope, so nothing else on your computer changes.
- **Self-updating.** Every half hour Merope checks GitHub for a newer version. She installs it, adds any new packages, and restarts once you're not talking to her. Running jobs carry on afterwards. You can also say "check for updates". Your data, models and settings are never touched.
- **Mac app in your Library.** Merope.app installs into `~/Library/Application Support/Merope`, so updates never change the app, and macOS keeps her permissions. The Mac setup window has a button for each Privacy setting she needs.

**Changed**
- Signing in to Claude or ChatGPT from Settings › Models opens only your browser, not a console window.
- The Windows installer is now called `Merope_Setup.exe`.

---

## Nov 29, 2026 (late): flat drawings first, guided tours

**New**
- **2D is the default.** Merope explains with flat drawings (graphs, flows, timelines, sketches, labels) on the screen or on a paper card, and uses 3D only when depth helps (molecules, machines, spatial objects).
- **Guided tour.** Ask Merope to walk you through something on screen: numbered steps, "click here, then that", with rings, boxes and labels on the real things. A "Next" button waits for you when you need to act; otherwise the next step follows the speech.

**Fixed**
- The "Connect your Google account" dialog no longer cuts off its buttons in a short window; they stay at the bottom while the steps scroll.
- Drawings never block the mouse: only the notch, the Clear pill and buttons catch clicks (checked on the live overlay).
- Hotkey is Right Ctrl only, so Left Ctrl stays free for shortcuts.

---

## Nov 29, 2026 (night): your own Gmail and apps, neat diagrams, sketch 3D, free 3D models

**New**
- **Your own integrations, with logos.** The Integrations page lists 33 apps by category, each with its real logo. Sign-ins are stored encrypted on this PC for your Windows account, so they work whichever Claude account Merope uses.
  - **Gmail & Google:** Gmail, Calendar and Drive through your own Google app (one-time setup, steps in the dialog). Merope's own connector can search and read mail, write drafts, send drafts when you ask, see and add events, and find and read Drive files.
  - **Email (any provider):** IMAP/SMTP with an app password, for Gmail, Outlook, iCloud or Yahoo.
  - **On this PC:** a folder, an Obsidian vault, a knowledge-graph memory and web-page fetching. The 27 hosted apps (Notion, Linear, GitHub, Atlassian, Stripe, and so on) are still there.
- **Diagrams lay themselves out:**
  - Flowcharts are laid out in layers, so arrows never pass through a box, loops go around the outside, and labels find a clear spot. Text grows or shrinks to fill the card.
  - Graphs get nice axis ranges, margins sized to their numbers, and line labels in their own margin. Long bar names wrap.
  - Timelines keep their labels inside the card.
  - Steps shrink to fit, and name pills keep clear of diagrams.
  - All handwriting uses Patrick Hand, and paper lines are hand-drawn.
- **Sketch 3D, the new default look:** flat pastel shading with hand-drawn ink outlines that waver slightly, cool shadows and flat floor shadows, drawn on the GPU. Add `"hatch": true` for cross-hatching. `"look": "studio"` gives the realistic look.
- **Free 3D models on demand:** about 2,000 CC0 models by Kenney and Quaternius (cars, police car, taxi, trains, boats, trees, food, furniture, people, tents, houses). A figure part `{"model": "taxi"}` downloads once and is drawn in Merope's style.

**Fixed**
- Merope couldn't hear you when Windows had no default microphone (for example, when the Bluetooth headset was off). She now uses any microphone she finds, and says so if there's none.

## Nov 29, 2026: 3D on your graphics card

**New**
- **3D figures are drawn on the GPU** (OpenGL on your NVIDIA card), not the processor:
  - curves are smooth, because figures get up to 90,000 triangles instead of 3,200;
  - parts no longer show through each other, because there's a real depth buffer;
  - parts cast shadows on each other and on the floor;
  - metal reflects a soft studio light, and glass shows what's inside it;
  - edges are smooth (8× antialiasing).
- **Smoother and lighter.** Figures turn at 60 frames a second. A frame takes under 1 ms (the old renderer took 5–9 ms), and Merope still uses less processor time than before.
- **Fallbacks.** If OpenGL can't start, figures use the old renderer automatically. The hand-inked "illustrated" look still uses the old renderer on purpose. Set `MEROPE_3D=cpu` to force the old renderer, or `MEROPE_3D_FPS=30` for a lower frame rate.

## Nov 29, 2026: drawings that explain, and Drive you can't bump

**New**
- **Explaining with a drawing.** When a picture helps, Merope draws on a card (a small window with a grid, dotted or plain board). If she doesn't pick a spot, she puts it on the calmest part of your screen. On the card she can draw:
  - graphs placed by value, with ticks, labelled lines, bars, reference lines and marked points;
  - timelines spaced by date, with labels alternating above and below so they don't collide;
  - flowcharts that lay themselves out;
  - numbered steps, legends, and handwritten notes (Patrick Hand) with a highlighter.

  Everything is drawn stroke by stroke while she says the line it belongs to.
- **Teaching on the real screen.** Names in gel pills that never land on each other, numbered step badges, dashed area frames, curved "then here" arrows, ticks and crosses, strike-throughs, and a spotlight that dims everything except one thing.
- **Drive holds your mouse and keyboard.** While Merope drives, your own input is held back so a nudge can't spoil a click. Esc is the only key that gets through, and it stops the drive. Approval cards still take your clicks. Turn it off with `drive.block_input: false`.

## Nov 29, 2026: Merope does the change herself, and shows you her steps

**New**
- **"Do it" tasks.** When you ask Merope to change, fix, remove or set up something on your PC, she hands it to Claude Code with all its tools (files anywhere in your home folder, commands, reloading apps), not her old four-step tool loop. She makes a plan, backs up config files before editing (`*.merope-bak`), applies the change, and checks that it worked.
- **Task panel on the right edge.** One card per thing Merope or her agents are working on: who · what, a live line, her plan as a checklist, and each step as it runs. A step spins, then gets a green tick, dims and folds away. When the task is done the card turns green, shows the summary, then fades out. "Needs you" cards stay until you answer. Background jobs show here too.
- **Drive can fill in and drag.** New actions: fill a field (click, replace its text, Enter if asked) and drag from one point to another. Drive steps show on the task panel too.
- **Free online voice.** Settings › Voice › Voice engine › "Online (free)": Microsoft Edge neural voices (Ava, Emma, Andrew, Brian, Sonia, Libby, Ryan, Natasha). No account needed. If you're offline she switches to Kokoro by herself. Agents keep their Kokoro voices.

---

## In progress (being built now)

**Coming in the next update**
- **Merope.exe and start at sign-in.** Double-click `Merope.exe` to start her (no console window; it does nothing if she's already running). Launch at login now uses it.
- **Sign in from Settings › Models.** Claude and ChatGPT subscriptions have an Account row showing whether you're signed in, with Sign in / Sign out (your browser opens to sign in). Codex can be installed from there too. New pay-per-token providers: xAI (Grok), Mistral, DeepSeek and Groq.
- **The island.** A HeyClicky-style panel that drops down from the bar at the top of the screen, with tabs for Home, Chat, Jobs, Memory, Integrations, Settings and Help. The full window stays available as an option.
- **Connect apps with one click.** A list of apps (such as Notion, Linear, GitHub and Asana). Click Connect, sign in in your browser, done. Background jobs can then use them.
- **Merope gets to know you.** After conversations she quietly notes lasting facts and preferences (never passwords or similar), learns how you like answers ("shorter", "more detail"), and keeps a short profile you can view, edit or wipe on the Memory page. Includes an optional "tell me about yourself" interview.
- **Agents with names and voices.** Background helpers are named after Merope's sisters in the Pleiades, each with a voice that fits its kind of work: Electra for research, Maia for writing, Atlas for coding and files, Alcyone for planning, and others. They report back in their own voices.
- **Morning task ideas.** Each morning, a few task ideas under the notch with a "Do it" button.
- **Jobs that don't get stuck.** A job that stays silent for 20 minutes is stopped and offers Retry. Long jobs ask "Keep going?" instead of failing.
- **3D drawings.** Merope can draw simple 3D models (atoms, planets, molecules and more) that turn slowly on screen.
- **Drawings follow scrolling.** Rings and arrows stay on what they point at when you scroll the page.
- **Different colours when pointing.** Each thing Merope points at gets its own colour.
- **Clear button.** A small Clear button appears under the notch while something is drawn.
- **Merope and Atlas.** Merope gets a real personality, and her big brother Atlas joins: a man's voice, serious and dry. Switch between them by name ("Atlas, …"). Both hear the whole conversation; the other one may cut in now and then, and they start a chat with you sometimes. "Be quiet for an hour" silences them. They're lighter when you joke and serious when you are.
- **Auto mode.** Merope does most things without asking and only stops for risky ones (deleting things, sending your data somewhere new, payments, security settings), following Claude Code's auto mode guardrails. You can also say "add a job to …" and she starts it herself.
- **HeyClicky update watch.** When HeyClicky releases an update, Merope tells you what changed, points out what you seem to care about, checks whether Merope already has it (or has the bug they fixed), and can build it for you once you say yes.
- **Richer 3D drawings,** matching what HeyClicky's 3D can do (more shapes, materials, motions and labels).

---

## Merope 0.4: smarter answers (Nov 28, 2026)

**New**
- **Next steps after every answer.** Up to three suggested follow-ups appear as buttons under the answer in Chat and under the notch after spoken answers. Click one to ask it. Turn off in Settings › General.
- **Change what it typed.** If Merope typed something into a field, ask "make that shorter" or "warmer" and she edits it in place. She asks first and shows before and after.
- **Drawings kept in chat.** When Merope draws on your screen, a small picture of it is saved in the chat. Click it to see it large.
- **"Not now" on requests.** When Merope asks to drive your mouse, type, or start a job, you can say "Not now (30 min)". She won't ask for that again for half an hour.
- **Job follow-ups include your screen.** When you answer or follow up a background job, it gets a fresh screenshot so it knows what you're looking at.
- **Switch the model by voice.** Say "switch to Haiku", "use Opus" or "use the local model". Ask "which model are you using?" any time.
- **Claude Sonnet on your subscription is the default model.**

**Changed**
- **Hold Ctrl to talk.** Either Ctrl key. Shortcuts like Ctrl+C and quick taps are ignored; Merope only listens when Ctrl is held on its own for a moment.
- **Highlighting needs no mouse button.** Keep holding Ctrl and just move the cursor over what you mean.
- **Spoken answers show as subtitles** at the bottom of the screen, word by word, in a readable font. The bubble beside the cursor is now only for short pointing labels and job updates.
- **Readable text on screen.** Labels and notes use a clear font with an outline; handwriting is optional.

---

## Merope 0.3: the new interface (Nov 28, 2026)

**New**
- **A new Merope window** replaces the old plain panel. Night-sky design, sidebar for Chat, Jobs, Memory, Settings and Help. It opens from the bar at the top of the screen or the tray star.
- **Chat:** your messages and Merope's answers as bubbles, small notes of what she did ("Looked at your screen", "Ran a command"), copy buttons, stop button, saved conversations you can reopen.
- **Help:** "Try saying" examples, your shortcuts, short guided tours ("Show me"), and a troubleshooter that checks your model, microphone, voice, overlay and keys, with fix buttons.
- **Settings pages:** General, Models, Voice (voice picker, speed, captions), Microphone (with a live level test), Dictation (your own word list), Shortcuts (record any key), Cursor (colours), Agents, Routines, Integrations, Privacy & data, About.
- **Welcome tour:** an interactive first-run guide that waits for you to really try each step (talk, highlight, type, dictate). Replay it from Help or the tray.
- **Opening animation:** the window flies out of the notch. If Windows animation effects are off, it fades in instead.
- **Approval cards** redesigned, with "Always allow".

**Fixed**
- Settings and General no longer both edit your keys.
- A page's settings could stop working after the window was reopened.
- A broken page could show the wrong window.

---

## Merope 0.2: the star (Nov 28, 2026)

**New**
- **Merope became a star.** A blue-white sparkle cursor that twinkles, hops when it starts or finishes something, and sprinkles stardust. A night-sky notch at the top, chime sounds, a tray icon.
- **Merope can act on your PC** (always asks first): run commands, read and write files, type into apps, open links, take over the mouse and keyboard to finish a task (press Esc to take back control).
- **Dictation:** hold F8 to type by voice into any app; double-tap for hands-free.
- **Background jobs** on your Claude subscription, routines on a schedule, browser control and app connections for jobs.
- **Memory** across sessions.
- **Reads the page** you're looking at when you ask about it.
- **Morning greeting and meeting countdowns.** Stays quiet during calls, fullscreen apps and Focus Assist.
- **Start at sign-in** option.

**Fixed**
- The Claude subscription model never saw the list of tools, so it couldn't use them.
- The tray "Pause listening" did nothing.

---

## Merope 0.1: first version (Nov 28, 2026)

- Hold a key, talk, and Merope looks at your screen, answers out loud while still thinking, and points or draws on the screen.
- Works with a free local model, your Claude or ChatGPT subscription, or paid APIs.
- Marks snap to the real button under them, so pointing is precise.
- Companion cursor, pointing flights and click rings based on HeyClicky's real timings.
