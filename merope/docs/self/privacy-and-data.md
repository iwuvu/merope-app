# Privacy and my data

Everything stays on this PC, except what goes to the model you picked with your question.

Where: Settings › Privacy & approvals › What Merope keeps [settings/privacy]

## What leaves the PC

- To the model in Settings › General › Models, with each question: your words, a screenshot (unless Screenshots is Lean or
  Never), page text when the page reader is used, the highlight, relevant memories and a short profile.
- Background jobs run through Claude Code on your plan and can use the web and your connected apps.
- The HeyClicky watch fetches HeyClicky's public changelog page.
- Connected apps: Gmail, Calendar, Drive, Docs and Sheets go straight from this PC to Google with your own sign-in;
  other apps to their own servers. Only what a tool call needs is sent.
- Telegram (when you set it up): your messages, my replies, /screen screenshots and approval questions.
- Cloud speech recognition and ElevenLabs only when you added their keys.
- Speech recognition (Whisper) and my voice (Kokoro or Windows) run locally. Microphone tests are never saved.
- My windows are hidden from screenshots and recordings (also from my own screenshots) unless you turn on
  "Show in screen recordings".

## The data folder

Where: Settings › Privacy & approvals › What Merope keeps › Data folder [settings/privacy]

data\ inside my folder (data/ on a Mac; open it with **Open**, or Help › Open the data folder):

| File or folder | What's in it |
|---|---|
| run.log | the console log of the running app (when started from a terminal with output saved there) |
| crash.log, merope-fx.log | where a crash happened; the overlay's log |
| merope.log | the log when I start at sign-in (Launch at login) |
| chats\<id>.json | saved conversations (Chat history) |
| memory.json | memories |
| style.json, learn.json | answer style; recent exchanges, recently learned, profile edits |
| jobs\jobs.json, jobs\<id>\ | job records; each job's folder (output\, .merope\ logs) |
| jobs\learned.json, jobs\mcp.json | how-tos learned by jobs; the MCP server list for job runs |
| proactive.json | greeting state, meeting cache, today's task ideas |
| companions.json | quiet mode |
| permissions\audit.json | "What Merope did on her own" (last 100) |
| backups\<time>\ | copies of files I replaced or deleted (7 days) |
| heyclicky\ | changelog snapshot, state, reports, code inventories |
| workspace\ | my own scratch folder; relative paths in my file tools land here |
| ui.json | window size and place |
| integrations_catalog.json | optional extra apps for the Integrations list |
| wake.json | (calling) learned corrections and loudness baseline |
| skills\, demos\ | learned skills (with earlier versions) and recorded "watch me" / take-over demonstrations |
| pending\ | results and "save this skill?" questions not delivered yet (kept across restarts) |
| permits\ | one-use approvals for sends and Google Docs/Sheets changes (private; expire after 15 minutes) |
| jobs\approval_rules.json | "Always" answers you gave a helper on a live approval card |
| knowhow\, notes\ | lessons per app; revision-session notes |
| telegram\, voice_cache\ | recent Telegram exchanges; my cached "mm" / "okay" clips |

Outside data\: config.json (all settings, in my folder) and secrets.bin (API keys and app tokens, encrypted with
Windows DPAPI so only your Windows account can read them; on a Mac they are in your login Keychain).

## Deleting things

- Chat history: Settings › Privacy & approvals › Chat history › **Clear history** → **Delete**.
- Memories, profile and style: Memory › **Forget everything**; single memories with Forget.
- The audit list: **Clear list**. Backups delete themselves after 7 days.
- "Always allow" choices: **Ask again** / **Ask for all**.
- App connections: Disconnect in Integrations (removes tokens too).

## Secrets

I never learn passwords, card numbers, API keys or government ids as memories, I refuse to type into password or
card-code fields, and cards about passwords and keys never offer "Always allow".
