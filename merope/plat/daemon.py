"""Platform backend that routes input + accessibility through the Rust Motor daemon (ADR-001 §3).

drive.py, macros/ and the rest keep calling the `Platform` interface; with MEROPE_PLAT=daemon, plat.get() wraps
the native backend in DaemonPlatform. Methods the daemon covers go over RPC (biomimetic cursor paths, synthetic
event tagging, input-control mutex aware); everything else falls through to the native backend unchanged.
If the daemon is unreachable the native backend is used directly.
"""
from __future__ import annotations

from typing import Any

from ..rpc.protocol import RpcError
from .base import Element, Platform


def _rect_tuple(r: Any) -> tuple:
    if isinstance(r, dict):
        return (int(r.get("x", 0)), int(r.get("y", 0)), int(r.get("w", 0)), int(r.get("h", 0)))
    return tuple(r or (0, 0, 0, 0))


class DaemonPlatform:
    """Not a Platform subclass on purpose: unknown attributes delegate to the native backend."""

    name = "daemon"

    def __init__(self, native: Platform, motor: Any):
        self.native = native
        self.motor = motor
        self._refs: dict[str, str] = {}

    def __getattr__(self, item: str) -> Any:
        return getattr(self.native, item)

    def _call(self, method: str, params: dict) -> Any:
        return self.motor.call(method, params)

    # -- input ---------------------------------------------------------------------------------------------
    def move_to(self, x: int, y: int, glide_s: float = 0.0) -> None:
        try:
            self._call("motor.move", {"to": {"x": x, "y": y}, "profile": "human" if glide_s > 0 else "fast"})
        except RpcError:
            self.native.move_to(x, y, glide_s)

    def click(self, x: int, y: int, button: str = "left", count: int = 1) -> bool:
        try:
            self._call("motor.click", {"at": {"x": x, "y": y}, "button": button, "count": max(1, min(3, count))})
            return True
        except RpcError:
            return False

    def drag(self, x1: int, y1: int, x2: int, y2: int, duration_s: float = 0.35, button: str = "left") -> bool:
        try:
            self._call("motor.drag", {"from": {"x": x1, "y": y1}, "to": {"x": x2, "y": y2}, "button": button})
            return True
        except RpcError:
            return False

    def scroll(self, x: int, y: int, dy: int = 0, dx: int = 0) -> bool:
        try:
            self._call("motor.scroll", {"at": {"x": x, "y": y}, "dy": dy, "dx": dx, "inertial": True})
            return True
        except RpcError:
            return False

    def type_text(self, text: str) -> int:
        try:
            self._call("motor.type", {"text": text, "cadence": "human"})
            return len(text)
        except RpcError:
            return 0

    def press_combo(self, combo: str) -> bool:
        try:
            self._call("motor.key", {"combo": combo.replace("cmd", "meta").replace("win", "meta")})
            return True
        except RpcError:
            return False

    def paste_text(self, text: str, verify: bool = True) -> bool:
        try:
            self._call("motor.paste", {"text": text, "private_clipboard": True})
            return True
        except RpcError:
            return self.native.paste_text(text, verify)

    # -- accessibility -------------------------------------------------------------------------------------
    def _to_element(self, d: dict, i: int, parent: str = "", depth: int = 0) -> Element:
        eid = f"d{i}"
        if d.get("ref"):
            self._refs[eid] = str(d["ref"])
        return Element(id=eid, name=str(d.get("name") or ""), role=str(d.get("role") or ""),
                       rect=_rect_tuple(d.get("rect")), value=str(d.get("value") or ""),
                       enabled=bool(d.get("enabled", True)), focused=bool(d.get("focused", False)),
                       parent=parent, depth=depth, hwnd_or_ref=d.get("ref"))

    def ax_tree(self, window: Any = None, max_nodes: int = 150, visible_only: bool = True) -> list:
        try:
            snap = self._call("ax.snapshot", {"deadline_ms": 400})
        except RpcError:
            return self.native.ax_tree(window, max_nodes, visible_only)
        out: list[Element] = []
        self._refs.clear()

        def walk(node: dict, parent: str, depth: int) -> None:
            if len(out) >= max_nodes:
                return
            el = self._to_element(node, len(out) + 1, parent, depth)
            if el.name or el.role.lower() not in ("pane", "group", "custom", ""):
                out.append(el)
            for ch in node.get("children") or []:
                walk(ch, el.id, depth + 1)
        if isinstance(snap, dict):
            walk(snap, "", 0)
        return out

    def _ref(self, el: Element | str) -> str | None:
        if isinstance(el, Element):
            return str(el.hwnd_or_ref) if el.hwnd_or_ref else self._refs.get(el.id)
        return self._refs.get(el, el)

    def ax_invoke(self, el: Element | str) -> str:
        ref = self._ref(el)
        if not ref:
            return self.native.ax_invoke(el)
        try:
            self._call("ax.invoke", {"ref": ref, "pattern": "invoke"})
            return "invoke"
        except RpcError:
            return ""

    def ax_set_value(self, el: Element | str, text: str) -> bool:
        ref = self._ref(el)
        if not ref:
            return self.native.ax_set_value(el, text)
        try:
            self._call("ax.set_value", {"ref": ref, "value": text})
            return True
        except RpcError:
            return False

    def ax_text(self, el: Element | str) -> str:
        ref = self._ref(el)
        if not ref:
            return self.native.ax_text(el)
        try:
            r = self._call("ax.read", {"ref": ref})
            return str((r or {}).get("value", "")) if isinstance(r, dict) else str(r or "")
        except RpcError:
            return ""


def wrap(native: Platform) -> Any:
    """Return DaemonPlatform(native) if the Motor daemon answers, else native."""
    try:
        from ..rpc.motor_client import MotorClient
        return DaemonPlatform(native, MotorClient.connect())
    except Exception:
        return native
