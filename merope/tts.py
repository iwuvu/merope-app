"""Pipelined text-to-speech.

Lines are queued as soon as the model streams them. A synth thread renders line N+1 while a player
thread speaks line N, so only the first line's synthesis is on the critical path.
Each queued line carries an on_start callback (used to draw that line's marks as it is heard).

Live settings (Settings > Voice; apply without a restart): voice (set_voice), speed 0.75-1.5, volume 0-1.5,
output device (a device name, "" = the Windows default). The engine (kokoro / sapi) needs a restart.
on_play(text, seconds): optional hook called as each line starts playing, with its audio length (captions).
Per-utterance voice: say(text, voice=..., speed=...) speaks one line in another Kokoro voice (job agents) without
changing the default voice; an unknown voice falls back to the default one.

engine "edge": Microsoft Edge's online neural voices (free, no key; package edge-tts), e.g.
en-US-AvaMultilingualNeural. Needs the internet; a line that can't be fetched is spoken with Kokoro instead.
Kokoro voice ids passed per line (job agents) still use Kokoro.

engine "eleven": ElevenLabs voices with the user's own key (merope/eleven.py). A line that fails (no key, quota,
offline) is spoken with Edge, then Kokoro. Word timings come from ElevenLabs' alignment.

Barge-in (merope/bargein.py): every clip that starts playing is noted in `pieces` ({text, start, seconds}) for the
current burst of speech. heard_report() splits the burst into what the user heard (a piece counts as heard once
HEARD_RATIO of it has played, Grok's 85%) and what they didn't (the rest, plus everything still queued).
"""
import queue
import threading
import time

import numpy as np

from . import eleven as _eleven
from .config import ROOT

_END = object()


class Clip:
    """Audio rendered earlier (a replayed drawing's saved voice): say_clip() plays it instead of synthesizing."""
    __slots__ = ("samples", "sr", "words")

    def __init__(self, samples, sr, words=()):
        self.samples, self.sr, self.words = samples, int(sr), [tuple(w) for w in (words or [])]
SPEED_MIN, SPEED_MAX = 0.75, 1.5
TAIL_PAD_S = 0.35   # silence after each line so the device buffer drains before the stream closes
EDGE_DEFAULT = "en-US-AvaMultilingualNeural"
EDGE_TIMEOUT_S = 12.0
HEARD_RATIO = 0.85  # a piece counts as heard once this much of it has played (barge-in)
BURST_GAP_S = 1.0   # quiet longer than this between clips starts a new burst (heard_report covers one burst)
KEEP_CLIPS = 24     # the last rendered clips kept (int16) so a finished turn can save its voice for Replay


def is_edge_voice(v: str) -> bool:
    """Edge voice names look like en-US-AvaMultilingualNeural; Kokoro ids like af_heart."""
    return bool(v) and "-" in v and v.endswith("Neural")


def edge_rate(speed: float) -> str:
    pct = int(round((float(speed) - 1.0) * 100))
    return f"{'+' if pct >= 0 else '-'}{abs(pct)}%"


def edge_synth(text: str, voice: str, speed: float = 1.0, timeout: float = EDGE_TIMEOUT_S, words: list | None = None):
    """(samples float32 mono, sample rate) for one line from Edge's online voices. Raises on failure.
    words: a list that gets [(start_s, word)] from Edge's WordBoundary events (drawing in time with the words)."""
    import asyncio
    import io

    import edge_tts
    import soundfile as sf

    async def fetch():
        buf = bytearray()
        try:
            com = edge_tts.Communicate(text, voice, rate=edge_rate(speed), boundary="WordBoundary")
        except TypeError:   # edge-tts before 7: word boundaries are the default
            com = edge_tts.Communicate(text, voice, rate=edge_rate(speed))
        async for ch in com.stream():
            if ch.get("type") == "audio":
                buf += ch["data"]
            elif ch.get("type") == "WordBoundary" and words is not None:
                words.append((round(ch.get("offset", 0) / 1e7, 3), str(ch.get("text", ""))))
        return bytes(buf)

    async def run():
        return await asyncio.wait_for(fetch(), timeout)

    data = asyncio.run(run())
    if not data:
        raise RuntimeError("Edge voice sent no audio")
    samples, sr = sf.read(io.BytesIO(data), dtype="float32")
    if samples.ndim > 1:
        samples = samples.mean(axis=1)
    return samples, sr


