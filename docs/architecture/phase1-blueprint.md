# Phase 1 blueprint: OSS map, monorepo, protocol, skills, bootstrap

Status: accepted 2026-12-03. Decisions and reasons: [ADR-001](../adr/0001-architecture-and-oss-map.md). Law: [CLAUDE.md](../../CLAUDE.md).

Machine-checked parts of this blueprint:
- protocol: `protocol/merope-rpc.schema.json`
- skills: `protocol/skill.schema.json` with an example in `skills/builtin/`
- sample messages: `docs/architecture/samples/`

---

## 1. Audit: what we reuse from Merope (no rebuild)
| Need | Already in Merope | Plan |
|---|---|---|
| OS boundary | `merope/plat/base.py` `Platform` ABC; `plat/win.py` (comtypes UIA, SendInput); `plat/mac.py` (Quartz, AXUIElement, `MacBlocker`) | Keep the ABC. Add a `plat/daemon.py` that implements the same ABC through RPC calls to the Rust daemon, so `drive.py` and `macros/` keep working unchanged. Keep the current Python backends as a fallback until the daemon matches them. |
| Signature on synthetic input | `winput.MEROPE_SIGNATURE = 0x4D45524F` in dwExtraInfo; `inputblock.py` low-level hooks with Esc | The daemon uses the **same marker** on Windows and in `kCGEventSourceUserData` on macOS. |
| O-H-V-A-C pieces | `drive.py` `_hard_check` L841, `_verify` L871, `_retry_action` L939, `_final_check` L901; `driveverify.StepLog`; `guard.check_drive_step` | Wrap these as the Verify and Confirm stages. Replace the full before/after screenshot comparison with ROI crop + perceptual-hash diff in the daemon, and call the VLM only when that check is ambiguous. |
| Tier 3 deterministic recipes | `merope/macros/` (`do_app`, AX recipes with `dry_run`) | These become the first skills in the new schema, at tier 3. |
| Skills (Hermes) | `skills.py` (SKILL.md + `.usage.json`, `review()`, `scan()`) after `findings/11-hermes-skills.md` | Keep the SKILL.md prose and add the `skill.yaml` executable spec (§5). |
| MCP | `integrations.py` (catalogs, OAuth 2.1), `mcp_stdio.py` (hand-rolled), `mcp_google.py`, `mcp_mail.py`, `jobs_core.mcp_servers()` | Move our own servers to the official `mcp` SDK v2. The Orchestrator becomes an MCP client of its own using `fastmcp` 4 (§2), so Tier 2 no longer depends on the claude CLI. |
| Browser | `browser_cdp.py` (separate profile, AX refs) | Leave in place. Playwright MCP becomes the Tier 2/3 browser route. |
| Overlay link | `fxclient.py` JSON lines with the `fx` process | This is the pattern for the protocol. `fx` stays for drawing and 3D. Halo and pill move to Tauri. |
| Permissions | `plat/mac.py permissions()` L1213, `ui/doctor.check_mac_permissions` L275, `guard.py` modes | These become the macOS half of preflight. The Windows half is new. |
| Release and updates | `release-merope.yml`, `updater.py` (`whats_new` parses CHANGELOG) | Keep. Add VERSION and `CHANGELOG_ONBOARDING.json` beside the existing files. |

**Conflict with the brain, resolved here:** `inputblock.py` swallows the user's input while Merope drives. The brain says Merope must *yield* when physical input appears. Plan: the mutex's default is **yield and pause**, with the Halo showing "You took over · Resume". Swallowing input stays as an opt-in "focus lock" per skill. Esc always kills.

---

## 2. OSS adopt / wrap / pattern-only map
**Adopt** = dependency used as is · **Wrap** = run as a subprocess or MCP behind our interface · **Pattern** = study and reimplement, no code taken · **Reject** = not used

