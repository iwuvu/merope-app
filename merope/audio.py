"""Push-to-talk microphone recorder (16 kHz mono float32), plus device listing for Settings.

Devices are stored in config by name ("" = the Windows default), because indices change when a headset is
plugged in. resolve_device() turns a name back into a sounddevice index, preferring the host API of the
default device (Windows lists every device once per host API: MME, DirectSound, WASAPI, WDM-KS).
"""
import re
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
PREFER_WIRED = True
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


def _inner(name: str) -> str:
    m = re.search(r"\((.+?)\)?\s*$", name or "")
    return (m.group(1) if m else name or "").strip()


def is_bluetooth(name: str | None, sd=None, products=None) -> bool:
    if not name:
        return False
    if re.search(r"hands-?free|bthhfenum|bluetooth", name, re.I):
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


def mic_note(cfg: dict, sd=None) -> str:
    """One line for Settings: which mic is used and what that does to Bluetooth earbuds."""
    try:
        sd = sd or _sd()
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


# ================================================================================================ shared input
class InputHub:
    """One 16 kHz mono input stream that several readers share (name listening + push-to-talk + dictation), so
    the microphone is opened once. Subscribers get the sounddevice callback signature fn(data, frames, t, status)
    with data shaped (frames, 1). Blocks are BLOCK samples (32 ms: one Silero VAD frame)."""
    BLOCK = 512

    def __init__(self, device: str | None = None, sd=None, open_stream=True):
        self.device = device or None
        self._sd = sd
        self._subs: dict[int, object] = {}
        self._next = 1
        self._lock = threading.Lock()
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
        if not self.open_stream or self._stream is not None:
            return
        sd = self._sd or _sd()
        dev = resolve_device(self.device, "input", sd)
        try:
            self._stream = open_input(sd, dev, samplerate=RATE, channels=1, dtype="float32", blocksize=self.BLOCK,
                                      callback=self.feed)
        except NoMicrophone as e:
            self.error = str(e)
            raise
        self._stream.start()
        self.error = ""
        try:
            self.opened_name = str(sd.query_devices(self._stream.device)["name"])
        except Exception:  # noqa: BLE001
            self.opened_name = self.device or ""

    def hold(self):
        """Close the stream but keep the subscribers (release() reopens it)."""
        if self._stream is not None:
            self.held = True
            self.stop()

    def release(self):
        if self.held:
            self.held = False
            if self._stream is None:
                self.start()

    def stop(self):
        s, self._stream = self._stream, None
        if s is not None:
            try:
                s.stop()
                s.close()
            except Exception:  # noqa: BLE001
                pass

    def restart(self, device: str | None = None):
        self.stop()
        self.device = device or None
        self.start()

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
        if self._stream:
            return
        self._chunks = []
        hub = shared()
        if hub is not None and hub.running and hub.matches(self.device):
            self._stream = _HubTap(hub, self._cb)   # the name listener already has the mic open: share it
            return
        sd = _sd()
        dev = resolve_device(self.device, "input", sd)
        self._stream = open_input(sd, dev, samplerate=RATE, channels=1, dtype="float32", callback=self._cb)
        self._stream.start()

    def stop(self) -> np.ndarray:
        if not self._stream:
            return np.zeros(0, dtype=np.float32)
        self._stream.stop()
        self._stream.close()
        self._stream = None
        with self._lock:
            return np.concatenate(self._chunks) if self._chunks else np.zeros(0, dtype=np.float32)
