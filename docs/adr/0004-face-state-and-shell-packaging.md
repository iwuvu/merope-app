# ADR-004: One face state over the Orchestrator, and the web shell in every release

- **Status:** Accepted, 2026-12-04
- **Law:** `merope/CLAUDE.md` §5 (typed IPC contract), §7 (the Alive UI law)
- **Builds on:** ADR-001 (three processes: Tauri shell, Python orchestrator, Rust motor)
- **Contract:** `protocol/merope-rpc.schema.json` (x-protocol-version 1.1.0): `e.face.state`, `e.chat.message`,
  `e.approval.request`, `e.approval.closed`, `p.approval.answer`, `p.ask.send`, `p.face.hello`.
  (The brief called this "ADR-003"; that number was already taken by the WhatsApp ADR.)

## Context
§7 says every surface shows Merope's state through motion, from real signals, with one state machine. The new
alive surfaces (island, Ask bar, chat, voice orb) are built in the web shell `apps/shell`. Until now the shell
only ran beside a separate orchestrator process and never shipped in a release; the QML app held all the signals.

## Decision
1. **Merope hosts the shell.** `merope/web_shell.py` (a plugin) starts an Orchestrator WebSocket server *inside*
   Merope's process (127.0.0.1, random port, 256-bit per-launch token, no Motor), then starts the shell binary with
   `MEROPE_SHELL_VIEWS=island,ask,chat,voice`, `MEROPE_ORCH_PORT`, `MEROPE_RPC_TOKEN`. The shell's supervisor sees an
   external Orchestrator and spawns nothing.
2. **Hosted mode in the shell** (`src-tauri/src/host.rs`): one hidden, transparent, frameless window per view
   (`index.html?view=<view>`; island/ask/voice always on top, voice never takes focus, ask and island hide on blur).
   Control channel = JSON lines on stdin (`show`/`hide`/`toggle`/`quit`); stdout reports `MEROPE_SHELL_READY` and
   `MEROPE_SHELL_VISIBLE view=<v> on=<0|1>`. stdin EOF exits the shell, so it never outlives Merope. Parked-window
   rule: hidden view windows wait at (-32000, -32000) on Windows and are positioned on every show.
3. **One state, derived in Python** (`merope/face_bus.py`) from signals that already exist: recorder blocks (mic
   RMS), `set_state` events, the TTS Speaker (playing, mixer RMS, word timings), the drive halo
   (`takeover.halo_listeners`), job listeners, the consent queue (approval and question cards), chat end/error,
   quiet hours, and the pointer (only while a view window is visible). Priority: waiting_for_you > error >
   listening > speaking > thinking > done > working > sleeping > idle. Broadcast at most 30 Hz and only on change;
   every message is the whole face. With no shell connected the ticker sleeps and nothing is computed.
4. **Chat and approvals mirror the existing paths.** `chat.message` mirrors the `chat` bus events (streaming: same
   id, growing text). `approval.request` mirrors every ConsentQueue approval card (`approval.closed` when it goes,
   answered anywhere); `approval.answer` closes the same card the QML window and Telegram answer, first answer wins
   (live_approval `Pending.resolve`). `ask.send` = `app.ask(text, typed=True)`, the composer / Ask bar path.
5. **QML stays as the fallback.** While the shell is live, the island, Ask bar and Chat open in the shell
   (`web_shell.take` in `ui/island.py`, `ui/quickask.py`, `ui/shell.py`) and the QML ones stay hidden; Settings
   and the rest stay QML. The shell is restarted once if it exits; a second exit, no READY within 25 s, or no
   binary means QML for the rest of the run. Off switch: config `shell.enabled: false` or `MEROPE_NO_SHELL=1`.
6. **Packaging.** The release workflow builds the shell with `tauri build --no-bundle` on the windows job
   (`merope-shell.exe`) and the mac job (universal arm64 + x86_64, ad-hoc signed with `entitlements.plist`),
   with cargo (rust-cache) and pnpm store caches, and a size limit. Binaries go to `merope/shell/win-x64/` and
   `merope/shell/mac/` inside Merope-Windows-x64.zip / Merope_Setup.exe / Merope-macOS.zip, and both are appended
   to the update tarball so installed copies get the shell from the updater. The updater renames a running
   `merope-shell.exe` aside (Windows can't overwrite a running exe); the next start deletes the `*.old-*` file.

## Consequences
- The update tarball grows by two shell binaries (~10-20 MB each); the workflow fails if it passes 120 MB.
- The frontend (`apps/shell/src`) must regenerate `src/rpc/gen.ts` (`pnpm --filter @merope/shell proto`) and
  render the views `island`, `ask`, `chat`, `voice` from `?view=`. The hub window (`pill`) still owns the link.
- In hosted mode the shell's own onboarding window is skipped (Merope's QML tour runs instead).
- macOS: the shell runs from Merope's install folder as her child, so TCC prompts are attributed to Merope.app.
- Untested on a Mac: universal build, ad-hoc signature with entitlements, window placement on Retina displays.
