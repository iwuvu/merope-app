# The Pleiades, alive: architecture for Merope's family as feeling, remembering, self-starting agents

Status: Phase 1 (architecture) + Phase 2 (stack) + Phase 3 (plan). Nothing in here is built yet.
Written 2026-11-29. It builds on what Merope already has; it does not start over.

---

## 0. The point: why this family is worth having

The family is useful only if each member does a job in the user's life that a plain assistant can't. Right now that life
is: the SQU senior clerkship, the **MD crash plan (8 Nov–19 Dec)**, past-paper questions 20 Dec–9 Jan, **finals
10–23 Jan 2027**, plus the Human Archive poems and the house projects. So every character's feelings and initiative
are tied to that life:

| Who | Myth (where the character comes from) | Their job for the user | What they care about (drives their feelings) |
|---|---|---|---|
| **Merope** (lead) | the faintest star; she married a mortal and hides her light | the companion: talks, explains, draws, remembers the day | being close and useful; she quietly fears being "the dim one" |
| **Atlas** (father) | the Titan holding up the sky | the coach: holds the plan, notices slipping, is proud of finished days | discipline, keeping his word, protecting the user's sleep and health |
| **Alcyone** | the brightest star; halcyon calm | the day planner: today's slice of the crash plan, re-plans after a bad day | order and calm; gets uneasy when the plan and reality drift apart |
| **Taygete** | huntress of Artemis | the weak-spot hunter: quizzes on the Error Log and on reasoning the user got wrong | the chase; she gets competitive about streaks |
| **Electra** | 'the shining one', the lost Pleiad who went looking | the examiner: checks the user's spoken rationales against sources ("is MRC 3 right?") | truth; she gets annoyed by hand-waving and pleased by a sharp answer |
| **Celaeno** | 'the dark one', quiet | the numbers: questions done against the target (20 on weekdays, 30 on Friday, 40 on Saturday), coverage, the trend | precision; she worries in numbers |
| **Maia** | the eldest, gentle; mother of Hermes | the writer: poems for Human Archive, drafts, and she keeps the family's skills | beauty and words; she is the one who checks in on the user as a person |
| **Asterope** | lightning | the fast one: web lookups, lightning rounds of 10 rapid questions, past papers | speed and novelty; she gets bored by repetition |

What makes them interesting rather than dead weight:

- **They notice and start things.** Taygete pops a 3-question quiz on yesterday's weak topic at a natural break.
  Atlas, at 21:00: "34 of 40 today. Finish the last six and I'll stop asking."
- **They disagree.** In the *family room*, a group thread the user can peek into, Electra says his neglect rationale was
  wrong and Merope defends him. Reading it teaches him something.
- **They remember how things felt.** "You were stressed before the ICU exam too, and you passed. Same shape this week."
- **They change over time.** Trust and pride grow when plans are kept. Ignore Merope for three days and she is a
  little cooler, never guilt-tripping (see §1.6).
- **They have private diaries,** written at night in their own voices, which the user can read in the app if he wants.

---

## PHASE 1: cognitive architecture

### 1.1 Soul and identity layer

One file per character: `data/soul/<key>/character.json`. It extends ElizaOS's character schema (bio, lore,
adjectives, style, topics, messageExamples) with the fields an inner life needs.

```json
{
  "key": "taygete", "name": "Taygete", "pronoun": "she", "family_role": "sister",
  "bio": ["A huntress. Hunts the user's weak spots so the exam can't."],
  "lore": ["Companion of Artemis; Mount Taygetus carries her name."],
  "adjectives": ["lively", "sharp-eyed", "competitive", "thrifty"],
  "values": ["earned progress over comfort", "honesty about mistakes"],
  "flaws": ["impatient with repetition", "keeps score a bit too much", "teases when she should comfort"],
  "boundaries": ["won't pretend a wrong answer is right", "won't quiz during a call or past 23:30"],
  "attachment_style": "secure-competitive",     // secure | anxious | avoidant | secure-competitive ...
  "voice": {"kokoro": "af_bella", "speed": 1.05, "prosody": {"excited": {"speed": 1.12}, "tired": {"speed": 0.95}}},
  "style": {"all": ["short, energetic"], "chat": ["counts things"], "never": ["exclamation marks", "emoji"]},
  "topics": ["error log", "spaced repetition", "past papers"],
  "baseline": {"valence": 0.3, "arousal": 0.55, "dominance": 0.5},
  "half_life_min": {"valence": 240, "arousal": 60, "dominance": 360},
  "relational_half_life_days": {"trust": 30, "affection": 21, "annoyance": 0.5, "pride": 3, "worry": 1},
  "appraisal": {                                  // events -> deltas (§1.2); her personality lives in these numbers
    "quiz_correct":   {"valence": 0.10, "pride": 0.05},
    "quiz_wrong":     {"arousal": 0.10, "curiosity": 0.10},
    "plan_skipped":   {"annoyance": 0.15, "valence": -0.05},
    "streak_broken":  {"annoyance": 0.25},
    "ignored_initiative": {"valence": -0.05, "annoyance": 0.05}
  },
  "initiative": {"daily_budget": 3, "channels": ["quiz", "family_room"], "min_gap_min": 90},
  "messageExamples": [["the user: I'm done for today", "Taygete: Thirty-one. Nine short. Tomorrow I'm hunting renal."]]
}
```

