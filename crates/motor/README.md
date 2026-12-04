# merope-motor

The Motor Daemon from ADR-001. It handles input synthesis with human-like kinematics, the Input Control Mutex with low-level hooks, accessibility (UIA and AX), screen capture with ROI diff, preflight checks and the demonstration recorder. It speaks JSON-RPC 2.0 according to `protocol/merope-rpc.schema.json`.

## Run

```
cargo build -p merope-motor
merope-motor                       # serve on \\.\pipe\merope-motor-<user> (Windows) or $TMPDIR/merope-motor.sock (0600)
merope-motor --endpoint NAME       # another pipe name or socket path
merope-motor --stdio               # newline-delimited JSON on stdin/stdout (tests)
merope-motor preflight --json      # [{check, ok, fix_hint, deeplink}]; exits 1 if any check fails
merope-motor dry-run move --from 10,10 --to 900,500 [--seed 7] [--profile fast]   # path + bbox, no input
```

- **Framing.** The pipe and socket use a u32 little-endian length prefix followed by the JSON. `--stdio` uses one JSON object per line.
- **Security.** The Windows pipe has a DACL that allows only SYSTEM and the current user, and it rejects remote clients. When `MEROPE_RPC_TOKEN` is set, `sys.hello` must carry the same token. Otherwise it returns -32014, which it also returns when the protocol major version isn't 1. Every other method needs `sys.hello` first.
- **Seed.** `MEROPE_MOTOR_SEED` pins the motion seed so runs are reproducible.

## Methods

| Method | Notes |
|---|---|
| `sys.hello` `sys.ping` `sys.shutdown` | hello checks the protocol version and the token |
| `mutex.acquire{task_id, mode: yield\|focus_lock, ttl_ms}` `mutex.release{task_id}` | Events: `mutex.preempted{task_id, cause}` and `mutex.killed{task_id, cause:"esc"}` |
| `motor.move` `motor.click` `motor.drag` `motor.scroll` `motor.type` `motor.key` `motor.paste` | Need the mutex: -32010 if it isn't held or was preempted, -32015 after Esc. With `dry_run` they return `{bbox_preview, path}` and inject nothing. |
| `ax.snapshot` `ax.find` `ax.invoke` `ax.set_value` `ax.read` | `ax.find` returns the element or `null`. `ax.read` returns `{value}`. A `ref` or `query` that matches nothing returns -32004. |
| `screen.capture` `screen.roi_diff` `screen.settle` | Images are PNG in base64, at most 1024 px on the long side. Baselines live in an LRU of 16. `roi_diff` returns `{changed, ratio, phash_dist}`. |
| `preflight.run` | Windows: DPI per-monitor-v2, UIA root, LL hooks, integrity level and UIPI, input desktop. macOS: Accessibility, Screen Recording, Input Monitoring, Automation (System Events). |
| `record.start{recording_id, dir, keyframes}` `record.stop{recording_id}` | Writes `dir/events.jsonl` and `dir/kf_<n>.png`. See `src/recorder.rs` for the fields. |
| `halo.attach{target}` `halo.detach` | Polls the window every 50 ms and emits `halo.geometry` and `ax.window_moved` |

Methods that are in the schema but belong to the Orchestrator (`palette.*`, `skill.*`, `task.*`) return -32601 with `data.owner`.

## Layout

The pure modules are unit-tested on every platform:
- `kinematics.rs`: Bézier path, Fitts, minimum-jerk, tremor, overshoot, scroll, typing cadence
- `mutex.rs`: the `Core` state machine
- `input.rs`: classifies events as ours or physical
- `ax/mod.rs`: query matching and role mapping
- `screen/diff.rs`: dHash and changed-pixel ratio
- `recorder.rs`: key helpers

Platform code:

| Area | Windows | macOS |
|---|---|---|
| Synthesis | `synth/win.rs` | `synth/mac.rs` |
| Hooks | `hooks/win.rs` | `hooks/mac.rs` |
| Accessibility | `ax/uia.rs` | `ax/mac.rs` |
| Window info | `winfo.rs` | `winfo.rs` |

On Linux the crate builds, and every platform call returns PermissionMissing or "unsupported".

Synthetic events carry `0x4D45524F` ("MERO"):
- Windows: in `dwExtraInfo`
- macOS: in `kCGEventSourceUserData`

The hooks classify any event that doesn't carry the marker as physical input.

## Dependencies

| Crate | License | Use |
|---|---|---|
| serde, serde_json | MIT OR Apache-2.0 | wire types |
| tokio | MIT | pipe, socket and stdio transport |
| rand, rand_chacha | MIT OR Apache-2.0 | seeded, reproducible kinematics |
| image (png only) | MIT OR Apache-2.0 | resize, PNG, diff |
| base64 | MIT OR Apache-2.0 | PNG payloads |
| regex | MIT OR Apache-2.0 | `AxQuery.name_re` |
| xcap (Windows, macOS) | Apache-2.0 | screen capture |
| windows (Windows) | MIT OR Apache-2.0 | SendInput, LL hooks, clipboard, DPI, token, pipe DACL |
| uiautomation (Windows) | Apache-2.0 | UI Automation |
| accessibility-sys (macOS) | MIT OR Apache-2.0 | AXUIElement FFI |
| core-graphics, core-foundation (macOS) | MIT OR Apache-2.0 | CGEvent, CGEventTap, CF types |
| arboard (macOS) | MIT OR Apache-2.0 | private pasteboard (concealed type) |
| embed-resource (build) | MIT | embeds `assets/merope-motor.manifest` |

The transitive tree uses only permissive licenses: MIT, Apache-2.0, BSD, Zlib, Unlicense and Unicode-3.0.

## Assets

- **`assets/merope-motor.manifest`.** PerMonitorV2 DPI awareness and `asInvoker`. `build.rs` embeds it into the binary only, not into test harnesses. Startup also calls `SetProcessDpiAwarenessContext(PER_MONITOR_AWARE_V2)`.
- **`assets/entitlements.plist`.** Hardened runtime plus `com.apple.security.automation.apple-events`, with no sandbox. Sign with `codesign -o runtime --entitlements`.

## Tests

```
cargo test -p merope-motor      # unit tests + tests/stdio_smoke.rs (dry-run only; nothing is injected)
cargo clippy -p merope-motor --all-targets -- -D warnings
```

No test injects real input: real `motor.*` calls in the tests run without the mutex, so they fail with -32010 before any input is sent.

## Known limits

- **macOS hasn't been run.** It passes `cargo check` and `cargo clippy --target aarch64-apple-darwin` but has never run on a Mac.
- **macOS paste restores text only.** Windows restores every HGLOBAL clipboard format.
- **Typed text in recordings.** It is derived from key presses with a US-layout guess. Synthetic Unicode typing is exact.
- **`clear_field`** is `Runner::clear_field` (Ctrl/Cmd+A, then Backspace). It is not an RPC method yet.
