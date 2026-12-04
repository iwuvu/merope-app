"""Push-to-talk microphone recorder (16 kHz mono float32), plus device listing for Settings.

Devices are stored in config by name ("" = the Windows default), because indices change when a headset is
plugged in. resolve_device() turns a name back into a sounddevice index, preferring the host API of the
default device (Windows lists every device once per host API: MME, DirectSound, WASAPI, WDM-KS).
"""
import json
import re
import subprocess
import sys
import threading
import time

import numpy as np

RATE = 16000


def _sd():
    import sounddevice as sd
    return sd


def list_devices(kind: str = "input", sd=None) -> list[dict]:
    """[{name, index, default}] for kind "input" or "output", one entry per device (default host API)."""
    sd = sd or _sd()
    try:
        devices = list(sd.query_devices())
    except Exception:  # noqa: BLE001
        return []
    ch = "max_input_channels" if kind == "input" else "max_output_channels"
    try:
        default = sd.default.device[0 if kind == "input" else 1]
    except Exception:  # noqa: BLE001
        default = -1
    default = default if isinstance(default, int) else -1
    api = devices[default]["hostapi"] if 0 <= default < len(devices) else None
    out, seen = [], set()
    for i, d in enumerate(devices):
        if d.get(ch, 0) <= 0 or (api is not None and d.get("hostapi") != api):
            continue
        name = str(d.get("name", "")).strip()
        if not name or name in seen:
            continue
        seen.add(name)
        out.append({"name": name, "index": i, "default": i == default})
    return out


# ================================================================================================ Bluetooth mics
# A Bluetooth headset's microphone only works in the hands-free (call) profile: while any app has it open, Windows
# plays everything through the earbuds in call quality (muffled, mono). So: with no microphone picked, a wired /
# USB / webcam mic is preferred over Bluetooth earbuds (PREFER_WIRED), and while Merope speaks the always-on
# listener lets go of a Bluetooth mic (ClearVoice) so her voice comes back in full quality.
# On top of that (listen_plan): the always-on listener (name listening, open mic) NEVER holds a Bluetooth mic open
# in the background, because the headset then stays in hands-free mode and normal stereo sound goes silent for every
# app. It listens on a non-Bluetooth mic when there is one; otherwise it pauses with a one-time notice and only
# push-to-talk opens the Bluetooth mic, while the key is held.
PREFER_WIRED = True
BT_PAUSE_NOTICE = ("Your Bluetooth headset goes quiet while I listen, so I'll only listen while you hold {key}. "
                   "Pick another mic in Settings to use my name.")
BT_SETTINGS_LINE = ("Bluetooth headsets switch to call mode while their mic is open, and other sound goes quiet. So "
                    "Merope never keeps a Bluetooth mic open in the background: she listens for her name on another "
                    "mic (webcam or PC mic), or only while you hold the talk key.")
_NOT_A_MIC = re.compile(r"sound mapper|stereo mix|primary sound capture|what u hear|wave out|loopback|steam streaming",
                        re.I)


def _all_names(sd) -> list[str]:
    try:
        return [str(d.get("name", "")) for d in sd.query_devices()]
    except Exception:  # noqa: BLE001
        return []


def bt_products(sd=None) -> set[str]:
    """Product names of Bluetooth hands-free devices ("soundcore Liberty 4 Pro"), from the WDM-KS endpoint names."""
    sd = sd or _sd()
    out = set()
    for n in _all_names(sd):
        if "bthhfenum" in n.lower() or "hands-free" in n.lower():
            m = re.search(r";\(([^()]+)\)\)?\s*$", n.strip())
            if m:
                out.add(m.group(1).strip())
    return out


# what the system itself says is Bluetooth (names alone miss "Microphone (A20 PRO)"); cached, cheap to ask often
_probe = None                       # tests: lambda: {"Headset (A20 PRO Hands-Free)"}
PROBE_TTL_S = 30.0
_probe_cache = [0.0, frozenset()]
_BTH = re.compile(r"\bBTH(HF|LE)?ENUM\b|\bBTHLE\b|BTHHFPAUDIO", re.I)
_MM = r"SOFTWARE\Microsoft\Windows\CurrentVersion\MMDevices\Audio\Capture"
_P_DESC, _P_IFACE = "{a45c254e-df1c-4efd-8020-67d146a850e0},2", "{b3f8fa53-0004-438e-9003-51a46e139bfc},6"