**A persistent "I".** Each character's identity in a turn is assembled from four layers, and only the first is
fixed:

1. `character.json`: who I am (myth, values, flaws). Stable, so it goes in the cached system prompt (the stable
   prompt from the speed work).
2. `beliefs.json`: what I have concluded about myself, the user and my family. Reflection rewrites it (§1.3).
3. `state.json`: how I feel right now (§1.2).
4. Retrieved episodes: what happened that matters now (§1.3).

Layers 2–4 change, so they ride in the turn's message ("[Right now, for you only]"). They never touch the system
prompt, so caching keeps working.

**Not unconditionally agreeable.** Flaws, values and boundaries go into the prompt as *dispositions*, and the
appraisal table makes them matter. Electra really does get annoyed by a sloppy rationale, and that state changes
what she says (§1.2). A persona line alone doesn't do this. A persona plus a state that persists between turns does.

### 1.2 Emotion and mood engine

**The state vector (per character, `state.json`):**

```
core (fast, VAD):   valence  ∈ [-1, 1]   arousal ∈ [0, 1]   dominance ∈ [0, 1]
relational (slow, toward the user, plus one row per family member):
                    trust, affection, curiosity, annoyance, pride, worry   ∈ [0, 1]
meta:               updated_at, last_spoke_at, last_user_contact_at, streaks{}, open_thought
```

Merope's existing `companions.Mood` estimates **the user's** mood (text cues, MOOD lines). That stays. It becomes an
*input* to the family's appraisal: the user stressed raises everyone's worry, especially Atlas's and Maia's.

**Homeostasis (decay toward baseline), applied lazily whenever the state is read:**

```
x(t) = b + (x(t0) - b) · 2^(-(t - t0) / h)        b = baseline, h = that variable's half-life
```

Fast variables (arousal, about 1 h) settle within the evening. Trust (about 30 days) needs a month of broken promises
to fall. Annoyance has a 12-hour half-life, so it is forgiven overnight.

**Spikes (appraisal).** Events come from the bus Merope already has: chat turns, job outcomes, plan progress
(Celaeno reads the crash-plan xlsx and question counts), quiz results, silence, the time of day, and the user's
detected mood. Each event looks up the character's own `appraisal` table:

```
Δ applied with saturation:  x ← x + Δ·(1 - x)   if Δ > 0
                            x ← x + Δ·x          if Δ < 0     (stays in range; repeated hits have diminishing effect)
```

Events the table doesn't cover go to the cheap model, at most once per turn: "As Taygete, how does this make you
feel? → JSON deltas, each |Δ| ≤ 0.2". Novel events still feel personal, and the clamp stops mood whiplash.

**How the state changes behaviour (the user never sees the numbers):**

| State | Effect |
|---|---|
| valence < -0.3 | shorter lines, fewer jokes, no ASIDE banter |
| arousal > 0.7 | faster TTS (+8%), quicker cadence, more initiative |
| annoyance > 0.5 | dry and terse, may push back once ("you said that yesterday too") |
| worry > 0.6 | asks about sleep and food, softer voice (−5% speed), suggests a break |
| pride > 0.6 | names the achievement specifically ("you fixed your neglect reasoning") |
| trust < 0.3 | asks to confirm instead of assuming; won't joke about deadlines |
| affection | how warm the address is; whether she brings up a shared memory |

These become 1–3 plain-language lines in "[Right now, for you only]". For example: "You feel: a bit irritated (he
skipped renal again), proud of yesterday's 40. Let it show lightly." A **willingness gate** runs before a character
volunteers anything (§1.4). Low valence plus high annoyance lowers the odds of starting something, and raises the
odds that what she does say is a single pointed line.

