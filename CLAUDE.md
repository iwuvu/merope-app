# PROJECT MEROPE — PERMANENT ARCHITECTURAL BRAIN & MASTER INVARIANTS
> **PERSISTENCE DIRECTIVE:** Treat every rule, raw concept, and engineering law in this file as an immutable system invariant across ALL conversations, tasks, and code generations for Project Merope. Never drift from these principles, never default to naive GUI clicking when deterministic routes exist, and never build from scratch what already exists in open source.

---

## 0. CORE IDENTITY & THE 8 RAW CONCEPTS
Project Merope is a **deterministic-first, vision-verified autonomous desktop execution and skill-synthesis engine**. Every architectural decision must obey these **8 Raw Concepts**:

1. **ZERO-REINVENT / OSS-FIRST SYNTHESIS:** Assume complete or near-complete open-source solutions already exist. Search, audit, wrap, and wire proven repos and MCP registries (`awesome-mcp-servers`, `glama.ai`, `mcpservers.org`) before writing custom subsystems. Be an assembler and extender, not a reinventer.
2. **TRAFFIC-TO-API ALCHEMY (NO-API → INSTANT API):** If an app or site lacks an API, intercept its network traffic (`goodnight000/api-anything` pattern) or wrap its authenticated session (`anything.notte.cc` / Notte pattern) to synthesize a deterministic REST/MCP endpoint with zero LLM overhead at runtime.
3. **CHAIN OF COMMAND WATERFALL:** Execute strictly from highest determinism to lowest:
   `Tier 1: Native/Unofficial API & CLI` → `Tier 2: MCP Servers (Prebuilt + Synthesized)` → `Tier 3: Accessibility Tree (AXTree) / DOM` → `Tier 4: Vision + Biomimetic Motor Control`.
4. **AUTOMATIC SKILL PROMOTION:** If a Tier 3/4 GUI flow runs twice on the same target, automatically reverse-engineer its network/CLI/AXTree path and promote it to Tier 1/2.
5. **OPTICAL-LOGICAL TRUTH GATE (O-H-V-A-C):** Cross-validate **Logical State** + **Optical/Semantic State** before every mutating action (e.g., verify non-empty text buffer AND Send icon/AXLabel—never click a microphone icon thinking it is Send), and confirm every action with a post-click ROI screen diff.
6. **BIOMIMETIC MOTOR KINEMATICS:** Move cursor on Bézier/Fitts's Law velocity curves with micro-tremor/overshoot, full click/drag/modifier/inertial-scroll vocabulary, hover-dwell delays, and human typing cadence.
7. **RECORD → PRUNE → ABSTRACT (REA SKILL SYNTHESIS — HERMES PATTERN):** Record user demonstrations → run **Redundancy Elimination & Abstraction (REA)** to strip wasted clicks, find hotkey/API shortcuts, parameterize variables, and allow stacking custom steps/logic on top.
8. **AMBIENT WINDOW HALO UX & GUIDED ONBOARDING:** Dark-mode minimalist aesthetic (`#09090B` / `#111113`). Frame controlled windows with a Claude Code–style translucent glowing perimeter border ("halo"), floating status pill (`Tier` + `Step` + `ESC` kill-switch), and update-aware onboarding with clickable *"Try This Now"* prompts.

---

## 1. MANDATORY PRE-BUILD DISCOVERY PIPELINE (ZERO-PAYWALL / RAW-FIRST)
> **ANTI-BLOCK & ZERO-COST INVARIANT:** Never scrape Cloudflare-protected HTML pages (`glama.ai`, `mcpservers.org`, GitHub web UI) or default to paid hosted MCP gateways. Always harvest raw open-source registries directly from static CDNs and public JSON endpoints, cache them locally, and execute `🏠` local servers via `uvx` / `npx` / `docker` at zero cost.

Before implementing any integration or connector, execute this 4-step pipeline in strict order:

1. **Free Raw Registry Harvester (Local SQLite/JSON Index with 24h TTL):**
   - **MCP Servers Index:** Fetch `https://raw.githubusercontent.com/punkpeye/awesome-mcp-servers/main/README.md` directly. Parse Markdown entries via regex (`repo_url`, `description`, language emoji `🐍/📇/🦀/🏎️`, OS support `🍎/🪟/🐧`, and hosting tag `🏠` local vs `☁️` remote). Prioritize `🏠` self-hosted servers.
   - **Official Model Context Protocol Registry & Reference Servers:** Fetch `https://raw.githubusercontent.com/modelcontextprotocol/servers/main/README.md` and the official registry index (`https://registry.modelcontextprotocol.io/v0/servers` public read endpoint) for verified zero-cost stdio/SSE servers.
   - **Free Public APIs Catalog:** Fetch `https://raw.githubusercontent.com/public-apis/public-apis/master/README.md` (or `marcelscruz/public-apis` raw JSON) to index thousands of free REST APIs by category and auth type (`No` / `apiKey` / `OAuth`).
   - **Unauthenticated GitHub Fallback Search:** If a target app isn't in the cached Markdown files, query GitHub's public REST search (`https://api.github.com/search/repositories?q=<app>+mcp+server&sort=stars`) with a standard `User-Agent` header, then read the top match's `raw.githubusercontent.com/{owner}/{repo}/main/README.md` (falling back to `master`) to extract `npx` or `uvx` install commands.
