# Merope plugin API

A feature is a module `merope/<name>.py` with `setup(app)` (and optionally `shutdown(app)`). `main.py` loads
these names in order if the file exists: memory, page_reader, system_tools, dictation, drive, jobs, proactive,
highlighter, extras. A plugin must never crash the app: catch your own errors, and degrade quietly if an
optional dependency is missing.

Ground rules
- Don't edit core files (main.py, protocol.py, tools.py, providers.py, merope/ui/*, capture.py, snap.py, fxclient.py)
  unless your brief says so. If you need a core change, describe it in your final report instead.
- Anything that changes the user's machine, sends data somewhere new, or acts for the user must ask first:
  register tools with `risk="ask"` (the registry shows a consent card), or call `app.consent(...)` yourself.
- Keep prompt text short. Every turn pays for the system prompt and tool list.
- Persist plugin data under `ROOT / "data" / ...` (`from merope.config import ROOT`). Never commit secrets.
- Threads: the Qt GUI runs on the main thread. Anything that touches QObjects/QML goes through `app.ui(fn, *args)`
  (safe from any thread, in order per calling thread). Never call `app.consent` or other blocking calls on
  the GUI thread (it works, but spins a nested event loop and logs a warning).

## The app object

| member | what it does |
|---|---|
| `app.cfg`, `app.save_config()` | config dict (config.json) and save |
| `app.ui(fn, *args)` | run fn on the GUI thread (see UI below) |
| `app.tools.register(Tool(...))` | add a model tool (see merope/tools.py: name, description, args hint, risk, fn(args, ctx)->str, describe(args)) |
| `app.add_context(fn(text, shot) -> str\|None, label=None)` | extra text appended to the user's turn (page text, memories, highlights). `label`: the activity line Chat shows when fn adds something ("Read the page") |
| `app.add_shot_hook(fn(img, mon) -> img)` | edit the full-resolution PIL screenshot before encoding (mon = mss monitor dict) |
| `app.add_prompt_extra(fn() -> str)` | text added to the system prompt (short!) |
| `app.add_hotkey(name, default_key, on_press, on_release=None)` | a key; users override with config.json `hotkeys.<name>`. Callbacks take no args, run on the keyboard hook thread: return fast, start threads for work |
| `app.hotkey(name)` | the effective key for a hotkey name |
| `app.on_fx_event(fn(ev))` | events from the overlay process (see fx ops below) |
| `app.consent(title, detail, allow_label="Allow", can_always=True)` | blocking approval card → "allow" / "always" / "deny" |
| `app.speak(text, marks=())` | say a line (and draw marks) without the model |
| `app.ask(text, typed=False)` | start a normal model turn as if the user said text (`typed=True`: spoken only when config `chat.read_aloud` is on, the default) |
| `app.complete(system, text, images=())` | one-shot model call, returns the full text (no tools, no speech). images = list of (b64 jpeg, caption) |
| `app.turn(text)` | run a turn synchronously (blocking) |
| `app.log(who, text)` | a line for the Chat page ("you", "merope", "sys"); emitted as event `chat` (kind user/say/note) |
| `app.add_page(...)`, `app.add_settings_page(...)`, `app.open_page(...)`, `app.on/emit` | the window (see UI below) |
| `app.panel.add_tab(...)` | **removed** with the Tk panel: prints a notice and returns None. `panel.add_line`, `set_stats`, `toggle` still work (shim) |
| `app.earcon(name)` | play a short cue in the overlay (names below) |
| `app.set_state(state, label)` | notch + cursor state: idle, listening, transcribing, thinking, speaking, error, or any custom label |
| `app.fx.send(op=..., ...)` | raw overlay command; also fx.draw(mark), fx.clear(), fx.say(text), fx.card(q, a) |
| `app.stt.transcribe(np_float32_16k) -> str` | Whisper (None in --selftest) |
| `app.provider`, `app.provider.s` | current model provider and its settings (`coords` is "pixels" or "norm1000") |
| `app.speaker` | TTS (`say(text, on_start)`, `after_all(cb)`, `interrupt()`) |
| `app.is_idle()`, `app.last_activity` | for proactive features |
| `app.cancel()` | what Esc does: stop speech, clear drawings, bump `app.turn_id` |
| `app.history` | list of {"role","content"} for this session |

Tool context `ctx` passed to `fn(args, ctx)`: `{"app", "shot" (capture.Shot of this turn), "text" (user's words), "cancelled" (callable)}`.

## Model reply protocol (merope/protocol.py)

```
SAY: spoken sentence
MARK: {"type":"ring|box|point|arrow|highlight|text|note|button|chart", ...}
TOOL: {"name":"...","args":{...}}
```
Coordinates: pixels of the screenshot for "pixels" providers, 0-1000 grid otherwise; main converts every mark to
the 0-1000 grid of the turn's monitor before it reaches the overlay.

## Overlay process ops (merope/fx.py, JSON lines)

Send with `app.fx.send(op=..., ...)` (or the FxClient helpers `earcon`, `ptt`, `job`, `job_remove`, `hop`,
`figure`, `scroll_follow`, `multi_color`). One
bad command is logged to the overlay's stderr and ignored; it never takes the overlay down. Look: BRAND.md.

