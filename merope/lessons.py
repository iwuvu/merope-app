"""Every drawing kept in the chat to replay (findings/13 §6): a turn's beats are saved with its reply, and the chat's
Replay button plays them again over the overlay in the same voice, each mark drawn on its word.

A lesson (data/chats/lessons/<name>.json, next to the chat sessions):

    {"v": 1, "turn": 12, "who": "merope", "screen": {"left": 0, "top": 0, "w": 2560, "h": 1440},
     "beats": [{"say": "The kidney filters blood.", "words": [[0.0, "The"], [0.21, "kidney"], ...], "seconds": 2.4,
                "marks": [{"type": "card", ...}, {"type": "sketch", "in": "c1", "at": "kidney", ...}],
                "audio": "l0.wav"}]}

Marks are kept as they were drawn (0-1000 grid of the screen, after snapping and placement), so cards, graphs, svg
schematics, labels, 3D figures and photos come back exactly. The voice: the clip each line was played with
(tts.Speaker keeps the last rendered clips; saved as 16-bit WAV in data/chats/lessons/<name>/), else the line is
spoken again in the same companion's voice. Typed turns (read aloud off) have no audio and are re-spoken.

Replay = a short turn of its own: everything stops first (app.cancel), the overlay moves to the screen the lesson
was drawn on (when that screen is still there), and each beat's marks are released by wordsync.plan on the words
as the line plays, through the retention rules like a live turn. Esc stops it like any turn. Click-and-wait steps
of a walkthrough ("wait") and action buttons are not replayed: they belonged to that moment.
"""
import json
import os
import re
import threading
import time
import traceback
import wave
from pathlib import Path

import numpy as np

from . import wordsync

DIR = "lessons"
MAX_AUDIO_BYTES = 6_000_000      # per lesson; longer explanations re-speak their later lines
SKIP_TYPES = {"button"}          # actions on a moment that's gone


# ------------------------------------------------------------------------------------------------ build
def build(lines, line_sync, drawn, turn, who="merope", screen=None) -> dict:
    """The lesson of a finished turn. lines: its SAY lines; line_sync: {i: (t0, words, seconds)}; drawn: every mark
    with "beat" = "<turn>.<i>" (main.py). Marks of a beat past the last line go with the last line."""
    beats = []
    for i, text in enumerate(lines):
        _t0, words, seconds = (line_sync or {}).get(i, (0.0, [], 0.0))
        beats.append({"say": str(text), "words": [[round(float(t), 3), str(w)] for t, w in (words or [])],
                      "seconds": round(float(seconds or 0.0), 3), "marks": []})
    if not beats:
        beats.append({"say": "", "words": [], "seconds": 0.0, "marks": []})
    for m in drawn or []:
        if not isinstance(m, dict) or not m.get("type"):
            continue
        try:
            i = int(str(m.get("beat") or f"{turn}.0").rsplit(".", 1)[1])
        except (ValueError, IndexError):
            i = 0
        beats[min(max(i, 0), len(beats) - 1)]["marks"].append(_jsonable(m))
    return {"v": 1, "turn": turn, "who": who or "merope", "screen": dict(screen or {}), "beats": beats,
            "created": time.time()}


def _jsonable(m: dict) -> dict:
    return json.loads(json.dumps(m, default=lambda o: o.tolist() if hasattr(o, "tolist") else str(o)))


def name_for(session_id: str, turn, salt: str) -> str:
    return re.sub(r"[^\w.-]+", "_", f"{session_id}-t{turn}-{salt}")


def save(folder: Path, name: str, lesson: dict) -> Path:
    d = Path(folder) / DIR
    d.mkdir(parents=True, exist_ok=True)
    p = d / f"{name}.json"
    tmp = p.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(lesson, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, p)
    return p


def load(folder: Path, name: str) -> dict | None:
    try:
        d = json.loads((Path(folder) / DIR / f"{name}.json").read_text(encoding="utf-8"))
        return d if isinstance(d, dict) and d.get("beats") else None
    except (OSError, ValueError):
        return None


def delete(folder: Path, session_id: str):
    """A session's lessons and their audio (the session was deleted)."""
    d = Path(folder) / DIR
    if not d.exists():
        return
    import shutil
    for p in d.glob(f"{session_id}-t*"):
        try:
            shutil.rmtree(p) if p.is_dir() else p.unlink(missing_ok=True)
        except OSError:
            traceback.print_exc()


