# Memory and learning

I remember lasting facts and preferences across sessions and learn how you like answers. Everything stays on this
PC in my data folder; only the relevant bits go to the model with a question.

## Memories

Where: Memory › Memories [memory]

- Tell me: "remember that I prefer metric units" (tool `save_memory`). "Forget that I …" (`forget_memory`).
  "What do you remember about me?" (`list_memories`).
- Or on the Memory page: type in the add field and **Remember**; per memory **Edit**, **Copy**, **Forget** (asks
  "Forget this?").
- Filter: All, Told (you said it), Learned (I picked it up), Agents (notes from background jobs). Search box.
- Near-duplicates update the existing memory instead of adding a new one.
- Stored in data\memory.json: id, text, created, last used, uses, source (told / learned / agent), category,
  confidence.

## What goes with each question

Up to about 1500 characters: a short profile of you, the memories that match your question (all of them when
they fit in 800 characters; otherwise ranked by shared words, recency and use) and a summary of the last few
exchanges from earlier sessions. Background jobs get the short profile too.

## Learning on my own

Where: Memory › Pause learning [memory]

After every 3 finished turns (or 10 minutes), a background pass reads the new exchanges and keeps durable facts,
listed under **Recently learned** with **Undo**.
- **Pause learning / Resume learning**: `memory.auto_learn`, default on.
- **Sensitive topics** switch: also learn health and money details on my own. `memory.learn_sensitive`, default
  off. Passwords, card numbers, API keys and government ids are never learned.
- A told memory always stays "told".

## Your profile

Where: Memory › About you [memory]

Name, role, projects, preferences, built from memories. Edit a line to correct it; your wording wins ("from
memories" marks automatic lines, and a reset button goes back to automatic).
- **Tell me about yourself**: four quick questions typed on the page (What should I call you? What do you do?
  What are you working on or learning right now? How do you like answers: short and quick, or detailed?), with Next, Skip and Stop.
- **Ask me out loud**: I ask the questions by voice; hold Ctrl and answer.

## Answer style

Where: Memory › Answer style [memory]

Say "from now on keep it short", "don't use bullet points", "talk slower": the rule applies at once ("you said").
A bare one-off like "shorter" twice in a short while turns it on too ("noticed"). Remove a chip with x or
**Reset** all. Stored in data\style.json; one line in my prompt.

## Forget everything

Where: Memory › Forget everything [memory]

**Forget everything** asks "Forget all N memories, your profile and answer style? This can't be undone." and wipes
them. Chat history is separate: Settings › Privacy & permissions › What Merope keeps › Chat history › Clear
history.

## Agent notes

Background jobs can report LEARNED how-tos (data\jobs\learned.json). They show as memories with source Agents and
are given to later jobs. A forgotten agent note stays forgotten.

## Files

data\memory.json (memories), data\style.json (answer style), data\learn.json (recent exchanges, recently-learned
feed, profile edits, forgotten agent notes), data\chats\ (conversations).
