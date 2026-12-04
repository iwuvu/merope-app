"""Local feature flags: turn a bad feature off without a release.

Config "flags": {"barge_in": false} switches a risky feature off on this computer. A flag is a kill switch on top of
the feature's own setting: barge-in runs only when voice.barge_in is on AND flags.barge_in is on. Every flag has a
typed default here, so a config without a "flags" block (every existing install) behaves exactly as before.

    from . import flags
    if flags.on(app.cfg, "barge_in"): ...
    flags.get(app.cfg, "some_number")       # typed: the default's type decides how the config value is read

A value of the wrong type ("yes", "0", 3 for a bool...) is read sensibly or falls back to the default; it never
raises. Unknown names return the default given (or None).
"""

# name -> (default, what it switches off)
FLAGS = {
    "barge_in": (True, "talking over her stops her (merope/bargein.py)"),
    "live_approval": (True, "sisters ask while they work (merope/live_approval.py via jobs.live_on)"),
    "apppage": (True, "reading an app's own page through its debug port (WebView2/Electron route)"),
    "filler": (True, "her quick 'mm' / 'okay' while she thinks (merope/filler.py first_sound)"),
    "backchannels": (True, "her 'mhm's while you talk (merope/filler.py backchannels)"),
}
DEFAULTS = {k: v[0] for k, v in FLAGS.items()}
_TRUE = {"1", "true", "yes", "on", "y"}
_FALSE = {"0", "false", "no", "off", "n", ""}
_MISSING = object()


def _cfg(src) -> dict:
    """Accepts the config dict or anything with a .cfg (the app)."""
    if isinstance(src, dict):
        return src
    c = getattr(src, "cfg", None)
    return c if isinstance(c, dict) else {}


def _coerce(value, default):
    if isinstance(default, bool):
        if isinstance(value, bool):
            return value
        if isinstance(value, (int, float)):
            return bool(value)
        if isinstance(value, str):
            s = value.strip().lower()
            if s in _TRUE:
                return True
            if s in _FALSE:
                return False
        return default
    if isinstance(default, int):
        try:
            return int(value)
        except (TypeError, ValueError):
            return default
    if isinstance(default, float):
        try:
            return float(value)
        except (TypeError, ValueError):
            return default
    if isinstance(default, str):
        return value if isinstance(value, str) else default
    return value


def get(src, name: str, default=_MISSING):
    """The flag's value from config "flags", read as the default's type."""
    d = DEFAULTS.get(name) if default is _MISSING else default
    block = _cfg(src).get("flags")
    if not isinstance(block, dict) or name not in block or block[name] is None:
        return d
    return _coerce(block[name], d) if d is not None else block[name]


def on(src, name: str) -> bool:
    return bool(get(src, name, DEFAULTS.get(name, False)))


def all_flags(src) -> dict:
    return {k: get(src, k) for k in DEFAULTS}