| op | fields | what it does |
|---|---|---|
| monitor | left, top, w, h (physical px) | the turn's monitor; marks are placed on it |
| draw | mark {type, ...} on the 0-1000 grid | ring, box/frame, arrow/line/underline, highlight (gold wash), text, point/target (orbit click ring, optional `frame`, `label`), note, button, chart, figure (below). Any mark may carry `color` (#hex) and `important` (true = gold, once per turn) |
| clear | | erase every mark (buttons fade and close); also resets the turn's target colours |
| state | state, label | notch + star: idle, listening (star breathes with `level`), transcribing/thinking (Pleiades orbit), speaking (pulse + word bubble, hops once), error, or any label |
| level | v 0..1 | microphone level |
| say | text | the line being spoken (word-by-word bubble) |
| card | q, a | answer card in the dock |
| job | id, title, state, detail, agent? | job card in the dock. `agent` {key, name, color, role} (optional): a small solid star in `agent.color` before the title (the name is prefixed as "Name · title" unless the title already starts with it), and `agent.color` is the card's accent (a line under the night band and a left edge; side cards show just the star). Without `agent` the card looks as before. state: Queued, Working, NeedsYou, Done, Failed, Stopped (unknown → Working). Badge colours: Working/Done #1ACB4B, Failed #D9543D, Queued #2F7CF6, NeedsYou gold, Stopped grey; Working cards shimmer, and the idle notch bar shows HeyClicky's green working sweep. Done / NeedsYou make the star hop. Repeat the op to update (title/detail kept if omitted) |
| job_remove | id | drop the job card |
| earcon | name | short synthesized chime (< 0.6 s, quiet, B major pentatonic): agent-launch, agent-done, agent-needs-you, agent-close, text-open, text-send, text-receive, question, skill-up, skill-down, reveal |
| ptt | down | push-to-talk held/released. While held, a left-button drag draws the gold highlighter trail (8 DIP, alpha 0.55, 1 s fade per point, centripetal Catmull-Rom, 68 Hz, 1.5 DIP spacing, starts after 8 DIP). The canvas stays click-through, so the app under the pointer also sees the drag |
| hop | | make the star hop (squash, leap, land, stardust puff) |
| paused | paused | tray menu shows Pause/Resume to match the app |
| config | color, clear_after_s, pen_sounds, earcons (bool), volume (0-2), scroll_follow (bool, default true), multi_color (bool, default true), captions, cursor_updates, hide_cursor, shake_detach, highlight, hand_font, capturable, device | `color` overrides the brand starlight #9DB8FF for the star and ink (and is the first target colour) |
| quit | | exit |

New mark types (coordinates on the 0-1000 grid like the others):
- `note` {x, y, text}: sticky note (top-left at x,y, kept on screen), handwritten, tilted, drawn in with a hop.
- `button` {x, y, text, action, value}: a real clickable pill centred at x,y (its own small window; the canvas is
  click-through). A click plays a press + gold stardust burst and emits `button`. Unanswered buttons keep the
  canvas from auto-clearing, and time out after 90 s. A row of buttons pops in one after another.
- `chart` {x, y, w, h, kind "bar"|"line", labels, values, title}: night panel (min 240x160 DIP), drawn
  progressively; the largest value is gold. Non-numeric values count as 0; at most 16 values.
- `figure` {id, x, y, w, h, title, look/style "studio"|"illustrated", parts | preset, camera, labels, readout,
  move}: a 3D model drawn by Merope's software renderer (merope/fx3d.py; no Qt 3D; full parity table in
  rea-heyclicky findings/10-3d.md). x, y = top-left (omitted: a square of 46 % of the screen's short side on the
  right). `preset`: atom, solar (solar system), molecule (methane), dice, globe (lat-long), dna, gear (gear train),
  arrows (vector field), house, tree, cup (coffee cup), spring; preset fields can be overridden.
  - Part `shape`: box | sphere | cylinder | cone | torus | capsule | plane | arrow | tube (hollow, `inner` ratio) |
    lathe (`profile` [[r,y],...]) | pipe (`points`, `r`, `closed`) | spring (`r`, `h`, `coils`, `wire`) | gear
    (`r`, `teeth`, `tooth`, `w`, `hole`; axle along z) | extrude (`pts` [[x,y],...], `depth`) | poly (`faces` 4, 6,
    8, 12, 20) | blob (`seed`, `lumps`) | surface (`fn` "0.4*sin(3*u)*cos(3*v)" over u, v in -1..1, or `grid`) |
    washer (flat ring) | group (an empty parent). Aliases: cube, ball, cyl, rod, disc, pyramid, ring (= torus),
    donut, pill, hose, wire, helix, coil, cog, prism, gem, rock, cloud, terrain, annulus. `arrow` with `points` is a
    flow arrow along a smooth curve (`r`, `head`, `headR`). Options: sphere `dome`, cylinder `top` (frustum ratio)
    and `open`.
  - Placement: `pos`/`at` [x,y,z] (y up, z towards you, any units: the camera frames the whole model, motions
    included), `size` [w,h,d] or a number (or `r`/`h` for round parts; for lathe/pipe/spring/gear/extrude, which are
    built in world units, `size` fits their box), `rot` [deg x,y,z], `dir`/`axis` (which way it points; `axis` is the
    motion axis when the part has a motion), `from`+`to` (a rod between two points), `name`, `parent` (a name or an
    index: the part rides its parent's position, turn and motion), `copies` {count, step, turn}, `around` {count,
    axis, center, arc}, `mirror` "x" | ["x","z"], `cut` true | "x" | {axis, at} (sliced open, inside hatched).
  - Material `mat`: steel, alu, titanium, chrome, brass, copper, gold, iron, black, rubber, glass, water, wood,
    ceramic, paper, gloss, paint, plastic, soft, matte, metal, glow, optionally ":tint" ("paint:red", "glow:orange";
    a bare colour = gloss). `color` takes #hex or a tone name (red, orange, yellow, cream, tan, brown, pink, lilac,
    violet, sky, blue, navy, teal, cyan, mint, green, leaf, grass, grey, white, black, ...: real colours in the
    studio look, marker colours in the illustrated one). `glow` true | 0..1, `opacity`, `rough`, `metal`.
  - Motion `motion`: spin | bob | orbit | path | pulse (or a list / {"orbit": {...}}), with `axis`, `period`,
    `speed`, `amount` (bob distance, pulse fraction), `center` (orbit), `points`/`path` + `once` (path). `tick`
    {pos: [ex, ex, ex], rot: [...], scale, show, glow}: safe expressions in t (seconds since the part landed;
    sin cos tan abs exp sqrt min max clamp mod fract smooth floor sign atan2 log, pi tau) evaluated every frame;
    ticks are switched off if they push a frame past the 8 ms budget.
  - Growth: parts grow in with a hop and a stardust puff, spread across the spoken line the mark arrives with (the
    overlay knows the line's length from `say`/`caption` dur); `beat` 0, 1, 2 ... groups parts into beats across
    the line; copies follow their original quickly; children land after their parent.
  - Camera: `camera`/`view` {tilt, turn (yaw offset), yaw, zoom 0.5..3, fov, spin (turn speed 0.25..3, false =
    still, "swing" = rocks ±32° to show the front), target}; legacy `tilt`, `yaw`, `turn` false still work.
  - Later beats: a mark with the same `id` extends the figure on screen: more `parts` (growing in now), a tweened
    `camera`, `labels`, `readout`, `move` [{part (name or index), to, rot, secs, delay}] glides.
  - Labels: a part's `label` (and `side` left|right), or `labels` [{at: [x,y,z] | part: name, text, side, beat}].
    Studio: night pills on starlit leaders; illustrated: small parchment paper flags on ink leader capsules
    (`labels`: "flag" | "pill" overrides). `readout` {key: value} shows a small night card in the corner.
  - Looks. Studio: hemisphere ambient + wrapped key + soft fill + GGX-ish specular, a procedural softbox
    environment for metals, fresnel glass, starlight rim, soft-shoulder tone curve, ambient-occlusion-ish darkening
    (near the floor, insides), a contact shadow and every part's shadow cast from above onto the floor.
    Illustrated: three flat marker bands, hatching on the shadow side, cut faces and cast shadows, night ink
    outline (silhouettes, creases, open edges).
  - Rendering: uniform spheres are shaded discs, hairline tori are 3D polylines, everything else is triangles:
    <= 3200 per figure (detail is lowered to fit), back faces culled, painter's-algorithm depth sort (parts nested
    inside other parts can poke through). Cached image at most 30 fps, fewer when a frame costs more than 8 ms, and
    none at all when nothing moves (`spin` false, no motions/ticks).

