# Self-knowledge docs (builder Y): status

## Done (merope/docs/self/)
who-i-am, how-to-talk (Calling section marked `<!-- refresh: calling -->`), the-island, the-window, settings
(index of every page id + General, Island & window, Models), settings-sound-and-keys (Voice, Companions,
Microphone, Dictation, Shortcuts, Cursor, Calling planned), settings-jobs-and-privacy (Agents, Routines,
Integrations, HeyClicky updates, Privacy & permissions, About), jobs-and-agents, memory-and-learning, permissions,
drawing-and-pointing, integrations, heyclicky-watch, proactive-and-quiet, privacy-and-data.
Convention: `Where: Settings › X › Row [page-id]` lines; [page-id] is an app.open_page id (window pages only).

## Done since (b4/gdocs)
- merope/selfknow.py (BM25 over `##` sections, title bonus; merope_help {query, topic?, open?}, <= 2500 chars with
  Where lines; open -> app.open_page; prompt hint; jobs about Merope get a docs line) and "selfknow" in PLUGINS.
- troubleshooting.md, shortcuts-and-voice-commands.md, files-and-architecture.md; privacy-and-data path fixed; v1.6.0 /
  v1.6.1 features added (watch me, live approvals, Telegram 1/2, Ask bar, tap to talk, routines with watches, morning
  brief, never-list, Docs & Sheets). tests/test_selfknow.py.
- Optional, not done: a Help.qml link to merope_help.

## Gaps found in the app
- (fixed) README said drag with the left button; highlight needs no button. Right Ctrl IS the default
  (config.default.json); "either Ctrl" was only this PC's old config. docs/self now say Right Ctrl.
- (fixed) README: keys are in Settings › Shortcuts.
- (fixed) About › Open log now opens the newest of data\merope.log / data\run.log.
- (fixed) Help guide and doctor: pause routines in Settings › Routines.
- keys_backend lists a "Type to Merope" (text_mode) hotkey that nothing registers.
- CHANGELOG lists Asana as one-click; the catalog leaves it out on purpose.
- main.reload_provider falls back to Local (Ollama) though Claude subscription Sonnet is the advertised default.
- Notch hover can both fan out the dock and open the island (overlap, not verified live).