def edge_voices(locale_prefix: str = "en-") -> list[dict]:
    """The online voice list [{name, gender, locale}] (needs the internet)."""
    import asyncio

    import edge_tts
    vs = asyncio.run(edge_tts.list_voices())
    return [{"name": v["ShortName"], "gender": v.get("Gender", ""), "locale": v.get("Locale", "")}
            for v in vs if str(v.get("Locale", "")).startswith(locale_prefix)]


def lang_for(voice: str) -> str:
    """Kokoro language code for a voice id (b* = British English, the rest American English here)."""
    return "en-gb" if (voice or "").startswith("b") else "en-us"


CHARS_PER_S = 18.0     # Kokoro speaks about 18 characters a second at speed 1.0
FIRST_PIECE_MIN = 24   # the first piece: at least this many characters (a clause, not a single word)
SPLIT_OVER = 70        # lines longer than this are voiced in pieces


def split_speech(text: str) -> list[str]:
    """A long line in speakable pieces: the first ends at the first clause break (, ; : - or a sentence end) after
    FIRST_PIECE_MIN characters, the rest at sentence ends. Short lines stay whole."""
    t = (text or "").strip()
    if len(t) <= SPLIT_OVER:
        return [t] if t else []
    import re as _re
    m = _re.search(r"[,;:.!?\u2014](?=\s)", t[FIRST_PIECE_MIN:])
    if not m:
        return [t]
    cut = FIRST_PIECE_MIN + m.end()
    head, rest = t[:cut].strip(), t[cut:].strip()
    if len(rest) < 12:
        return [t]
    tail = [x.strip() for x in _re.split(r"(?<=[.!?])\s+", rest) if x.strip()]
    return [head] + tail


