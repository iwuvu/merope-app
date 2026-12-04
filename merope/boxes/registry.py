"""Merope's list of agent computers: this PC ("host") plus any number of paired Linux boxes.

Config (config.json "boxes"; defaults in config.default.json):

    {"where": "auto" | "pc",            # "Where agents work": a ready Linux box for web/research/writing, or always here
     "kinds": [...],                    # job kinds a box takes unless the box names its own
     "lease_s": 60,
     "list": [{"name": "studio-box", "address": "192.168.1.20", "port": 8765, "fingerprint": "<sha256 hex>",
               "use": true, "kinds"?: [...]}]}

Each box's pairing token is in Merope's secrets ("box:<name>"), never in config. Box credentials (Claude Code's
sign-in, Chrome's sign-ins) stay in the box. Unpair asks the box to forget the token (a new `pair` on the box makes
another) and removes it here.
"""
from __future__ import annotations

import re
import threading
import time
import traceback
import webbrowser

from .base import HostBox
from .client import BoxClient, BoxError, parse_code
from .linux import LinuxBox
from .relay import Relay, viewer_url

NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,23}$")
RESERVED = {"host", "pc", "this-pc", "local"}


def _secret_get(name: str) -> str:
    try:
        from .. import secrets
        return secrets.get_key(f"box:{name}") or ""
    except Exception:  # noqa: BLE001
        return ""


def _secret_set(name: str, value: str):
    from .. import secrets
    secrets.set_key(f"box:{name}", value)


