# The Merope window

One frameless night-sky window with a sidebar on the left and the page on the right. Pages: Chat, Jobs, Memory,
Settings, Help (plugins may add more). The same pages show inside the island's tabs.

## Opening, closing, keys

- Open it: click the notch or the tray star (when "Clicking the notch or the tray star opens" is set to Window),
  or click **Open in a window** in the island, or **Open window** on the island's Home tab. The window flies out
  of the notch (or fades in when Windows animations are off or Reduce motion is on).
- Esc or the close button hides it; I keep running in the notch.
- Ctrl+Tab: next page, Ctrl+Shift+Tab: previous page, Ctrl+, (comma): Settings. Enter sends in Chat, Shift+Enter
  is a new line.
- The window is hidden from screenshots and screen recordings unless "Show in screen recordings" is on.
- Its size and place are remembered in data/ui.json.

Where: Settings › Look & cursor › Island & window › Clicking the notch or the tray star opens [settings/appearance]
Where: Settings › General › Display [settings/general]

## Sidebar

From top to bottom: the Merope star and name, the page list (Chat, Jobs, Memory, Settings, Help), the saved
conversations (Recents / Earlier; click one to reopen it), and a status footer: Ready, Listening, Got it,
Thinking, Speaking, an error line, or "Listening paused".

## Chat page

Where: Chat [chat]

- Header: "Chat", the **Merope | Atlas | Both** switcher (who answers), **Copy the conversation** (copy icon) and
  **New chat** (starts a fresh conversation; I forget the old one's context, but it stays saved in Recents).
- A quiet chip ("Quiet until 3:00 PM: no chatter or asides" with **Talk again**) shows while quiet mode is on.
- Messages: your bubbles, my replies (Atlas's under his name, asides marked "aside"), small activity lines of what
  I did ("Looked at your screen", "Read the page", "Ran a command", "On my own: …"), a stats line (first word,
  model time, tokens), **Copy** on each reply, a "Stopped" tag when cancelled, and errors.
- **Drew N marks**: a small picture of what I drew on your screen; click it to see it large (click or Esc closes).
- **Next steps**: up to three suggestion pills under a reply; click to ask.
- Message box at the bottom: "Ask Merope…" (or Atlas), **Read answers aloud** switch, Enter to send, the button
  is **Send** or **Stop** while I'm answering.
- Empty chat: "Hold Ctrl to talk" and a few "Try saying" examples.
- A new conversation also starts by itself after 30 idle minutes.

## Jobs page

Where: Jobs [jobs]

Header: "Jobs · Background work that runs on your Claude plan", an **Active | Archived (N)** switch and **New job**.
- New job form: "What should the job do?", an optional title, **Cancel** / **Start job** (Ctrl+Enter starts).
- **Ideas for today**: suggested tasks with **Do it** and a dismiss (x) button.
- The list: each job with its state badge (Queued, Working, Needs you, Done, Failed, Stopped), agent and last
  update. Click one to see its details on the right.
- Details: title, state, start time and number of runs, the agent with a picker "Change who runs this job",
  buttons **Stop**, **Retry**, **Open folder**, **Archive** (asks "Stop it and archive?" if it's still running;
  **Restore** in the Archived view) and **Copy details**.
- "Keep going?" box when a run hit the time limit: **Keep going** / **Stop here**.
- "It didn't finish" alert with the error and **Retry**.
- Summary, Answer, "<agent> needs you" with **Your answer** + **Answer**, or **Follow up** + **Send** on a
  finished job, the Task and the Results folder.
- Without Claude Code: "Jobs need the Claude Code CLI" with an install hint.

## Memory page

Where: Memory [memory]

"What Merope knows about you, sent with a question when it helps". Buttons **Pause learning / Resume learning**
and **Forget everything** (asks to confirm; wipes memories, profile and answer style). A **Sensitive topics**
switch. **About you**: the profile lines (name, role, projects, preferences) you can edit, with **Tell me about
yourself** (typed interview) and **Ask me out loud** (spoken interview). **Answer style** chips ("you said" /
"noticed") with remove and **Reset**. **Recently learned** with **Undo**. **Memories**: filter All / Told /
Learned / Agents, search, add ("Remember"), and per memory Edit, Copy, Forget.

## Settings page

Where: Settings [settings/general]

Eight sections on the left (General, Voice & listening, Look & cursor, Helpers & routines, Connections, Privacy &
approvals, Shortcuts, About), the selected page on the right; a section with several pages shows them as tabs on
top. Rarely used groups fold under "More options". Every row is described in settings, settings-sound-and-keys and
settings-jobs-and-privacy.

## Help page

Where: Help [help]

- **Replay the tour** (top right).
- **Try saying**: example chips; clicking one asks it in Chat (the job one fills the box instead).
- **Shortcuts**: your talk, stop and dictation keys with **Change** (opens Settings › Shortcuts).
- **In this window**: Esc, Ctrl+Tab, Ctrl+, and Enter.
- **Guides** with **Show me** (a short guided demo): Talk and point, Highlight to ask, Dictation, Background
  jobs, Routines, Memory, Speaking up first, Switching models, Approvals.
- **Troubleshooting**: **Run checks** / **Run again**, one row per check with a fix button (see troubleshooting).
- **Something not right**: **Report a bug** (Copy details: the end of my log plus versions) and **Open the data
  folder**.
- **What's new**: the latest changelog items and versions.

## Approval cards

A separate always-on-top card, "Merope needs your OK": the title, why I'm asking, the details (the command, file,
text or job) and "N more waiting" when several queue up. Buttons: the allow button (its label fits the action,
e.g. **Allow** or **Start job**), **Always allow this** (never for passwords, payments, security, power or my own
settings), **Not now (30 min)** for driving, typing and jobs, and **Don't allow**. Esc means no.

A helper's question while she works (live approval) uses the same card: "Maia wants to use …" or "Celaeno wants to
run a command" with the exact command or content, and **Allow once**, **Always** (that helper, that tool) and
**Deny**. It never blocks me, several can wait at once, and no answer in 10 minutes means no. With Telegram
approvals on, the same question goes to your phone (reply 1 or 2); the first answer wins.

The "Keep running …?" card for a routine nobody reads, and "Your turn" cards (a step I hand to you) also come here.
