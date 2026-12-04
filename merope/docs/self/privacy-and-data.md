# Privacy and my data

Everything stays on this PC, except what goes to the model you picked with your question.

Where: Settings › Privacy & approvals › What Merope keeps [settings/privacy]

## What leaves the PC

- To the model in Settings › General › Models, with each question: your words, a screenshot (unless Screenshots is Lean or
  Never), page text when the page reader is used, the highlight, relevant memories and a short profile.
- Background jobs run through Claude Code on your plan and can use the web and your connected apps.
- The HeyClicky watch fetches HeyClicky's public changelog page.
- Speech recognition (Whisper) and my voice (Kokoro or Windows) run locally. Microphone tests are never saved.
- My windows are hidden from screenshots and recordings (also from my own screenshots) unless you turn on
  "Show in screen recordings".

## The data folder

Where: Settings › Privacy & approvals › What Merope keeps › Data folder [settings/privacy]

`%USERPROFILE%\rea-heyclicky\merope\data\` (open it with **Open**, or Help › Open the data folder):

| File or folder | What's in it |
|---|---|
| run.log | the console log of the running app (when started from a terminal with output saved there) |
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
| wake.json | (calling, when it lands) learned corrections and loudness baseline |

Outside data\: config.json (all settings, in my folder) and secrets.bin (API keys and app tokens, encrypted with
Windows DPAPI so only your Windows account can read them).

## Deleting things

- Chat history: Settings › Privacy & approvals › Chat history › **Clear history** → **Delete**.
- Memories, profile and style: Memory › **Forget everything**; single memories with Forget.
- The audit list: **Clear list**. Backups delete themselves after 7 days.
- "Always allow" choices: **Ask again** / **Ask for all**.
- App connections: Disconnect in Integrations (removes tokens too).

## Secrets

I never learn passwords, card numbers, API keys or government ids as memories, I refuse to type into password or
card-code fields, and cards about passwords and keys never offer "Always allow".