Target colours (`overlay.multi_color`, config `multi_color`): every distinct target pointed at in a turn gets its
own colour, in order the user's `color` (starlight by default), nebula cyan #52D6FF, rose #FF8FB3, mint #7BE0B5,
light violet #B9A6FF; gold #FFC95C only for one mark per turn flagged `important`. A mark whose target point lies
on or near an earlier target of the turn takes that target's colour (an arrow's head end, a `text` label within
~110 DIP of a box), so related marks match. A mark's own `color` wins. The highlight wash stays gold unless it has
a `color`. The companion star's stardust trail takes the colour of the target it flies to (and of the stroke it
rides). A turn's colours start over after `clear`, when nothing is left on screen, or on state listening/thinking.

Scroll following (`overlay.scroll_follow`, config `scroll_follow`; HeyClicky 1.1.7): while marks are on screen the
overlay watches for scrolling (a WH_MOUSE_LL wheel hook on its own thread, installed only then; PgUp/PgDn, arrows,
space, Home/End and scrollbar drags by polling) and keeps a grayscale baseline of the screen columns under the
marks (mss, overlay windows excluded from capture; refreshed every 2 s while nothing scrolls). ~80 ms after a
burst settles it grabs the columns again and, per group of marks (all marks of one `draw`), finds a textured band
next to the group's anchor by normalized cross-correlation (coarse 4x, then full resolution; whole height, plus
horizontal when the scroll was horizontal). The group glides there on a spring; a group over a region that did not
move (a sidebar) stays; a group whose content left the screen fades out (HeyClicky "skipped: it scrolled out of
view"). Click rings keep their hit area and buttons move their windows with their offset. Up to three follow-up
checks catch smooth scrolling that is still running. Code: merope/fx_scroll.py (`estimate_shift` is pure).

Clear pill (HeyClicky 1.1.6): a small night pill "Clear" under the notch island, shown only while something is
drawn (and hidden while the dock is open). It pops in with a hop; a click erases every mark with the usual erase
animation and emits `cleared`.

Events on stdout (`app.on_fx_event`):

| event | fields | when |
|---|---|---|
| notch_click | page? | notch clicked (main opens the window on `page` or Chat) |
| card_click | index (among answer cards, newest = 0) | focused answer card clicked |
| job_click | id | focused job card clicked |
| target_clicked | | the user clicked inside a click ring |
| cleared | | the user pressed the Clear pill under the notch (the drawing is erased) |
| button | action, value | a `button` mark was clicked |
| highlight_pending | | a highlighter drag started during this push-to-talk hold |
| highlight | strokes [[[x,y],...],...], bbox [l,t,r,b] | push-to-talk released after highlighting; physical screen px; all strokes of the hold; then cleared |
| tray_open | | tray icon left-click or "Open Merope" |
| tray_pause | paused | "Pause/Resume listening" (the overlay flips its own label) |
| tray_quit | | "Quit" |

Assets: `python -m merope.fx --assets` writes `merope/assets/merope.png` (512), `merope-<16..256>.png` and
`merope.ico` (also created on first start if missing). Debug: `MEROPE_FX_CAPTURABLE=1` makes the overlay visible
to screenshots.

`highlighter` plugin: keeps the latest `highlight` (ignored after 20 s; the screenshot hook waits up to 150 ms
when a highlight is still on its way), paints the strokes onto the turn's screenshot in gold, and adds context
"The user highlighted an area (bounds in the model's coordinates) while asking; text under the highlight: ..."
(UI Automation along the strokes: TextPattern line under each point, else Name/Value, max 1500 chars, ~350 ms).

## System tools, dictation and drive (system_tools.py, dictation.py, drive.py, winput.py)

| tool | args | risk |
|---|---|---|
| shell_exec | {"command", "cwd"?} | ask; PowerShell -NoProfile -NonInteractive, 60 s, Esc kills it; default folder = workspace |
| file_read | {"path", "offset"?} | safe inside `ROOT/data/workspace`, otherwise asks (app.consent); 20 KB per call |
| file_list | {"path"} | same as file_read |
| file_write | {"path", "content", "append"?} | ask; card shows path + first 8 lines |
| insert_text | {"text"} | ask; card shows text + target window; pastes via private clipboard, then restores it |
| copy_to_clipboard | {"text"} | safe |
| open_url | {"url"} | safe; http/https only; logged in Chat |
| open_path | {"path"} | ask; programs/scripts always re-ask even if "Always allow" was chosen |
| drive | {"goal", "max_steps"? <= 20} | ask; screenshot -> one JSON action per step -> SendInput. Stops on done, max_steps, Esc, 3 failures in a row, or when you move the mouse |

Relative paths resolve inside the workspace. Hotkey `dictation` (default **F8**): hold to dictate, double-tap for
hands-free (next press ends it), Esc cancels. Config: `"dictation": {"cleanup": true, "words": [...]}`;
the first dictation asks once before pasting into other apps. `"drive": {"preview_s": 0.7, "snap": true}`.

`merope/winput.py` (shared): `paste_text(text, hwnd)`, `set_text/get_text/snapshot/restore` (clipboard, with
ExcludeClipboardContentFromMonitorProcessing / CanIncludeInClipboardHistory=0 / CanUploadToCloudClipboard=0),
`parse_combo`, `press_combo`, `type_text`, `click_inputs`, `wheel_inputs`, `move_to`, `foreground`, `focus_window`.
Injected events carry `dwExtraInfo = MEROPE_SIGNATURE`.

## Jobs (merope/jobs.py, jobs_core.py, jobs_ui.py)

Background work through the official Claude Code CLI on the user's Claude subscription (`claude` must be on PATH;
otherwise the plugin registers nothing and logs one line). `app.jobs` is the `JobManager`.

