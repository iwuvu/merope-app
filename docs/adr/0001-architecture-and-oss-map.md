# ADR-001: Three-process architecture and OSS adoption map

- **Status:** Accepted, 2026-12-03 (approved by the owner in planning)
- **Law:** `merope/CLAUDE.md`
- **Detail:** `docs/architecture/phase1-blueprint.md`

## Context
`CLAUDE.md` makes Merope a deterministic-first, vision-verified desktop agent. Merope v1.3.1 is one Python + PySide6/QML process plus the `fx` overlay process. It has:
- a working `drive` loop (`drive.py`)
- an OS layer (`plat/`)
- input blocking with Esc (`inputblock.py`)
- Hermes-style skills (`skills.py`)
- AX recipes (`macros/`)
- MCP integrations (`integrations.py`)

Several things the brain requires are missing:
- No typed contract between components.
- Input is swallowed instead of yielding to the user.
- No tier router; computer use is GUI-only.
- No ROI diff, human cursor paths, skill promotion, Halo/palette, or Windows preflight.

## Decision
1. **Three processes**, all supervised by the Tauri shell:
   - **Shell:** Tauri v2 + React + shadcn/ui + cmdk + motion + driver.js. It owns the Halo, the status pill, the command palette and onboarding.
   - **Orchestrator:** the existing Python package `merope/` (voice, soul, jobs, MCP, tier router, REA).
   - **Motor:** a new Rust daemon, `crates/motor`. It handles input synthesis, low-level hooks, the input-control mutex, UIA/AX reading, screen capture and ROI diff, preflight, and recording.
2. **One typed protocol.** JSON-RPC 2.0, schema-first in `protocol/merope-rpc.schema.json`. Python, TypeScript and Rust types are generated from it; nobody writes them by hand. `sys.hello` checks `protocol_version`.
3. **Reuse the OS boundary.** The `plat.base.Platform` ABC stays. A new `plat/daemon.py` implements it over Motor RPC, so `drive.py` and `macros/` run unchanged. The Python backends remain as fallback until Motor matches them.
4. **Tier router** (CLAUDE.md §0.3). Order:
   - Tier 1: api-anything or a CLI.
   - Tier 2: MCP, through a fastmcp client using a local registry index.
   - Tier 3: AX via Motor (uiautomation-rs or accessibility-sys).
   - Tier 4: vision. OmniParser icon_detect_v3 and Holo2 run locally; the remote model is used only when confidence is low.

   Every mutating step passes the O-H-V-A-C gate and is confirmed by an ROI diff 150–400 ms after the action.
5. **Skills.** Executable `*.skill.yaml` files validated by `protocol/skill.schema.json`, kept next to the Hermes `SKILL.md` prose. A flow that runs twice at Tier 3/4 is proposed for promotion.
6. **Mutex default = yield.** Physical input pauses Merope and hands control back. "Focus lock" (today's `inputblock.py` behaviour) is opt-in per skill. Esc always kills.
7. **Synthetic-event marker.** Keep `0x4D45524F` (`winput.MEROPE_SIGNATURE`) in `dwExtraInfo` on Windows and in `kCGEventSourceUserData` on macOS.

## Adopted / wrapped
| Slot | Pick | License | Mode |
|---|---|---|---|
| Traffic → API | goodnight000/api-anything (pinned) | MIT | MCP stdio subprocess, `--local-only` |
| Desktop traffic → OpenAPI | alufers/mitmproxy2swagger | MIT | CLI |
| Our MCP servers | official `mcp` SDK v2 (`MCPServer`) | MIT | library |
| MCP client and aggregator | PrefectHQ/fastmcp 4 | Apache-2.0 | library |
| Browser tier | microsoft/playwright-mcp (pinned), persistent `--user-data-dir` | Apache-2.0 | MCP stdio |
| Registry index (raw-first, 24h TTL) | awesome-mcp-servers raw README (🏠 first), modelcontextprotocol/servers raw README, official MCP Registry JSON (`/v0.1/servers`, `/v0/servers` fallback), public-apis raw README, unauthenticated GitHub search API + raw README install commands | MIT / Apache-2.0 | local SQLite FTS5 cache |
| Skills, memory, self-improvement | NousResearch/hermes-agent | MIT | pattern plus selective port (skill_manage/skill_view, background review with write approval, FTS5 session store) |
| Element boxes | microsoft/OmniParser **icon_detect_v3** + Florence-2 | MIT | local Python worker, Tier 4 only |
| Local grounding VLM | Hcompany Holo2-4B / 8B (FP8/AWQ) | Apache-2.0 | OpenAI-compatible server (vLLM/llama.cpp) |
| Windows UIA | uiautomation-rs | Apache-2.0 | crate in Motor |
| macOS AX | accessibility-sys + thin safe wrapper | MIT/Apache | crate in Motor |
| Shell | tauri 2 (+ shell, global-shortcut, updater) | MIT/Apache | app |
| UI kit | shadcn/ui + its `Command` (cmdk underneath) | MIT | app |
| Motion and tours | motion (`motion/react`), driver.js | MIT | app |
| Key and text synthesis | enigo | MIT | crate in Motor |
| Human cursor | ghost-cursor `path()` algorithm (Bézier + Fitts) | MIT | ported to Rust |

## Rejected
| Item | Reason |
|---|---|
| Notte / anything.notte.cc | SSPL-1.0 and cloud-only API synthesis; borrow ideas only |
| UI-TARS 1.5 / UI-TARS-desktop | both repos archived 9 Nov 2026 |
| OmniParser v2 `icon_detect` | AGPL-3.0 weights |
| Narsil/rdev | unmaintained since June 2023; we write our own hooks, ported from `inputblock.py` / `MacBlocker` |
| pynput | LGPL, and not needed once hooks live in Rust |
| atomacos | GPL-2.0, archived |
| screenpipe, UI-Venus | non-commercial or research-only licenses |
| Integuru, browser-use/workflow-use | AGPL; ideas only |
| OpenAdapt | not rejected; to be evaluated in Phase 5 as a recorder (Windows support unconfirmed) |

## Deviations from CLAUDE.md (recorded on purpose)
- **glama.ai, mcpservers.org** — superseded: CLAUDE.md §1 (revised 2026-12-03, zero-paywall / raw-first) forbids scraping these Cloudflare-protected pages. Discovery uses only raw static registries and public JSON endpoints.
- **Notte** (§0.2, §1.3): SSPL. Authenticated flows use api-anything `login` plus the Playwright persistent profile, with secrets in `secrets.py` (DPAPI/Keychain).
- **rdev** (§1.4): replaced by our own hooks.
- **UI-TARS** (§1.4): replaced by Holo2, because it is archived.

## Consequences
- Three toolchains (uv, cargo, pnpm) and three lockfiles to keep current, per CLAUDE.md §4.
- QML and Tauri UIs coexist during migration. A QML page is removed only once its Tauri replacement has shipped.
- macOS TCC grants reset with every ad-hoc-signed build. A stable signing identity (Apple Developer ID, $99/yr) is needed for packaged builds; deferred, and a local self-signed cert covers development.
- On Windows, vLLM needs WSL2; llama.cpp is the native fallback.
- CI (`release-merope.yml`) must gain cargo and pnpm builds and run the tests.
