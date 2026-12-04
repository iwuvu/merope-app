# Background jobs and agents

Jobs are longer tasks (research, writing, files, code, web) that run in the background through the official Claude
Code CLI on your Claude plan, while you keep working. Each job is run by one of my Pleiades agents.

## Starting a job

Where: Jobs › New job [jobs]

- Say it: "do this in the background…", "start a job to research…", "add a job to…", or name an agent ("Electra,
  look into…" as a job). I call `start_job`.
- Type it: Jobs › **New job**, describe the task, optional title, **Start job** (Ctrl+Enter).
- From an idea: **Do it** on Jobs › Ideas for today, the island's Home tab, or the card under the notch.
- From a routine (on a schedule).

Consent: in Auto and Full access no card is shown (Claude Code's own auto mode checks every step) and the start goes
into "What Merope did on her own". In Ask first, or when "Background jobs" is switched on under "Always ask me
first for", a card shows the task, folder, model, tools and connections, with **Start job**, Always allow and
**Not now (30 min)**.

## States

Queued (waiting for a free slot) → Working → Needs you → Done, Failed or Stopped. At most `jobs.max_parallel` (2)
run at once. Every change shows as a card in the notch's dock (the star hops when a job is done or needs you) and
chimes: launch, done, needs you, close. The agent speaks "I'm on '…'" at the start and the summary at the end
(Settings › Helpers & routines › Agents › Speak when a job starts or finishes).

## Results and files

Each job has a folder data\jobs\<id>\ with results in output\ and the CLI's logs in .merope\ (stream-N.jsonl,
stderr-N.txt, final.md). The record is in data\jobs\jobs.json. The job's final reply gives a spoken SUMMARY, an
ANSWER, maybe an ASK (→ Needs you), a ROUTINE proposal (I ask you) and LEARNED how-tos (kept in
data\jobs\learned.json and given to later jobs). **Open folder** on the job, or say "open the job's output".

Where: Jobs › (a job) › Open folder [jobs]

## Answering and following up

- When a job needs you, its question shows in Jobs ("<agent> needs you"), in the dock and in my prompt, so you can
  answer by voice ("tell the job yes, the blue one") or in **Your answer** + **Answer**.
- On a finished job, **Follow up** + **Send** asks for a change or a next step; it resumes the same session.
- Answers and follow-ups bring a fresh screenshot so the job sees what you're looking at.

## Retry, keep going, stalls

Where: Jobs › (a job) › Retry [jobs]

- **Retry** on a Failed or Stopped job runs it again, resuming its session when there is one. Say "retry the job".
- A job that shows no progress for 20 minutes (`jobs.idle_minutes`) is stopped: "Stopped after 20 minutes without
  progress", and offers Retry.
- When a run reaches the time limit (`jobs.timeout_minutes`, 30) and has a session, it asks "I've worked on this
  for 30 minutes. Keep going?": **Keep going** or **Stop here** (or say "keep going"). Without a session it fails
  with "Stopped at the 30 minutes time limit".
- **Stop** ends a working job (Stopped, retryable).

## Archive and restore

Where: Jobs › Archived [jobs]

- **Archive** hides a job from the Active list and removes its dock card; a running job asks "Stop it and
  archive?" first.
- Switch the header to **Archived (N)** to see archived jobs; **Restore** brings one back to Active.

## Ideas for today

Each morning (after the greeting, under the same quiet rules) the model suggests 2-4 jobs from your memories and
recent chat titles. They show under the notch with **Do it**, on the island's Home tab ("Electra could …") and in
Jobs › Ideas for today with **Do it** and dismiss. Cached per day in data\proactive.json. Off: Settings › Helpers & routines › Agents ›
Suggest agent tasks.

Where: Jobs › Ideas for today [jobs]

## Who runs a job

Each job goes to the agent whose kind fits it best (keyword rules first, a tiny model call only when unclear):
Electra research, Maia writing and everything else, Alcyone planning, Taygete shopping, Celaeno data, code and
files, Asterope browser and web. Change it in the job's details ("Change who runs this job") or ask for
one by name. Rename agents and change voices in Settings › Helpers & routines › Agents.

## Helpers ask while they work (live approvals)

Where: Settings › Privacy & approvals [settings/privacy]
Where: Settings › Connections › Telegram › Approve helpers from my phone when I'm away [settings/telegram]

A helper no longer only asks before she starts. When her next step is risky (a command, a file change outside her
folder, a write to a connected app), a card shows exactly what she wants to run: "Celaeno wants to run a command"
with the command, or "Maia wants to use mcp__google__docs_append" with the exact content. Buttons: **Allow once**,
**Always** (for that helper and that tool) and **Deny**. No answer in 10 minutes means no; stopping the job means
no. What you allowed is exactly what runs.

- Never allowed, whatever you say: wiping or formatting a drive, diskpart, deleting system registry keys and the rest
  of the safety floor. A command I can't read to the end always asks you (no "Always").
- Reading (Read, Glob, Grep, search) never asks.
- Google Docs and Sheets changes ask every time (no "Always") and each OK works once, for exactly that content.
- Away from the PC: with Settings › Telegram › "Approve helpers from my phone when I'm away" on, the card also comes
  to Telegram: reply 1 to allow, 2 to deny. The first answer, PC or phone, wins.
- "Always" answers live in data\jobs\approval_rules.json. Live approval is `jobs.live_approval` (on).

## Results arrive later

When a helper takes a job you hear a quick receipt ("Electra's on the flight prices") and a soft tone. The answer
comes later as a short aside at a good moment (not while you talk or I speak). Results wait in data\pending\results
and are never dropped, even after a restart. Unread results also show in the morning brief.

## Routines

Where: Settings › Helpers & routines › Routines [settings/routines]

A routine repeats a job (`create_routine` asks you once; or Settings › Routines › New routine). Each run then starts
a job without asking again.
- **On a clock**: "every 3 hours", "every day at 7:30", "every weekday at 8", "Mon/Wed 18:00", a cron line, in your
  time zone or a named one (`tz`). After the computer slept it runs once to catch up, not once per missed time.
- **On a change (a watch)**: "when this page changes", "when a new file lands in Downloads", "when mail from my boss
  arrives", "when the price drops below 40", "when this file hasn't changed for a day". Sources: a web page, a
  file, a folder, your Gmail (a search, through the Google connection) or a command's output. It looks every 15
  minutes by default (files and folders from every minute), wakes the routine only when something new happened,
  and an optional "only if…" question ("only if it's from my boss") is checked first.
- Skipped while its last job is still queued or working; paused after 3 failures in a row.
- **Keep running?** When the last 3 results of a routine were never opened or heard, I ask once: Keep running, or it
  pauses ("paused: nobody opened its last results").
- Only while I'm running.

## Why didn't my job start?

Where: Settings › Helpers & routines › Agents › Claude Code [settings/agents]

Check in this order:
1. **Claude Code isn't installed or not found.** Settings › Helpers & routines › Agents shows "Not found" (or Jobs says "Jobs need the
   Claude Code CLI"). Install Claude Code, sign in with your Claude plan, then restart me ("Restart Merope to use
   it"). Without it, the jobs plugin registers nothing.
2. **It's queued.** "Waiting for a free slot": the other jobs fill `jobs.max_parallel`. Raise "Jobs at the same
   time" or stop one.
3. **You said no, or "Not now".** A denied card means no job ("The job didn't start."). "Not now (30 min)" blocks
   new job cards for half an hour.
4. **Ask first mode or the "Background jobs" switch** means every job waits for your card; look for it.
5. **It failed at once.** Open it in Jobs: the "It didn't finish" alert has the error (often a sign-in or plan
   limit). Also look at .merope\stderr-1.txt in its folder, and data\run.log.
6. **A routine didn't run:** it needs your OK (Approve), is Off, is paused after 3 failures or because nobody read
   its results, its last job is still running, its watch saw nothing new, or I wasn't open at that time.
7. **It's waiting on a card:** a live approval card is open (maybe behind a window, or on your phone).

## Permissions inside jobs

| My mode | Job runs with |
|---|---|
| Auto | Claude Code `--permission-mode auto` (its own classifier); commands on |
| Ask first | `acceptEdits` and a fixed tool list; commands only with Allow commands |
| Full access | auto, or `bypassPermissions` when "Background jobs get full access too" is on |

Tools: Read, Write, Edit, Glob, Grep, WebSearch, WebFetch, Bash when commands are on, plus every enabled connection
(`mcp__<name>`). ANTHROPIC_API_KEY is removed so jobs never bill the API. With live approval on (the default) the
job asks me on its stdin and the card above answers; in `bypassPermissions` nothing asks, so Google Docs and Sheets
writes are refused there (nobody approved them).

## Model tools for jobs

start_job {task, title?, agent?}, job_status {id?}, answer_job {id, answer}, stop_job {id}, retry_job {id} (also
"keep going"), open_job_output {id} (asks), create_routine {title, task, every_minutes? | at | days + at | cron, tz?, watch?} (asks). Ids also
match a title fragment.

Agents can also work on a Linux box of their own instead of your screen: see agent-computers.