def _win_bt_names() -> set[str]:
    """Windows: capture endpoints whose enumerator is the Bluetooth one (BTHENUM / BTHHFENUM / BTHLEENUM), as
    "<description> (<interface>)", the way PortAudio names them: "Headset (A20 PRO Hands-Free)"."""
    import winreg
    out = set()
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, _MM) as root:
        i = 0
        while True:
            try:
                guid = winreg.EnumKey(root, i)
            except OSError:
                break
            i += 1
            try:
                with winreg.OpenKey(root, guid + "\\Properties") as pk:
                    vals, j = {}, 0
                    while True:
                        try:
                            n, v, _t = winreg.EnumValue(pk, j)
                        except OSError:
                            break
                        j += 1
                        if isinstance(v, str):
                            vals[n] = v
            except OSError:
                continue
            if any(_BTH.search(v) for v in vals.values()):
                desc, iface = vals.get(_P_DESC, ""), vals.get(_P_IFACE, "")
                for n in (f"{desc} ({iface})" if desc and iface else "", iface):
                    if n:
                        out.add(n)
    return out


def _mac_bt_names() -> set[str]:
    """macOS: CoreAudio devices whose transport type is Bluetooth / Bluetooth LE (system_profiler reads it)."""
    r = subprocess.run(["system_profiler", "SPAudioDataType", "-json"], capture_output=True, text=True, timeout=8)
    out = set()

    def walk(x):
        if isinstance(x, dict):
            t = str(x.get("coreaudio_device_transport") or "")
            if "bluetooth" in t.lower() and x.get("_name"):
                out.add(str(x["_name"]))
            for v in x.values():
                walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)
    walk(json.loads(r.stdout or "{}"))
    return out


def bt_endpoint_names() -> frozenset:
    if _probe is not None:
        return frozenset(_probe())
    now = time.monotonic()
    if _probe_cache[0] and now - _probe_cache[0] < PROBE_TTL_S:
        return _probe_cache[1]
    try:
        names = _win_bt_names() if sys.platform == "win32" else _mac_bt_names() if sys.platform == "darwin" else set()
    except Exception:  # noqa: BLE001 - no registry / no system_profiler: the name rules still apply
        names = set()
    _probe_cache[:] = [now, frozenset(names)]
    return _probe_cache[1]


def _probe_says_bt(name: str) -> bool:
    n = name.strip().lower()
    inner = _inner(name).lower()          # "Headset (A20 PRO)" -> "a20 pro", the interface "A20 PRO Hands-Free"
    for b in bt_endpoint_names():
        b = b.strip().lower()
        if n == b or (len(n) >= 8 and (b.startswith(n) or n.startswith(b))):    # MME cuts names at 31 characters
            return True
        if len(inner) >= 4 and inner != n:
            bi = _inner(b)
            if any(x == inner or x.startswith(inner + " ") for x in (b, bi)):
                return True
    return False


def _inner(name: str) -> str:
    m = re.search(r"\((.+?)\)?\s*$", name or "")
    return (m.group(1) if m else name or "").strip()


def is_bluetooth(name: str | None, sd=None, products=None) -> bool:
    if not name:
        return False
    if re.search(r"hands-?free|bthhfenum|bluetooth", name, re.I):
        return True
    if _probe_says_bt(name):
        return True
    inner = _inner(name)
    if len(inner) < 4:
        return False
    products = bt_products(sd) if products is None else products
    return any(p.startswith(inner) or inner.startswith(p) for p in products)


def default_input_name(sd=None) -> str:
    for d in list_devices("input", sd):
        if d["default"]:
            return d["name"]
    return ""


def wired_alternative(sd=None):
    """(index, name) of a non-Bluetooth microphone when the Windows default input is a Bluetooth headset."""
    sd = sd or _sd()
    devs = list_devices("input", sd)
    products = bt_products(sd)
    default = next((d for d in devs if d["default"]), None)
    if default is None or not is_bluetooth(default["name"], sd, products):
        return None
    for d in devs:
        if not d["default"] and not _NOT_A_MIC.search(d["name"]) and not is_bluetooth(d["name"], sd, products):
            return d["index"], d["name"]
    return None


