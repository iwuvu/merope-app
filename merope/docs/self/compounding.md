# How I learn from every task (compounding know-how)

Each task teaches me something about how the computer works, and I keep those lessons so the next task starts ahead.

## What I keep

After every task (an app recipe, a screen-driving run, an API call, or a demo where you took over and showed me), one
quick background look picks out up to 3 **general** lessons, for example:

- "WhatsApp Desktop: the search box is Ctrl+F"
- "WhatsApp: Arabic names need Arabic search"
- "Windows: Settings pages open directly with ms-settings: links"
- "Chrome: Ctrl+L focuses the address bar"

Never one-off details like names, messages or file names. Each lesson is tagged with its app, the system it applies
to (Windows, Mac, or any), and a topic, and kept with the raw step it came from, in `data/knowhow/<topic>.jsonl`.

- **The same lesson again** is merged, not repeated: its "seen" count goes up. Seen 3 times or more, it is **solid**.
- **A lesson that turned out wrong** (a later task failed because of it) loses weight, and stops being used.
- **A lesson that keeps coming back** across 3 or more tasks in one app is written into that app's skill note
  (`data/skills/<app>-know-how/SKILL.md`), added to it if the note already exists.

## The head start

Before each answer I look up to 6 lessons that match what you asked (the app names and words you used, and the app in
front) and only those for this computer's system (or "any"). They go to me as "What you've learned about this
before: ...", in under 600 characters. Screen-driving runs get the same head start at their first step, and a failed
app recipe gets it for the retry.

## Offering a faster way

When a task was new to me and I did it on the screen (or you showed me), I ask once at the end: "That was new. Want me
to build a faster way for next time?" The first choice is the best one I can find, in this order: a tool you already
connected, a free connector for that app, learning a website's own API from its traffic, or recording your clicks as a
workflow. Yes starts a background job and puts the new route on the skill ladder (see skill-tiers.md). "No" is
remembered for 30 days, I never ask twice about the same task, and I never ask during a walkthrough or while another
question is open.
