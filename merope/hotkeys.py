"""The hotkey layer's macOS backend (push-to-talk, stop, dictation...). Windows keeps the `keyboard` package
code in main.py (App.bind_keys / _bind_modifier_ptt); on darwin bind_keys hands the same bindings to MacHotkeys.

MacHotkeys is a listen-only Quartz event tap (plat.mac.ListenTap) on keyDown / keyUp / flagsChanged, matched by
virtual key code, so it never needs the keyboard layout and never touches the Text Services Manager from a
background thread (what makes pynput's key listener crash on recent macOS). Merope's own injected events (they
carry MEROPE_SIGNATURE) are ignored.

Key names stay Windows-style in config.json. "right ctrl" (the push-to-talk default) has no good Mac twin (most
Mac keyboards have no right Control key), so it maps to config "mac_ptt_key", default "right option". Other names:
"right option" / "right alt" / "alt gr", "left option", "option" / "alt", "right cmd" / "right windows",
"cmd" / "windows", "ctrl" / "control" (the Control key), "shift" and its sides, "fn", and every key of
plat.mac.KEYCODES ("f8", "esc", "space", letters...). A combo of modifiers + one key ("option+space", the Ask
Merope bar) fires when the key goes down while every modifier is held (mac_combo).

A modifier held alone to talk works like Windows: talking starts once it has been held for ptt_hold_delay_s with
no other key pressed and no mouse button down, so Option+click, Option+letter and quick taps are left alone.

Permissions: Input Monitoring (to see keys at all) and Accessibility (System Settings > Privacy & Security).
Without them the tap can't be created and no hotkey works; the Help page's checks say so.
"""
from __future__ import annotations

import threading

MAC_PTT_DEFAULT = "right option"

# names -> macOS virtual key codes (Carbon kVK_*)
MAC_MODIFIER_KEYS = {
    "right option": (61,), "right alt": (61,), "alt gr": (61,), "left option": (58,), "left alt": (58,),
    "option": (58, 61), "alt": (58, 61), "opt": (58, 61),
    "right cmd": (54,), "right command": (54,), "right windows": (54,), "left cmd": (55,), "left command": (55,),
    "left windows": (55,), "cmd": (54, 55), "command": (54, 55), "windows": (54, 55),
    "right ctrl": (62,), "right control": (62,), "left ctrl": (59,), "left control": (59,), "ctrl": (59, 62),
    "control": (59, 62),
    "right shift": (60,), "left shift": (56,), "shift": (56, 60), "fn": (63,), "globe": (63,),
}
MODIFIER_CODES = {54, 55, 56, 57, 58, 59, 60, 61, 62, 63}
# device-dependent CGEventFlags bits (IOLLEvent.h NX_DEVICE*KEYMASK) tell left from right; fn and caps lock have
# only the device-independent bit
DEVICE_MASK = {59: 0x01, 56: 0x02, 60: 0x04, 55: 0x08, 54: 0x10, 58: 0x20, 61: 0x40, 62: 0x2000,
               63: 1 << 23, 57: 1 << 16}
MOUSE_BUTTONS = (0, 1, 2)
DISPLAY = {61: "Right Option", 58: "Left Option", 54: "Right Command", 55: "Left Command", 62: "Right Control",
           59: "Left Control", 60: "Right Shift", 56: "Left Shift", 63: "Fn"}


def mac_key(name: str, cfg: dict | None = None) -> tuple:
    """A config key name -> (keycodes tuple, is_modifier). Raises ValueError for names macOS can't watch."""
    n = " ".join(str(name or "").strip().lower().replace("_", " ").split())
    if not n:
        raise ValueError("empty key")
    if n == "right ctrl":
        n = " ".join(str((cfg or {}).get("mac_ptt_key") or MAC_PTT_DEFAULT).strip().lower().split())
        if n == "right ctrl":
            return (62,), True
    if n in MAC_MODIFIER_KEYS:
        return tuple(MAC_MODIFIER_KEYS[n]), True
    from .plat.mac import KEYCODES
    k = n.replace(" ", "")
    if k in KEYCODES:
        kc = KEYCODES[k]
        return (kc,), kc in MODIFIER_CODES
    raise ValueError(f"unknown key {name!r} on macOS")