def picked_input(cfg: dict) -> str:
    """The microphone picked in Settings, "" for auto (the system default, non-Bluetooth preferred)."""
    p = str(((cfg or {}).get("audio") or {}).get("input_device") or "").strip()
    return "" if p.lower() in ("auto", "default") else p


def listen_plan(cfg: dict, sd=None) -> dict:
    """Which mic the always-on listener may hold open. {"device": name to open (None = auto), "bt": the Bluetooth
    mic it keeps closed ("" when none is involved), "paused": True when the only mic is Bluetooth}."""
    sd = sd or _sd()
    picked = picked_input(cfg)
    devs = list_devices("input", sd)
    products = bt_products(sd)
    if picked:
        if not is_bluetooth(picked, sd, products):
            return {"device": picked, "bt": "", "paused": False}
        bt = picked
    else:
        default = next((d for d in devs if d["default"]), None)
        if default is None or not is_bluetooth(default["name"], sd, products):
            return {"device": None, "bt": "", "paused": False}
        bt = default["name"]
    alt = next((d for d in devs if not _NOT_A_MIC.search(d["name"]) and not is_bluetooth(d["name"], sd, products)),
               None)
    if alt is not None:     # auto: resolve_device(None) opens this same non-Bluetooth mic (wired_alternative)
        return {"device": alt["name"] if picked else None, "bt": bt, "paused": False}
    return {"device": None, "bt": bt, "paused": True}


def bt_pause_notice() -> str:
    return BT_PAUSE_NOTICE.format(key="Right Option" if sys.platform == "darwin" else "Right Ctrl")


def mic_note(cfg: dict, sd=None) -> str:
    """One line for Settings: which mic is used and what that does to Bluetooth earbuds."""
    try:
        sd = sd or _sd()
        plan = listen_plan(cfg, sd)
        if plan["bt"] and plan["paused"]:
            return bt_pause_notice()
        if plan["bt"] and plan["device"]:
            return (f"Listening for my name on {plan['device']}, so your Bluetooth headset keeps full sound. "
                    "Push-to-talk uses the headset while you hold the key.")
        picked = (cfg.get("audio") or {}).get("input_device") or ""
        if not picked and PREFER_WIRED:
            alt = wired_alternative(sd)
            if alt:
                return f"Using {alt[1]} for listening, so your Bluetooth earbuds keep full sound quality."
        name = picked or default_input_name(sd)
        if is_bluetooth(name, sd):
            clear = (cfg.get("audio") or {}).get("bt_clear_voice", True)
            inner = _inner(name)
            full = next((p for p in bt_products(sd) if p.startswith(inner)), inner)
            return (f"The microphone is your Bluetooth earbuds ({full}). While their mic is open Windows plays "
                    "sound in call quality. " + ("Merope lets go of the mic while she speaks, so her voice stays "
                    "clear (her replies start about a second later). " if clear else "") +
                    "Plug in any USB mic or webcam to fix this completely: Merope switches to it by herself.")
    except Exception:  # noqa: BLE001
        pass
    return ""


def resolve_device(name: str | None, kind: str = "input", sd=None):
    """Index for a stored device name, or None for the system default (also when the device is gone). With no name,
    an input is a wired / USB mic instead of Bluetooth earbuds when one is plugged in (PREFER_WIRED)."""
    if not name:
        if kind == "input" and PREFER_WIRED:
            try:
                alt = wired_alternative(sd)
                if alt:
                    return alt[0]
            except Exception:  # noqa: BLE001
                pass
        return None
    for d in list_devices(kind, sd):
        if d["name"] == name:
            return d["index"]
    for d in list_devices(kind, sd):  # names can gain a suffix when re-plugged
        if name in d["name"] or d["name"] in name:
            return d["index"]
    return None


class NoMicrophone(RuntimeError):
    """No input device could be opened (none plugged in, or every one refused)."""


