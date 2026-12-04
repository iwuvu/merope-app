"""The family's inner life (docs/soul-architecture.md): feelings, memories, an inner voice, a heartbeat that lets them
start things, a family room, and nightly diaries. Plugin "soul".

Per turn (lead = Merope or Atlas):
  before: code appraisal of what the user said (emotion.appraise_text) -> the lead's state; family-wide cues (stress,
          wins) reach the sisters too. Context sent with the turn: how the lead feels (tone lines), what she remembers
          (episodes.retrieve), what she believes (beliefs), the latest family-room lines.
  model:  writes one hidden INNER line first: her appraisal (deltas) and honest opinion (never shown or spoken).
  after:  the exchange + the inner line become an episode with the feeling attached.
Heartbeat (every TICK_S): per character drives (social, duty by role, concern, boredom) x willingness -> silence,
  a journal line, a family-room exchange (2 members, cheap model), or speaking first (budgeted, gated by
  proactive.quiet_reason and the user being at the PC). Ignored initiations lower that member's urge for a day.
Dreaming: once a night when the user is away, each member writes a diary entry and updates beliefs (pattern rule:
  a claim seen twice is a pattern, three times strong), and her baseline drifts a little.
The inner mind runs on Claude Haiku (config soul.mind_model) through the subscription CLI.
Law: feelings never change what gets done (characters.LAW).
"""
import copy
import datetime as dt
import difflib
import json
import random
import re
import threading
import time
import traceback
from pathlib import Path

from . import characters as C
from . import emotion as E
from . import episodes as EP
from .expressive import parse_tags

TICK_S = 600
DEFAULTS = {"enabled": True, "daily_budget": 10, "per_member": 3, "min_gap_min": 20, "member_gap_min": 60,
            "room_per_day": 24, "room_gap_min": 15, "mind_model": "haiku", "inner_line": True, "tick_min": 4,
            "dream": True, "crosstalk": "often", "silent_family": True}

STABLE_PROMPT = (C.LAW + "\nBefore your first SAY write ONE hidden line: INNER: <how this lands on you as deltas, "
                 "e.g. anger+0.1 affection+0.05 exasperation+0.2> | <your honest opinion, max 12 words>. It is never "
                 "shown or spoken. Feelings come from the [How you feel] notes and your own reaction.\n"
                 "Voice cues you may put inside a SAY line, sparingly: [sighs] [scoffs] [softly] [annoyed] "
                 "[laughs softly] [hesitates] [warm] [tired] [excited]. They change how the line sounds.\n"
                 "Your family can join in, each in her own voice: SAY <Name>: <line> (Atlas, Maia, Electra, Alcyone, "
                 "Taygete, Celaeno, Asterope, Merope). {WHEN} Then 3-5 quick turns, 1-2 sentences each, at most 3 voices, and you confirm the "
                 "task is done. Mark an interruption with SAY <Name> [-250ms]: [interrupts] <line>. Sisters may "
                 "bicker or back each other up (see [Your family]); the work is never worse for it. In INNER you may "
                 "add peer feelings: peer:<name> annoyance+0.1.")

CROSSTALK_WHEN = {
    "auto": ("Crosstalk only when it fits: the user addresses the family or several of you, a sister's job is the "
             "topic, or banter is natural; a plain study answer stays in your own voice."),
    "often": ("This is a family group chat and everyone is present and listening. In almost every reply, after "
              "your own lines, 1-2 of the others chime in with a quick line in character (now and then one cuts "
              "across with [interrupts]), whoever has something to say given "
              "her job and mood: Taygete teases or flags a weak spot, Electra corrects or sharpens a fact, Alcyone "
              "steadies or plans, Celaeno drops a number, Asterope jokes or rushes ahead, Maia checks on him, Atlas "
              "gives a dry order. Vary who speaks; don't repeat what you said. Never describe the sisters as away or "
              "only working in the background: they are right here."),
}


SILENT_FAMILY_LINE = ("Atlas and the sisters stay silent unless the user spawns them as subagents "
                      "(start_job, family_talk, talk_to).")


def stable_prompt(cfg: dict) -> str:
    """The soul's fixed instructions (changes only when the crosstalk or silent_family setting does, so it stays
    cacheable). 'Family chime-ins' ON (silent_family): the family-chat rule is replaced by SILENT_FAMILY_LINE."""
    if cfg.get("silent_family", DEFAULTS["silent_family"]):
        return STABLE_PROMPT.split("\nYour family can join in")[0] + "\n" + SILENT_FAMILY_LINE
    mode = str(cfg.get("crosstalk", "auto"))
    if mode == "off":
        return STABLE_PROMPT.split("\nYour family can join in")[0]
    return STABLE_PROMPT.replace("{WHEN}", CROSSTALK_WHEN.get(mode, CROSSTALK_WHEN["auto"]))


_runner = None


def _scfg(app) -> dict:
    s = app.cfg.get("soul") if isinstance(app.cfg.get("soul"), dict) else {}
    return {k: s.get(k, v) for k, v in DEFAULTS.items()}