- Lifecycle: Queued → Working → NeedsYou → Done / Failed / Stopped. At most `jobs.max_parallel` (2) run at once.
- Each job: folder `data/jobs/<id>/` (results in `output/`, CLI logs in `.merope/`), record in `data/jobs/jobs.json`
  (id, title, task, state, created, updated, session_id, summary, answer, ask, error, detail, routine_id, archived).
- Run: `claude -p <prompt> --output-format stream-json --verbose --model <jobs.model|sonnet> --permission-mode
  acceptEdits --add-dir <folder> --tools <built-ins> --allowedTools <list> --append-system-prompt <contract>
  --setting-sources local [--resume <session>] [--mcp-config data/jobs/mcp.json] --strict-mcp-config`, cwd = folder,
  ANTHROPIC_API_KEY / ANTHROPIC_AUTH_TOKEN removed. Tools: Read Write Edit Glob Grep WebSearch WebFetch, + Bash if
  `jobs.allow_commands`, + `mcp__<name>` per enabled connection. `jobs.timeout_minutes` (30) kills a run.
- Final reply contract (lines or `<TAG>…</TAG>`): `SUMMARY:` (spoken), `ANSWER:`, `ASK:` / `WAIT_FOR:` (→ NeedsYou;
  the answer resumes the session), `ROUTINE: {"title","task","every_minutes"|"at"}` (user is asked), `LEARNED:`
  (kept in data/jobs/learned.json and added to later jobs' prompts).
- Overlay: `fx.send(op="job", id, title, state, detail)` on every change (progress throttled to 2/s),
  `op="job_remove"` when archived; `{"event":"job_click","id"}` runs `app.open_page("jobs", select=id)`.
  Earcons: agent-launch, agent-needs-you, agent-done, agent-close (failed/stopped).
- Consent: every new job shows a card (task, folder, model, tools, connections) unless the user chose "Always
  allow" (stored as tools.always_allow.start_job). Routines are approved once when created (`approved: true`).
- Model tools: start_job {task, title?}, job_status {id?}, answer_job {id, answer}, stop_job {id},
  open_job_output {id} (ask), create_routine {title, task, every_minutes? | at "HH:MM"} (ask). Ids also match a
  title fragment. While a job needs the user, one short prompt line lists it so a spoken reply can go to answer_job.
- Routines: config.json `routines` [{id, title, task, every_minutes | at, enabled, approved, failures, last_run}];
  checked every 30 s; a routine whose job is still queued/working is skipped; paused after 3 failures in a row.
- Connections: config.json `jobs.connections` [{name, enabled, type "stdio"|"http", command/args/env | url/headers,
  token_env?}]. Default `browser` = Playwright MCP (`cmd /c npx -y @playwright/mcp@latest`), disabled. Tokens live
  in secrets.bin under `mcp:<name>`; mcp.json only holds `${MEROPE_MCP_TOKEN_<NAME>}` (header `Authorization: Bearer`
  for http, env `token_env` for stdio) and the value goes in the CLI's environment. Hosted app connectors (Gmail,
  Outlook, Jira, Slack…) are added as remote MCP servers (url + token) or the user's own MCP servers.

## Integrations (merope/integrations.py, ui/integrations_backend.py, components/IntegrationsList.qml)

Click-to-connect apps, HeyClicky style (CONNECTED / AVAILABLE INTEGRATIONS, search, Connect), but without a hosted
backend: each app is an official vendor-run remote MCP server and Merope signs in with standard MCP OAuth 2.1 itself.