def open_input(sd, dev, **kw):
    """sd.InputStream on dev; else the Windows default; else every other microphone in turn. Windows can have no
    default input at all (a Bluetooth headset that was the default is off), which made sounddevice fail with
    'Error querying device -1' and left Merope deaf."""
    tried = []
    for d in [dev, None] + [x["index"] for x in list_devices("input", sd)]:
        if d in tried:
            continue
        tried.append(d)
        try:
            return sd.InputStream(device=d, **kw)
        except Exception:  # noqa: BLE001 - busy, gone, or no default: the next one
            continue
    raise NoMicrophone("No microphone found. Plug one in or pick one in Settings > Microphone.")


def rms(data: np.ndarray) -> float:
    return float(np.sqrt(np.mean(np.square(data)))) if data.size else 0.0


# A sounddevice stream keeps its CFFI callback in a reference cycle with itself and has no __del__. A stream that is
# dropped while PortAudio still runs it is freed by the garbage collector some time later (often on the audio thread
# itself, "Garbage-collecting <no Python frame>"), and the next callback jumps into freed memory: a native crash
# (data/crash.log 4 Dec 2026, 0xc0000096). So every stream is closed before it is let go, under one lock per owner,
# and one whose stop/close failed (it may still be calling back) is kept here for the life of the process.
_unclosed: list = []


def close_stream(s) -> bool:
    """stop() + close() a sounddevice stream; True when closed. A stream that refuses is kept alive in _unclosed."""
    if s is None:
        return True
    try:
        s.stop()
    except Exception:  # noqa: BLE001
        pass
    try:
        s.close()
        return True
    except Exception:  # noqa: BLE001
        _unclosed.append(s)
        return False


def _open_started(sd, dev, **kw):
    """open_input() + start(); a stream that won't start is closed, never dropped while open."""
    s = open_input(sd, dev, **kw)
    try:
        s.start()
    except BaseException:
        close_stream(s)
        raise
    return s


# ================================================================================================ shared input
class BluetoothOnly(RuntimeError):
    """A background listener would have had to hold a Bluetooth mic open (the headset's sound goes quiet)."""


class InputHub:
    """One 16 kHz mono input stream that several readers share (name listening + push-to-talk + dictation), so
    the microphone is opened once. Subscribers get the sounddevice callback signature fn(data, frames, t, status)
    with data shaped (frames, 1). Blocks are BLOCK samples (32 ms: one Silero VAD frame).
    background=True (the always-on listener): never keep a Bluetooth mic open; start() closes it again and raises
    BluetoothOnly (open_input can fall back to the default device, which may be the headset)."""
    BLOCK = 512

    def __init__(self, device: str | None = None, sd=None, open_stream=True, background: bool = False):
        self.background = bool(background)
        self.device = device or None
        self._sd = sd
        self._subs: dict[int, object] = {}
        self._next = 1
        self._lock = threading.Lock()     # the subscribers (taken on the audio thread: never held long)
        self._life = threading.RLock()    # open / close / hold / release: one thread at a time (see close_stream)
        self._stream = None
        self.open_stream = open_stream   # tests: False, then feed() blocks by hand
        self.error = ""
        self.held = False                # ClearVoice let go of the mic while Merope speaks
        self.opened_name = ""            # the device actually opened

    @property
    def running(self) -> bool:
        if not self.open_stream:
            return True
        s = self._stream
        try:
            return bool(s is not None and s.active)
        except Exception:  # noqa: BLE001
            return False

    def start(self):
        with self._life:
            if not self.open_stream or self._stream is not None:
                return
            sd = self._sd or _sd()
            dev = resolve_device(self.device, "input", sd)
            try:
                s = _open_started(sd, dev, samplerate=RATE, channels=1, dtype="float32", blocksize=self.BLOCK,
                                  callback=self.feed)
            except NoMicrophone as e:
                self.error = str(e)
                raise
            try:
                name = str(sd.query_devices(s.device)["name"])
            except Exception:  # noqa: BLE001
                name = self.device or ""
            if self.background and is_bluetooth(name, sd):
                close_stream(s)
                self.error = f"{name} is a Bluetooth mic: not kept open in the background"
                raise BluetoothOnly(self.error)
            self._stream = s
            self.error = ""
            self.opened_name = name

    def hold(self):
        """Close the stream but keep the subscribers (release() reopens it)."""
        with self._life:
            if self._stream is not None:
                self.held = True
                self.stop()

    def release(self):
        with self._life:
            if self.held:
                self.held = False
                if self._stream is None:
                    self.start()

    def stop(self):
        with self._life:
            s, self._stream = self._stream, None
            close_stream(s)

    def restart(self, device: str | None = None):
        with self._life:
            self.stop()
            self.device = device or None
            self.start()

    def revive(self) -> bool:
        """Reopen the mic when it stopped by itself (gone, re-plugged) and nobody is holding it: the check and the
        reopen are one step, so it can't race ClearVoice giving the mic back (two streams, one dropped running)."""
        with self._life:
            if not self.open_stream or self.held or self.running:
                return False
            self.restart(self.device)
            return True

    def subscribe(self, fn) -> int:
        with self._lock:
            tok = self._next
            self._next += 1
            self._subs[tok] = fn
            return tok

    def unsubscribe(self, tok):
        with self._lock:
            self._subs.pop(tok, None)

    def feed(self, data, frames=None, time_info=None, status=None):
        """The stream callback (also called by tests with a (n, 1) or (n,) float32 block)."""
        data = np.asarray(data, dtype=np.float32)
        if data.ndim == 1:
            data = data[:, None]
        with self._lock:
            subs = list(self._subs.values())
        for fn in subs:
            try:
                fn(data, len(data), time_info, status)
            except Exception:  # noqa: BLE001 - one reader must never stop the others
                pass

    def matches(self, device: str | None) -> bool:
        return (device or None) == self.device


