"""Settings > Helpers > Where agents work, the `agent_computers` tool, and the shell's box.* methods.

Shell contract (protocol/merope-rpc.schema.json): requests box.list, box.screen, box.takeover, box.handoff_done;
notification box.state (the whole list on every change).
"""
from __future__ import annotations

import threading
import traceback

SCHEMA = [
    {"title": "Where agents work", "rows": [
        {"type": "choice", "key": "boxes.where", "default": "auto", "style": "segmented",
         "options": [{"value": "auto", "label": "On a Linux box when one is ready"},
                     {"value": "pc", "label": "Always on this PC"}],
         "title": "Web, research and writing jobs",
         "subtitle": "On a box they never use your screen or mouse. WhatsApp, Teams and Office jobs stay on this PC"},
        {"type": "info", "key": "boxes.status", "text": "No Linux box paired: agents work on this PC."},
        {"type": "button", "label": "Check again", "action": "refresh",
         "title": "Check the boxes", "subtitle": "Asks each paired box if it's up and ready"},
    ]},
    {"title": "Pair a Linux box", "footer": "Set the box up once with scripts/box/install_linux_box.sh (see Help: "
                                            "Agent computers). It prints the pairing code once.", "rows": [
        {"type": "text", "key": "boxes.new_name", "default": "", "placeholder": "studio-box", "width": 180,
         "title": "1. A name for it", "subtitle": "Short: letters, digits and dashes"},
        {"type": "text", "key": "boxes.new_address", "default": "", "placeholder": "192.168.1.20", "width": 180,
         "title": "2. Its address on your network", "subtitle": "The address the install script printed"},
        {"type": "secret", "secret": "box_pairing_code", "placeholder": "Paste the pairing code",
         "title": "3. The pairing code", "subtitle": "Kept in Merope's secrets; the box keeps only its hash"},
        {"type": "button", "label": "Pair", "variant": "primary", "action": "pair",
         "title": "4. Pair", "subtitle": "Merope checks the code and the box's certificate"},
    ]},
    {"title": "One box", "rows": [
        {"type": "text", "key": "boxes.selected", "default": "", "placeholder": "studio-box", "width": 180,
         "title": "Which box", "subtitle": "Its name, for the settings below"},
        {"type": "toggle", "get": "getUse", "set": "setUse",
         "title": "Agents may work on this box", "subtitle": "Off: jobs it would take run on this PC"},
        {"type": "button", "label": "Watch", "action": "show",
         "title": "Watch its screen", "subtitle": "Live, in Merope's box view; Take over to use it yourself"},
        {"type": "button", "label": "Unpair", "variant": "danger", "action": "unpair",
         "title": "Unpair", "subtitle": "The box forgets the code at once; pair it again with a new one"},
    ]},
]

TOOL_ARGS = '{"op": "status|show|use|where|unpair|done|takeover", "box"?: str, "on"?: bool, "where"?: "pc|auto"}'


def tool_fn(reg):
    def fn(args, ctx):
        op = str(args.get("op") or "status")
        box = str(args.get("box") or "")
        try:
            if op == "status":
                return reg.status_text()
            if op == "show":
                return reg.show(box)
            if op == "use":
                return reg.set_use(box, bool(args.get("on", True)))
            if op == "where":
                return reg.set_where(str(args.get("where") or "auto"))
            if op == "unpair":
                return reg.unpair(box)
            if op == "done":
                return "Told the helper you're done." if reg.handoff_done(box) else "Nobody was waiting on a box."
            if op == "takeover":
                name = box or reg.busiest()
                r = reg.takeover(name, bool(args.get("on", True)))
                return f"{'You have' if args.get('on', True) else 'Gave back'} {name}'s screen" + \
                    (" (the helper is paused)." if r.get("paused") else ".")
        except Exception as e:  # noqa: BLE001
            return f"error: {e}"
        return "error: unknown op"
    return fn


def _backend(reg):
    def factory(app):
        from PySide6.QtCore import QObject, Slot

        def run(fn):
            def go():
                try:
                    msg = fn()
                    if msg:
                        app.bridge.toast(str(msg), "info")
                except Exception as e:  # noqa: BLE001
                    app.bridge.toast(str(e)[:200], "danger")
            threading.Thread(target=go, daemon=True).start()

        def selected():
            return str(reg.cfg.get("selected") or "").strip().lower() or (reg.names()[0] if reg.names() else "")

        class BoxesBackend(QObject):
            @Slot()
            def pair(self):
                from .. import secrets

                def go():
                    code = secrets.get_key("box_pairing_code")
                    if not code:
                        raise ValueError("Paste the pairing code the box printed first.")
                    msg = reg.pair(reg.cfg.get("new_name"), reg.cfg.get("new_address"), code)
                    secrets.set_key("box_pairing_code", "")
                    reg.cfg["selected"] = reg.cfg.get("new_name", "")
                    return msg
                run(go)

            @Slot()
            def refresh(self):
                run(lambda: (reg.changed(), reg.status_text())[1])

            @Slot()
            def show(self):
                run(lambda: reg.show(selected()))

            @Slot()
            def unpair(self):
                run(lambda: reg.unpair(selected()))

            @Slot(result=bool)
            def getUse(self):  # noqa: N802
                e = reg.entry(selected())
                return bool(e and e.get("use", True))

            @Slot(bool)
            def setUse(self, on):  # noqa: N802
                name = selected()
                if name:
                    run(lambda: reg.set_use(name, on))

        return BoxesBackend()
    return factory


def shell_handlers(reg) -> dict:
    """box.* requests from the shell's box view."""
    def lst(p):
        return reg.state()

    def screen(p):
        s = reg.screen(str(p.get("box") or ""))
        return s or {"box": str(p.get("box") or ""), "port": 0, "password": "", "path": ""}

    def takeover(p):
        return reg.takeover(str(p.get("box") or ""), bool(p.get("on")))

    def done(p):
        return {"ok": reg.handoff_done(str(p.get("box") or ""), str(p.get("note") or ""))}
    return {"box.list": lst, "box.screen": screen, "box.takeover": takeover, "box.handoff_done": done}


def register(app, reg):
    from ..tools import Tool
    try:
        app.tools.register(Tool(
            "agent_computers", "the Linux boxes your sisters work on (their own screen, so they don't use the user's): "
                               "status, show a box's screen, let agents use a box or not, where agents work "
                               "(pc|auto), unpair, done (the user finished a hand-off), takeover on/off",
            TOOL_ARGS, "safe", tool_fn(reg)))
    except Exception:  # noqa: BLE001
        traceback.print_exc()
    try:
        app.add_settings_page("boxes", "Where agents work", "Your sisters' own computers", schema=SCHEMA,
                              backend=_backend(reg), after="agents", icon="jobs")
    except Exception:  # noqa: BLE001
        traceback.print_exc()
    bus = getattr(app, "face_bus", None)
    if bus is not None and hasattr(bus, "add_handler"):
        for m, fn in shell_handlers(reg).items():
            bus.add_handler(m, fn)
        reg.listeners.append(lambda st: bus.broadcast("box.state", st))