### API synthesis and MCP discovery
| Component | License | Verdict | How |
|---|---|---|---|
| goodnight000/api-anything v0.6.0 (TypeScript, Node ≥22.13) | MIT | **Wrap** (Tier 1/2 core) | MCP stdio subprocess with `--local-only`, so the shared catalog is off. Replay order: raw HTTP, then in-page fetch, then DOM read. Its self-healing and cookie-by-reference login are kept as they are. Pin the version. |
| Notte (nottelabs/notte) | **SSPL-1.0**, telemetry | **Pattern only** | SSPL conflicts with any future hosted Merope, and anything.notte.cc is cloud-only. Authenticated flows instead use api-anything `login` plus the Playwright persistent profile. Credentials go in `secrets.py` (DPAPI on Windows, Keychain on macOS). |
| Official `mcp` SDK v2.3 (FastMCP 1 lives on as `MCPServer`) | MIT | **Adopt** for our servers | Port `mcp_google`, `mcp_mail` and the synthesized servers. |
| PrefectHQ/fastmcp 4.2 | Apache-2.0 | **Adopt** as the Orchestrator's MCP client and aggregator | Supervises child servers, proxies and composes them. |
| microsoft/playwright-mcp 0.0.86 | Apache-2.0 | **Wrap** | `npx @playwright/mcp@<pin> --user-data-dir <data>/browser-profile`. Uses the accessibility snapshot by default, with `--caps=vision` only at Tier 4. |
| Official MCP Registry `GET /v0.1/servers` (+`updated_since`) | Apache-2.0 | **Adopt** as the primary index | Hourly incremental sync into SQLite FTS5 (`data/mcp_index.db`), applying `status: deleted` entries. |
| punkpeye/awesome-mcp-servers README | MIT | **Wrap** as the secondary index | Regex parse of `- [owner/repo](url) tags - desc`, merged by repo URL. |
| glama.ai API | proprietary, **401 without key** | **Optional** | Enabled only if `GLAMA_API_KEY` is set. |
| mcpservers.org | **no API found**, 403 to fetches | **Manual link only** | Recorded in ADR-001 as a deviation from §1 of the brain. |
| alufers/mitmproxy2swagger | MIT | **Adopt** (desktop-app traffic) | HAR or mitm flow to OpenAPI, for apps outside the browser. |
| Integuru, browser-use/workflow-use | **AGPL** | **Pattern only** | Request-dependency graph idea and recording with variables. |

### REA skill synthesis and memory
| Component | License | Verdict | How |
|---|---|---|---|
| NousResearch/hermes-agent v0.23 | MIT | **Pattern, plus selective port** | Merope already follows its SKILL.md format. Port the `skill_manage`/`skill_view` tool contract, the background-review loop with `write_approval` (approval through a Halo gate) and the **SQLite FTS5 session store**. Not taken: the whole agent and the Nous cloud gateway. |
| OpenAdaptAI/OpenAdapt | MIT | **Evaluate in Phase 5** | Recorder candidate, but Windows support is not confirmed. Fallback: our own recorder in the Rust daemon (hooks + AX snapshot per event + CDP HAR). |
| REA pruning | n/a (thin glue) | **Build** | Collapse duplicate moves and focus clicks. Swap menu paths for hotkeys found in the AX tree (`AcceleratorKey`/`AXMenuItemCmdChar`). Parameterize typed literals. Promote to Tier 1/2 when a matching HAR or CLI exists. |