class ClearVoice:
    """While Merope speaks, let go of a Bluetooth mic held open by the always-on listener, so the earbuds leave the
    call profile and her voice plays in full quality; take it back shortly after she stops. Speaker hooks:
    before_play() -> seconds to wait before the line (the profile switch), after_line(queue_empty)."""
    SWITCH_S = 1.2     # the earbuds need about this long to come back to full-quality sound
    GRACE_S = 0.9      # quiet after the last line before the mic opens again

    def __init__(self, cfg_fn, speaker=None):
        self.cfg_fn, self.speaker = cfg_fn, speaker
        self._timer = None
        self._lock = threading.Lock()
        self._bt_cache = (None, False)

    def on(self) -> bool:
        a = (self.cfg_fn() or {}).get("audio") or {}
        return bool(a.get("bt_clear_voice", True))

    def _hub_is_bt(self, hub) -> bool:
        n = hub.opened_name
        if self._bt_cache[0] != n:
            self._bt_cache = (n, is_bluetooth(n))
        return self._bt_cache[1]

    def before_play(self) -> float:
        with self._lock:
            if self._timer is not None:
                self._timer.cancel()
                self._timer = None
            hub = shared()
            if hub is None or hub.held or not self.on() or not hub.running or not self._hub_is_bt(hub):
                return 0.0
            hub.hold()
            print("[audio] Bluetooth mic released while speaking", flush=True)
            a = (self.cfg_fn() or {}).get("audio") or {}
            return float(a.get("bt_switch_s", self.SWITCH_S))

    def after_line(self, queue_empty: bool):
        if not queue_empty:
            return
        with self._lock:
            hub = shared()
            if hub is None or not hub.held:
                return
            if self._timer is not None:
                self._timer.cancel()
            self._timer = threading.Timer(self.GRACE_S, self._take_back)
            self._timer.daemon = True
            self._timer.start()

    def tick(self, quiet_s: float = 2.0) -> bool:
        """Safety net (wake.Listener polls it every 2 s): the mic is still released although the speaker has been
        quiet for quiet_s -> take it back. True when it did."""
        hub = shared()
        sp = self.speaker
        if hub is None or not hub.held:
            return False
        if sp is not None and (getattr(sp, "playing", False) or time.time() - float(getattr(sp, "last_end", 0) or 0) < quiet_s):
            return False
        with self._lock:
            if self._timer is not None:
                self._timer.cancel()
                self._timer = None
        self._take_back()
        return not hub.held

    def _take_back(self):
        with self._lock:
            self._timer = None
            sp = self.speaker
            if sp is not None and getattr(sp, "playing", False):
                return
            hub = shared()
            if hub is not None and hub.held:
                try:
                    hub.release()
                    print("[audio] mic back on", flush=True)
                except Exception as e:  # noqa: BLE001
                    print(f"[audio] couldn't reopen the mic: {e}", flush=True)


