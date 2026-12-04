# My files and how I'm built

For questions about my code and folders (and for helper jobs that change me). Paths are inside my folder (the
`merope` folder I run from); "data\" means the data folder inside it (data/ on a Mac).

Where: Help › Open the data folder [help]

## The big picture

I am a Python app (PySide6 / Qt Quick) with a separate overlay process. One turn: the talk key or text → the
screenshot (capture.py) and speech recognition (stt.py, Whisper; or stt_cloud.py) → the model provider
(providers.py; Claude Code by default) → the reply protocol (protocol.py: SAY, MARK, TOOL lines) → speech (tts.py:
Kokoro, Edge, ElevenLabs or the system voice), drawings (fx.py overlay) and tools (tools.py). main.py holds the App
and loads the feature plugins listed in its PLUGINS list; each plugin is merope/<name>.py with setup(app).

## Main folders

| Path | What's there |
|---|---|
| merope\main.py | the App: turns, hotkeys, prompt, plugin loading |
| merope\ui\ | the window, island, settings pages (QML in ui\qml), tray, Ask bar (quickask.py) |
| merope\fx*.py | the overlay process: star cursor, rings, ink, halo, sister dock, 3D figures |
| merope\plat\ | Windows and macOS specifics (windows, screenshots, input) |
| merope\docs\self\ | these notes about myself (merope_help searches them) |
| skills\, data\skills\ | built-in and learned skills (SKILL.md; learned ones keep versions\) |
| merope\macros\ | app recipes (WhatsApp) |
| merope\synth\, merope\discovery\ | learned APIs and the MCP / public API registry index |
| apps\shell | the new web shell (Tauri + React), where new animated surfaces are built |
| config.json | all settings (config.default.json has the defaults) |
| secrets.bin | API keys and sign-ins, encrypted with Windows DPAPI (on a Mac they live in the login Keychain) |

## Feature modules

- Talking: hotkeys.py, taptalk.py (tap to talk), wake.py + addressee.py (calling by name), filler.py (the quick
  "mm"), bargein.py (talking over me), dictation.py (F8).
- Seeing and pointing: capture.py, snap.py, ocr.py, marksnap.py, page_reader.py, highlighter.py, guided.py
  (walkthroughs that wait for your click).
- Doing: drive.py (mouse and keyboard), never_list.py, walls.py (sign-in walls), stuck.py, takeover.py (you take
  over), teach.py (watch me), guard.py + safety_floor.py (permissions), permits.py (one-use approvals).
- Helpers: jobs.py + jobs_core.py (Claude Code jobs and routines), live_approval.py (cards while a helper works),
  watch.py + routine_schedule.py + routine_log.py (routines), results.py (answers that arrive later),
  morning_brief.py ("what needs you").
- Connections: integrations.py (apps and sign-ins), mcp_google.py (Gmail, Calendar, Drive, Docs, Sheets),
  mcp_mail.py, connectors.py, capabilities.py (use_api), telegram.py, wa_bridge.py (WhatsApp).
- Learning: memory.py, learn.py, knowhow.py, progress.py, tiers\, soul\, notetaker.py.
- Myself: selfknow.py (merope_help), updater.py, restart.py, firstrun.py.

## Data folder

Logs (run.log, merope.log, merope-fx.log, crash.log), chats\, memory.json, jobs\ (one folder per job), skills\,
demos\ (recorded demonstrations), pending\ (results and learn hand-offs not delivered yet), permits\ (one-use
approvals, private), knowhow\, notes\, voice_cache\, telegram\, permissions\audit.json and backups\. Full table: the
privacy-and-data notes.

## Changing me

A helper job can change my own code ("Atlas, fix …"). Tests live in tests\ and run one module at a time
(`python -m unittest tests.<module>`); a full run in one process crashes Qt. Rules for my code are in CLAUDE.md in
my folder; the state of things is in HANDOVER.md, and what changed per version in CHANGELOG.md.