- Catalog: `integrations.DEFAULT_CATALOG` (27 apps, each verified on the vendor's docs; `source` per entry), plus
  optional `data/integrations_catalog.json` (a list or `{"integrations": [...]}`, same fields; same id replaces).
  Fields: `id` (also the MCP server name jobs see), `name`, `category`, `url` (streamable HTTP endpoint), `auth`
  `"oauth" | "token" | "none"`, `docs`, `source`, `description`, optional `token_hint`, `token_url`, `monogram`.
  Tiles show a monogram on a colour (no vendor logos). Left out on purpose: apps whose OAuth needs a pre-registered
  client (Asana, HubSpot, Slack, Box, Figma, Vercel) and SSE-only servers; add those as custom connectors.
- Connect (`auth: "oauth"`): probe = JSON-RPC `initialize` (401 + `WWW-Authenticate: Bearer resource_metadata=…`)
  → protected-resource metadata (RFC 9728, path-inserted then root) → authorization-server metadata (RFC 8414, then
  OIDC discovery) → dynamic client registration (RFC 7591, `client_name: "Merope"`, public client) → PKCE S256 +
  state → system browser → loopback `http://127.0.0.1:<random port>/callback` (state checked; a night-sky
  "Connected — you can close this tab" page) → token exchange with the RFC 8707 `resource`. Failures are
  `OAuthError.kind` (HeyClicky's McpOAuthFailure names: DiscoveryFailed, RegistrationFailed, StateMismatch,
  AuthorizationDenied, TokenExchangeFailed, TimedOut (5 min), Cancelled, RefreshFailed, …).
  `auth: "token"`: a paste-a-key dialog (`connect_token`). `auth: "none"`: connects at once.
- Storage: access token in secrets.bin (DPAPI) under `mcp:<id>`; refresh token, expiry, token endpoint, client id,
  resource, account label under `mcp-oauth:<id>` (JSON). Config: `jobs.connections` gets `{"name": id, "type":
  "http", "url", "enabled": true, "integration": id, "auth", "note", "added"}`, so jobs get it through jobs_core's
  mcp.json unchanged (`Authorization: Bearer ${MEROPE_MCP_TOKEN_<ID>}`). A custom connector with the same name blocks
  the connect. Disconnect removes the entry and both secrets.
- Refresh: `app.integrations` (IntegrationManager, created by `create_shell`) checks every 60 s and refreshes tokens
  that expire within 5 min. Hook for the jobs plugin (not wired yet): call `integrations.ensure_fresh(app, name)` for
  each enabled connection in `JobManager.plan()` before reading the tokens (HeyClicky's
  RefreshConnectorTokensBeforePrepareAsync). A job keeps the token it started with, so a run longer than the
  token's lifetime (often 1 h) can lose access mid-run.
- Test: `initialize` → `notifications/initialized` → `tools/list` (all pages; JSON or SSE replies) → `DELETE` the
  session. Counts tools only; no other calls.
- UI: `Pages.backend("integrations-catalog")` → IntegrationsBackend: `connected` / `available` DictListModels (roles
  `id name category description monogram color auth status statusLabel tone account detail busy error step docs url
  token_hint token_url`), `query`, `total`, `connectedTotal`; slots `search(text)`, `connectApp(id)` →
  `{ok, needsToken, message}`, `connectToken(id, key)`, `cancel(id)`, `disconnectApp(id)`, `test(id)`, `openDocs(id)`,
  `openTokenPage(id)`, `isIntegration(name)`. (The slot names avoid QObject's own `connect` / `disconnect`.)
  `IntegrationsList { width: …; backend: Pages.backend("integrations-catalog") }` is the full list (search,
  CONNECTED rows with status chips Connected / Needs sign-in / Token expired / Error, AVAILABLE tiles with a spinner
  and step while signing in, the key dialog); props `columns`, `showSearch`, `showHeadings`, `maxAvailable`.
  Settings › Integrations shows it above the custom connectors.

## Page reader, memory, proactive, extras

- `page_reader`: reads the window in front with UI Automation on a 2-thread worker pool (own COM apartment each)
  under a 400 ms deadline. Order: selection (focused element or document TextPattern.GetSelection), then the
  document text (browsers: the Document element; other apps: the largest element with a TextPattern), then a cached
  FindAll walk of Text/Edit/Hyperlink/ListItem/DataItem/... names and values (de-duplicated, password fields
  skipped). It is sent only when the question sounds like reading (read, summarize, this page/email/..., selected,
  explain this, translate, reply to...) or when text is selected. Merope's own windows (`snap.skip_pids`) are skipped;
  a question typed in the panel uses the last non-Merope window. config `page_reader`: `mode` auto|always|off,
  `max_chars` 4000, `deadline_ms` 400.
- `memory`: `data/memory.json` [{id "m1", text, created, last_used, uses}]. Tools `save_memory {"text"}`,
  `forget_memory {"id"|"text"}`, `list_memories {}` (all safe). Near-duplicates (same normalized text, containment, or
  token Jaccard >= 0.75) update the existing memory. Context: all memories when they fit in 800 chars, else ranked by
  keyword overlap x2 + recency 1/(1+days) + small use bonus. Sidebar page "Memory"; `MemoryStore.listeners` (fn() after every save) drive refreshes.
  Items also carry `source` told|learned|agent, `category`, `confidence`. `merope/learn.py` (set up by memory,
  `app.learner`): background fact extraction after every 3 finished turns or 10 min (config `memory.auto_learn`,
  default on; `memory.learn_sensitive`, default off; secrets never), answer-style profile (`data/style.json`, one
  prompt line), profile + relevant memories + recent earlier-session exchanges as the turn context (<= 1500 chars),
  `data/jobs/learned.json` imported as agent memories, the four-question interview. `app.learner.profile_text()` is the
  compact profile (<= 600 chars) for other prompts.
- `proactive`: `quiet_reason(app, meeting=False)` -> None | "busy" | "fullscreen" | QUNS name | "focus_assist" |
  "on_call" (use it before any unprompted speech; `MEROPE_IGNORE_QUIET_CONTEXT=1` disables it). `meeting=True` lets
  Focus assist / quiet time through but never a fullscreen app or a call. Lanes: morning greeting (once a day, on the
  first input inside `morning_window`, 10 s arm delay), meeting countdown from `ics_url` (fetched every 10 min;
  UTC, TZID (IANA if tzdata is installed, else local wall time), floating times, DAILY/WEEKLY RRULE with
  INTERVAL/COUNT/UNTIL/BYDAY, EXDATE, RECURRENCE-ID; all-day and cancelled events skipped), idle check-in
  (`checkin_minutes`, 0 = off). State in `data/proactive.json`. It also handles overlay `button` events:
  `open_url` (http/https/msteams/zoommtg only) and `ask`. config `proactive`: `morning`, `morning_window`, `ics_url`,
  `lead_minutes`, `checkin_minutes`, `respect_focus_assist`.
- `extras`: Settings > General (a schema page: launch at login, pause, proactive, page reader, shortcuts written to
  `hotkeys.<name>` and, for push_to_talk/stop, also the legacy `hotkey`/`clear_key`); launch at login is the HKCU Run
  value "Merope" running `.venv\Scripts\pythonw.exe -c ...` (chdir to the project, log to `data/merope.log`, run
  `merope.main`); the onboarding tour runs once when `onboarding_done` is not true (`run_tour(app)` replays it).
- `winutil`: foreground window/process helpers, `idle_seconds()`, `is_fullscreen_foreground()`,
  `notification_state()`, `focus_assist_profile()`, `mic_users()`.

## Companions: Merope and Atlas (merope/companions.py)

Two companions share one conversation. Merope (the star, starlight #9DB8FF, the Speaker's default voice) and Atlas
(her big brother: serious, grounded, dry humour; the code agent of agents_cast, so name/voice/colour come from
`jobs.cast.code`: am_michael, ember #FF9A6B, speed 0.92). `app.companions` (Companions) and `app.mood` (Mood).

- Who answers: `companions.active` ("merope" | "atlas" | "both"), `companions.switch(key_or_name)`,
  `companions.names()` -> [(key, name)], bus event `companion` (key, name, color) and fx op `companion` on change.
  Voice phrases ("Atlas, ...", "talk to Atlas", "let me talk to Merope", "both of you") switch at turn start.
- Protocol: the other companion may add `ASIDE <Name>: line` (spoken in its voice, a small bubble in Chat; max 1
  per turn and 1 in 8 / 4 turns for banter low / normal; never when the user is serious, stressed or tired or in
  quiet mode; 1-2 per turn in "both"). `MOOD: serious|neutral|playful|stressed|tired` is never spoken.
- History: replies by Atlas are tagged "Atlas: ...", asides "Atlas (aside): ..."; Merope-only replies stay plain.
- `app.speak(text, marks=(), who=None)`: who="atlas" speaks in his voice under his name.
- Mood: `app.mood.update(source, label, confidence)` (text cues, MOOD lines; hook for an audio-emotion layer).
- Quiet: "shut up for an hour", "quiet until tomorrow", "you can talk again", tool `be_quiet {minutes}`;
  `proactive.quiet_reason(app)` returns "user_quiet" meanwhile (meeting reminders still come). Tool `talk_to {who}`.
- Chatter: an unprompted line now and then (`companions.chatter`, `chatter_every` rare/normal/often = 90-180 /
  45-90 / 25-45 min) via `app.complete`, only 08:30-22:00, user active in the last 10 min but not typing, no turn in
  the last 5 min, no quiet reason. Chat events: `user`/`say` take `who`; `aside` (turn, who, text).
- config `companions`: active, banter off|low|normal, chatter, chatter_every, mood_adapt, chatter_hours. Quiet
  state: data/companions.json. Settings > Companions.

## HeyClicky watch (merope/heyclicky_watch.py, heyclicky_ui.py, settings/HeyClickyWatch.qml)

Watches HeyClicky updates and relates them to the user and to Merope. `app.heyclicky` is the `Watcher` (pure Python;
`fetch`, `idle_seconds`, `quiet`, `deep`, `repo`, `data`, `install_dir` are injectable).

- Sources: `https://heyclicky.com/changelog?p=windows` (requests, User-Agent `Merope/0.4`) parsed by
  `parse_changelog(html)` → `[{version, date (ISO), title, intro, items[{id, group, kind new|fix|improved, lead,
  text, tags}], source}]` (article.cl-entry markup; the page's JSON-LD release list as fallback; requester names are
  dropped). Snapshot `data/heyclicky/changelog.json`; `new_entries(snapshot, entries)` = unseen versions + seen
  versions that gained items (the first run only sets the baseline). Local install
  `%LOCALAPPDATA%\HeyClickyApp\current`: `sq.version` (version + releaseNotes markdown → items, so an installed
  version gets a report even before the site lists it) and the sha256 of `HeyClicky*.dll` (re-hashed only when
  size/mtime change). `data/heyclicky/state.json`: `install`, `install_prev`, `installs` (history), `last_check`,
  `last_daily`, `reported`, `pending_present`, `implement` (item id → job).
- Schedule: a 30 s tick; once a day after `check_time` while `app.is_idle()`; the install alone is re-checked 25 s
  after start. "Check now" = `watcher.check_async(manual=True)` (a "Nothing new" note in Chat when so).
- Report (`make_report`): `rank_items(items, interests(app), complete)` (profile `app.learner.profile_text()`, 14
  recent memories, chat titles + this session's questions; one model call returning JSON lines `{i, score 0-3, why}`;
  keyword overlap as fallback); `compare_items(items, MeropeIndex(repo), complete)` (item keywords searched in
  CHANGELOG.md released vs "In progress", PLUGINS.md, README.md, merope/*.py, ui/*.py and QML; heuristics → have /
  in_progress / partial / missing / maybe_bug / n/a, then one model call judges with that evidence) → recommendation
  implement / skip / have / check. Score >= 2 = "This update you seem to care about: …", otherwise "Nothing here
  seems to interest you, but here's what changed: …". Saved as `data/heyclicky/reports/<v>.md` + `.json`; posted to
  Chat at once (a reply bubble with a synthetic int turn id >= 1e9 and "next" pills
  `Implement HeyClicky's “<lead>” in Merope`).
- Presenting: only when the user had input in the last 120 s and `proactive.quiet_reason(app)` is None (otherwise
  kept for up to 12 h): earcon, `fx.card`, button marks "Show report" (`action: "heyclicky_report"` →
  `open_page("settings/heyclicky", version=…)`) and up to 3 "Implement …" (`action: "ask"`, so proactive calls
  `app.ask`; an `add_context` hook points the model at `heyclicky_implement`), and `app.speak(spoken)` when `speak`
  is on.
- Deep code diff (`deep_diff`; consent card "Analyse HeyClicky's new code?", "Always" stored as
  `tools.always_allow.heyclicky_deep_diff`): only when the installed DLLs changed, on its own thread after the
  report. `DeepDiffer.run` runs `rea inspect-managed-members <dll> --format json` per changed DLL (below-normal
  priority, 15 min each, 40 min in all), reduces the output to `{types, Type::method, strings}` in a child process
  (`python -m merope.heyclicky_watch --inventory in out`; files > 400 MB skipped), keeps inventories in
  `data/heyclicky/inventory/<version>/` (the raw members.json is deleted) and diffs them (generated/interop names
  left out). The previous version's inventory is seeded from `../out/<dll>.members.json` when its sha256 matches.
  The summary becomes the report's "What changed in the code"; the full diff is `reports/<v>.diff.json`.
- Implement (`watcher.implement(item)`: tool, settings button, chat pill): always a consent card
  (`can_always=False`, even when start_job is always-allowed), then `app.jobs.start(task, consent=False,
  agent="code", add_dirs=[Merope repo])` = Atlas. `add_dirs` is passed only when `JobManager.start` accepts it;
  without it the task tells Atlas to put a patch in `output\patch.diff`. The task holds the item, its changelog text,
  Merope's status and evidence, related lines of the REA diff and pointers (README, PLUGINS, CHANGELOG, tests).
- Tools: `heyclicky_updates {}` (check now + latest report summary), `heyclicky_implement {item, version?}` (safe;
  asks itself). Config `heyclicky_watch`: `enabled`, `speak`, `deep_diff` (all true), `check_time` "10:00".
- UI: Settings › HeyClicky updates (`HeyClickyBackend`: `statusLine`, `latest`, `installed`, `checking`,
  `lastError`, `reports`, `items`, `selected*`; slots `checkNow`, `reportLatest`, `select`, `implement`,
  `reportPath`). Screenshots with fake data: `python -m merope.heyclicky_watch --preview data/ui-shots/W`.

## UI (merope/ui, Qt Quick)

One frameless window (`qml/Main.qml`): a sidebar of pages (Chat, Jobs, Memory, Settings, Help, plus plugin pages)
and a page area. A separate always-on-top consent card (`qml/Consent.qml`). Both are hidden from screen capture
unless config `ui.capturable` is true or `MEROPE_UI_CAPTURABLE=1`; during `capture.grab` they are always hidden.
Components and design tokens: `merope/ui/qml/components/README.md`. Screenshots of any page with fake data:
`python -m merope.ui.preview --page <id> --shot out.png` (`--all <dir>`, `--list`).

| API | what it does |
|---|---|
| `app.add_page(id, title, icon, qml, backend=None, order=50)` | sidebar page. `icon`: a `Theme.icons` name. `qml`: file name in `merope/ui/qml/pages/` or an absolute path; the root item must derive from `Page`. `backend`: a QObject or a factory `fn(app) -> QObject` (created lazily on the GUI thread), set as the page's `backend`. Core orders: chat 10, jobs 20, memory 30, settings 90, help 95 |
| `app.add_settings_page(id, title, subtitle, qml=None, schema=None, backend=None, after=None, icon="")` | a Settings sub-page: your own QML (`merope/ui/qml/settings/<file>` or absolute; derive from `Page`) or a declarative `schema` (below). `after`: id of the sub-page to follow (default: append) |
| `app.add_settings_search(id, entries)` | extra entries for the search box at the top of Settings (Ctrl+F / Cmd+F): `[{"title", "subtitle", "section", "keywords": [...], "anchor"}]`. `anchor`: title of the row or group to scroll to and highlight (default: `title`; `""` = top of the page). Every page's title and subtitle, and every row of a `schema` page (with its group heading), are searchable without this |
| `app.open_page(id, **args)` | show the window on a page; `"settings/<sub>"` opens a settings sub-page. `args` reach the page as `args` and `opened(args)` (e.g. `open_page("jobs", select=id)`) |
| `app.on(event, fn, ui=False)` / `app.off(event, fn)` / `app.emit(event, **kw)` | tiny thread-safe event bus. `fn(**kw)` runs on the emitting thread, or on the GUI thread with `ui=True` |
| `app.ui(fn, *args)` | run on the GUI thread |
| `app.config_bridge` | QML `Config`: `get("a.b", default)`, `set("a.b", value)` (coerced to the stored type, saved after 300 ms), `notify(key)` after editing `app.cfg` from Python (GUI thread), `add_hook(prefix, fn(key))` |
| `app.bridge` | QML `Merope`: `state`, `stateDetail`, `paused`, `hotkeys`, `reducedMotion`, `capturable`, `starPath`; slots `ask`, `cancel`, `openPage`, `speak`, `replayTour`, `copy`, `openPath`, `openUrl`, `toast(text, tone)`, `hotkey/hotkeyDefault/hotkeyTitle(name)`, `secretGet/secretSet(name)` |
| `app.consents` | QML `Consents` (the queue behind `app.consent`): `current`, `waiting`, `count`, `answer(id, result)` |
| `app.pages` | QML `Pages`: `pages`, `settings`, `backend(id)`, `get(id)` |
| `app.shell` | the windows (None until `main()` builds them after plugins load): `open(page)`, `show()`, `hide()`, `toggle()`, `excluded_from_capture()` |
| `merope.ui.models.DictListModel` | list model for QML: `set_items([{id, ...}])` diffs by id (GUI thread); roles = keys; `count`, `get(row)`, `indexOf(id)`, `upsert`, `remove` |

Events on the bus: `ptt` (down), `state` (state, detail), `chat` (structured turn events, below).

Chat (`merope/ui/chat.py`): `app.chat(kind, **fields)` emits a `chat` event. A turn sends `user` (turn, text,
source voice|typed|app), `activity` (turn, text, icon: "Looked at your screen", the `add_context` labels, a line
per tool), `say` (turn, text: each spoken line, appended to one reply bubble), `marks` (turn, count), `error`
(turn, text) and always one `end` (turn, cancelled, first_word, total, stt, tokens_in, tokens_out), also when the
turn is cancelled (Esc, push-to-talk) or fails. Without a turn: `say` (app.speak lines), `note` (text, tone),
`user` (dictation). `app.log(who, text)` maps to user / say / note. `app.chats` (ChatStore) keeps the current
session and writes `data/chats/<id>.json`; a new session starts on New chat or after 30 idle minutes (both reset
`app.history`); opening an old one loads its history. `app.chats.clear_all()` deletes every saved chat.

Config apply hooks (by key prefix, run on the GUI thread 60 ms after a change): `overlay.*` → `app.apply_settings()`,
`hotkeys.*` → legacy `hotkey`/`clear_key` kept in step + `app.bind_keys()`, `ui.capturable` → window capture
affinity, `ui.reduce_motion` → `Merope.reducedMotion`, `proactive.ics_url` → refetch the calendar (extras).
Settings pages (merope/ui/settings_backend.py) add: `tts.kokoro_voice/speed/volume` → the Speaker live,
`audio.input_device` → `Recorder.device`, `audio.output_device` → the Speaker (and overlay sounds when
`overlay.sounds_follow_output`), `stt.language` → the Transcriber, `ui.capturable` → also the overlay windows,
`ui.show_in_taskbar` → the taskbar button, `ptt_hold_delay_s` → rebinds keys. New overlay keys (all sent by
`app.apply_settings()`): `overlay.captions`, `cursor_updates`, `earcons`, `volume`, `hide_cursor`, `shake_detach`,
`highlight`, `hand_font`. Spoken lines show as captions at the bottom of the screen (fx op `caption` carries the
line's audio length from `Speaker.on_play`); the cursor bubble only shows pointing labels and job updates.

### Settings schema

`schema` is a list of groups `{"title", "footer"?, "advanced"?, "rows": [...]}` (or a flat list of rows = one untitled group). `"advanced": true` folds the group under "More options" (search still finds its rows). Give every row a one-sentence `subtitle`. Settings shows its pages in 8 sections (`ui/bridge.py SETTINGS_SECTIONS`); a page id no section lists gets a section of its own, and `settings/<id>` keeps working.
Every row has `type`, `title`, optional `subtitle`, `icon`, `enabled_if` ("a.b" or "!a.b": enabled while that config
value is truthy / falsy). Value rows read and write config by `key` (dotted) with an optional `default`.

| type | extra fields | control |
|---|---|---|
| toggle | `key`, `default` — or `get`/`set`: backend slot names (`get() -> bool`, `set(bool)`) | StarSwitch |
| choice | `key`, `options` (strings or `{value, label}`), `style` "menu" (default) or "segmented" | MenuPicker / SegmentedControl |
| number | `key`, `min`, `max`, `suffix` | InputField (committed on Enter / focus out) |
| slider | `key`, `min`, `max`, `step`, `suffix` | GelSlider |
| text | `key`, `placeholder`, `width` | InputField |
| secret | `key` (config) or `secret` (name in secrets.bin, DPAPI), `placeholder` | SecretField |
| keys | `hotkey` (an `app.add_hotkey` name) | KeyRecorder; writes `hotkeys.<name>`, refuses a combo another hotkey uses |
| button | `label`, `variant`, `action`: `"page:<id>"`, `"ask:<text>"`, `"url:<http…>"`, `"path:<file>"`, `"replayTour"`, or a backend slot name | GelButton |
| info | `text`, `tone` | a line of text |

```python
app.add_settings_page("proactive", "Proactive", "When Merope speaks up on its own", schema=[
    {"title": "Morning", "rows": [
        {"type": "toggle", "key": "proactive.morning", "default": True, "title": "Morning greeting"},
        {"type": "number", "key": "proactive.checkin_minutes", "default": 0, "min": 0, "suffix": "min",
         "title": "Idle check-in"}]}])
```

Threading rules: QObjects (backends, models) live on the GUI thread; update models only through `app.ui`. Slots
called from QML run on the GUI thread: start a thread for anything slow (network, model calls, consent) and
come back with `app.ui`. Never block the GUI thread.
