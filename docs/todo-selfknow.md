# Self-knowledge docs (builder Y): status

## Done (merope/docs/self/)
who-i-am, how-to-talk (Calling section marked `<!-- refresh: calling -->`), the-island, the-window, settings
(index of every page id + General, Island & window, Models), settings-sound-and-keys (Voice, Companions,
Microphone, Dictation, Shortcuts, Cursor, Calling planned), settings-jobs-and-privacy (Agents, Routines,
Integrations, HeyClicky updates, Privacy & permissions, About), jobs-and-agents, memory-and-learning, permissions,
drawing-and-pointing, integrations, heyclicky-watch, proactive-and-quiet, privacy-and-data.
Convention: `Where: Settings › X › Row [page-id]` lines; [page-id] is an app.open_page id (window pages only).

## Remaining
- privacy-and-data.md: replace the hard-coded `C:\Users\...\merope\data\` path with "data\ inside my folder".
- Write troubleshooting.md, shortcuts-and-voice-commands.md, files-and-architecture.md.
- merope/selfknow.py: BM25 over `##` sections, tool `merope_help {query, topic?, open?}` (safe, result <= 2500
  chars, includes Where lines; `open` calls app.open_page; no open_page tool exists), prompt hint via
  add_prompt_extra, wrap app.jobs.system_prompt per instance to mention docs/self for Merope-code jobs
  (JobManager has add_dirs but no prompt hook). Then add "selfknow" to PLUGINS in main.py (NOT added yet).
- tests/test_selfknow.py (queries, cap, tool registered, every settings id in settings.md as `settings/<id>`).
- Optional Help.qml link.
- Run tests per module: all 14 modules pass at baseline when run one per process; running them all in one
  process segfaults (Qt).

## Gaps found in the app
- README says Right Ctrl and drag with the left button; real default is either Ctrl, highlight needs no button.
- README says keys are in Settings > General (they are in Settings › Shortcuts).
- About › Open log opens data\merope.log if it exists (a stale 1-line file here) instead of the live data\run.log.
- Help guide "Routines" says pause it under Jobs; routines live in Settings › Routines.
- keys_backend lists a "Type to Merope" (text_mode) hotkey that nothing registers.
- CHANGELOG lists Asana as one-click; the catalog leaves it out on purpose.
- main.reload_provider falls back to Local (Ollama) though Claude subscription Sonnet is the advertised default.
- Notch hover can both fan out the dock and open the island (overlap, not verified live).