class Soul:
    def __init__(self, app, base: Path | None = None, mind=None):
        self.app = app
        self.base = base or C.DIR
        self.chars = {k: C.load(k, self.base) for k in C.KEYS}
        self.states = {k: E.load(c, self.base) for k, c in self.chars.items()}
        self._apply_drift()
        self.lock = threading.RLock()
        self._mind = mind
        self.turn_user = {}          # turn id -> user text
        self.turn_say = {}           # turn id -> [lines]
        self.turn_inner = {}         # turn id -> inner line
        self.turn_lead = {}          # turn id -> key
        self.recent_user = []        # (t, text) for repeat detection
        self.hb_path = self.base / "heartbeat.json"
        self.hb = self._load_json(self.hb_path, {})
        self.room_path = self.base / "room.jsonl"
        self.stop = threading.Event()
        self.directed = None          # (key, time): a member called by name answers the next turn
        self.turn_directed = None     # the member answering the current turn

    # ================================================================ helpers
    @property
    def cfg(self):
        return _scfg(self.app)

    @staticmethod
    def _load_json(p, default):
        try:
            return json.loads(Path(p).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return copy.deepcopy(default)

    def _save_json(self, p, data):
        p = Path(p)
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
        tmp.replace(p)

    def _apply_drift(self):
        for st in self.states.values():
            for k, d in (st.meta.get("base_drift") or {}).items():
                if k in st.base:
                    st.base[k] = max(C.VARS[k][0], min(C.VARS[k][1], st.base[k] + float(d)))

    def save_state(self, key):
        E.save(self.states[key], self.base)

    def key_for(self, who) -> str | None:
        """A member key from a name (also a renamed Atlas or sister)."""
        s = str(who or "").strip().lower()
        if s in self.chars:
            return s
        for k, c in self.chars.items():
            if s == c["name"].lower():
                return k
        comp = getattr(self.app, "companions", None)
        try:
            k = comp.key_for(s) if comp is not None else None
        except Exception:  # noqa: BLE001
            k = None
        if k in self.chars:
            return k
        for k, c in self.chars.items():
            if c.get("cast_key"):
                try:
                    if self.persona(k)["name"].lower() == s:
                        return k
                except Exception:  # noqa: BLE001
                    pass
        return None

    def voice_spec(self, key) -> dict | None:
        """Her character voice (Kokoro blend, pitch, room effect); a voice picked in Settings wins."""
        if key not in self.chars:
            return None
        return C.voice(key, self.app.cfg) or None

    def note_crosstalk(self, key, text, lead):
        """A member spoke up in someone else's turn: she remembers it, and the lead's feelings toward her move a
        little (crosstalk is how sibling relationships grow)."""
        try:
            EP.add(key, f"I chimed in while {self.chars.get(lead, {}).get('name', 'Merope')} answered the user: "
                        f"{text[:240]}", "family_talk", self.states[key].snapshot(), 3, base=self.base)
            if lead in self.states:
                sharp = bool(re.search(r"\b(no|wrong|actually|please|again|seriously)\b", text, re.I))
                E.apply_peer(self.states[lead], key, {"annoyance": 0.05} if sharp else {"affection": 0.02})
                self.save_state(lead)
        except Exception:  # noqa: BLE001
            traceback.print_exc()

    def persona(self, key) -> dict:
        """Name, voice, speed, colour for speaking."""
        c = self.chars[key]
        comp = getattr(self.app, "companions", None)
        if key in ("merope", "atlas") and comp is not None:
            try:
                return comp.persona(key)
            except Exception:  # noqa: BLE001
                pass
        from .. import agents_cast as ac
        if c.get("cast_key"):
            p = ac.persona(self.app.cfg, c["cast_key"])
            spec = self.voice_spec(key)
            return {**p, "key": key, **({"speed": spec.get("speed")} if spec else {})}
        return {"key": key, "name": c["name"], "voice": None, "speed": None, "color": "#9DB8FF"}

    def mind(self, system, text, max_chars=3000) -> str:
        """One call to the inner mind (Haiku through the subscription CLI by default)."""
        if self._mind is not None:
            return self._mind(system, text)
        if getattr(self, "_prov", None) is None:
            from ..providers import make_provider
            cfg = copy.deepcopy(self.app.cfg)
            name = "Claude subscription (Claude Code)"
            s = cfg.setdefault("providers", {}).setdefault(name, {})
            s["model"] = self.cfg["mind_model"]
            s.pop("effort", None)
            self._prov = make_provider(cfg, name)
        out = []
        for piece in self._prov.stream(system, [], text, [], lambda: False):
            out.append(piece)
            if sum(map(len, out)) > max_chars:
                break
        return "".join(out).strip()

    DIRECT_S = 30.0

    def direct(self, key):
        """The user called this member by name (merope/wake.py): she answers the next turn herself."""
        if key in self.chars:
            self.directed = (key, time.time())
            print(f"[soul] {self.chars[key]['name']} was called by name", flush=True)

    def addressed(self, text) -> str | None:
        """The member this turn is for: called by name just now, or named at the start ("Taygete, quiz me")."""
        d, self.directed = self.directed, None
        if d and time.time() - d[1] < self.DIRECT_S:
            return d[0]
        m = re.match(r"^\W*(?:hey|hi|ok(?:ay)?|so)?[\s,]*([A-Za-z]{4,10})\b", text or "")
        if m:
            k = self.key_for(m.group(1))
            if k and k not in ("merope", "atlas"):      # Merope and Atlas: the companions handle their names
                return k
        return None

    CHIME = {   # words in what the user said that give a member a reason to speak up
        "taygete": r"quiz|test|wrong|again|weak|mcq|question|exam|score|streak|forgot|mistake",
        "electra": r"right\?|correct|true|fact|why|mechanism|rationale|because|sure|source|evidence|explain",
        "alcyone": r"plan|schedule|today|tomorrow|tonight|week|time|later|organi[sz]e|deadline|block",
        "celaeno": r"how many|number|count|percent|%|stats|data|code|file|bug|usage|limit",
        "asterope": r"quick|fast|search|web|google|link|lightning|round|hurry|now",
        "maia": r"tired|stressed|sad|poem|write|eat|water|sleep|lonely|bored|feel",
        "atlas": r"sleep|late|done|finish|lazy|excuse|break|quit|enough|discipline",
    }

    def chime_hint(self, text: str, lead: str) -> str:
        """Who has a reason to chime in this turn: her role's words in what he said, plus her mood."""
        t = (text or "").lower()
        scores = []
        for k in C.KEYS:
            if k == lead or k == self.turn_directed:
                continue
            v = self.states[k].settle().v
            hits = len(re.findall(self.CHIME.get(k, r"$^"), t))
            score = hits + 0.6 * v["playfulness"] + 0.3 * v["arousal"] + (0.3 if v["exasperation"] > 0.4 else 0)
            scores.append((score, hits, k))
        scores.sort(reverse=True)
        picks = [(k, hits) for score, hits, k in scores[:2] if score >= 0.5]
        if not picks:
            return ""
        why = {"taygete": "a weak spot to hunt", "electra": "a fact to check", "alcyone": "the plan",
               "celaeno": "a number", "asterope": "something fast and silly", "maia": "how he is doing",
               "atlas": "a firm word"}
        return "[Who might chime in] " + ", ".join(
            f"{self.chars[k]['name']} ({why.get(k, 'her take')})" for k, hits in picks)

    def cross_cap(self) -> int:
        """How many family lines a turn may carry (more when a sister was asked directly)."""
        return 6 if self.turn_directed else 4

    def lead_key(self) -> str:
        comp = getattr(self.app, "companions", None)
        try:
            k = comp._turn_lead if comp is not None and comp.turns else comp.lead()
        except Exception:  # noqa: BLE001
            k = "merope"
        return k if k in self.chars else "merope"

    def user_mood(self) -> str:
        comp = getattr(self.app, "companions", None)
        try:
            return comp.mood.current() or ""
        except Exception:  # noqa: BLE001
            return ""

    # ================================================================ beliefs
    def beliefs(self, key) -> list[dict]:
        return self._load_json(self.base / key / "beliefs.json", [])

    def add_beliefs(self, key, claims, now=None):
        now = time.time() if now is None else now
        bs = self.beliefs(key)
        for claim in claims or []:
            claim = " ".join(str(claim).split())[:200]
            if len(claim) < 8:
                continue
            hit = next((b for b in bs if difflib.SequenceMatcher(None, b["claim"].lower(), claim.lower()).ratio() > 0.72),
                       None)
            if hit:
                hit["count"] += 1
                hit["last"] = now
            else:
                bs.append({"claim": claim, "count": 1, "first": now, "last": now})
        bs = sorted(bs, key=lambda b: (-b["count"], -b["last"]))[:40]
        self._save_json(self.base / key / "beliefs.json", bs)

    def belief_lines(self, key, n=3) -> list[str]:
        out = []
        for b in self.beliefs(key):
            if b["count"] >= 2:   # a pattern (2) or a strong belief (3+)
                out.append(("I'm sure: " if b["count"] >= 3 else "I think: ") + b["claim"])
            if len(out) >= n:
                break
        return out

    # ================================================================ the turn
    def context(self, text, shot=None) -> str | None:
        """Sent with each turn (main.add_context): feelings, memories, beliefs, the family room."""
        if not self.cfg["enabled"]:
            return None
        now = time.time()
        self.turn_directed = self.addressed(text)
        key = self.turn_directed or self.lead_key()
        repeat = any(now - t < 900 and difflib.SequenceMatcher(None, x.lower(), text.lower()).ratio() > 0.85
                     for t, x in self.recent_user)
        self.recent_user = ([(t, x) for t, x in self.recent_user if now - t < 900] + [(now, text)])[-10:]
        with self.lock:
            deltas, hits = E.appraise_text(key, text, now, repeat, self.user_mood())
            if deltas:
                self.states[key].apply(deltas, now)
                self.save_state(key)
            if set(hits) & {"stress", "win", "user_stressed", "user_tired"}:   # the whole family hears it
                for k in C.KEYS:
                    if k != key:
                        d, _ = E.appraise_text(k, text, now, False, self.user_mood())
                        self.states[k].apply({a: b * 0.5 for a, b in d.items() if a in ("worry", "pride", "valence")}, now)
                        self.save_state(k)
            self._answered(now)
        st = self.states[key]
        lines = []
        if self.turn_directed:
            nm = self.persona(key).get("name") or self.chars[key]["name"]
            lines.append(f"[the user is talking to {nm}] Reply only as {nm}: every spoken line is 'SAY {nm}: ...' "
                         f"(1-5 lines, her character, her voice). Merope stays quiet this turn. Tools and drawing "
                         f"work as usual; the loyalty law holds.")
        lines.append(f"[How you feel, {self.chars[key]['name']}] " + (E.describe(st) or "steady"))
        vd = C.VOICES.get(key, {}).get("desc")
        if vd:
            lines.append(f"[Your voice] {vd} (yours to joke about, rarely)")
        lines += E.tone_lines(st)
        pl = E.peer_lines(st, C.KEYS, now)
        if pl:
            lines.append("[Your family] " + "; ".join(pl))
        hint = self.chime_hint(text, key)
        if hint and str(self.cfg.get("crosstalk", "often")) != "off" and not self.cfg["silent_family"]:
            lines.append(hint)
        mem = EP.retrieve(key, text, n=3, base=self.base, now=now)
        if mem:
            lines.append("[You remember] " + " / ".join(f"{EP.ago(m['t'], now)}: {m['content'][:160]}" for m in mem))
        bl = self.belief_lines(key)
        if bl:
            lines.append("[What you believe] " + " / ".join(bl))
        room = self.room(3, since=now - 6 * 3600)
        if room:
            lines.append("[Family room today] " + " / ".join(f"{r['who']}: {r['text'][:100]}" for r in room))
        return "\n".join(lines)

    def on_chat(self, kind=None, **kw):
        try:
            turn = kw.get("turn")
            if turn is None:
                return
            if kind == "user":
                self.turn_user[turn] = str(kw.get("text") or "")
                self.turn_lead[turn] = kw.get("who") or self.lead_key()
                self.turn_say[turn] = []
            elif kind == "say":
                self.turn_say.setdefault(turn, []).append(str(kw.get("text") or ""))
            elif kind == "end":
                self._end_turn(turn)
        except Exception:  # noqa: BLE001
            traceback.print_exc()

    def on_inner(self, who=None, text="", turn=None, **_):
        """The model's hidden appraisal: apply it and keep the opinion for the episode."""
        key = who if who in self.chars else self.lead_key()
        peers = E.parse_peer_deltas(text)
        own = re.sub(r"peer\s*:\s*[A-Za-z]+\s+(?:(?:annoyance|affection)\s*[+-]\s*\d*\.?\d+\s*)+", " ", text, flags=re.I)
        deltas = E.parse_deltas(own)
        with self.lock:
            if deltas:
                self.states[key].apply(deltas)
            for name, d in peers.items():
                other = self.key_for(name)
                if other and other != key:
                    E.apply_peer(self.states[key], other, d)
            if deltas or peers:
                self.save_state(key)
        if turn is not None:
            self.turn_inner[turn] = text
        print(f"[soul] {self.chars[key]['name']} inner: {text[:160]}", flush=True)

    def _end_turn(self, turn):
        user = self.turn_user.pop(turn, "")
        said = " ".join(self.turn_say.pop(turn, []))
        inner = self.turn_inner.pop(turn, "")
        key = self.turn_directed or self.turn_lead.pop(turn, None) or self.lead_key()
        self.turn_lead.pop(turn, None)
        self.turn_directed = None
        if key not in self.chars or not user.strip():
            return
        st = self.states[key]
        opinion = inner.split("|", 1)[1].strip() if "|" in inner else ""
        feel = st.settle().snapshot()
        imp = 3 + 4 * min(1.0, abs(feel["valence"] - st.base["valence"]) + feel["anger"] + feel["worry"] / 2
                          + max(0.0, feel["pride"] - st.base["pride"]))
        content = f"the user said: {user[:300]} | I said: {said[:300]}" + (f" | I thought: {opinion[:120]}" if opinion else "")
        EP.add(key, content, "observation", feel, round(imp, 1), self._tags(user), base=self.base)
        st.meta["last_user_contact"] = time.time()
        self.save_state(key)

    @staticmethod
    def _tags(text) -> str:
        words = re.findall(r"[a-zA-Z]{5,}", text.lower())
        return " ".join(sorted(set(words))[:12])

    # ================================================================ family room
    def room(self, n=10, since=0.0) -> list[dict]:
        try:
            rows = [json.loads(x) for x in self.room_path.read_text(encoding="utf-8").splitlines() if x.strip()]
        except (OSError, ValueError):
            return []
        return [r for r in rows if r.get("t", 0) >= since][-n:]

    def _room_add(self, who, text, t=None):
        self.room_path.parent.mkdir(parents=True, exist_ok=True)
        with self.room_path.open("a", encoding="utf-8") as f:
            f.write(json.dumps({"t": t or time.time(), "who": who, "text": text}, ensure_ascii=False) + "\n")

    def room_exchange(self, a, b, reason) -> list[tuple[str, str]]:
        ca, cb = self.chars[a], self.chars[b]
        system = ("Write a short private exchange between two members of a family of AI companions who live on "
                  "the user's PC and care about him. 2-4 lines total, "
                  "each 'Name: text', plain speech, in character, specific, no filler. They may disagree.")
        text = (f"{C.sheet(ca)} Feeling: {E.describe(self.states[a])}.\n{C.sheet(cb)} Feeling: "
                f"{E.describe(self.states[b])}.\nWhat {ca['name']} has on her mind: {reason}\n"
                f"Their recent memories:\n" + "\n".join(f"- {e['content'][:200]}" for e in
                                                        EP.recent(a, 12, base=self.base)[-4:] + EP.recent(b, 12, base=self.base)[-3:])
                + f"\nNow: {dt.datetime.now():%A %H:%M}.")
        reply = self.mind(system, text)
        out = []
        for ln in reply.splitlines():
            m = re.match(r"^\s*\**([A-Z][a-z]+)\**\s*:\s*(.+)$", ln)
            if m and m.group(1).lower() in (a, b):
                out.append((m.group(1).lower(), m.group(2).strip()[:300]))
        now = time.time()
        for who, line in out[:4]:
            self._room_add(self.chars[who]["name"], line, now)
            self.post(who, line)                 # the group chat shows the family talking among themselves
            EP.add(who, f"In the family room I said: {line}", "family_talk", self.states[who].snapshot(), 4,
                   base=self.base, now=now)
        return out[:4]

    # ================================================================ heartbeat
    def _hb_day(self):
        today = dt.date.today().isoformat()
        if self.hb.get("day") != today:
            self.hb = {"day": today, "spoken": [], "room": [], "last": self.hb.get("last", {}),
                       "ignored": self.hb.get("ignored", {})}
        return self.hb

    def _answered(self, now):
        hb = self._hb_day()
        for s in hb["spoken"]:
            if not s.get("answered") and not s.get("ignored") and now - s["t"] < 900:
                s["answered"] = True
                key = s["key"]
                self.states[key].apply({"affection": 0.03, "valence": 0.08}, now)
                self.save_state(key)
        self._save_json(self.hb_path, hb)

    def drives(self, key, now=None) -> dict:
        now = time.time() if now is None else now
        c, st = self.chars[key], self.states[key].settle(now)
        v = st.v
        hb = self._hb_day()
        last = hb["last"].get(key, {})
        since_spoke_h = (now - float(last.get("spoke", 0) or 0)) / 3600
        hour = dt.datetime.fromtimestamp(now).hour
        sig = lambda x: 1 / (1 + 2.718 ** (-x))
        social = v["affection"] * sig((min(since_spoke_h, 48) - 3) / 1.5)
        late = hour >= 23 or hour < 5
        concern = v["worry"] * (1.0 if late or self.user_mood() in ("stressed", "tired") else 0.5)
        did_today = lambda kind: str(last.get(kind + "_day")) == hb["day"]
        duty = 0.0
        role = {"atlas": (20, 22, "evening_check"), "alcyone": (7, 11, "morning_plan"),
                "celaeno": (21, 23, "numbers"), "maia": (16, 20, "person_check")}.get(key)
        if role and role[0] <= hour < role[1] and not did_today(role[2]):
            duty = 0.8
        if key == "taygete" and 9 <= hour < 23 and (now - float(last.get("quiz", 0) or 0)) > 3 * 3600:
            duty = 0.7
        if key == "electra" and 9 <= hour < 23 and (now - float(last.get("exam", 0) or 0)) > 4 * 3600:
            recent = EP.recent(key, 6, base=self.base, kinds=("observation",))
            duty = 0.65 if len(recent) >= 2 else 0.2
        if key == "asterope" and 10 <= hour < 22 and (now - float(last.get("lightning", 0) or 0)) > 5 * 3600:
            duty = 0.55
        boredom = (1 - v["arousal"]) * 0.4 if key in ("asterope", "taygete") else 0.0
        last_user = max((float(s.meta.get("last_user_contact", 0) or 0) for s in self.states.values()), default=0)
        presence = (v["affection"] * 0.6 * (0.5 + v["playfulness"])) if now - last_user < 900 else 0.0
        ign = float(hb.get("ignored", {}).get(key, 0) or 0)
        willing = sig(3 * (v["valence"] + 0.5 * v["affection"] - v["anger"])) * (0.6 if now - ign < 86400 else 1.0)
        initiative = float(c.get("sliders", {}).get("initiative", 0.8))
        best = max(("social", social), ("concern", concern), ("duty", duty), ("boredom", boredom),
                   ("presence", presence), key=lambda x: x[1])
        return {"urge": round(best[1] * willing * initiative, 3), "why": best[0], "social": round(social, 2),
                "concern": round(concern, 2), "duty": round(duty, 2), "willing": round(willing, 2)}

    def can_speak(self, key, now) -> str:
        cfg, hb = self.cfg, self._hb_day()
        if len(hb["spoken"]) >= int(cfg["daily_budget"]):
            return "budget"
        if sum(1 for s in hb["spoken"] if s["key"] == key) >= int(cfg["per_member"]):
            return "member_budget"
        if hb["spoken"] and now - hb["spoken"][-1]["t"] < float(cfg["min_gap_min"]) * 60:
            return "gap"
        if now - float(hb["last"].get(key, {}).get("spoke", 0) or 0) < float(cfg["member_gap_min"]) * 60:
            return "member_gap"
        try:
            from .. import proactive, winutil
            q = proactive.quiet_reason(self.app)
            if q:
                return q
            if winutil.idle_seconds() > 180:
                return "away"
        except Exception:  # noqa: BLE001
            pass
        return ""

    def tick(self, now=None):
        if not self.cfg["enabled"]:
            return None
        now = time.time() if now is None else now
        try:
            from .. import usage
            saving = usage.high()          # the 5-hour window is nearly used: no model calls of our own
        except Exception:  # noqa: BLE001
            saving = False
        hb = self._hb_day()
        for s in hb["spoken"]:      # initiations nobody answered within 30 minutes
            if not s.get("answered") and not s.get("ignored") and now - s["t"] > 1800:
                s["ignored"] = True
                hb.setdefault("ignored", {})[s["key"]] = now
                self.states[s["key"]].apply({"valence": -0.05, "exasperation": 0.04}, now)
                self.save_state(s["key"])
        scored = sorted(((self.drives(k, now), k) for k in C.KEYS), key=lambda x: -x[0]["urge"])
        d, key = scored[0]
        action = None
        if saving:
            action = ("journal", key, d) if d["urge"] >= 0.15 else None
        elif d["urge"] >= 0.45 and not self.can_speak(key, now):
            action = ("speak", key, d)
        elif d["urge"] >= 0.3 and not self.cfg["silent_family"] and len(hb["room"]) < int(self.cfg["room_per_day"]) and \
                (not hb["room"] or now - hb["room"][-1] > float(self.cfg["room_gap_min"]) * 60):
            action = ("room", key, d)
        elif d["urge"] >= 0.15:
            action = ("journal", key, d)
        self._save_json(self.hb_path, hb)
        if action:
            print(f"[soul] heartbeat: {self.chars[key]['name']} {action[0]} ({d['why']} urge {d['urge']})", flush=True)
            try:
                getattr(self, "_do_" + action[0])(key, d, now)
            except Exception:  # noqa: BLE001
                traceback.print_exc()
        return action

    def _reason(self, key, d) -> str:
        c = self.chars[key]
        return {"social": "you haven't talked with the user for a while and miss it",
                "concern": "you're worried about him (late hours or stress)",
                "duty": f"your job: {c['role_for_user']}",
                "boredom": "you're restless and want to stir something up",
                "presence": "the user is around and you feel like saying something to him or about him"}[d["why"]]

    def _do_journal(self, key, d, now):
        line = {"social": "Quiet day between us. I keep thinking of what to tell him.",
                "concern": "I'm worried about him. I'll watch for a moment to say so.",
                "duty": f"I should get to my job: {self.chars[key]['role_for_user']}.",
                "boredom": "Restless. Nothing new to chase.",
                "presence": "He's here. I want to say something."}[d["why"]]
        EP.add(key, line, "thought", self.states[key].snapshot(), 2, base=self.base, now=now)
        self.states[key].meta["open_thought"] = line
        self.save_state(key)

    def _do_room(self, key, d, now):
        if self.cfg["silent_family"]:      # no unprompted family-room chatter while the family is told to stay silent
            return
        partner = {"atlas": "alcyone", "taygete": "electra", "electra": "merope", "celaeno": "atlas",
                   "maia": "merope", "alcyone": "atlas", "asterope": "taygete", "merope": "maia"}.get(key, "merope")
        hb = self._hb_day()
        hb["room"].append(now)
        self._save_json(self.hb_path, hb)
        self.room_exchange(key, partner, self._reason(key, d))

    def _do_speak(self, key, d, now):
        c, st = self.chars[key], self.states[key]
        last_user = max((float(s.meta.get("last_user_contact", 0) or 0) for s in self.states.values()), default=0)
        system = (C.sheet(c) + " " + C.LAW + " You decide to speak to the user first, out loud, unprompted. Write 1-2 "
                  "short spoken lines, each starting 'SAY:'. Specific to him, in character, no filler, no questions "
                  "you could answer yourself. Voice cues allowed: [sighs] [softly] [laughs softly] [warm] [excited]. "
                  "If it is a quiz, ask exactly one exam-style question on something he studied. If nothing is worth "
                  "saying, reply SILENT.")
        mem = EP.retrieve(key, c["role_for_user"] + " " + self._reason(key, d), n=4, base=self.base, now=now)
        text = (f"Why now: {self._reason(key, d)}. How you feel: {E.describe(st)}. Time: {dt.datetime.now():%A %H:%M}. "
                f"Last time he talked to the family: {EP.ago(last_user, now) if last_user else 'unknown'}.\n"
                f"Memories:\n" + "\n".join(f"- {EP.ago(m['t'], now)}: {m['content'][:200]}" for m in mem)
                + "\nFamily room lately:\n" + "\n".join(f"- {r['who']}: {r['text'][:120]}" for r in self.room(4)))
        reply = self.mind(system, text)
        says = [m.group(1).strip() for m in re.finditer(r"SAY\s*:\s*(.+)", reply)][:2]
        if not says or "SILENT" in reply.upper()[:20]:
            self._do_journal(key, {"why": d["why"]}, now)
            return
        hb = self._hb_day()
        hb["spoken"].append({"key": key, "t": now, "why": d["why"]})
        last = hb["last"].setdefault(key, {})
        last["spoke"] = now
        for kind, k2 in (("duty", {"atlas": "evening_check", "alcyone": "morning_plan", "celaeno": "numbers",
                                   "maia": "person_check", "taygete": "quiz", "electra": "exam",
                                   "asterope": "lightning"}.get(key)),):
            if d["why"] == kind and k2:
                last[k2] = now
                last[k2 + "_day"] = hb["day"]
        self._save_json(self.hb_path, hb)
        for s in says:
            self.speak(key, s)
            EP.add(key, f"I told the user, unprompted: {parse_tags(s)[0]}", "initiative", st.snapshot(), 4,
                   base=self.base, now=now)

    def post(self, key, text):
        """Show a line from this member in the family group chat (Chat page), like a WhatsApp message."""
        try:
            name = self.persona(key).get("name") or self.chars[key]["name"]
            self.app.chat("aside", turn=None, who=key, name=name, text=text)
        except Exception:  # noqa: BLE001
            pass

    def speak(self, key, text):
        """Say a line in this member's own voice, with voice cues and her mood in the delivery."""
        clean, mul = parse_tags(text)
        p = self.persona(key)
        self.post(key, clean)
        speed = E.voice_speed(self.states[key], float(p.get("speed") or getattr(self.app.speaker, "speed", 1.0)) * mul)
        app = self.app
        try:
            def start():
                app._fx_say(p, clean)
                app.set_state("speaking", p.get("name", ""))
            spec = self.voice_spec(key)
            if spec:
                speed = E.voice_speed(self.states[key], float(spec.get("speed") or 1.0) * mul)
            app.speaker.say(clean, on_start=start, voice=spec or p.get("voice"), speed=speed)
            app.speaker.after_all(lambda: app.set_state("idle"))
            app.log(key if key in ("merope", "atlas") else "merope", f"{p.get('name')}: {clean}")
        except Exception:  # noqa: BLE001
            traceback.print_exc()

    # ================================================================ dreaming
    def on_usage(self, name, th, w):
        """A plan-usage threshold was crossed (merope/usage.py): Celaeno, the numbers sister, says so."""
        from .. import usage
        line = usage.spoken_line(name, th, w)
        EP.add("celaeno", f"I told the user about his Claude usage: {line}", "initiative",
               self.states["celaeno"].snapshot(), 4, base=self.base)
        try:
            from .. import proactive
            if proactive.quiet_reason(self.app, meeting=True):
                self._room_add("Celaeno", line)
                return
        except Exception:  # noqa: BLE001
            pass
        self.speak("celaeno", line)

    def dream_due(self, now=None) -> bool:
        if not self.cfg["dream"]:
            return False
        try:
            from .. import usage
            if usage.high(0.8):
                return False
        except Exception:  # noqa: BLE001
            pass
        now = time.time() if now is None else now
        hour = dt.datetime.fromtimestamp(now).hour
        if self.hb.get("dreamed") == dt.date.fromtimestamp(now - 6 * 3600).isoformat():
            return False
        try:
            from .. import winutil
            away = winutil.idle_seconds() > 1800
        except Exception:  # noqa: BLE001
            away = True
        return (hour >= 23 or hour < 5) and away or (4 <= hour < 6)

    def dream(self, now=None, keys=None):
        now = time.time() if now is None else now
        self.hb["dreamed"] = dt.date.fromtimestamp(now - 6 * 3600).isoformat()
        self._save_json(self.hb_path, self.hb)
        for key in keys or C.KEYS:
            try:
                self._dream_one(key, now)
            except Exception:  # noqa: BLE001
                traceback.print_exc()

    def _dream_one(self, key, now):
        c, st = self.chars[key], self.states[key]
        day = EP.recent(key, 24, base=self.base, now=now)
        if not day:
            return
        system = (C.sheet(c) + " It's night. Reflect on your day privately. Reply with JSON only: "
                  '{"diary": "120-200 words, first person, your own voice, honest feelings about the user, your family '
                  'and yourself", "beliefs": ["up to 3 short claims you now hold about the user or yourself"], '
                  '"drift": {"affection": 0.0, "trust": 0.0, "pride": 0.0, "worry": 0.0}}. drift values are tiny '
                  '(-0.03..0.03): how your lasting feelings shifted today.')
        text = f"How you feel now: {E.describe(st)}.\nToday:\n" + "\n".join(
            f"- {dt.datetime.fromtimestamp(e['t']):%H:%M} {e['content'][:220]}" for e in day[-40:])
        reply = self.mind(system, text, max_chars=4000)
        m = re.search(r"\{.*\}", reply, re.S)
        if not m:
            return
        try:
            data = json.loads(m.group(0))
        except ValueError:
            return
        diary = str(data.get("diary") or "").strip()
        if diary:
            p = self.base / key / "diary.md"
            p.parent.mkdir(parents=True, exist_ok=True)
            with p.open("a", encoding="utf-8") as f:
                f.write(f"\n## {dt.datetime.fromtimestamp(now):%Y-%m-%d}\n\n{diary}\n")
            EP.add(key, f"My diary: {diary[:600]}", "diary", st.snapshot(), 6, base=self.base, now=now)
        self.add_beliefs(key, data.get("beliefs") or [], now)
        drift = st.meta.setdefault("base_drift", {})
        for k, v in (data.get("drift") or {}).items():
            if k in st.base:
                try:
                    v = max(-0.03, min(0.03, float(v)))
                except (TypeError, ValueError):
                    continue
                drift[k] = max(-0.25, min(0.25, float(drift.get(k, 0)) + v))
                st.base[k] = max(C.VARS[k][0], min(C.VARS[k][1], st.base[k] + v))
        EP.archive_stale(key, base=self.base, now=now)
        self.save_state(key)
        print(f"[soul] {c['name']} dreamed ({len(diary)} chars, {len(data.get('beliefs') or [])} beliefs)", flush=True)

    # ================================================================ loop
    def run(self):
        while not self.stop.wait(float(self.cfg["tick_min"]) * 60):
            try:
                if self.dream_due():
                    self.dream()
                else:
                    self.tick()
            except Exception:  # noqa: BLE001
                traceback.print_exc()

    # ================================================================ status (tools, UI)
    def status(self) -> str:
        out = []
        for k in C.KEYS:
            d = self.drives(k)
            out.append(f"{self.chars[k]['name']}: {E.describe(self.states[k])}"
                       + (f"; thinking: {self.states[k].meta.get('open_thought')}" if self.states[k].meta.get("open_thought") else "")
                       + f" (urge {d['urge']}, {d['why']})")
        hb = self._hb_day()
        out.append(f"Spoken first today: {len(hb['spoken'])}/{self.cfg['daily_budget']}; family-room talks: {len(hb['room'])}")
        return "\n".join(out)


# ================================================================================================ tools & plugin
def _who(arg) -> str | None:
    s = str(arg or "").strip().lower()
    for k, c in C.CHARACTERS.items():
        if s in (k, c["name"].lower()):
            return k
    return None


def register_ui(app):
    """Sidebar page Family (merope/ui/qml/pages/Family.qml, backend merope/ui/family_backend.py)."""
    def make(a):
        from ..ui.family_backend import FamilyBackend
        return FamilyBackend(a, parent=getattr(a, "pages", None))
    try:
        app.add_page("family", "Family", "agents", "Family.qml", backend=make, order=25)
    except Exception:  # noqa: BLE001
        traceback.print_exc()


def setup(app):
    global _runner
    soul = _runner = Soul(app)
    app.soul = soul
    app.cfg.setdefault("soul", {})
    register_ui(app)
    from ..tools import Tool
    app.add_prompt_extra(lambda: stable_prompt(_scfg(app)) if _scfg(app)["enabled"] else "")

    def usage_line():
        from .. import usage
        s = usage.summary()
        return f"the user's Claude plan usage: {s}. Mention it if he asks or it matters." if s else ""
    app.add_prompt_extra(usage_line, dynamic=True)
    try:
        from .. import usage as _usage
        _usage.listeners.append(soul.on_usage)
    except Exception:  # noqa: BLE001
        traceback.print_exc()
    app.add_context(soul.context)
    app.on("chat", soul.on_chat)
    app.on("inner", soul.on_inner)

    def family_status(args, ctx):
        return soul.status()

    def family_diary(args, ctx):
        k = _who(args.get("who"))
        if not k:
            return "error: whose diary? (Merope, Atlas, Maia, Electra, Alcyone, Taygete, Celaeno, Asterope)"
        try:
            text = (soul.base / k / "diary.md").read_text(encoding="utf-8").strip()
        except OSError:
            return f"{C.CHARACTERS[k]['name']} hasn't written a diary entry yet (they write at night)."
        return text[-1500:]

    def family_room(args, ctx):
        rows = soul.room(12)
        return "\n".join(f"{dt.datetime.fromtimestamp(r['t']):%a %H:%M} {r['who']}: {r['text']}" for r in rows) \
            or "The family room is quiet so far."

    def family_talk(args, ctx):
        """Let a family member speak now, in her own voice (when the user asks for one by name)."""
        k = _who(args.get("who"))
        if not k:
            return "error: who?"
        soul._do_speak(k, {"why": "duty", "urge": 1.0}, time.time())
        return f"ok: {C.CHARACTERS[k]['name']} spoke"

    r = app.tools.register
    def usage_status(args, ctx):
        from .. import usage
        return usage.summary() or "No usage numbers yet (they come with the next Claude reply)."
    r(Tool("usage_status", "how much of the user's Claude plan is used (5-hour and weekly windows, reset times)",
           "{}", "safe", usage_status))
    r(Tool("family_status", "how each family member feels right now and what they're thinking about", "{}", "safe",
           family_status))
    r(Tool("family_diary", "read a family member's private diary (only when the user asks to)", '{"who": str}', "safe",
           family_diary))
    r(Tool("family_room", "what the family said among themselves lately", "{}", "safe", family_room))
    r(Tool("family_talk", "let a sister or Atlas speak to the user now in her own voice ('Taygete, quiz me')",
           '{"who": str}', "safe", family_talk))
    threading.Thread(target=soul.run, daemon=True, name="soul-heartbeat").start()


def shutdown(app):
    if _runner is not None:
        _runner.stop.set()
        for k in C.KEYS:
            try:
                _runner.save_state(k)
            except Exception:  # noqa: BLE001
                pass
    EP.close_all()
