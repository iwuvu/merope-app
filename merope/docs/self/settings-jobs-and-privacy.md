# Settings: agents, routines, integrations, HeyClicky, privacy, about

Rows of the Agents, Routines, Integrations, HeyClicky updates, Privacy & permissions and About pages.

## Agents

Where: Settings › Helpers & routines › Agents [settings/agents]

Claude Code
- **Claude Code CLI**: its path and a chip: Ready, Not found, or "Restart Merope to use it" (installed after I
  started). **Get Claude Code** opens the download page; the refresh button checks again. Jobs need it.

How jobs run
- **Model**: Haiku (quickest), Sonnet (balanced), Opus (most capable). `jobs.model`, default `sonnet`.
- **Jobs at the same time**: 1 to 4; the rest wait in the queue. `jobs.max_parallel`, default 2.
- **Time limit per run**: 10 min to 2 h; then the agent asks "Keep going?". `jobs.timeout_minutes`, default 30.
- **Stop a job that stalls**: when it shows no progress for 10, 20, 30 or 60 min, or Never; you can retry it.
  `jobs.idle_minutes`, default 20.
- **Allow commands**: jobs may run PowerShell commands. `jobs.allow_commands`; when unset it is on in Auto and
  Full access and off in Ask first. A red card warns when commands run without asking.

Your agents (each job goes to the agent that fits it best)
- Per agent: click the name to rename it, a voice picker, **Hear <name>**, and "Back to the original name and
  voice". Stored in `jobs.cast.<key>` (keys research, writing, code, plan, shopping, data, web, personal).
  Renaming the code agent renames Atlas.

Updates
- **Speak when a job starts or finishes**: the job's agent says it; quiet in calls, full-screen apps and Focus
  assist; notch cards always show. `jobs.speak_updates`, default on.
- **Suggest agent tasks**: each morning a few job ideas under the notch and on the Jobs page.
  `jobs.suggest_tasks`, default on.

Files
- **Agent folder**: data\jobs, **Open**. Each job gets its own folder: results in output, run logs in .merope.

## Routines

Where: Settings › Helpers & routines › Routines [settings/routines]

- **New routine** (top right or in the empty state): Title, "What the job does each time", When: **Every** N
  minutes or **Daily at** HH:MM (24-hour). **Add routine**. You OK it once; after that each run starts a job
  without asking, and it pauses after 3 failed runs in a row. Weekdays, cron lines, time zones and watches ("when
  this page changes") are set by asking me ("every weekday at 8, …"); see jobs-and-agents › Routines.
- **Your routines**: title, schedule ("Daily at 07:30", "Every 3 hours"), last run, and a chip: Next …, Running
  now, Needs your OK (with **Approve**), Off, Last run failed, Paused after 3 failed runs. Buttons: **Run now**,
  **Pause** / **Resume**, **Delete** (asks "Delete this routine?").
- I check every 30 seconds; a routine waits while its last job is still running. Routines only run while I'm
  open. Without Claude Code a note says they need the CLI.
- A routine nobody reads (its last 3 results unopened) gets one "Keep running?" card; no pauses it.
- Stored in config `routines` [{id, title, task, every_minutes | at | days | cron, tz, watch, enabled, approved,
  failures, last_run}]; run history and watch state in the routine log.

## Integrations

Where: Settings › Connections › Integrations [settings/integrations]

- At the top: the click-to-connect list (search, CONNECTED, AVAILABLE INTEGRATIONS). See integrations.
- **Add custom connector**: Remote server (URL) or Command on this PC; Name, Server URL or Command, API token
  (optional; sent as Authorization: Bearer, or given to the command as API_TOKEN; stored encrypted), Extra headers
  or Environment variables (saved in config.json as plain text). **Add connector**.
- CUSTOM CONNECTORS rows: name, note, kind and target, chips (Token, Needs Node.js), an on/off switch and
  **Remove** (asks first). Stored in `jobs.connections`; the built-in `browser` (Playwright) is one of them.
- "Don't see your app?": apps like Gmail, Slack or HubSpot need a custom connector with a URL and token.

## HeyClicky updates

Where: Settings › About › HeyClicky updates [settings/heyclicky]

- Header: **Check now** ("Checking…"), a status line, "Latest on the changelog" and "Installed on this PC".
- Watching: **Watch for HeyClicky updates** (`heyclicky_watch.enabled`, on), **Tell me out loud**
  (`heyclicky_watch.speak`, on), **Compare the code** (REA diff of changed DLLs, asks before each run;
  `heyclicky_watch.deep_diff`, on), **Check time** (24-hour; `heyclicky_watch.check_time`, "10:00").
- Reports: one row per version (chips "N for you", "N to do", "Showing"); **Report on the latest version** when
  there are none. The selected report: **Open report**, the headline, "What changed, for you and for Merope" items
  with chips and **Implement** / **Fix in Merope**, and "What changed in the code".

## Privacy & permissions

Where: Settings › Privacy & approvals [settings/privacy]

Permissions
- **How freely Merope acts**: Auto | Ask first | Full access. `permissions.mode`, default `auto`.
- **Quick check for unclear commands**: ask the model before asking you when the rules can't tell.
  `permissions.model_check`, default on.
- **Background jobs get full access too** (Full access only): jobs skip every check (bypassPermissions).
  `permissions.jobs_bypass`, default off. A red card warns while Full access is on.

Where: Settings › Privacy & approvals › Always ask me first for [settings/privacy]
- **Always ask me first for**: switches for Deleting files, Replacing existing files, Installing or removing
  software, System settings, Sending data off this PC, Closing programs, Running programs and scripts, Other
  commands, Typing into other apps, Sending messages and posts, Background jobs. `permissions.overrides.<key>` =
  "ask". Payments, passwords and security always ask anyway.

Where: Settings › Privacy & approvals › What Merope did on her own [settings/privacy]
- **What Merope did on her own**: the last 100 actions without asking (summary, time, category); **Restore** on
  ones with a backup. "Nothing yet" when empty. **Backups**: the data\backups folder, **Open**, **Clear list**.

- **What Merope reads**: **Page reader** Auto | Always | Off (`page_reader.mode`, default `auto`); **Screenshots**
  → **Open Models**.
- **Always allowed**: tools you chose "Always allow" for, each with **Ask again**; **Ask for all** resets them.
  `tools.always_allow`.
- **What Merope keeps**: **Chat history** (count, **Clear history** → "Delete them all?" **Delete**),
  **Memories** (count, **Open Memory**), **Data folder** (**Open**), **API keys** (encrypted in secrets.bin).

## About

Where: Settings › About [settings/about]

- Version and a tagline. Right now: Model (provider and model), Voice, Speech recognition, Claude Code CLI
  (Installed / Not found). Versions: Python, Qt (PySide6), Windows.
- Troubleshooting: **Log** with **Open log** (data\merope.log if it exists, else data\run.log), **Something not
  working** → **Open Help**, **Merope's folder** → **Open**.