2. **OSS Unofficial SDKs & OS Bridges:** Check GitHub raw READMEs for reverse-engineered clients (Baileys, Telethon, AppleScript/JXA on macOS, PowerShell/COM on Windows).
3. **Automated API Synthesis (When No Free MCP/API Exists):**
   - **Local Traffic-Diff & Self-Healing (`https://github.com/goodnight000/api-anything`):** Capture XHR/Fetch/GraphQL traffic across 2 sample runs in a local instrumented browser, diff dynamic params, keep cookies by reference only, replay via raw HTTP first → in-page `fetch` second → DOM fallback third, with auto-repair on schema drift and write-safety/idempotency guards.
   - **Authenticated Session Flows (`https://anything.notte.cc/` pattern):** Compile multi-step authenticated flows into typed local/REST endpoints backed by encrypted session vaults.
4. **Reference Stack:** `NousResearch/Hermes-Agent` (REA/proactive skill synthesis), `Microsoft OmniParser` & `UI-TARS` (screen grounding), `FastMCP`, `Playwright MCP`, `tauri-apps/tauri`, `shadcn-ui/ui`, `pacocoursey/cmdk`, `driver.js`, `motion`, `Narsil/rdev`.

---

## 2. ANTI-HALLUCINATION EXECUTION GUARDRAILS (O-H-V-A-C)
Every GUI/Motor step MUST pass **Observe → Hypothesize → Verify State → Act → Confirm**:
- **Invariant Cross-Check:** Optical identity MUST match logical state before clicking. Halt immediately and remediate if they contradict.
- **Post-Action ROI Diff:** Verify cropped region-of-interest diff 150–400ms after every action before proceeding.
- **Built-in Safeguards:** Hardware `ESC` kill-switch, 1-click confirmation gates in Halo pill for destructive/external actions, self-healing hybrid skill graphs (HTTP/MCP + AXTree + visual anchor), and local-first PII/password/OTP masking.

---

## 3. UI/UX & NEW FEATURE COMPLETION CHECKLIST
No feature is "done" until all 4 are wired:
1. **Command Palette (`cmdk`):** Verb-first action registered with shortcut hint and `[Tier 1–4]` badge.
2. **Halo Telemetry Card:** Human-readable step updates in the floating Halo pill—zero raw log spam.
3. **Update Digest (`CHANGELOG_ONBOARDING.json`):** 1-sentence summary + permission check + **1 clickable *"Try This Now"* starter prompt**.
4. **Progressive Disclosure:** Hide raw JSON specs, network diffs, and REA graphs behind collapsible drawers.

---

## 4. MULTI-ROLE ENGINEERING GOVERNANCE (PM, DEVOPS, QA, RELEASE)
- **Technical PM:** Ship complete vertical slices; always regenerate and verify lockfiles (`package-lock.json` / `pnpm-lock.yaml` / `uv.lock` / `Cargo.lock`) whenever dependencies change; log key decisions in `/docs/adr/`; delete dead code immediately.
- **DevOps & Cross-Platform:** Maintain one-command bootstrap (`Makefile` / `justfile`) + `.env.example`; run `preflight` checks for macOS (`AXIsProcessTrusted`, Screen Recording, AppleEvents) and Windows (UIA, `SetProcessDpiAwarenessContext`); supervise MCP/proxy child processes with clean shutdown.
- **QA & Safety:** Provide `--dry-run` visual bounding-box preview for motor skills; run typecheck/lint/build automatically before finishing; enforce `.gitignore` on cookies, traces, and `.env`.
- **Release:** Bump `VERSION`, auto-migrate local skill schemas on startup, and update `CHANGELOG_ONBOARDING.json`.

---

