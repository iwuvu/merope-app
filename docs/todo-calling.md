# Calling by name (builder X): status

`wake.enabled` defaults to **False** (wake.DEFAULTS) until the listener is verified live. Ctrl push-to-talk is
unchanged; with name listening off, Recorder opens its own stream exactly as before.

## Done
- `merope/audio.py`: `InputHub` (one shared 16 kHz stream, 512-sample blocks), `set_shared/shared`; `Recorder.start`
  reads the hub via `_HubTap` when one is running for the same device (`_stream` stays truthy while recording).
- `merope/tts.py`: `Speaker.playing`, `last_end`, `recent` (echo guard).
- `merope/addressee.py`: NameMatcher (exact + fuzzy/phonetic, "at last" -> Atlas only at the start/end with a pause),
  rhyme/couplet/metre/repetition (espeak via kokoro tokenizer), pitch track + held-note (sung) detection, loudness
  vs baseline, request shape, vocative vs mention, `Judge` (sigmoid score, Relaxed/Balanced/Strict, ambiguous
  zone -> model call with 1.5 s timeout = not addressed), `WakeStore` (data/wake.json, text only), corrections.
- `merope/wake.py`: Silero VAD (faster-whisper's bundled ONNX, onnxruntime already installed: no new pip
  packages), energy-gated Segmenter, Spotter (small.en/small GPU, base.en CPU), Listener (window, hail, echo/PTT/
  TTS/call/fullscreen/quiet pauses, "that's all", "stop listening for an hour", corrections, test mode), fx op
  `wake`, tray `tray_wake`, plugin setup/shutdown, Settings page registration.
- `merope/main.py`: "wake" in PLUGINS; `App.voice_turn(text, started, stt_s)` -> `_from_audio(..., text=)` (same
  path as a PTT recording).
- `merope/fx.py` (notch only + tray): mic dot, listening glow in companion colour, "Listen for names" tray item.
  `merope/fx_audio.py`: earcon "wake".
- Settings > Calling: `merope/ui/qml/settings/Calling.qml` + `merope/ui/calling_backend.py`; preview registers it
  (`merope/ui/preview.py::_preview_wake`). Screenshot checked: data/ui-shots/X/settings-calling-tall.png.
- Probe measurements: VAD 0.06 ms/frame; small model on GPU ~100 ms per segment.

## Remaining
- Fixed on b2/voice2 (Dec 4): `state()` reads the live `pause_reason()`, `_start_turn(key=)` opens the window for the
  verdict's name, a rhyme that picks up the previous segment's line end counts as a verse ("across"), a negative
  correction lifts the threshold by 0.06; test prints never crash a cp1252 console. `test_wake` in the worktree: 22 run,
  all pass (Kokoro clip tests skip without models/). Old notes:
- `tests/test_wake.py`: 29 tests, last run 24 pass / 5 fail. Open failures:
  - test_call_suppresses: the notch "on" flag is not re-sent after poll_context sets on_call (reason only
    updates in `_frame`; make `state()` use `pause_reason()` / ctx_reason).
  - test_other_name_switches_companion: `_start_turn` keeps the old window_key; open the window with the
    verdict key (pass key into `_start_turn`).
  - `Judge`: couplet penalty did not fire in `test_rhyme_across_segments` (score 0.69) and the correction test's
    borderline case stayed addressed after 3 negatives (offset step 0.04 too small vs zone) — tune.
  - Kokoro verse clip: whisper merges lines into one segment ("Atlas, Atlas. Strong and tall. Hold the sky...")
    and it was addressed: needs the rhyme check to fire on that text (period-split phrases) — check rhyme keys.
- Measure end-of-speech -> turn latency with large-v3-turbo as `full` (test_latency uses the small model).
- Run the full suite (`python -m unittest discover -s tests`), esp. test_ui_settings page order (Calling after
  Microphone) and test_companions.
- PLUGINS.md / README / CHANGELOG sections not written yet.
- Live check with the user, then flip `wake.enabled` default to True.
- Gaps: no barge-in while TTS speaks; no second-speaker detection; mood hook not used.
