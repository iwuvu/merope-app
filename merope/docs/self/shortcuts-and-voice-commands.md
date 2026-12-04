# Shortcuts and voice commands

Every key you can press and the things you can say to make me do something specific. Keys are changed in Settings
› Shortcuts (click the key, press the new one, let go; on a Mac a shortcut is a single key).

Where: Settings › Shortcuts [settings/shortcuts]

## Keys

| What | Windows default | Mac default | Config |
|---|---|---|---|
| Talk: hold, talk, let go; or tap once to start and once to send | Right Ctrl | Right Option | `hotkeys.push_to_talk` (Mac: `mac_ptt_key`) |
| Highlight to ask: keep holding the talk key and move the pointer | same key | same key | Settings › Cursor › Screen highlight |
| Stop: speech, drawings and the turn; also ends "watch me" | Esc | Esc | `hotkeys.stop` |
| Ask Merope bar, from any app | Ctrl+Alt+Space | Option+Space | `hotkeys.quick_ask` |
| Dictation: type by voice into any text field | F8 | F8 | `hotkeys.dictation` |
| Settings, in my window | Ctrl+, | Command+, | |

Hold before listening (0.1 to 0.6 s, default 0.2) is how long the talk key must be held alone before I listen, so
Ctrl+C and Ctrl+click never start me. Tap to talk is Settings › Voice & listening › Voice › Tap to talk (on by
default): a quick tap starts listening and I send when you stop talking (about 1.6 s of quiet) or tap again.

Where: Settings › Shortcuts › Push to talk [settings/shortcuts]
Where: Settings › Voice & listening › Voice › Tap to talk [settings/voice]

## Talking to me and Atlas

- "Merope, …" or "Atlas, …" without a key, when Calling is on.
- "Talk to Atlas", "switch to Atlas", "let me talk to Merope", "both of you".
- "That's all" / "thanks, bye" ends a called conversation.

Where: Settings › Voice & listening › Calling [settings/calling]

## Teaching and doing

- "Watch me" / "let me show you" / "learn this": I record what you do; say "done" or press Esc. I write it up as a
  skill and ask before saving.
- "Learn what I just showed you": turns the last take-over demo into a skill.
- "I'll show you" (on any question card): you do the step, I watch and carry on.
- "Do it for me", "click …", "type …": I drive the mouse and keyboard; grab the mouse to take over.
- "Show me how to …": a walkthrough; click where I point and the next step comes by itself. "Next" also works.

## Jobs, routines and results

- "Have Electra research …", "start a job to …", "ask Maia to write …": a background job.
- "How's the job going?", "keep going", "retry the job", "stop the job", "open the job's output".
- "Every weekday at 8, …", "every 3 hours, …", "when this page changes, tell me", "watch my inbox for mail from
  …": a routine (I ask once).

## Models and permissions

- "Switch to Haiku", "use Opus", "use the local model", "which model are you using?".
- "You can just do it" / "stop asking" → Auto. "Always ask me first" → Ask first. "Give yourself full access" →
  Full access (after a warning card). "Ask me first for deletes", "back to normal for deletes".

## Quiet, memory and style

- "Be quiet for an hour", "quiet until tomorrow", "you can talk again".
- "Remember that …", "forget that …", "what do you remember about me?".
- "From now on keep it short", "talk slower", "don't use bullet points".
- "Note this revision session" starts notes; "stop notes" ends and opens them.

## Help about me

- "Where is the … setting?", "how do I …?", "why doesn't … work?": I look it up in these docs (merope_help) and can
  open the page for you ("open it").