# ------------------------------------------------------------------------------------------------ audio
def join_clips(pieces) -> tuple | None:
    """One line voiced in several pieces (tts.split_speech): [(int16, sr, words)] -> (int16, sr, words) with the
    later pieces' word times shifted; a piece without word timings gets them estimated. None if any is missing."""
    if not pieces or any(p is None for p in pieces):
        return None
    sr = pieces[0][1]
    if any(p[1] != sr for p in pieces):
        return None
    out, words, at = [], [], 0.0
    for samples, _sr, ws, *text in pieces:
        n = len(samples)
        ws = list(ws or []) or (wordsync.estimate(text[0], n / sr) if text else [])
        words += [(round(at + float(t), 3), str(w)) for t, w in ws]
        out.append(np.asarray(samples, dtype=np.int16))
        at += n / sr
    return np.concatenate(out), sr, words


def line_clip(speaker, text, pieces_of=None) -> tuple | None:
    """The clip a whole SAY line was played with, from the speaker's kept clips (None when not kept)."""
    take = getattr(speaker, "take_clip", None)
    if take is None:
        return None
    if pieces_of is None:
        try:
            from .tts import split_speech
            pieces_of = split_speech if getattr(speaker, "chunked", True) else (lambda t: [t])
        except Exception:  # noqa: BLE001
            pieces_of = lambda t: [t]   # noqa: E731
    parts = pieces_of(text) or [text]
    got = []
    for part in parts:
        c = take(part)
        got.append(None if c is None else (c[0], c[1], c[2], part))
    return join_clips(got)


def write_wav(path: Path, samples, sr: int):
    path.parent.mkdir(parents=True, exist_ok=True)
    a = np.asarray(samples)
    if a.dtype != np.int16:
        a = (np.clip(a.astype(np.float32), -1, 1) * 32767).astype(np.int16)
    tmp = path.with_suffix(".wav.tmp")
    with wave.open(str(tmp), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(int(sr))
        w.writeframes(a.tobytes())
    os.replace(tmp, path)


def read_wav(path: Path) -> tuple | None:
    try:
        with wave.open(str(path), "rb") as w:
            if w.getsampwidth() != 2:
                return None
            a = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)
            if w.getnchannels() > 1:
                a = a.reshape(-1, w.getnchannels())[:, 0]
            return a.copy(), w.getframerate()
    except (OSError, wave.Error, EOFError):
        return None


def save_audio(folder: Path, name: str, lesson: dict, clips: dict) -> dict:
    """clips: {beat index: (int16, sr, words)}. Writes the WAVs, notes them (and the clip's own word timings) in the
    lesson, and saves it. Stops at MAX_AUDIO_BYTES: later beats are re-spoken on replay."""
    total = 0
    for i, beat in enumerate(lesson.get("beats") or []):
        c = clips.get(i) if clips else None
        if c is None:
            continue
        samples, sr, words = c[0], c[1], c[2]
        total += len(samples) * 2
        if total > MAX_AUDIO_BYTES:
            break
        rel = f"{name}/l{i}.wav"
        try:
            write_wav(Path(folder) / DIR / rel, samples, sr)
        except OSError:
            traceback.print_exc()
            continue
        beat["audio"] = rel
        if words:
            beat["words"] = [[round(float(t), 3), str(w)] for t, w in words]
        beat["seconds"] = round(len(samples) / float(sr), 3)
    save(folder, name, lesson)
    return lesson


# ------------------------------------------------------------------------------------------------ replay
def replay_marks(beat: dict, tag: str) -> list[dict]:
    out = []
    for m in beat.get("marks") or []:
        if not isinstance(m, dict) or m.get("type") in SKIP_TYPES:
            continue
        mm = {k: v for k, v in m.items() if k not in ("wait", "sync", "pace_s")}
        if mm.get("type") == "photo" and not Path(str(mm.get("path") or "")).is_file():
            continue          # the cached photo was cleared: nothing to show
        if "beat" in mm:
            mm["beat"] = tag   # retention fades by beat: keep replay beats apart from live ones
        out.append(mm)
    return out