class Speaker:
    def __init__(self, engine: str = "auto", kokoro_voice: str = "af_heart", rate: int = 185, speed: float = 1.0,
                 device: str | None = None, volume: float = 1.0, edge_voice: str = EDGE_DEFAULT,
                 eleven_voice: str = "", eleven_model: str = ""):
        self.voice = kokoro_voice
        self.eleven_voice = eleven_voice or ""
        self.eleven_model = eleven_model or ""
        self.eleven_ok = True
        self.edge_voice = edge_voice if is_edge_voice(edge_voice) else EDGE_DEFAULT
        self.edge_ok = True       # False after the online voice failed; retried every line anyway
        self.rate = rate
        self.speed = self._clamp_speed(speed)
        self.volume = max(0.0, min(1.5, float(volume)))
        self.device = device or None
        self.on_play = None
        self.before_play = None   # fn() -> seconds to wait first (audio.ClearVoice: Bluetooth mic let go)
        self.after_line = None    # fn(queue_empty)
        self.engine = engine
        self.playing = False      # True while a line is coming out of the speaker (wake.py's echo guard)
        self.last_end = 0.0       # time.time() the last line stopped playing
        self.recent: list = []    # [(time.time(), text)] of the last spoken lines (echo guard)
        self.pieces: list = []    # [{text, start, seconds}] of the clips of the current burst (barge-in)
        self.gen = 0  # bumped by interrupt(); stale items are skipped
        self._whole = {}          # first piece -> (the whole line, its estimated seconds): captions and pacing
        self._tails = set()       # later pieces of split lines (no caption of their own)
        self._synth_q: queue.Queue = queue.Queue()
        self._play_q: queue.Queue = queue.Queue()
        self.mixer = None         # Mixer: one output stream, lines scheduled back to back or overlapping
        self.kokoro = None
        if engine in ("auto", "kokoro", "edge", "eleven"):  # online engines keep Kokoro as the offline fallback
            try:
                from kokoro_onnx import Kokoro
                self.kokoro = Kokoro(str(ROOT / "models" / "kokoro-v1.0.onnx"), str(ROOT / "models" / "voices-v1.0.bin"))
            except Exception as e:  # noqa: BLE001
                if engine == "kokoro":
                    print(f"[tts] kokoro unavailable, using Windows voice: {e}", flush=True)
        self._sapi = None
        self._sapi_ready = threading.Event()
        threading.Thread(target=self._synth_loop, daemon=True, name="tts-synth").start()
        threading.Thread(target=self._play_loop, daemon=True, name="tts-play").start()
        if not self.kokoro:
            self._sapi_ready.wait(20)

    @property
    def desc(self) -> str:
        if self.engine == "eleven":
            return "elevenlabs" + (", kokoro fallback" if self.kokoro else "")
        if self.engine == "edge":
            return f"edge online ({self.edge_voice})" + (", kokoro fallback" if self.kokoro else "")
        return f"kokoro ({self.voice})" if self.kokoro else ("macos nsss" if __import__("sys").platform == "darwin"
                                                              else "windows sapi")

    @staticmethod
    def _clamp_speed(v) -> float:
        try:
            return max(SPEED_MIN, min(SPEED_MAX, float(v)))
        except (TypeError, ValueError):
            return 1.0

    # ---- live settings ---------------------------------------------------------------------------------
    def voices(self) -> list[str]:
        if not self.kokoro:
            return []
        try:
            return list(self.kokoro.get_voices())
        except Exception:  # noqa: BLE001
            return []

    def set_voice(self, voice: str):
        if voice and is_edge_voice(voice):
            self.edge_voice = voice
        elif voice:
            self.voice = voice

    def set_speed(self, speed: float):
        self.speed = self._clamp_speed(speed)
        if self._sapi:
            try:
                self._sapi.setProperty("rate", int(self.rate * self.speed))
            except Exception:  # noqa: BLE001
                pass

    def set_volume(self, volume: float):
        self.volume = max(0.0, min(1.5, float(volume)))

    def set_device(self, device: str | None):
        self.device = device or None
        if self.mixer is not None:
            self.mixer.quiet_since = 0.0    # reopen on the new device once the current line is done

    def _device_index(self):
        if not self.device:
            return None
        try:
            from .audio import resolve_device
            return resolve_device(self.device, "output")
        except Exception:  # noqa: BLE001
            return None

    # ---- public --------------------------------------------------------------------------------------
    def say(self, text: str, on_start=None, voice=None, speed: float | None = None, overlap_ms: int = 0):
        """Queue a line. voice / speed: this line only (None = the current default). voice may be a Kokoro id or a
        character voice spec {"blend", "speed", "pitch", "fx"} (merope/soul/voicefx.py). overlap_ms < 0 starts the
        line that much before the previous one ends (crosstalk, interruptions). A long line is voiced in pieces
        (split_speech), so its first words play while the rest is still being synthesized."""
        sp = None if speed is None else self._clamp_speed(speed)
        parts = split_speech(text) if getattr(self, "chunked", True) else [text]
        if len(parts) > 1:
            self._whole[parts[0]] = (text, len(text) / (CHARS_PER_S * (sp or self.speed)))
            self._tails.update(parts[1:])
        for i, part in enumerate(parts):
            self._synth_q.put((self.gen, part, on_start if i == 0 else None, voice or None, sp,
                               int(overlap_ms or 0) if i == 0 else 0))

    def say_clip(self, text: str, samples, sr: int, words=(), on_start=None):
        """Queue a clip rendered before (Replay of a kept drawing): played and captioned like a spoken line, with its
        saved word timings, so its marks are drawn on the same words."""
        a = np.asarray(samples)
        if a.dtype == np.int16:
            a = a.astype(np.float32) / 32767.0
        self._synth_q.put((self.gen, str(text), on_start, Clip(a.astype(np.float32), sr, words), None, 0))

    def _keep_clip(self, text, audio, words):
        clips = getattr(self, "clips", None)
        if clips is None:
            from collections import OrderedDict
            clips = self.clips = OrderedDict()
        samples, sr = audio
        a = np.clip(np.asarray(samples, dtype=np.float32), -1, 1)
        clips[str(text)] = ((a * 32767).astype(np.int16), int(sr), [(float(t), str(w)) for t, w in words or []])
        clips.move_to_end(str(text))
        while len(clips) > KEEP_CLIPS:
            clips.popitem(last=False)

    def take_clip(self, text):
        """(int16 samples, sr, [(start_s, word)]) of a recently rendered clip of exactly this text, or None."""
        clips = getattr(self, "clips", None)
        return None if not clips else clips.get(str(text))

    def after_all(self, callback):
        """Run callback (on the player thread) once everything queued so far has been spoken."""
        self._synth_q.put((self.gen, _END, callback, None, None, 0))

    def _is_tail(self, text) -> bool:
        """A later piece of a split line (its caption was shown with the first piece)."""
        if text in self._tails:
            self._tails.discard(text)
            return True
        return False

    def queued_texts(self) -> list[str]:
        """Pieces still waiting to be played (synthesized or not), oldest first."""
        out = []
        for q in (self._play_q, self._synth_q):
            with q.mutex:
                items = list(q.queue)
            for it in items:
                if it and it[0] == self.gen and isinstance(it[1], str) and it[1].strip():
                    out.append(it[1])
        return out

    def _note_piece(self, text, start, seconds):
        """A clip was scheduled: remember it for heard_report (a new burst after BURST_GAP_S of quiet)."""
        now = time.time()
        pieces = list(getattr(self, "pieces", None) or [])
        if not getattr(self, "playing", False) and now - float(getattr(self, "last_end", 0) or 0) > BURST_GAP_S                 and all(p["start"] + p["seconds"] <= now for p in pieces):
            pieces = []
        pieces.append({"text": str(text), "start": float(start), "seconds": max(0.01, float(seconds))})
        self.pieces = pieces[-40:]

    def heard_report(self, now: float | None = None, ratio: float = HEARD_RATIO) -> tuple[list, list]:
        """(heard, unheard) pieces of the current burst: heard once `ratio` of a piece has played; unheard = the
        rest plus everything still queued. Read it before interrupt() (which forgets the queue)."""
        now = time.time() if now is None else now
        heard, unheard = [], []
        for p in list(getattr(self, "pieces", None) or []):
            done = (now - p["start"]) / p["seconds"]
            (heard if done >= ratio else unheard).append(p["text"])
        return heard, unheard + self.queued_texts()

    def cut(self) -> tuple[list, list]:
        """Stop where the playback is now (the user talked over her): (heard, unheard), then interrupt()."""
        report = self.heard_report()
        self.interrupt()
        return report

    def interrupt(self):
        self.gen += 1
        self.pieces = []
        self._whole.clear()
        self._tails.clear()
        for q in (self._synth_q, self._play_q):
            try:
                while True:
                    q.get_nowait()
            except queue.Empty:
                pass
        mx = getattr(self, "mixer", None)
        if mx is not None:
            mx.clear()
        try:
            import sounddevice as sd
            sd.stop()
        except Exception:  # noqa: BLE001
            pass
        if self._sapi:
            try:
                self._sapi.stop()
            except Exception:  # noqa: BLE001
                pass

    # ---- threads -------------------------------------------------------------------------------------
    def _synth_loop(self):
        while True:
            self._synth_one(self._synth_q.get())

    def _kokoro(self, text, voice, speed):
        """Kokoro audio for a plain voice id or a character voice spec (blend, pitch, room effect)."""
        if isinstance(voice, dict):
            from .soul import voicefx
            blend = voice.get("blend") or {self.voice: 1.0}
            first = next(iter(blend))
            semis = float(voice.get("pitch") or 0)
            samples, sr = self.kokoro.create(text, voice=voicefx.style(self.kokoro, blend),
                                             speed=voicefx.synth_speed(speed, semis), lang=lang_for(first))
            samples = voicefx.fx(voicefx.pitch(samples, semis), sr, voice.get("fx"))
            return samples, sr
        return self.kokoro.create(text, voice=voice, speed=speed, lang=lang_for(voice))

    def render(self, text, voice=None, speed=None, words=None, alive=None):
        """One clip through the engine waterfall (ElevenLabs -> Edge -> Kokoro) without the queue: (samples, sr), or
        None (no engine could say it, or alive() turned False on the way). words: filled with (start_s, word) when
        the engine gives timings. Also used for the cached "mm" / "mhm" clips (merope/filler.py)."""
        alive = alive or (lambda: True)
        words = [] if words is None else words
        audio = None
        plain = voice if isinstance(voice, str) else None
        engine = getattr(self, "engine", "")
        if engine == "eleven" and not isinstance(voice, dict)                 and not (plain and not _eleven.is_voice(plain) and self.kokoro):
            try:
                audio = _eleven.synth(text, plain if _eleven.is_voice(plain) else self.eleven_voice,
                                      model=self.eleven_model or _eleven.DEFAULT_MODEL, speed=speed or self.speed,
                                      words=words)
                self.eleven_ok = True
            except Exception as e:  # noqa: BLE001 - no key / quota / offline: Edge or Kokoro says this line
                words.clear()
                if self.eleven_ok:
                    print(f"[tts] [MER-E0301] elevenlabs unavailable ({e}); using the free voice", flush=True)
                self.eleven_ok = False
            if not alive():
                return None
        if audio is None and engine in ("edge", "eleven") and not isinstance(voice, dict)                 and not (plain and not is_edge_voice(plain) and self.kokoro):
            v = plain if plain and is_edge_voice(plain) else self.edge_voice
            try:
                audio = edge_synth(text, v, speed or self.speed, words=words)
                self.edge_ok = True
            except Exception as e:  # noqa: BLE001 - offline or the service hiccuped: Kokoro says this line
                if self.edge_ok:
                    print(f"[tts] [MER-E0302] edge voice unavailable ({type(e).__name__}: {e}); using kokoro",
                          flush=True)
                self.edge_ok = False
            if not alive():
                return None
        if audio is None and self.kokoro:
            v, sp = voice or self.voice, speed or self.speed
            try:
                audio = self._kokoro(text, v, sp)
            except Exception as e:  # noqa: BLE001
                print(f"[tts] {e}", flush=True)
                if v != self.voice:  # an agent voice that isn't installed: say it in the default voice
                    try:
                        audio = self.kokoro.create(text, voice=self.voice, speed=self.speed, lang=lang_for(self.voice))
                    except Exception as e2:  # noqa: BLE001
                        print(f"[tts] {e2}", flush=True)
        if audio is None and alive() and str(text or "").strip() and not getattr(self, "_sapi", None):
            print("[tts] [MER-E0303] no voice engine could say this line", flush=True)
        return audio

    def _synth_one(self, item):
        gen, text, cb, voice, speed, overlap = item
        if gen != self.gen:
            return
        audio = None
        words = []                 # [(start_s, word)] from Edge; estimated later for other voices
        if isinstance(voice, Clip):    # say_clip: already rendered
            audio, words = (voice.samples, voice.sr), list(voice.words)
        elif text is not _END:
            audio = self.render(text, voice, speed, words, alive=lambda: gen == self.gen)
            if gen != self.gen:
                return
            if audio is not None:
                try:
                    self._keep_clip(text, audio, words)
                except Exception as e:  # noqa: BLE001 - Replay falls back to speaking the line again
                    print(f"[tts] keep clip: {e}", flush=True)
        self._play_q.put((gen, text, audio, cb, speed or self.speed, overlap, words if audio is not None else []))

    def _finish_line(self, queue_empty):
        self.playing = False
        self.last_end = time.time()
        if queue_empty:
            self._unreported = False     # after_line(True) was said: ClearVoice can give the mic back
        if self.after_line:
            try:
                self.after_line(queue_empty)
            except Exception as e:  # noqa: BLE001
                print(f"[tts] after_line: {e}", flush=True)

    def _play_loop(self):
        if not self.kokoro:
            import pyttsx3
            self._sapi = pyttsx3.init()
            self._sapi.setProperty("rate", int(self.rate * self.speed))
        self._sapi_ready.set()
        if self.mixer is None:
            self.mixer = Mixer(device_fn=self._device_index)
        mx = self.mixer
        while True:
            try:
                gen, text, audio, cb, speed, overlap, *rest = self._play_q.get(timeout=0.05)
            except queue.Empty:
                if self.playing and mx.idle():          # the last clip ran out: the speaker is quiet now
                    self._finish_line(self._play_q.empty() and self._synth_q.empty())
                mx.tick_close()
                continue
            if gen != self.gen:
                continue
            if text is _END:
                mx.wait_idle(lambda: gen != self.gen)   # "after everything said": really after it
                # always report the end once everything queued so far is said: an earlier report may have seen
                # this _END still queued (queue_empty False) and ClearVoice would keep the mic released for good
                if self.playing or getattr(self, "_unreported", False):
                    self._finish_line(self._play_q.empty() and self._synth_q.empty())
                if cb and gen == self.gen:
                    cb()
                continue
            seconds = len(audio[0]) / audio[1] if audio is not None else len(text.split()) / (2.6 * speed)
            whole = self._whole.pop(text, None)
            words = line_words(text, seconds, rest[0] if rest else [])
            if whole:                    # the first piece of a split line: callers see the whole line
                piece_s = seconds
                caption, seconds = whole[0], max(seconds, whole[1])
                words = words + estimate_rest(whole[0], text, piece_s, seconds)
            else:
                caption = text
            if self.before_play:
                try:
                    wait = float(self.before_play() or 0)
                    if wait > 0:
                        time.sleep(wait)
                except Exception as e:  # noqa: BLE001
                    print(f"[tts] before_play: {e}", flush=True)
                if gen != self.gen:      # interrupted while the earbuds switched: give the mic back
                    if self.after_line:
                        try:
                            self.after_line(True)
                        except Exception:  # noqa: BLE001
                            pass
                    continue
            if audio is not None:
                samples, sr = audio
                if self.volume != 1.0:
                    samples = (samples * self.volume).clip(-1, 1)
                try:
                    start = mx.schedule(np.asarray(samples, dtype=np.float32), sr, overlap_ms=overlap)
                except Exception as e:  # noqa: BLE001 - no output device: nothing to wait for
                    print(f"[tts] {e}", flush=True)
                    start = time.time()
                self._note_piece(text, start, len(samples) / sr if sr else seconds)
                delay = start - time.time()
                if delay > 0:           # wait for the clip's turn (overlaps start before the previous one ends)
                    end = time.time() + delay
                    while time.time() < end and gen == self.gen:
                        time.sleep(min(0.01, max(0.0, end - time.time())))
                    if gen != self.gen:
                        continue
            self.line_seconds = seconds   # read by on_start callbacks: marks of this line pace their drawing to it
            self.line_words = words       # [(start_s, word)] of the whole line (merope/wordsync.py)
            self.playing = True
            self._unreported = True
            self.recent = (self.recent + [(time.time(), caption)])[-6:]   # the whole line (echo guard)
            if cb:
                try:
                    cb()
                except Exception as e:  # noqa: BLE001
                    print(f"[tts] on_start: {e}", flush=True)
            if self.on_play and (cb or whole or not self._is_tail(text)):
                try:
                    self.on_play(caption, seconds)
                except Exception as e:  # noqa: BLE001
                    print(f"[tts] on_play: {e}", flush=True)
            if audio is None and self._sapi:
                self._note_piece(text, time.time(), seconds)
                try:
                    self._sapi.setProperty("volume", min(1.0, self.volume))
                    self._sapi.say(text)
                    self._sapi.runAndWait()
                except Exception as e:  # noqa: BLE001
                    print(f"[tts] {e}", flush=True)
                self._finish_line(self._play_q.empty() and self._synth_q.empty())