class Registry:
    def __init__(self, app, *, client_factory=None, secret_get=_secret_get, secret_set=_secret_set,
                 open_viewer=None):
        self.app = app
        self.client_factory = client_factory
        self.secret_get, self.secret_set = secret_get, secret_set
        self.open_viewer = open_viewer
        self.host = HostBox()
        self._boxes: dict[str, LinuxBox] = {}
        self.relays: dict[str, Relay] = {}
        self.listeners: list = []          # fn(state dict) on any change (the shell's box.state)
        self.lock = threading.RLock()

    # ------------------------------------------------------------------ config
    @property
    def cfg(self) -> dict:
        c = self.app.cfg.setdefault("boxes", {})
        c.setdefault("where", "auto")
        c.setdefault("list", [])
        return c

    def save(self):
        try:
            self.app.save_config()
        except Exception:  # noqa: BLE001
            traceback.print_exc()

    def entries(self) -> list[dict]:
        return [b for b in self.cfg.get("list") or [] if isinstance(b, dict) and b.get("name")]

    def entry(self, name: str) -> dict | None:
        return next((b for b in self.entries() if b["name"] == name), None)

    def names(self) -> list[str]:
        return [b["name"] for b in self.entries()]

    def get(self, name: str):
        if name in (None, "", "host"):
            return self.host
        e = self.entry(name)
        if e is None:
            return None
        with self.lock:
            b = self._boxes.get(name)
            if b is None or b.entry != e:
                old = b
                b = LinuxBox(e, self.secret_get(name), **({"client_factory": self.client_factory}
                                                          if self.client_factory else {}))
                if old is not None:
                    b.procs = old.procs
                self._boxes[name] = b
            return b

    def lease_s(self) -> float:
        try:
            return max(15.0, float(self.cfg.get("lease_s", 60)))
        except (TypeError, ValueError):
            return 60.0

    # ------------------------------------------------------------------ pairing (per box)
    def pair(self, name: str, address: str, code: str, port: int = 8765) -> str:
        name = str(name or "").strip().lower()
        address = str(address or "").strip()
        if not NAME_RE.match(name) or name in RESERVED:
            raise ValueError("Give the box a short name: lower-case letters, digits and dashes (like studio-box).")
        if not address:
            raise ValueError("Type the box's address on your network (like 192.168.1.20).")
        tok, prefix = parse_code(code)
        if len(tok) < 16:
            raise ValueError("That pairing code looks too short. Run the pair command on the box again.")
        if self.client_factory:
            c = self.client_factory({"name": name, "address": address, "port": port, "fingerprint": prefix}, tok)
        else:
            if len(prefix) < 16:
                raise ValueError("The pairing code should end with a dot and 16 letters or digits (the box's "
                                 "certificate). Copy the whole code the box printed.")
            c = BoxClient(address, port, tok, prefix, prefix=True)
        st = c.status()       # proves the token and (over TLS) the certificate prefix
        fp = c.seen_fp or prefix
        entry = {"name": name, "address": address, "port": int(port), "fingerprint": fp, "use": True,
                 "paired": time.strftime("%Y-%m-%d")}
        with self.lock:
            lst = [b for b in self.entries() if b["name"] != name]
            lst.append(entry)
            self.cfg["list"] = lst
            self._boxes.pop(name, None)
        self.secret_set(name, tok)
        self.save()
        self.changed()
        return f"Paired with {name} ({st.get('name') or address})."

    def unpair(self, name: str) -> str:
        """Rotate: the box forgets the token (best effort if it's down), Merope forgets it and the box."""
        b = self.get(name)
        if b is None or b is self.host:
            raise ValueError(f"There's no box called {name}.")
        note = ""
        try:
            b.stop()
            b.unpair()
        except BoxError as e:
            note = f" The box didn't answer ({e}); its old code stops working once you run pair on it again."
        with self.lock:
            self.cfg["list"] = [x for x in self.entries() if x["name"] != name]
            self._boxes.pop(name, None)
            r = self.relays.pop(name, None)
        if r:
            r.stop()
        try:
            self.secret_set(name, "")
        except Exception:  # noqa: BLE001
            traceback.print_exc()
        self.save()
        self.changed()
        return f"Unpaired {name}." + note

    def set_use(self, name: str, on: bool) -> str:
        e = self.entry(name)
        if e is None:
            raise ValueError(f"There's no box called {name}.")
        e["use"] = bool(on)
        self.save()
        self.changed()
        return f"Agents {'may' if on else 'will not'} work on {name}."

    def set_where(self, where: str) -> str:
        w = "pc" if str(where).lower() in ("pc", "host", "here", "this pc", "local") else "auto"
        self.cfg["where"] = w
        self.save()
        self.changed()
        return "Agents work on this PC." if w == "pc" else "Web, research and writing jobs go to a Linux box when one is ready."

    # ------------------------------------------------------------------ status
    def status_all(self, fresh: bool = False) -> list[dict]:
        out = []
        for n in self.names():
            b = self.get(n)
            st = b.status(fresh=fresh).as_dict()
            p = b.active()
            st.update(use=self.entry(n).get("use", True), address=self.entry(n).get("address", ""),
                      job=self._job_info(p),
                      handoff={"reason": p.handoff.get("reason", "")} if p is not None and p.handoff else None,
                      paused=bool(p and p.paused))
            out.append(st)
        return out

    def _job_info(self, p) -> dict | None:
        if p is None:
            return None
        jm = getattr(self.app, "jobs", None)
        hid = next((k for k, v in self.get(p.box_name).procs.items() if v is p), "") if p.box_name else ""
        job = jm.store.get(hid) if jm is not None and hid else None
        return {"id": hid, "title": (job or {}).get("title", p.brief.get("title", "")),
                "sister": (job or {}).get("agent", p.brief.get("sister", ""))}

    def status_text(self) -> str:
        rows = self.status_all()
        if not rows:
            return "No Linux box paired: agents work on this PC."
        where = "Always on this PC. " if self.cfg.get("where") == "pc" else ""
        return where + "; ".join(f"{r['name']}: {r['detail']}" + ("" if r["use"] else " (agents off here)")
                                 for r in rows)

    def state(self) -> dict:
        try:
            rows = self.status_all()
        except Exception:  # noqa: BLE001
            traceback.print_exc()
            rows = []
        return {"where": self.cfg.get("where", "auto"), "boxes": rows}

    def changed(self):
        try:
            self.cfg["status"] = self.status_text()
        except Exception:  # noqa: BLE001
            pass
        st = self.state()
        for fn in list(self.listeners):
            try:
                fn(st)
            except Exception:  # noqa: BLE001
                traceback.print_exc()

    # ------------------------------------------------------------------ watching and taking over
    def screen(self, name: str) -> dict | None:
        b = self.get(name)
        if b is None or b is self.host:
            return None
        s = b.screen()
        if not s:
            return None
        with self.lock:
            r = self.relays.get(name)
            if r is None:
                e = self.entry(name)
                r = self.relays[name] = Relay(e["address"], int(s.get("port") or 6080), e.get("fingerprint", ""))
            port = r.start()
        return {"box": name, "port": port, "password": s.get("password", ""), "path": s.get("path", "websockify")}

    def show(self, name: str = "") -> str:
        """Open the box screen: the shell's box view, else noVNC in the browser (through the local relay)."""
        name = name or self.busiest()
        if not name:
            return "No Linux box is paired."
        opener = self.open_viewer
        if opener is not None and opener(name):
            return f"Showing {name}'s screen."
        s = self.screen(name)
        if not s:
            return f"I can't show {name}'s screen right now: {self.get(name).status(fresh=True).detail}."
        webbrowser.open(viewer_url(s["port"], s["password"], view_only=True, path=s["path"]))
        return f"Opened {name}'s screen in your browser."

    def busiest(self) -> str:
        rows = self.status_all()
        hand = [r for r in rows if r.get("handoff")]
        busy = [r for r in rows if r.get("job")]
        pick = (hand or busy or rows or [None])[0]
        return pick["name"] if pick else ""

    def takeover(self, name: str, on: bool) -> dict:
        b = self.get(name)
        if b is None or b is self.host:
            raise ValueError(f"There's no box called {name}.")
        r = b.takeover(on)
        self.changed()
        return r

    def handoff_done(self, name: str = "", note: str = "") -> bool:
        name = name or next((r["name"] for r in self.status_all() if r.get("handoff")), "")
        b = self.get(name) if name else None
        ok = bool(b and b is not self.host and b.handoff_end(note))
        hb = getattr(self.app, "box_handoff", None)
        if ok and hb is not None:
            hb.close(name)
        self.changed()
        return ok

    def on_event(self, ev: dict):
        """box_event lines from a run (RemoteProc): hand-offs open the card and the screen; the rest updates views."""
        name = ev.get("box", "")
        if ev.get("event") == "handoff":
            hb = getattr(self.app, "box_handoff", None)
            if ev.get("state") == "begin":
                who = self._sister_name(name)
                if hb is not None:
                    hb.begin(name, str(ev.get("reason") or ""), who=who, end=lambda n=name: self.handoff_done(n))
                try:
                    self.show(name)
                except Exception:  # noqa: BLE001
                    traceback.print_exc()
            elif hb is not None:
                hb.close(name)
        if ev.get("event") != "keepalive":
            self.changed()

    def _sister_name(self, box: str) -> str:
        b = self.get(box)
        info = self._job_info(b.active()) if b is not None and b is not self.host else None
        jm = getattr(self.app, "jobs", None)
        try:
            if info and jm is not None:
                return jm.persona_for({"agent": info.get("sister")})["name"]
        except Exception:  # noqa: BLE001
            pass
        return "Your helper"

    def shutdown(self):
        for r in list(self.relays.values()):
            r.stop()