### Vision grounding and OS accessibility
| Component | License | Verdict | How |
|---|---|---|---|
| microsoft/OmniParser **icon_detect_v3 (YOLOv9)** + Florence-2 caption | MIT (v3 only; **v2 detector is AGPL, do not use**) | **Wrap** (local element boxes) | Python worker that runs only at Tier 4 and only when AX returns nothing usable. |
| UI-TARS 1.5 / UI-TARS-desktop | Apache-2.0, **both repos archived 9 Nov 2026** | **Reject** (frozen) | Superseded by Holo2. |
| Hcompany **Holo2-4B / 8B** (Qwen3-VL) | Apache-2.0 (not the 30B) | **Adopt** as the local grounding VLM | Served by vLLM or llama.cpp, OpenAI-compatible at `MEROPE_VLM_URL`. 8B needs FP8/AWQ on 16 GB. The remote model stays the escalation path. |
| UI-Venus, screenpipe | research-only / non-commercial | **Reject** | |
| Windows UIA: **uiautomation-rs 0.25** | Apache-2.0 | **Adopt** in the daemon | Includes the event handlers needed for Halo tracking (focus and window-rect changes). |
| macOS AX: **accessibility-sys 0.2** (+ our safe wrapper) | MIT/Apache | **Adopt** in the daemon | Its safe layer is incomplete, so we add a thin wrapper of our own. |
| Windows-MCP, mediar-ai/mcp-server-macos-use, terminator | MIT | **Pattern** (tree serialization, tool shapes) | Terminator dropped macOS. Windows-MCP sends telemetry. |

