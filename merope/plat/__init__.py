"""merope.plat: the single OS boundary (input, screen, windows/apps, clipboard, accessibility, input blocking,
overlay window flags). The interface and data types are in base.py; win.py and mac.py implement it.

    from merope import plat
    p = plat.get()                     # the backend for this OS (one shared instance)
    p.click(400, 300)
    plat.ax_tree()                     # module-level shortcuts delegate to get()

Named `plat`, not `platform`, so it can never shadow the stdlib `platform` module (see base.py).
"""
from __future__ import annotations

import os
import sys
import threading

from .base import PUBLIC, Element, InputBlockerHandle, Monitor, Platform, Window, interface_methods  # noqa: F401

_backend: Platform | None = None
_lock = threading.Lock()


def backend_name(sys_platform: str | None = None) -> str:
    """"win" | "mac" | "unsupported" for a sys.platform value (default: this one)."""
    sp = sys_platform or sys.platform
    if sp.startswith("win"):
        return "win"
    if sp == "darwin":
        return "mac"
    return "unsupported"


def get() -> Platform:
    """The shared backend instance for this OS. Raises NotImplementedError on other systems."""
    global _backend
    if _backend is None:
        with _lock:
            if _backend is None:
                which = backend_name()
                if which == "win":
                    from .win import WinPlatform
                    _backend = WinPlatform()
                elif which == "mac":
                    from .mac import MacPlatform
                    _backend = MacPlatform()
                else:
                    raise NotImplementedError(f"merope.plat has no backend for {sys.platform}")
                if os.environ.get("MEROPE_PLAT") == "daemon":     # route input/AX through the Rust Motor daemon
                    from .daemon import wrap
                    _backend = wrap(_backend)
    return _backend


def set_backend(b: Platform | None):
    """Swap the backend (tests pass a fake; None goes back to the OS default on the next get())."""
    global _backend
    _backend = b


def __getattr__(name):
    if name in PUBLIC:
        return getattr(get(), name)
    raise AttributeError(f"module 'merope.plat' has no attribute {name!r}")


__all__ = ["Element", "Window", "Monitor", "Platform", "InputBlockerHandle", "get", "set_backend",
           "backend_name", "interface_methods"] + PUBLIC
