# How to talk to me

All the ways to ask Merope something: hold Ctrl, call her by name, type, dictate, highlight.

## Hold Ctrl and talk (push to talk)

Hold **Ctrl** (either Ctrl key) on its own, talk, and let go. I take a screenshot of the monitor your pointer is
on, transcribe what you said with Whisper, and answer out loud while I point and draw.

- Ctrl is also used for shortcuts, so I only start listening after Ctrl has been held alone for a moment
  (0.2 s by default). Ctrl+C, Ctrl+click and quick taps are ignored.
- While you hold it the star breathes with your voice and the notch shows "Listening".
- Esc stops me at any time: speech, drawings and the turn.
- You can change the key and the hold delay.

Where: Settings › Shortcuts › Push to talk [settings/shortcuts]
Where: Settings › Shortcuts › Hold before listening [settings/shortcuts]

## Highlight to ask

Keep holding Ctrl and just move the pointer over what you mean. A gold highlighter trail follows the pointer (it
starts after 8 DIP of movement; no mouse button is needed). When you let go, the strokes are painted onto the
screenshot I see and the text under them is read with UI Automation and sent with your question.
Turn it off with Screen highlight.

Where: Settings › Look & cursor › Cursor › The floating star › Screen highlight [settings/cursor]

## Calling me by name (being built)

<!-- refresh: calling. Builder X is building merope/wake.py, merope/addressee.py and Settings › Voice & listening › Calling.
     Re-check this section against those files when they land. -->
This feature is being built and may not be on your PC yet. When it lands:
- Say "Merope, ..." or "Atlas, ..." without holding a key. A small local listener spots the name; the rest of
  the sentence is transcribed with the large model, so "Merope, what's this button?" works in one breath.
- After the name, that companion keeps listening for follow-ups for a while (default 10 s, extended after each
  reply). "That's all" or "thanks, bye" ends it.
- It tries to ignore speech not meant for us: mentions ("Merope said..."), rehearsing, rhymes, songs, reading
  aloud, calls. Unclear cases get a quick check with the cheapest model.
- "I wasn't talking to you" teaches it; it learns from corrections (data/wake.json).
- Audio is never saved; it pauses during calls, full-screen apps, push to talk, and while we speak.
- Planned settings: on/off, follow-up window length, sensitivity (Relaxed / Balanced / Strict), wake chime,
  pause in calls / full screen, and a "Test: say a name" meter.

Where: Settings › Voice & listening › Calling [settings/calling]

## Typing to me (text mode)

Open the Chat page (in the island or the window), type in the box at the bottom ("Ask Merope…") and press Enter.
Shift+Enter starts a new line; the Send button turns into Stop while I answer.

- **Read answers aloud** (switch under the box, config `chat.read_aloud`, default on): when it's off, typed
  questions are answered in text only, without speech.
- Typed questions still get a screenshot (my own windows are hidden from it) unless screenshots are set to Never
  in Settings › General › Models; the page reader reads the last window that wasn't mine.
- The island's Home tab has "New chat" and the next-step pills; clicking a pill asks it.

Where: Chat › message box [chat]
Where: Island › Chat tab [chat]

## Talking to Atlas, or both of us

- Say "Atlas, ..." to ask Atlas once and switch to him, or "talk to Atlas", "switch to Atlas", "put Atlas on".
- "Let me talk to Merope", "back to Merope" switches back.
- "Both of you" or "you two": I answer and Atlas adds his take.
- In Chat, the Merope | Atlas | Both switcher at the top does the same.
- The tool `talk_to` does it too ("from the next turn").

Where: Chat › Merope | Atlas | Both switcher [chat]
Where: Settings › Voice & listening › Companions › Who you talk to › Answering now [settings/companions]

## Dictation (F8)

Dictation types your words into whatever text field you're in; it is not a question to me.
- Hold **F8**, speak, let go: the cleaned-up text is pasted where your cursor is.
- Double-tap F8 for hands-free; the next press ends it. Esc cancels.
- "Clean up what I say" fixes punctuation and capitals and drops filler words, using your model.
- Your word list helps with names and jargon. The first dictation asks once before it pastes into other apps.

Where: Settings › Voice & listening › Dictation [settings/dictation]

## What I see and send

- A screenshot of the monitor under your pointer, never including my own windows (they are hidden from capture).
- With "Lean", only when your words point at the screen; with "Never", no screenshots.
- The text of the window in front when you ask me to read, summarise, reply, translate or explain, or when text
  is selected (Page reader: Auto / Always / Off).
- Relevant memories and a short profile of you.

Where: Settings › General › Models › Seeing your screen › Screenshots [settings/models]
Where: Settings › Privacy & approvals › What Merope reads › Page reader [settings/privacy]

## Follow-up suggestions

After an answer I may suggest up to three next questions: as pills under the answer in Chat, and as clickable pills
under the notch after spoken answers. Click one to ask it. Turn off with Suggest next steps.

Where: Settings › General › Proactive › Suggest next steps [settings/general]