def mac_combo(name: str, cfg: dict | None = None) -> tuple:
    """"option+space" -> (modifier groups [(58, 61)], key codes (49,)): modifiers held + one key pressed (the Ask
    Merope bar). Raises ValueError unless every part but the last is a modifier and the last is a plain key."""
    parts = [p for p in str(name or "").lower().split("+") if p.strip()]
    if len(parts) < 2:
        raise ValueError("a combo needs a modifier and a key")
    groups = []
    for part in parts[:-1]:
        codes, mod = mac_key(part, cfg)
        if not mod:
            raise ValueError(f"{part!r} is not a modifier")
        groups.append(tuple(codes))
    codes, mod = mac_key(parts[-1], cfg)
    if mod:
        raise ValueError("the last key of a combo can't be a modifier")
    return groups, tuple(codes)


def display_name(name: str, cfg: dict | None = None) -> str:
    """What to show the user for a key name on this Mac ("right ctrl" -> "Right Option")."""
    try:
        codes, _ = mac_key(name, cfg)
    except ValueError:
        return str(name or "").title()
    if len(codes) == 1 and codes[0] in DISPLAY:
        return DISPLAY[codes[0]]
    return str(name or "").title()


def modifier_down(keycode: int, flags: int) -> bool:
    """For a kCGEventFlagsChanged event of keycode: is that modifier now down? Pure (tests)."""
    m = DEVICE_MASK.get(int(keycode))
    return bool(m and int(flags) & m)


class HoldPTT:
    """Hold a modifier alone to talk (the Windows _bind_modifier_ptt rules, backend-neutral). Feed it down() /
    up() for the bound key and other_key() for any other key press; key_held() / mouse_busy() read the live
    state; timer(delay, fn) makes a started timer (threading.Timer by default).
    on_tap: a quick tap (down and up before the hold timer fired, no other key, no mouse button) -> on_tap() (tap to
    talk: App.toggle_talk). Without on_tap a quick tap is left alone, as before."""

    def __init__(self, on_press, on_release, hold_s=0.2, key_held=None, mouse_busy=None, timer=None, on_tap=None):
        self.on_press, self.on_release, self.hold_s = on_press, on_release, float(hold_s)
        self.on_tap = on_tap
        self.key_held = key_held or (lambda: True)
        self.mouse_busy = mouse_busy or (lambda: False)
        self.timer = timer or self._thread_timer
        self.st = {"down": False, "committed": False, "aborted": False, "timer": None, "fired": False}

    @staticmethod
    def _thread_timer(delay, fn):
        t = threading.Timer(delay, fn)
        t.daemon = True
        t.start()
        return t

    def _commit(self):
        st = self.st
        st["fired"] = True
        if st["down"] and not self.key_held():
            st["down"] = False   # the key-up never reached us (secure input, lock screen): don't get stuck
            return
        if st["down"] and not st["aborted"] and not st["committed"] and not self.mouse_busy():
            st["committed"] = True
            self.on_press()

    def _cancel_timer(self):
        t = self.st["timer"]
        if t is not None:
            try:
                t.cancel()
            except Exception:  # noqa: BLE001
                pass

    def down(self):
        st = self.st
        if st["down"]:
            if self.key_held():
                return   # auto-repeat / a second flagsChanged for the same key
            self._cancel_timer()
            if st["committed"]:
                st["committed"] = False
                if self.on_release:
                    self.on_release()
        st.update(down=True, committed=False, aborted=self.mouse_busy(), fired=False)
        st["timer"] = self.timer(self.hold_s, self._commit)

    def up(self):
        st = self.st
        was_down = st["down"]
        st["down"] = False
        self._cancel_timer()
        if was_down and not st["committed"] and not st["aborted"] and not st["fired"] and self.on_tap                 and not self.mouse_busy():
            _safe(self.on_tap)   # a quick tap of the key alone
            return
        if st["committed"]:
            st["committed"] = False
            if self.on_release:
                self.on_release()

    def other_key(self):
        st = self.st
        if st["down"] and not st["committed"]:
            st["aborted"] = True   # Option+<key>: a shortcut, not push-to-talk