## 5. DEEP-TECH KERNEL, IPC, FINOPS & STEALTH ENGINEERING
- **IPC & Concurrency Mutex:** Enforce a strict typed JSON-RPC / Tauri IPC contract between the UI Halo shell, Orchestrator, and OS Motor Daemon. Hold an exclusive **Input Control Mutex** whenever Merope moves the cursor—if physical user mouse/keyboard input is detected outside Merope's synthetic event tag, immediately yield control and pause.
- **Latency & Token-Budget FinOps:** Never stream raw full-screen 4K screenshots to remote VLMs in a tight loop. Use perceptual frame-diff gating (skip VLM calls if screen hasn't changed), crop to active window/ROI (`<= 1024px`), and run local `OmniParser` / OS AXTree extraction first—escalating to remote VLM only on low-confidence ambiguity.
- **OS Security, TCC & Code-Signing Hygiene:** Maintain proper macOS entitlements (`com.apple.security.automation.apple-events`, hardened runtime) and Windows manifest DPI/UIA flags so OS security prompts work predictably during local dev and packaged builds.
- **Anti-Bot & Session Stealth:** When running browser capture/replay (`api-anything` / Playwright), reuse persistent user/isolated browser profiles with realistic viewport/UA/TLS headers and randomized jitter backoff so target web apps do not flag automated sessions.

---

## 6. ADDITIONS (2026-12-03) — NEW PRINCIPLES & REFERENCE STACK
> Added on top of §0–§5; nothing above is replaced. Where wording overlaps, §0–§5 stay authoritative.

- **North Star:** Build a deterministic-first, vision-verified autonomous desktop engine by assembling proven open-source foundations rather than reinventing subsystems. Treat every capability as a modular, adaptive contract—never hardcode brittle paths, static model names, or rigid pixel rules.
- **Additional Reference Stack:**
  - *Desktop Control & Recording:* `munim-computer-use` (Accessibility-first MCP + agent pointer; github.com/munimtechnologies/munim-computer-use, Apache-2.0), `OpenAdapt` (demonstration capture + zero-token compiled replays + pre-click verification).
  - *Frontier Model & Agent Plumbing:* `LiteLLM` / `Vercel AI SDK` (provider-agnostic routing, caching, fallbacks), `Instructor` / `Zod` (schema-enforced VLM outputs), `claude-agent-sdk`.
  - *Desktop Shell & UI/UX:* `Radix UI`.
- **Privacy Gate before any VLM call:** redact sensitive fields (passwords, OTPs, tokens) locally before any screenshot or text leaves the machine.
- **Adaptive Compute:** keep compiled skills zero-token at runtime; when VLM reasoning is needed, maximize prompt caching and scale reasoning effort dynamically (fast/low effort for routine checks; deep effort only for novel synthesis or recovery).
- **Step Efficiency ($WES^+$):** Track agent steps against human baseline steps and flag bloated workflows for REA compression.

---

## 7. ADDITIONS (2026-12-04) — THE ALIVE UI LAW (applies to every new UI)
> Added on top of §0–§6; nothing above is replaced. The owner's words: "make it alive and use assets — think about what I want, then look for what fits it."

- **Merope is a living character, not a dashboard.** Every surface shows her state through motion, never through text alone. One state machine with the same states everywhere (island, Ask bar, tray icon, sister dock, halo pill, onboarding): `idle`, `listening`, `thinking`, `speaking`, `working`, `waiting_for_you`, `happy/done`, `error`, `sleeping` (quiet hours).
- **Assets first, never hand-drawn motion.** Animate with real animation assets: **Rive** state machines first (rive.app marketplace / community), then **Lottie** (LottieFiles), then **Lordicon**. Do not hand-code new vector or face animation in QML/CSS/SVG when an asset can do it; code only wires real signals into the asset's state-machine inputs. Before shipping an asset: confirm its licence (CC BY 4.0, Lottie Simple License, or marketplace terms that allow use in a distributed app), record it in `merope/assets/CREDITS.md` and `NOTICE.md`, and keep the source file (`.riv` / `.json` / `.lottie`) in the repo.
- **Responsiveness bar** = Rive "Character Poses" (rive.app/marketplace/28745-54500-character-poses): the character reacts continuously. Wire real signals, not timers: mic level → listening; TTS amplitude / word timings → speaking; token stream → thinking; cursor position → eyes and head look toward it; job state → working / waiting / done; approval card open → waiting_for_you. React within 100 ms, run at 60 fps, pause animation when hidden (idle CPU ~0%), and honour reduced-motion.
- **Micro-motion defaults** (when the asset leaves them to us): idle breathing scale 1.00 → 1.03 over ~3 s; a natural blink (eyes scaleY → 0.1) every 3–5 s at random; eyes drift slightly toward the cursor or the active text; thinking = slow orbit or rhythmic pulse; speaking = amplitude-driven scale on the face.
- **Look:** minimalist dark (`#09090B` / `#111113`), a circular container (`border-radius: 9999px`), a 1 px inner border `rgba(255,255,255,0.08)`, a soft radial glow, one accent colour. The sisters are variants of the same rig (colour, accessory, voice), so the family reads as one design.
- **Where new UI is built:** new and alive surfaces are built in the web shell `apps/shell` (Tauri + React + shadcn/Radix), using: **Rive** (`@rive-app/react-canvas`) for the character; **assistant-ui** (assistant-ui.com) primitives for chat threads, the composer and streaming; **ai-elements** (Vercel AI SDK UI) for thinking shimmer, badges and reasoning blocks; **ElevenLabs UI** orbs and waveforms for voice states. The QML UI is maintained but not extended with new alive surfaces.
- **Design sources to study, not copy:** Figma Community AI chat / dark-mode kits and Grok Bot's measurements (`rea-grokbot/findings/5` and `10`). Learn spacing, type and rhythm; never copy another product's logos, mascot or trade dress.