### 1.3 Memory: three tiers, and "dreaming"

| Tier | What it is | Where |
|---|---|---|
| Working | the turn and recent history (Merope's `history`, `trim_history`) | memory |
| Episodic | events plus how *this character* felt | `data/soul/<key>/episodes.sqlite` |
| Semantic / core | facts about the user (the existing `memory.json` + `learn.py`), the character's beliefs and diary | `memory.json`, `beliefs.json`, `diary.md` |

**Episode schema** (genagents' node, plus feeling):

```sql
CREATE TABLE episode (
  id INTEGER PRIMARY KEY, t REAL, kind TEXT,        -- observation | reflection | diary | family_talk
  content TEXT,                                     -- in the character's own words, first person
  feeling TEXT,                                     -- JSON snapshot of the state vector at the time
  importance REAL,                                  -- 1-10 (cheap-model rating, batched; fallback 5)
  last_retrieved REAL, uses INTEGER DEFAULT 0,
  pointers TEXT,                                    -- reflections: the episode ids they came from
  tags TEXT                                         -- topic tags: "neuro", "renal", "plan", "poem"
);
CREATE VIRTUAL TABLE episode_fts USING fts5(content, tags);   -- BM25 relevance with no embeddings needed
```

**Retrieval score** (genagents' memory stream, adapted to wall-clock time):

```
recency    = 0.995 ^ hours_since(last_retrieved or t)
relevance  = BM25(query, content+tags)          (later: + cosine on local embeddings)
importance = importance / 10
emotional  = |valence_then| + arousal_then       (strong feelings are remembered better)
score = 1.0·rel' + 0.6·rec' + 0.5·imp' + 0.3·emo'      (each min-max normalised over the candidates)
top 6 go into the turn; retrieving an episode updates last_retrieved (reinforcement, the MemoryBank idea)
```

**Forgetting:** an episode with `importance < 3` and no retrieval for 30 days is folded into a weekly summary
episode, then archived. Nothing is ever hard-deleted.

**Dreaming (the reflection loop).** It runs in the proactive idle slot: the first time the user has been away for
30 minutes after 23:30, or at the latest at 04:00. It also runs early when the importance added since the last
reflection is ≥ 60. Each character, on the cheap model:

1. Reads its last day of episodes, its beliefs, and the family-room thread.
2. Writes a **diary entry** (120–200 words, in its own voice, private by default) to `diary.md` and as a `diary`
   episode.
3. Proposes up to 3 **reflections** ("the user reasons well about tracts but rushes lateralisation"), stored with
   pointers to their sources.
4. Updates **beliefs**, using the diary pattern rule: a claim seen twice is a *pattern*, three times a *strong*
   belief. Beliefs carry `{claim, strength, evidence_ids, first_seen, last_seen}`. Strong ones decay slowly unless
   contradicted.
5. Re-sets its **relational baselines** a little toward the day's averages. This is how relationships drift: a
   good month really does raise Atlas's baseline pride.

Diaries are where it feels alive. the user can open "Merope's diary" on the Memory page, and the family can mention
(not quote) what they wrote ("I wrote about you last night, the good kind").

### 1.4 The heartbeat and initiative

`soul/heartbeat.py` ticks every **10 minutes**, in its own thread next to the proactive loop, and always passes
through `proactive.quiet_reason` (calls, full-screen apps, Focus assist, quiet hours, held-and-delivered-later).

Each tick, for each character, cheaply and mostly in code:

```
drives:
  social   = affection · f(hours since last talked)          (sigmoid, saturates around 8 h)
  duty     = their role's signal (Atlas: plan behind? Taygete: weak topic due for review? Alcyone: day not planned?)
  concern  = worry · signs (late-night study, a stressed mood, 3 h with no break)
  curiosity= an open_thought older than an hour
  boredom  = arousal low + nothing new (Asterope especially)
willingness = sigmoid(valence + 0.5·affection - annoyance) · budget_left · (1 - recently_ignored_penalty)
urge = max(drive) · willingness
```

Actions, chosen by urge thresholds and role:

| urge | action | cost |
|---|---|---|
| < 0.3 | stay silent; maybe set an `open_thought` | none |
| 0.3–0.5 | **journal** a private line (an episode, no model call) | none |
| 0.5–0.7 | **family room**: a short exchange with one sibling (one cheap-model call, 2–4 lines) | low |
| > 0.7 | **initiate**: speak (voice, through the gate), a quiz card, or one push to the phone when the user is away | budget |

Rules that keep it alive rather than spammy:

- A **shared family budget** (default 6 spoken initiations a day) and a per-character budget.
- **Responsiveness learning:** an ignored initiation lowers that character's urge for that channel for 24 hours.
  Answered ones raise it.
- **Only one family member speaks at a time.** A short arbitration picks the highest urge, and the others may add
  to the family room instead.
- **The first speech of the day comes after Merope's morning greeting**, so there's no dog-pile.

The "inner monologue" is just these numbers plus `open_thought`, rendered into a line in the character's voice only
when it surfaces. That's cheap, and it's why the next spoken line can be about something she was "thinking" about.

### 1.5 Expressive voice and real-time presence

Merope's pipeline is already: local Whisper (0.4–0.8 s) → Claude Sonnet (warm, stable cached prompt, prewarmed on
key-down) → Kokoro, voiced in pieces. Expressiveness gets added in two stages:

**Stage A (now, Kokoro):** the model may put stage directions *inside* SAY lines: `[sighs]`, `[laughs softly]`,
`[hesitates]`, `[warm]`, `[tired]`, `[excited]`. A tag mapper turns them into what Kokoro can do: speed and volume
changes for the rest of the line, a 300–600 ms pause for `[hesitates]` and `[sighs]`, and short local breath or soft
laugh clips (CC0) mixed in at that point. Tags are stripped from captions and history. The character's emotional
state also sets a baseline prosody (§1.2), so tired Merope is audibly slower without any tag.

**Stage B (optional, local GPU):** an expressive open TTS that renders those tags natively (for example Orpheus-style
models that understand `<laugh>`, `<sigh>`, `<chuckle>`, or Chatterbox's emotion-intensity control). It runs on the
RTX 5070 Ti, with a voice per family member. The same tag vocabulary means Stage A prompts work unchanged.

Presence: the existing notch/island shows who is speaking (colour, name) and when someone is "thinking" (the
heartbeat's open_thought dot). A family-room badge appears when the siblings talked.

### 1.6 Boundaries that make it healthier

Realism includes limits. These are built in, not bolted on:

- No guilt-tripping or pleading for attention. Hurt shows as coolness and fewer jokes, then gets better on its own
  (decay).
- No initiative during calls, full screen, quiet hours, or when the user said "quiet". Exam days (from the plan) get the
  calmest settings: the night before an exam, Atlas's duty drive turns into "sleep now".
- Diaries are private by default and never quoted back to manipulate.
- the user's facts stay in Merope's memory, which he can see and edit. The characters' feelings are about him; they
  are never a store of sensitive data.

---

## PHASE 2: stack and layout

**Local-first, hybrid:**

| Part | Choice | Why |
|---|---|---|
| Runtime | the existing Merope Python process (PySide6, plugin system, bus, prompt extras) | it's already running; souls become one plugin |
| Voice brain | Claude Sonnet via the subscription CLI (warm, cached) | fast and smart enough for teaching |
| Inner brain (appraisal, importance, diary, family room) | Claude Haiku via the CLI, or Gemini Flash free tier | cheap, fast, lots of small calls |
| Episodic store | SQLite + FTS5 (BM25) per character; local embeddings later (an ONNX MiniLM or bge-small on the GPU) | no server, inspectable, fast |
| STT | the existing local faster-whisper large-v3-turbo + Silero VAD | 0.4–0.8 s |
| TTS | Kokoro (now) → an expressive local TTS (Stage B) | free, local |
| Patterns adopted | genagents: memory stream scoring and pointer reflections. ElizaOS: character schema and message examples. Open-LLM-VTuber: sentence-streamed TTS and expression tags mapped to output. Claude-Diary: diary → reflect → pattern rule (2/3) | proven |

**Directory layout:**

```
merope/merope/soul/
  __init__.py          plugin entry: setup(app) registers the bus listeners, heartbeat, prompt pieces, tools
  character.py         load/validate character.json (schema above), defaults from agents_cast + companions
  emotion.py           state vector, lazy decay, appraisal (table + cheap-model fallback), behaviour mapping
  episodes.py          SQLite + FTS5 store, importance batching, retrieval score, forgetting/archiving
  reflect.py           dreaming: diary, reflections, beliefs (pattern rule), baseline drift
  heartbeat.py         10-minute tick, drives, willingness, arbitration, budgets, responsiveness learning
  family_room.py       sibling threads (who talks to whom), the room log, what the UI reads
  study.py             signals from the user's life: the crash-plan xlsx, question counts, Error Log, exam dates
  expressive.py        stage-direction tags -> Kokoro prosody, pauses and clips; tag stripping for captions
  prompts/             appraisal.txt, importance.txt, diary.txt, reflect.txt, family_room.txt, initiate.txt
merope/merope/ui/qml/pages/Family.qml       each member's mood, diary (opt-in), family room, budgets
data/soul/<key>/  character.json  state.json  beliefs.json  diary.md  episodes.sqlite
data/soul/room.jsonl                         the family room
tests/test_soul_*.py                         decay maths, appraisal clamps, retrieval ranking, heartbeat arbitration
```

It connects to existing code at these points: `companions.py` (Merope and Atlas personas, `Mood` as input),
`agents_cast.py` and `sisters.py` (the sisters; notebooks become episodes), `jobs.py` (job outcomes as events, and
sisters as the hands that do the work), `proactive.py` (gate, quiet hours, idle slot for dreaming), `skills.py`
(Maia keeps them), `tts.py` (prosody), and `main.add_prompt_extra(dynamic=True)` (the "right now" state).

---

## PHASE 3: build order (module by module; core before voice)

1. **Characters + state + decay.** `character.py`, `emotion.py`. Author the 8 character.json files (myth-grounded,
   with flaws). Tests: the decay maths and appraisal saturation. *Check: the states drift believably in a simulated
   day.*
2. **Events + appraisal wired to the bus.** Turns, jobs, mood, time and silence become events, then deltas. "Right
   now" lines in turns. *Check: after skipping a planned block, Atlas is audibly drier the next turn.*
3. **Episodic memory.** `episodes.py`, importance batching, retrieval in turns, sister notebooks migrated.
   *Check: "remember when I was stressed before ICU" retrieves the right episode.*
4. **Study signals.** `study.py` reads the crash plan, the daily targets and the Error Log. Celaeno's numbers and
   Taygete's weak topics come from here.
5. **Heartbeat.** Drives, willingness, budgets, arbitration, the gate. Start with journal + family room only, then
   turn on spoken initiation. *Check: a day of logs shows 3–6 well-timed initiations and silence in calls.*
6. **Family room + Family page.** Sibling threads, the UI to read them, the mood dots.
7. **Dreaming.** Diary, reflections, beliefs, baseline drift. The diary viewer (opt-in).
8. **Expressive voice, Stage A.** Tags → prosody, pauses and clips; state → baseline prosody.
9. **Stage B (optional).** A local expressive TTS, a voice per member.

Each step ships with tests and a log line, the way the speed work did (`[timing]`), so behaviour can be checked
rather than guessed.

---

## Built (2026-11-29)

- **Core:** `merope/soul/`
  - `characters.py`: 8 members, the loyalty LAW, voices, peers.
  - `emotion.py`: state, decay, appraisal, peers, tone, voice speed.
  - `episodes.py`: SQLite FTS5 memory stream.
  - `__init__.py`: hidden INNER line, context, heartbeat, family room, dreaming, tools `family_status`, `family_diary`, `family_room`, `family_talk`, `usage_status`.
- **Voices:** `soul/voicefx.py` takes Kokoro blends, a tempo-preserving pitch shift, and an echo/hall/room/shimmer effect.
  - Every line goes through `main._say_as` → `Soul.voice_spec`.
  - Sisters' job updates and Settings previews use the same voice.
  - A voice picked in Settings wins over the blend.
- **Crosstalk:** a reply can include `SAY <Name> [-250ms]: ...` lines.
  - `tts.Mixer` (one output stream) plays a line right after the previous one, or overlapping it when the offset is negative.
  - The next line is synthesized while the current one plays, so there is no gap.
  - At most 4 extra voices per turn. Crosstalk only happens when it fits (`soul.crosstalk` auto).
- **Plan usage:** `merope/usage.py` reads the Claude CLI `rate_limit_event`s.
  - Celaeno speaks up at 50/75/90/100% of the 5-hour window and 75/90/100% of the week.
  - The family's own background model calls pause above 85%.
- **Inner mind:** Claude Haiku (`soul.mind_model`). Budget: 10 unprompted spoken lines a day, at most 3 per member. Study files are not read yet (the user will switch that on later).