class MacHotkeys:
    """Bindings on one listen-only event tap. bind() validates (ValueError), start() opens the tap (False when
    Input Monitoring / Accessibility is missing), stop() closes it."""

    def __init__(self, hold_delay: float = 0.2):
        self.hold_delay = float(hold_delay)
        self.bindings = []      # dicts: name, codes, mod, on_press, on_release, ptt (HoldPTT or None)
        self.tap = None
        self._down = set()      # non-modifier keycodes currently down (auto-repeat filter)
        self._mods = {}         # modifier keycode -> down, from the tap's own flagsChanged events

    # ---- live state (Quartz)
    @staticmethod
    def _key_state(kc) -> bool:
        try:
            from .plat import mac
            Q = mac.Quartz
            return bool(Q.CGEventSourceKeyState(Q.kCGEventSourceStateCombinedSessionState, int(kc)))
        except Exception:  # noqa: BLE001
            return True

    @staticmethod
    def _mouse_busy() -> bool:
        try:
            from .plat import mac
            Q = mac.Quartz
            st = Q.kCGEventSourceStateCombinedSessionState
            return any(Q.CGEventSourceButtonState(st, b) for b in MOUSE_BUTTONS)
        except Exception:  # noqa: BLE001
            return False

    # ---- bindings
    def bind(self, name, key, on_press, on_release=None, ptt=False, cfg=None, on_tap=None):
        if "+" in str(key or "").strip("+"):   # modifier(s) + key ("option+space"): fires on the key's press
            groups, codes = mac_combo(key, cfg)
            self.bindings.append({"name": name, "codes": set(codes), "mod": False, "on_press": on_press,
                                  "on_release": on_release, "ptt": None, "need": groups})
            return codes
        codes, mod = mac_key(key, cfg)
        hold = None
        if ptt and mod:
            # The tap's own flagsChanged events say whether the modifier is down. CGEventSourceKeyState for a
            # modifier keycode reads False while it is held on some Macs (seen on macOS 26.5: Right Option held,
            # key_state False), which cancelled every push-to-talk at the hold timer.
            hold = HoldPTT(on_press, on_release, self.hold_delay,
                           key_held=lambda c=codes: any(self._mods.get(k, False) for k in c),
                           mouse_busy=self._mouse_busy, on_tap=on_tap)
        self.bindings.append({"name": name, "codes": set(codes), "mod": mod, "on_press": on_press,
                              "on_release": on_release, "ptt": hold})
        return codes

    def handle(self, kind: str, keycode: int, flags: int = 0, autorepeat: bool = False):
        """One key event: kind "down" | "up" | "flags" (a modifier changed; flags = CGEventFlags). Pure dispatch
        (the tap callback and the tests call it)."""
        kc = int(keycode)
        if kind == "flags":
            down = modifier_down(kc, flags)
            self._mods[kc] = down
        else:
            down = kind == "down"
        if kind == "down" and not autorepeat:
            for b in self.bindings:
                if b["ptt"] is not None and kc not in b["codes"]:
                    b["ptt"].other_key()
        for b in self.bindings:
            if kc not in b["codes"]:
                continue
            need = b.get("need")
            if need and kind == "down" and not all(any(self._mods.get(c, False) for c in g) for g in need):
                continue   # the key without its modifiers: not this shortcut
            if b["ptt"] is not None:
                (b["ptt"].down if down else b["ptt"].up)()
                continue
            if down:
                if autorepeat or kc in self._down:
                    continue
                self._down.add(kc)
                _safe(b["on_press"])
            else:
                self._down.discard(kc)
                if b["on_release"]:
                    _safe(b["on_release"])

    def _cb(self, etype, event):  # pragma: no cover - macOS only
        from .plat import mac
        Q = mac.Quartz
        if Q.CGEventGetIntegerValueField(event, Q.kCGEventSourceUserData) == mac.MEROPE_SIGNATURE:
            return   # Merope's own typing (drive, dictation) never fires a hotkey
        kc = Q.CGEventGetIntegerValueField(event, Q.kCGKeyboardEventKeycode)
        if etype == Q.kCGEventFlagsChanged:
            self.handle("flags", kc, Q.CGEventGetFlags(event))
        else:
            rep = bool(Q.CGEventGetIntegerValueField(event, Q.kCGKeyboardEventAutorepeat))
            self.handle("down" if etype == Q.kCGEventKeyDown else "up", kc, autorepeat=rep)

    def start(self) -> bool:
        from .plat import mac
        if mac.Quartz is None:
            print("[hotkey] macOS hotkeys need pyobjc-framework-Quartz", flush=True)
            return False
        Q = mac.Quartz
        self.tap = mac.ListenTap([Q.kCGEventKeyDown, Q.kCGEventKeyUp, Q.kCGEventFlagsChanged], self._cb,
                                 name="merope-hotkeys")
        ok = self.tap.start()
        if not ok:
            print("[hotkey] no key events: allow Merope's Python in System Settings > Privacy & Security > "
                  "Input Monitoring and Accessibility, then restart Merope", flush=True)
        return ok

    def stop(self):
        if self.tap is not None:
            self.tap.stop()
        self.tap = None


def _safe(fn):
    try:
        fn()
    except Exception as e:  # noqa: BLE001
        print(f"[hotkey] {e}", flush=True)
