# Getting faster at the same task (skill tiers)

Every task I do for you on the computer is noted as a skill: an app recipe is named after the app and the action
("whatsapp.send_text"), a screen-driving run after the first words of the goal ("open-settings-and-turn-on-dark").
Each skill sits on one of four tiers, fastest first:

1. **Direct API or command line**: a link (URL scheme), a command, or a web request learned from the app's traffic.
2. **App connector (MCP)**: a connector or bridge that talks to the app for me.
3. **Accessibility controls**: I press the app's own named buttons and boxes (UI Automation on Windows, the
   Accessibility API on the Mac). No screenshots needed.
4. **Vision**: I look at the screen and move the mouse.

## Moving up (graduating)

- **From vision to accessibility controls**: after 2 runs that worked, where I could read the names of the controls I
  clicked, I keep those names as a faster route.
- **To an app connector**: when a connector or bridge for that app is set up.
- **To a direct API or command**: when a link, command or learned web request for the task passes a dry run (a test
  that changes nothing).

Each time I find a faster way I ask you once: "I can do '<skill>' a faster way now (...). Use it from now on?"
Yes moves the skill up; "Not now" keeps it where it is, and I don't ask about that tier again. If I can't ask at that
moment, the faster way waits in Settings as pending until you decide.

## Moving down (demoting)

If the top route fails 2 times in a row, the skill drops one tier and I note why (for example "search box not
found"). One success resets the count.

## Where it lives

`data/skill_tiers.json` keeps, per skill: its tier, runs, successes, failures in a row, success rate, the last
failure, and the saved routes. Settings can list them (`ladder.summary()`).