class Replay:
    """One replay run. start() returns at once; the beats play on the speaker's thread."""

    def __init__(self, app, lesson: dict, folder: Path | None = None, clock=time.perf_counter):
        self.app, self.lesson, self.folder, self.clock = app, lesson, Path(folder) if folder else None, clock
        self.turn = None
        self.timers: list = []
        self.drawn: list[dict] = []

    def alive(self) -> bool:
        return getattr(self.app, "turn_id", None) == self.turn

    def start(self):
        app = self.app
        try:
            app.cancel()           # stop whatever she was doing; clears the overlay and the retention beats
        except Exception:  # noqa: BLE001
            traceback.print_exc()
        self.turn = getattr(app, "turn_id", None)
        sc = self.lesson.get("screen") or {}
        if all(k in sc for k in ("left", "top", "w", "h")):
            try:
                app.fx.set_monitor(sc["left"], sc["top"], sc["w"], sc["h"])
            except Exception:  # noqa: BLE001
                traceback.print_exc()
        p = self._persona()
        sp = getattr(app, "speaker", None)
        tag0 = f"r{int(time.time() * 1000) % 10**8}"
        beats = self.lesson.get("beats") or []
        if sp is None:
            threading.Thread(target=self._silent, args=(beats, tag0, p), daemon=True, name="replay").start()
            return self
        for i, beat in enumerate(beats):
            marks = replay_marks(beat, f"{tag0}.{i}")
            text = str(beat.get("say") or "")
            cb = (lambda b=beat, ms=marks, t=text: self._beat_started(b, ms, t, p))
            if not text.strip():
                cb()
                continue
            clip = self._clip(beat)
            if clip is not None and hasattr(sp, "say_clip"):
                sp.say_clip(text, clip[0], clip[1], beat.get("words") or [], on_start=cb)
            else:
                say_as = getattr(app, "_say_as", None)
                if say_as is not None:
                    say_as(p, text, cb)
                else:
                    sp.say(text, on_start=cb)
        try:
            sp.after_all(lambda: self.alive() and app.set_state("idle"))
        except Exception:  # noqa: BLE001
            pass
        return self

    def _persona(self):
        who = self.lesson.get("who") or "merope"
        try:
            from .companions import ensure
            return ensure(self.app).persona(who)
        except Exception:  # noqa: BLE001
            return None

    def _clip(self, beat):
        rel = beat.get("audio")
        if not rel or self.folder is None:
            return None
        return read_wav(self.folder / DIR / rel)

    def _say_caption(self, p, text):
        app = self.app
        fx_say = getattr(app, "_fx_say", None)
        try:
            if fx_say is not None:
                fx_say(p, text)
            else:
                app.fx.say(text)
            app.set_state("speaking", "" if not p or p.get("key") == "merope" else p.get("name", ""))
        except Exception:  # noqa: BLE001
            traceback.print_exc()

    def _beat_started(self, beat, marks, text, p):
        if not self.alive():
            return
        if text.strip():
            self._say_caption(p, text)
        sp = getattr(self.app, "speaker", None)
        seconds = float(getattr(sp, "line_seconds", 0) or 0) or float(beat.get("seconds") or 0)
        words = list(getattr(sp, "line_words", None) or []) or [tuple(w) for w in beat.get("words") or []]
        for delay, m in wordsync.plan(marks, words, seconds):
            self._draw_later(delay, m)

    def _draw_later(self, delay, m):
        if delay <= 0.02:
            self._draw(m)
            return
        tm = threading.Timer(delay, lambda: self._draw(m))
        tm.daemon = True
        self.timers.append(tm)
        tm.start()

    def _draw(self, m):
        if not self.alive():
            return
        self.drawn.append(m)
        draw = getattr(self.app, "_draw_kept", None)
        (draw or self.app.fx.draw)(m)

    def _silent(self, beats, tag0, p):
        """No speaker: captions and marks beat by beat, each beat as long as it was."""
        for i, beat in enumerate(beats):
            if not self.alive():
                return
            text = str(beat.get("say") or "")
            marks = replay_marks(beat, f"{tag0}.{i}")
            if text.strip():
                self._say_caption(p, text)
            for _d, m in wordsync.plan(marks, [], 0.0):
                self._draw(m)
            time.sleep(min(8.0, float(beat.get("seconds") or 0) or 0.6))
        if self.alive():
            self.app.set_state("idle")


def replay(app, lesson: dict, folder: Path | None = None) -> Replay:
    return Replay(app, lesson, folder).start()