def line_words(text: str, seconds: float, got: list) -> list:
    """Word timings of one clip: Edge's own, else spread over the clip's length."""
    from .wordsync import estimate
    return list(got) if got else estimate(text, seconds)


def estimate_rest(whole: str, first: str, first_s: float, seconds: float) -> list:
    """A split line's later pieces aren't voiced yet when it starts: estimate their words over the time after the
    first piece's clip (first_s) until the whole line's estimated end."""
    from .wordsync import estimate
    rest = whole[len(first):] if whole.startswith(first) else whole.replace(first, "", 1)
    return estimate(rest, max(0.0, seconds - first_s), first_s)


class Mixer:
    """One persistent output stream that sums scheduled clips, so a line can start before the previous one ends
    (crosstalk) and there is no gap or click between lines. schedule() returns the wall-clock start time.
    The stream closes after IDLE_CLOSE_S of silence and reopens on the next clip."""
    RATE = 24000
    IDLE_CLOSE_S = 20.0

    def __init__(self, device_fn=lambda: None, stream_factory=None, clock=time.time):
        self.device_fn = device_fn
        self.stream_factory = stream_factory
        self.clock = clock
        self.lock = threading.Lock()
        self.clips = []          # [samples, position] (position < 0: frames still to wait)
        self.frame = 0           # frames handed to the device so far
        self.end_frame = 0       # where the last scheduled clip ends
        self.stream = None
        self.t0 = None           # clock time at frame 0
        self.quiet_since = clock()

    def _open(self):
        if self.stream is not None:
            return
        if self.stream_factory is not None:
            self.stream = self.stream_factory(self._callback)
        else:
            import sounddevice as sd
            dev = self.device_fn()
            try:
                self.stream = sd.OutputStream(samplerate=self.RATE, channels=1, dtype="float32", device=dev,
                                              callback=self._callback, blocksize=480)
            except Exception:  # noqa: BLE001 - the chosen speaker is gone: the default one
                self.stream = sd.OutputStream(samplerate=self.RATE, channels=1, dtype="float32",
                                              callback=self._callback, blocksize=480)
            self.stream.start()
        self.frame = self.end_frame = 0
        self.t0 = self.clock()

    def _now_frame(self) -> int:
        return int((self.clock() - self.t0) * self.RATE) if self.t0 is not None else 0

    def schedule(self, samples, sr, overlap_ms=0) -> float:
        if sr != self.RATE and samples.size > 1:     # Edge voices and others: to the mixer's rate
            n = max(2, int(round(samples.size * self.RATE / sr)))
            samples = np.interp(np.linspace(0, samples.size - 1, n), np.arange(samples.size), samples).astype(np.float32)
        with self.lock:
            self._open()
            now = max(self._now_frame(), self.frame)
            start = max(now, self.end_frame + int(self.RATE * (overlap_ms or 0) / 1000)) if self.clips else now
            self.clips.append([samples, -(start - self.frame)])
            self.end_frame = max(self.end_frame, start + samples.size)
            return self.t0 + start / self.RATE

    def _callback(self, out, frames, time_info=None, status=None):
        buf = np.zeros(frames, dtype=np.float32)
        with self.lock:
            keep = []
            for clip in self.clips:
                samples, pos = clip
                if pos < 0:
                    skip = min(frames, -pos)
                    n = min(frames - skip, samples.size)
                    if n > 0:
                        buf[skip:skip + n] += samples[:n]
                    clip[1] = pos + frames
                else:
                    n = min(frames, samples.size - pos)
                    if n > 0:
                        buf[:n] += samples[pos:pos + n]
                    clip[1] = pos + frames
                if clip[1] < samples.size:
                    keep.append(clip)
            self.clips = keep
            self.frame += frames
            if keep:
                self.quiet_since = self.clock()
        out[:, 0] = np.clip(buf, -1.0, 1.0)

    def idle(self) -> bool:
        with self.lock:
            return not self.clips

    def wait_idle(self, cancelled=lambda: False, timeout=120.0):
        end = self.clock() + timeout
        while not self.idle() and not cancelled() and self.clock() < end:
            time.sleep(0.01)
        time.sleep(0.12 if self.stream is not None and self.stream_factory is None else 0)   # the device buffer drains

    def clear(self):
        with self.lock:
            self.clips = []
            self.end_frame = self.frame

    def tick_close(self):
        with self.lock:
            if self.stream is None or self.clips or self.clock() - self.quiet_since < self.IDLE_CLOSE_S:
                return
            s, self.stream = self.stream, None
            self.t0 = None
        try:
            s.stop()
            s.close()
        except Exception:  # noqa: BLE001
            pass
