# ADR-002: munim-computer-use as the Tier 3 driver, OpenAdapt as the recorder

- **Status:** Accepted, 2026-12-03
- **Law:** `merope/CLAUDE.md` §6 (additions)

## Decision
1. **munim-computer-use 0.16.4** (Apache-2.0, `npx -y munim-computer-use@0.16.4`) is registered with the discovery AutoLoader as a pinned local stdio MCP server. `merope/adapters/munim.py` compiles a skill's Tier 3 `ax` steps into `run_steps` calls, one per gate segment. Element ids come from `get_app_state` with a `query`.
2. **Policy.** munim's `policy.json` stays the single source of truth for the user's rules. Merope points munim's `COMPUTER_USE_POLICY` at a derived file (`data/munim_policy.effective.json`):
   - `ask` is answered through the Halo gate, not munim's OS dialog, and the grant ends with the task.
   - `foreground` defaults to `block`, so munim never takes the screen while the user works.
   - An invalid user file blocks everything, as in munim.
3. **Motor fallback.** The Rust motor (Bézier/Fitts paths, mutex, Esc) runs the route when a step needs the physical cursor (`motor.move`, `motor.drag`, private-clipboard paste), or when munim answers `foreground_required` *before any step ran*. A mid-route failure is never re-run on the motor, which avoids double sends.
4. **O-H-V-A-C on munim.** Before a gated act, the optical label (`reject_name_re`) and the logical value are read from `get_app_state`. `return_state` after the act confirms it (`tier.verified`). Esc (`task.abort`) is honoured between `run_steps` calls.
5. **OpenAdapt** (MIT, `uvx --python 3.12 openadapt@latest`, override with `MEROPE_OPENADAPT_SPEC`) records demonstrations (`record --backend windows|macos|linux`). `adapters/openadapt.py` converts its `events.jsonl` into REA events, so the existing prune/abstract pipeline produces the skill. The user approves the save in the Halo, and Esc kills a recording without saving it.

## Deviation
- `openadapt mcpify serve` imports `fcntl` through openadapt-verify and crashes on Windows (checked 2026-12-03). On Windows the zero-token REA skill replaces it. On macOS/Linux, `adapters.openadapt.mcp_entry()` exposes compiled demos through the AutoLoader.

## Protocol
New events: `tier.verified{step, ok, how?, ratio?}` and `halo.state{state, reason?}`. `CHANGELOG_ONBOARDING.json` Try-This-Now items may carry `params`.