class _HubTap:
    """What Recorder._stream holds while it reads the shared hub (truthy, stop()/close() like a stream)."""

    def __init__(self, hub: InputHub, fn):
        self.hub, self.tok = hub, hub.subscribe(fn)

    def stop(self):
        self.hub.unsubscribe(self.tok)

    def close(self):
        pass


_shared: InputHub | None = None


def set_shared(hub: InputHub | None):
    """The hub every Recorder reads while it runs (merope/wake.py sets it while name listening is on)."""
    global _shared
    _shared = hub


def shared() -> InputHub | None:
    return _shared


def refresh_devices() -> bool:
    """Reload the sound device list and reopen the shared mic. PortAudio keeps the device list it saw at start, so
    earbuds connected (or a default mic changed) after Merope started record pure silence until this runs.
    Called after a silent recording; the next push-to-talk opens the current default device."""
    sd = _sd()
    hub = _shared
    if hub is not None:
        with hub._life:     # nobody opens the hub's stream while PortAudio is down
            return _refresh(sd, hub)
    return _refresh(sd, None)


def _refresh(sd, hub) -> bool:
    was = bool(hub is not None and hub.running)
    try:
        if hub is not None:
            hub.stop()
        sd._terminate()
        sd._initialize()
        print(f"[mic] reloaded sound devices; default input: {default_input_name(sd)!r}", flush=True)
        return True
    except Exception as e:  # noqa: BLE001
        print(f"[mic] reload failed: {e}", flush=True)
        return False
    finally:
        if was:
            try:
                hub.start()
            except Exception as e:  # noqa: BLE001
                print(f"[mic] couldn't reopen the listener: {e}", flush=True)


class Recorder:
    def __init__(self, on_level=None, device: str | None = None):
        self.on_level = on_level  # called with the RMS level (~20x a second) while recording
        self.device = device or None  # device name ("" / None = the Windows default)
        self._last_level = 0.0
        self._chunks: list[np.ndarray] = []
        self._lock = threading.Lock()
        self._life = threading.RLock()    # start / stop from the key hook, tap-to-talk and dictation threads
        self._stream = None
        self.on_chunk = None  # called with every audio block (merope/pending.py spools it to disk)

    def _cb(self, data, frames, time_info, status):
        with self._lock:
            self._chunks.append(data[:, 0].copy())
        if self.on_chunk:
            try:
                self.on_chunk(data[:, 0])
            except Exception:  # noqa: BLE001
                pass
        if self.on_level and time.perf_counter() - self._last_level > 0.05:
            self._last_level = time.perf_counter()
            self.on_level(rms(data[:, 0]))

    def start(self):
        with self._life:
            if self._stream:
                return
            self._chunks = []
            hub = shared()
            if hub is not None and hub.running and hub.matches(self.device):
                self._stream = _HubTap(hub, self._cb)   # the name listener already has the mic open: share it
                return
            sd = _sd()
            dev = resolve_device(self.device, "input", sd)
            self._stream = _open_started(sd, dev, samplerate=RATE, channels=1, dtype="float32", callback=self._cb)

    def peek(self, max_s: float | None = None) -> np.ndarray:
        """The audio recorded so far (the last max_s seconds), without stopping: dictation's live transcript."""
        with self._lock:
            chunks = list(self._chunks)
        if not chunks:
            return np.zeros(0, dtype=np.float32)
        a = np.concatenate(chunks)
        if max_s:
            a = a[-int(RATE * max_s):]
        return a

    def stop(self) -> np.ndarray:
        with self._life:
            s, self._stream = self._stream, None
        if not s:
            return np.zeros(0, dtype=np.float32)
        if isinstance(s, _HubTap):
            s.stop()
        else:
            close_stream(s)
        with self._lock:
            return np.concatenate(self._chunks) if self._chunks else np.zeros(0, dtype=np.float32)