### Desktop shell, Halo, palette and input
| Component | License | Verdict | Notes |
|---|---|---|---|
| tauri 2.13 (+ global-shortcut, shell, updater plugins) | MIT/Apache | **Adopt** | Halo: one transparent window per controlled target, `setIgnoreCursorEvents(true)`. Pill: Tauri can't make part of a window click-through, so we poll the cursor about every 100 ms and toggle the setting. Workarounds for the platform gaps: on Windows `setVisibleOnAllWorkspaces` doesn't work, so we reposition from daemon events; on macOS `setSkipTaskbar` doesn't work, so we set `ActivationPolicy::Accessory`. |
| shadcn/ui + its `Command` (cmdk 1.1.1 underneath) | MIT | **Adopt** | cmdk has been slow-moving since Mar 2025. Using it only through shadcn `Command` keeps it swappable. |
| motion (`motion/react`) | MIT | **Adopt** | No paid Motion+ features. |
| driver.js 1.14 | MIT | **Adopt** | Onboarding tours and "Try This Now". |
| Narsil/rdev | MIT, **stale since 2023** | **Reject** | Hooks are our own: `SetWindowsHookEx` (LLKHF_/LLMHF_INJECTED + dwExtraInfo) and `CGEventTap` (kCGEventSourceUserData). This is a port of `inputblock.py` / `MacBlocker`. |
| enigo 0.6 | MIT | **Adopt** for keyboard and text | Mouse goes through our own SendInput/CGEvent so the Merope marker stays (enigo's fixed marker is 100). |
| ghost-cursor `path()` | MIT | **Port** (~100 lines to Rust) | Bézier path + Fitts's-law timing, plus our tremor, overshoot and momentum scroll. Replaces the smoothstep `move_to`. |
| pynput | LGPL | **Reject** | Not needed once hooks live in Rust. |

---

## 2b. Pre-build discovery pipeline: `merope discover <target>`
Runs before any new connector is written:
1. Local MCP index (official registry + awesome list, plus Glama if a key is set). Rank by match, license, update date and local-vs-remote.
2. The Tier 2 options found get written to `data/discovery/<target>.json`. The Halo shows the top 3 in a collapsed drawer.
3. If nothing is found: search GitHub for unofficial SDKs (`gh search repos`).
4. If still nothing: api-anything `learn` for a website, or mitmproxy + mitmproxy2swagger for a desktop app.
5. A thin skill (§5) is written only when all of the above miss.

---

## 3. Monorepo tree (inside `rea-heyclicky/merope/`, Python package stays where it is so `updater.py` and release keep working)
```
merope/
├─ CLAUDE.md  VERSION  justfile  .env.example  CHANGELOG.md  CHANGELOG_ONBOARDING.json
├─ pyproject.toml  uv.lock            # Orchestrator deps; requirements.txt generated from uv.lock for updater
├─ Cargo.toml  Cargo.lock             # Rust workspace
├─ package.json  pnpm-workspace.yaml  pnpm-lock.yaml
├─ protocol/                          # SINGLE SOURCE OF TRUTH for IPC
│  ├─ merope-rpc.schema.json          # JSON Schema 2020-12: envelopes, methods, events
│  ├─ skill.schema.json
│  └─ gen/ (py/ ts/ rs/)              # generated: datamodel-code-generator, json-schema-to-typescript, typify
├─ apps/shell/                        # Tauri v2
│  ├─ src-tauri/ (main.rs supervisor, halo.rs, pill.rs, capabilities/, Info.plist, entitlements.plist, app.manifest)
│  └─ src/ (React + shadcn: Halo, Pill, Palette, Onboarding, Drawers)
├─ crates/
│  ├─ motor/                          # merope-motor daemon binary (Tauri sidecar)
│  │  └─ src/ (rpc.rs, mutex.rs, hooks/{win,mac}.rs, synth/{win,mac}.rs, kinematics.rs,
│  │          ax/{uia,macax}.rs, screen/{capture,roi_diff}.rs, preflight.rs, recorder.rs)
│  └─ proto/                          # generated Rust types
├─ merope/                            # existing Python package = Orchestrator
│  ├─ rpc/ (server.py, client_motor.py, shell_bridge.py)
│  ├─ tiers/ (router.py, t1_api.py, t2_mcp.py, t3_ax.py, t4_vision.py, gate.py  # O-H-V-A-C)
│  ├─ discovery/ (registry_sync.py, awesome_parse.py, discover.py)
│  ├─ rea/ (record_ingest.py, prune.py, abstract.py, promote.py)
│  ├─ vision/ (omniparser_worker.py, vlm_client.py, framegate.py)
│  ├─ preflight.py
│  └─ plat/daemon.py                  # Platform ABC → motor RPC
├─ mcp/servers/                       # our own + synthesized MCP servers (mcp SDK v2)
├─ skills/ (builtin/*.skill.yaml, migrations/)
├─ docs/ (adr/0001-architecture-and-oss-map.md, architecture/phase1-blueprint.md, …)
├─ scripts/ (bootstrap.ps1, bootstrap.sh, setup_win.ps1, setup_mac.sh)
└─ tests/ (existing unittest + protocol contract tests + tests/motor via cargo test)
```
`fx.py` and the QML remain in place. A QML page is retired only once its replacement in the Tauri shell has shipped.

---

## 4. Typed IPC protocol (JSON-RPC 2.0, schema-first, `protocol_version` checked at hello)
**Processes and links:**
- **Shell (Tauri)** is the supervisor. It spawns **Orchestrator (Python)** and **Motor (Rust sidecar)**, and restarts or kills them cleanly with the process tree.
- **Shell ↔ Orchestrator:** WebSocket on `127.0.0.1:<ephemeral>` with a per-launch token passed by environment variable.
- **Orchestrator ↔ Motor:** a named pipe `\\.\pipe\merope-motor-<uid>` on Windows, or a Unix socket `$TMPDIR/merope-motor.sock` (mode 0600) on macOS. Frames are length-prefixed.
- **Motor → Shell:** Halo geometry events go straight to the Shell over a second pipe, because they need low latency. Everything else goes through the Orchestrator.

**Envelope:** `{jsonrpc:"2.0", id?, method, params, meta:{trace_id, step_id?, tier?, ts}}`. Notifications have no `id`.

| Namespace | Methods / events (dir) |
|---|---|
| `sys.*` | `hello{protocol_version, caps}`, `ping`, `shutdown`, event `sys.log` (dev only) |
| `mutex.*` (Orch→Motor) | `acquire{task_id, mode: yield\|focus_lock, ttl_ms}`, `release`; events `mutex.preempted{cause: physical_mouse\|physical_key\|esc}`, `mutex.killed` |
| `motor.*` | `move{to, profile: human\|fast, dry_run}`, `click{button, count, mods}`, `drag`, `scroll{dx,dy, inertial}`, `type{text, cadence, secret}`, `key{combo}`, `paste{text}`. With `dry_run` these return `{bbox_preview}` instead of acting. |
| `ax.*` | `snapshot{window, depth, roi}`, `find{query}`, `invoke{ref, pattern}`, `set_value{ref, value}`, `read{ref}`; event `ax.focus_changed`, `ax.window_moved{hwnd/pid, rect}` |
| `screen.*` | `capture{roi, max_side:1024}`, `roi_diff{roi, baseline_id, after_ms:150..400}` returns `{changed, ratio, phash_dist}`, `settle{timeout}` |
| `tier.*` (Orch→Shell) | events `tier.step{tier, step, of, label}`, `tier.escalated{from,to,reason}`, `gate.confirm_request{action, risk}` ↔ `gate.confirm_reply{ok}` |
| `halo.*` (Orch/Motor→Shell) | `attach{target, color}`, `detach`, event `halo.geometry{rect, dpi}` |
| `palette.*` (Shell→Orch) | `list_actions` returns `[{verb, label, shortcut, tier_badge}]`, `run{action_id, params}` |
| `skill.*` | `list`, `run{id, params, dry_run}`, `record.start/stop`, `rea.propose` returns a diff, `promote{id}` |
| `preflight.*` | `run` returns `[{check, ok, fix_hint, deeplink}]` |

Errors use JSON-RPC codes plus Merope codes: `-32010 MutexPreempted`, `-32011 GateMismatch` (the optical and logical states disagree), `-32012 PermissionMissing{check}`, `-32013 DiffUnconfirmed`.

---

## 5. Declarative Skill schema (`*.skill.yaml`, validated by `protocol/skill.schema.json`)
```yaml
schema_version: 1
id: whatsapp.send_message
version: 3
name: Send a WhatsApp message
summary: Send text to a contact in WhatsApp Desktop.
platforms: [windows, macos]
params:
  contact: {type: string, required: true}
  text:    {type: string, required: true, pii: false}
safety: {mutating: true, external: true, destructive: false, confirm: halo_gate}
target: {app: {win: "WhatsApp.exe", mac: "net.whatsapp.WhatsApp"}}
routes:                     # tried in order; first passing precondition wins
  - tier: 2
    kind: mcp
    server: whatsapp-mcp     # found by `merope discover`
    tool: send_message
    args: {to: "{{contact}}", body: "{{text}}"}
  - tier: 3
    kind: ax
    steps:
      - do: {ax.invoke: {query: {role: Edit, name: "Search"}}}
      - do: {motor.type: {text: "{{contact}}"}}
      - do: {key: Enter}
      - do: {ax.set_value: {query: {role: Edit, name_re: "Type a message"}, value: "{{text}}"}}
      - gate:                # O-H-V-A-C before mutate
          logical: {ax.read: {query: {role: Edit, name_re: "Type a message"}}, expect: non_empty}
          optical: {ax.find: {role: Button, name: "Send"}, not: {name_re: "Voice|Microphone"}}
        do: {ax.invoke: {query: {role: Button, name: "Send"}}}
        confirm: {roi_diff: {roi: message_list, min_ratio: 0.02, after_ms: 250}}
  - tier: 4
    kind: vision
    goal: "Send '{{text}}' to {{contact}}"
    max_steps: 12
promotion: {runs_t34: 0, promote_after: 2, candidates: []}
provenance: {source: recorded, recorded_at: null, rea: {pruned_steps: 0, hotkeys_found: []}}
palette: {verb: "Send WhatsApp", shortcut: null}
```
Notes:
- The prose `SKILL.md` stays alongside as the Hermes-style how-to.
- Migrations live in `skills/migrations/v{n}_to_v{n+1}.py` and run on startup.
- `secret: true` params are masked in logs, the Halo and recordings.

---

## 6. Bootstrap, env and preflight
**justfile** (`set windows-shell := ["powershell.exe","-NoLogo","-Command"]`):
- `just bootstrap`:
  - Checks or installs uv, rustup, Node 22 + pnpm (corepack), and the claude CLI.
  - Runs `uv sync`, `pnpm i`, `cargo fetch` and `playwright install chromium`, then copies `.env.example` to `.env` if it's missing.
  - Calls `scripts/bootstrap.ps1` or `scripts/bootstrap.sh` for the OS-specific steps.
- `just proto`: regenerates the py/ts/rs types and fails if `git diff` is not clean in CI.
- `just preflight`: runs `cargo run -p motor -- preflight --json` and `python -m merope.preflight`.
- `just dev`: `pnpm tauri dev`, which spawns the Orchestrator and Motor.
- `just test`: unittest per module (the full run segfaults in one process), `cargo test` and `pnpm test`.
- `just lint`: ruff + mypy on new modules, `cargo clippy -D warnings`, `tsc --noEmit` + eslint.
- `just build`: `pnpm tauri build`.
- `just release v=X.Y.Z`: bumps VERSION, updates CHANGELOG and CHANGELOG_ONBOARDING, then runs `gh workflow run release-merope.yml`.
- `just discover target=…`: runs the §2b pipeline.

**`.env.example`** holds non-secret settings only. Secrets stay in `secrets.py` (DPAPI on Windows, Keychain on macOS).
```
MEROPE_ENV=dev
MEROPE_LOG_LEVEL=info
MEROPE_DATA_DIR=./data
MEROPE_DRY_RUN=0
MEROPE_MUTEX_DEFAULT=yield            # yield | focus_lock
MEROPE_VLM_URL=http://127.0.0.1:8000/v1   # local Holo2 (vLLM/llama.cpp); empty = remote only
MEROPE_VLM_MODEL=Hcompany/Holo2-4B
MEROPE_VLM_MAX_SIDE=1024
MEROPE_OMNIPARSER=off                 # off | on
MEROPE_MCP_REGISTRY_URL=https://registry.modelcontextprotocol.io
MEROPE_MCP_SYNC_MINUTES=60
GLAMA_API_KEY=                        # optional
API_ANYTHING_LOCAL_ONLY=1
PLAYWRIGHT_MCP_PROFILE_DIR=./data/browser-profile
MEROPE_3D=gpu
```
**Preflight checks.** Each check returns `{check, ok, fix_hint, deeplink}`. The Halo onboarding shows failures with "Open Settings" buttons.

macOS (Motor):
- `AXIsProcessTrusted`
- `CGPreflightScreenCaptureAccess`
- `CGPreflightListenEventAccess` (Input Monitoring)
- AppleEvents: `AEDeterminePermissionToAutomateTarget` per target app
- Microphone
- Whether the app is signed with a stable identity. Ad-hoc signing resets TCC on every build; see ADR consequences.

Windows (Motor):
- Per-monitor-v2 DPI context active (app.manifest)
- UIA root element reachable
- LL hooks install
- **UIPI integrity mismatch** (Merope at medium integrity can't drive elevated windows). The check warns, and the fix is "run target non-elevated".
- Focus-assist / secure desktop not active

Toolchain (Orchestrator):
- Node ≥22.13, uv, claude CLI logged in
- Playwright chromium installed
- api-anything and playwright-mcp pinned versions present
- Optional: local VLM reachable, CUDA/WSL2 for vLLM

---


## 7. Roadmap

- **P1 (done 2026-12-03):** write the ADR-001 file, `docs/architecture/phase1-blueprint.md` (sections 1–6), `protocol/*.schema.json` + one example skill, `justfile`, `.env.example`, `CHANGELOG_ONBOARDING.json` skeleton and `VERSION`. No app code.
- **P2:** protocol codegen; the Motor daemon (hello, mutex, hooks, synth with the human cursor path, `ax.snapshot`, `screen.roi_diff`, preflight); `plat/daemon.py`; the drive loop running through the daemon.
- **P3:** the Tauri shell with Halo, pill and Esc, palette with tier badges, driver.js onboarding, and the supervisor.
- **P4:** Tier router, api-anything + playwright-mcp + the registry index, and `merope discover`.
- **P5:** recorder, REA pruning, promotion, and approval gates on skill writes.
- **P6:** local vision (OmniParser v3 + Holo2), frame gating and the escalation policy.

