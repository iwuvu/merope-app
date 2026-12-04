# Merope

A voice companion for your own PC, named after Merope (23 Tauri), the blue-white star in the Pleiades wrapped in its own nebula. Hold a key and talk: Merope looks at your screen, answers out loud while the model is still writing, and lends the screen its light: a starlight cursor that flies to what it means, ink that draws itself, stardust when it does things. Brand and motion: `BRAND.md`. Plugin API: `PLUGINS.md`.

Its timings and sizes (cursor spring, flights, click rings, notch, dock, snapping rules) were recovered from HeyClicky with REA (`../findings/7-ui-constants.md`). Merope's code, visuals and sounds are its own.

## Run

```powershell
cd %USERPROFILE%\rea-heyclicky\merope
.venv\Scripts\python -m merope.main
```

Using the local model? Start Ollama first. The first turn after it starts takes 15–55 s while the model loads.

New Windows machine: `powershell -ExecutionPolicy Bypass -File scripts\setup_win.ps1` makes `.venv`, installs `requirements.txt` and downloads the Kokoro voice into `models\`. `Merope.exe` (built with `launcher\build.ps1`) is the Windows launcher.

## Run on macOS

macOS 12 or newer, Apple Silicon or Intel.

```bash
cd merope
bash scripts/setup_mac.sh        # Python 3.11+ (Homebrew if needed), .venv, packages, Kokoro voice files
open scripts/run_mac.command     # or double-click it in Finder; it stands in for Merope.exe
```

`setup_mac.sh` finds Python 3.11 or newer (or installs `python@3.12` with Homebrew), creates `.venv`, installs `requirements.txt` (the `sys_platform == "darwin"` lines bring pyobjc and keyring; CUDA, `keyboard` and `comtypes` are skipped) plus `kokoro-onnx`, and downloads `kokoro-v1.0.onnx` and `voices-v1.0.bin` from the kokoro-onnx GitHub release (`model-files-v1.0`).

**Permissions.** Grant these in System Settings › Privacy & Security to the app that starts Merope: **Terminal** when you use `run_mac.command`, **Python** (`.venv/bin/python`) when it starts at login. Quit and restart Merope after granting the first three; macOS applies them only to a new process. Help › Checks shows what is missing and opens the right pane.

| Permission | What needs it |
|---|---|
| Accessibility | drive and `do_app` (mouse, keys), reading controls (page text, snapping, the guard), pasting, the input blocker during a drive |
| Screen Recording | every screenshot; without it the screen comes back blank |
| Input Monitoring | push-to-talk and the other shortcuts, scroll following of marks |
| Microphone | your voice (macOS asks the first time you talk) |

**What differs from Windows**

- Push-to-talk is **Right Option** (config `"hotkey": "right ctrl"` maps to `"mac_ptt_key"`, default `"right option"`; set it to `"fn"`, `"right cmd"`, `"right shift"`…). Shortcuts written as `ctrl+…` mean Command on a Mac. F8 dictation may need Fn+F8 unless the F keys are set to standard function keys.
- Speech-to-text runs faster-whisper on the CPU (int8, the `small` model in auto mode); there is no CUDA on a Mac. Kokoro and Edge voices work as on Windows; without the Kokoro files the fallback is the macOS system voice.
- API keys live in the login Keychain (service "Merope") instead of DPAPI `secrets.bin`. Nothing migrates; enter them again.
- Start at login writes `~/Library/LaunchAgents/com.merope.app.plist` (it takes effect at the next login).
- The shell tool runs zsh. Focus modes and "another app is using the mic" can't be read on macOS, so proactive moments only stay quiet for full-screen apps.
- The overlay sits at screen-saver level on every Space; Merope's windows use `sharingType = none` to stay out of its own screenshots.

**Mac smoke test** (first run, in order)

1. `bash scripts/setup_mac.sh` ends with every import `ok`.
2. `scripts/run_mac.command`: the terminal prints `[mac] permissions: …` and `Ready. Hold [Right Option]…`; macOS shows the Accessibility, Screen Recording and Input Monitoring prompts. Grant them, quit (Ctrl+C), start again; Help › Checks › macOS permissions is green.
3. Overlay: the notch shows at the top of the main display and the star cursor follows the pointer on every Space, including over a full-screen app; clicks pass through it; there is no Dock icon for the overlay process.
4. Push-to-talk: hold Right Option, say "what am I looking at?", let go. Option+letter and Option+click must not start talking. The voice answers (Kokoro), captions show.
5. Drawing: ask "circle the Apple menu" and "draw a chart of 3, 5, 2". The ring lands on the control (Retina and a second monitor if you have one); a card can be dragged and closed with its red dot; scrolling a Safari page moves the marks with it.
6. Drive on Finder: "open Finder and go to Downloads". Each click previews first, your mouse is held back, Esc stops it.
7. Drive on Notes: "make a new note that says hello from Merope". Text lands in the note (paste through the pasteboard; the old clipboard comes back).
8. `do_app` WhatsApp, dry run: "send hi to <a contact> on WhatsApp, dry run". It opens WhatsApp, finds the chat and stops before sending.
9. Browser tool: "open example.com in the browser tool and read the heading" (Chrome, Edge or Brave in /Applications).
10. Settings › General › Start at login on, then off: `~/Library/LaunchAgents/com.merope.app.plist` appears and goes away.

## Using it

| Do this | What happens |
|---|---|
| Hold **Right Ctrl** (Right Option on a Mac), talk, let go, or tap it once and just talk | Merope sees your screen, answers aloud, points and draws |
| Keep holding the talk key and **move the pointer** over something (no mouse button) | Highlighter: your stroke and the text under it go with the question |
| **Ctrl+Alt+Space** (Option+Space on a Mac) in any app | The Ask Merope bar: type a question from anywhere |
| Hold **F8**, talk, let go (double-tap F8 = hands-free) | Dictation: cleaned-up text is pasted into the field you're typing in |
| **Esc** | Stop speaking, erase drawings, stop a drive or a turn |
| Click the **notch** (the small bar at the top) or the tray star | The Merope window: Chat, Jobs, Memory, Settings, Help (Esc hides it) |
| Hover the notch | Dock: recent answers and background jobs fanned out |
| "Do this in the background…" | A background job on your Claude subscription (asks first) |

Keys are configurable in Settings > Shortcuts. The window is hidden from screenshots and recordings unless you turn on "Show in screen recordings" (or set `MEROPE_UI_CAPTURABLE=1`).

## What it can do

- **Answer about your screen** with a screenshot plus, when you ask to read/summarize/reply/translate or have text selected, the page or document text (UI Automation).
- **Point and draw:** rings, boxes, arrows, highlights, labels, sticky notes, clickable buttons, bar/line charts. Marks snap to the real control under them (HeyClicky's rules), so rings hug the actual button.
- **Tools** (the model asks; risky ones show an approval card with Allow / Always allow / Don't allow): run a PowerShell command, read/list/write files (free inside `data/workspace`), type text into the focused app (kept out of clipboard history), copy, open links or files, save/forget/list memories.
- **Drive:** take over mouse and keyboard to reach a goal step by step, showing each click first. Asks first, Esc stops, moving your mouse stops it.
- **Background jobs** via your Claude subscription (Claude Code CLI): states Queued → Working → Needs you → Done/Failed/Stopped in the dock and the Jobs tab; answer a job's question by voice or in the panel; routines on a schedule; optional browser control (Playwright MCP) and your own app connections (MCP servers, tokens stored encrypted).
- **Memory** across sessions (`data/memory.json`, Memory tab).
- **Proactive, quietly:** a morning greeting, meeting countdowns from an ICS calendar link with a Join button; silent during fullscreen apps, presentations, Focus Assist, calls, or when busy.
- **HeyClicky watch:** once a day (and on "Check now" in Settings › HeyClicky updates) Merope reads HeyClicky's Windows changelog and the installed version, tells you what changed in your terms ("This update you seem to care about: …"), says whether Merope already has each item (or may have the bug they fixed), and, only after your yes, asks Atlas to implement one. Optional REA comparison of HeyClicky's changed code (asks first). Reports in `data/heyclicky/reports/`.
- **Polish:** start at sign-in, first-run tour (replay from General), tray menu (open, pause listening, quit), chime cues.

## Models (Models tab)

| Provider | Cost | Notes |
|---|---|---|
| Local (Ollama) | free | `qwen3-vl:8b-instruct`; good at pointing, weak at using tools |
| Claude subscription (Claude Code) | your Pro/Max plan, fixed | 1–2 s to first word; uses tools well; personal use only |
| ChatGPT subscription (Codex CLI) | your ChatGPT plan, fixed | needs `codex` installed and logged in; untested |
| Anthropic API / OpenAI (`gpt-6.1-sol`) / Gemini / OpenRouter / rented GPU | per token or hourly | |

## Tested so far

- All 9 plugins load; the app starts with Whisper on the GPU and the hotkeys bound.
- Full turns with the local model and with Claude Haiku via the subscription; the tool loop works (Haiku saved a memory and used it on the next question).
- Each feature has its own tests (tool argument checks, clipboard round-trip, job runner with one real tiny job, ICS parsing, page reading timings, overlay renders of every star state and mark).
- **Not yet tested live:** drive and dictation on real apps, pasting into apps, approval cards clicked by a person, the tray menu, Playwright browser control.

## Known limits

- Small local models often ignore tools; use the Claude subscription or an API model for tool use and jobs.
- While you highlight, the app under the pointer also receives the drag.
- Apps that draw their own UI (games, Godot) expose no text or controls for reading or snapping.
- Routines only run while Merope is open.

Debug: set `MEROPE_FX_CAPTURABLE=1` to make the overlay visible in screenshots.
