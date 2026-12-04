"""Orchestrator process: the Shell (Tauri Halo/pill/palette/onboarding) talks to this over WebSocket JSON-RPC.

    python -m merope.orchestrator            # spawned by the Tauri supervisor

Env: MEROPE_ORCH_PORT (0 = pick one), MEROPE_RPC_TOKEN (shared secret from the Shell), MEROPE_DATA_DIR.
Prints `MEROPE_ORCH_READY port=<n>` on stdout when listening (the Shell reads it).

Methods (shell -> orch): sys.hello, sys.ping, preflight.run, palette.list_actions, palette.run, skill.list,
skill.run, task.abort. Notifications (orch -> shell): tier.step, tier.escalated, gate.confirm_request,
task.finished. Notification (shell -> orch): gate.confirm_reply.

Inside Merope (merope/web_shell.py) the same server runs in-process and the face bus (merope/face_bus.py) adds
face.state, chat.message, approval.request/closed and the requests approval.answer, ask.send, face.hello
(`handlers` / `on_connect`; docs/adr/0004-face-state-and-shell-packaging.md).
"""
from __future__ import annotations

import dataclasses
import hmac
import json
import os
import sys
import threading
import uuid
from pathlib import Path
from typing import Any

from . import preflight
from .rpc.protocol import PROTOCOL_VERSION, RpcError, make_error, make_notification, make_response
from .tiers import skill as sk
from .tiers.promotion import PromotionTracker
from .tiers.router import Router

ROOT = Path(__file__).resolve().parents[1]
GATE_TIMEOUT_S = 120.0

BUILTIN_ACTIONS: list[dict[str, Any]] = [
    {"action_id": "merope.preflight", "verb": "Check permissions", "label": "Run the OS permission check",
     "shortcut": None, "tier_badge": None, "group": "Merope"},
    {"action_id": "merope.record", "verb": "Record a skill", "label": "Show Merope once; she learns the steps",
     "shortcut": None, "tier_badge": 3, "group": "Merope"},
    {"action_id": "merope.discover", "verb": "Search Free MCPs & APIs",
     "label": "Free local (🏠) MCP servers and no-auth public APIs for an app or task, with the npx/uvx command",
     "shortcut": None, "tier_badge": 2, "group": "Merope", "params": {"target": {"type": "string", "required": True}}},
    {"action_id": "merope.record_desktop", "verb": "Record Desktop Skill",
     "label": "OpenAdapt records you once; REA trims it into a zero-token skill (run again to stop)",
     "shortcut": None, "tier_badge": 3, "group": "Merope", "params": {"name": {"type": "string", "required": True}}},
    {"action_id": "merope.ax_action", "verb": "Run Accessibility Action",
     "label": "Click or fill a control by its name through the accessibility tree, in the background",
     "shortcut": None, "tier_badge": 3, "group": "Merope",
     "params": {"app": {"type": "string", "required": True}, "element": {"type": "string", "required": True},
                "value": {"type": "string"}}},
    {"action_id": "merope.quick_ask", "verb": "Ask Merope",
     "label": "Send Merope a question from anywhere (the floating ask bar)",
     "shortcut": "Option+Space" if sys.platform == "darwin" else "Ctrl+Alt+Space", "tier_badge": None,
     "group": "Merope", "params": {"text": {"type": "string", "required": True}}},
    {"action_id": "merope.whatsapp_link", "verb": "Link WhatsApp",
     "label": "Link WhatsApp as a device (scan a QR from your phone); sends then skip the screen",
     "shortcut": None, "tier_badge": 1, "group": "Merope"},
]


class Orchestrator:
    def __init__(self, data_dir: Path, motor: bool = True):
        self.data_dir = data_dir
        self.handlers: dict[str, Any] = {}      # method -> fn(params): extra requests (merope/face_bus.py)
        self.on_connect: list[Any] = []         # fn() after a shell's sys.hello
        self.store = sk.SkillStore(data_dir / "skills_exec")
        self.clients: set[Any] = set()
        self._clients_lock = threading.Lock()
        self._gates: dict[str, tuple[threading.Event, list[bool]]] = {}
        self.motor = self._connect_motor() if motor else None
        self.mcp = self._mcp()
        self.http = self._http()
        self.promotion = PromotionTracker(data_dir, self.store, discover=self._discover_fn(),
                                          list_tools=getattr(self.mcp, "list_tools", None),
                                          approve=lambda s, c: self.confirm(
                                              f"Use a faster route for '{s.data['name']}'? {c['why']}",
                                              {"risk": "external", "route": c["route"]}))
        self.ax_driver = self._ax_driver()
        self.recorder: Any = None
        self.router = Router(self.motor, emit=self.broadcast, mcp=self.mcp, http=self.http,
                             confirm=self.confirm, promotion=self.promotion, data_dir=data_dir,
                             ax_driver=self.ax_driver, apppage=self._apppage(), browser=self._browser())

    # -- optional subsystems (each degrades to "not available" instead of crashing) ---------------------------
    def _apppage(self) -> Any:
        """Tier 3 app-page route (merope/apppage.py), only when config apppage.enabled. Questions go to the Halo
        gate: a yes picks the first option ("reopen it" / "restart it normally")."""
        try:
            from .config import ROOT
            full = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
            cfg = full.get("apppage") or {}
            from . import flags
            if not cfg.get("enabled") or not flags.on(full, "apppage"):
                return None
            from .apppage import AppPages, RouterPort
            return RouterPort(AppPages(cfg, self.data_dir),
                              ask=lambda q, opts: opts[0] if self.confirm(q, {"risk": "external"}) else None)
        except Exception:
            return None

    def _browser(self) -> Any:
        """Tier 3 browser route (merope/own_browser.py): Merope's own Chrome / Edge window, unless config
        browser.mode is "off". The sign-in card goes to the Halo gate: a yes means "done"."""
        try:
            from .config import ROOT
            cfg = json.loads((ROOT / "config.json").read_text(encoding="utf-8")).get("browser") or {}
        except (OSError, ValueError):
            cfg = {}
        try:
            from .own_browser import RouterPort
            if str(cfg.get("mode") or "own").lower() == "off":
                return None
            return RouterPort(cfg, ask=lambda q, opts: opts[0] if self.confirm(q, {"risk": "external"}) else None)
        except Exception:
            return None

    def _connect_motor(self) -> Any:
        if os.environ.get("MEROPE_NO_MOTOR"):
            return None
        try:
            from .rpc.motor_client import MotorClient
            return MotorClient.connect(on_event=self.broadcast)
        except Exception:
            return None

    def _mcp(self) -> Any:
        try:
            from .discovery.autoload import AutoLoader
            return AutoLoader(self.data_dir)
        except Exception:
            return None

    def _ax_driver(self) -> Any:
        if not self.mcp:
            return None
        try:
            from .adapters.munim import MunimDriver
            return MunimDriver(self.mcp, emit=self.broadcast, data_dir=self.data_dir,
                               confirm=lambda text, action: self.confirm(text, {"risk": "external", "action": action}))
        except Exception:
            return None

    # -- adapters (CLAUDE.md §6) ---------------------------------------------------------------------------------
    def ax_action(self, p: dict, dry_run: bool) -> dict:
        """Palette "Run Accessibility Action": one click / fill by control name through munim (Tier 3)."""
        from .adapters import munim
        if not self.ax_driver:
            raise RpcError("the accessibility driver is not available", code=-32601)
        if not self.ax_driver.available():
            if not self.confirm("Add munim-computer-use (Apache-2.0, runs locally) as Merope's accessibility driver?",
                                {"risk": "external", "package": f"{munim.PACKAGE}@{munim.VERSION}"}):
                raise RpcError("not added", code=-32012)
            self.ax_driver.register(self.mcp, approved=True)
        query = {"name": str(p.get("element", ""))}
        value = p.get("value")
        step = {"do": {"ax.set_value": {"query": query, "value": str(value)}} if value not in (None, "")
                else {"ax.invoke": {"query": query}}, "label": f"{'Fill' if value else 'Click'} {query['name']}"}
        segs = self.ax_driver.run({"kind": "ax", "label": step["label"]}, [step], app=str(p.get("app", "")),
                                  dry_run=dry_run)
        return {"ok": True, "badge": munim.BADGE, "segments": segs}

    def record_desktop(self, p: dict, dry_run: bool) -> dict:
        """Palette "Record Desktop Skill": first run starts OpenAdapt, second run stops and proposes the skill."""
        from .adapters import openadapt
        if self.recorder is None:
            name = str(p.get("name") or p.get("text") or "recorded skill")[:60]
            sid = "rec." + "".join(c if c.isalnum() else "_" for c in name.lower()).strip("_")[:40]
            out = self.data_dir / "recordings" / f"{sid}-{uuid.uuid4().hex[:6]}"
            rec = openadapt.Recorder(out)
            res = rec.start(dry_run=dry_run)
            if not dry_run:
                self.recorder = (rec, sid, name)
            self.broadcast("tier.step", {"tier": 3, "step": 0, "of": 0,
                                         "label": "Recording — show me once, run again to stop"})
            return {"recording": not dry_run, "argv": res.argv, "out_dir": res.out_dir}
        rec, sid, name = self.recorder
        self.recorder = None
        res = rec.stop()
        if not res.ok:
            return {"ok": False, "error": res.error or "recording did not finish"}
        data, stats = openadapt.to_skill(res.out_dir, skill_id=sid, name=name, discover=self._discover_fn())
        ask = f"Save '{name}' as a skill? {stats.raw_events} raw events trimmed to {stats.actions} steps"
        if not self.confirm(ask, {"risk": "write", "skill": data}):
            return {"ok": False, "saved": False, "skill": data}
        self.store.save(sk.Skill(data))
        return {"ok": True, "saved": True, "skill_id": sid, "stats": dataclasses.asdict(stats),
                "badge": openadapt.BADGE}

    def _http(self) -> Any:
        try:
            from .synth.api import call_route
            return lambda route, params, **kw: call_route(route, params, data_dir=self.data_dir, **kw)
        except Exception:
            return None

    def _discover_fn(self) -> Any:
        try:
            from .discovery.discover import discover
            return lambda target: discover(target, offline=False)
        except Exception:
            return None

    # -- shell link --------------------------------------------------------------------------------------
    def broadcast(self, method: str, params: dict) -> None:
        msg = json.dumps(make_notification(method, params), ensure_ascii=False)
        with self._clients_lock:
            clients = list(self.clients)
        for c in clients:
            try:
                c.send(msg)
            except Exception:
                with self._clients_lock:
                    self.clients.discard(c)

    def confirm(self, text: str, detail: dict) -> bool:
        """One-click Halo gate; no Shell connected or no answer in time = no."""
        if not self.clients:
            return False
        gid = uuid.uuid4().hex[:10]
        ev, box = threading.Event(), list[bool]()
        self._gates[gid] = (ev, box)
        self.broadcast("gate.confirm_request", {"gate_id": gid, "action": text[:200],
                                                "risk": detail.get("risk", "external"), "detail": detail})
        ev.wait(GATE_TIMEOUT_S)
        self._gates.pop(gid, None)
        return bool(box and box[0])

    # -- methods -----------------------------------------------------------------------------------------
    def palette_actions(self) -> list[dict]:
        acts = []
        for s in self.store.all():
            tiers = [int(r["tier"]) for r in s.routes]
            pal = s.data.get("palette") or {}
            acts.append({"action_id": f"skill:{s.id}", "verb": pal.get("verb") or s.data["name"],
                         "label": s.data.get("summary", ""), "shortcut": pal.get("shortcut"),
                         "tier_badge": min(tiers) if tiers else None, "group": "Skills",
                         "params": {k: {kk: vv for kk, vv in v.items() if kk != "default"}
                                    for k, v in s.params_spec.items()}})
        from . import palette_features
        return acts + BUILTIN_ACTIONS + palette_features.actions(self._config())

    def _config(self) -> dict:
        try:
            from .config import ROOT as CROOT
            return json.loads((CROOT / "config.json").read_text(encoding="utf-8"))
        except (OSError, ValueError, ImportError):
            return {}

    def run_feature(self, action: dict, params: dict) -> dict:
        """Palette actions for the v1.6.x features (merope/palette_features.py). The halo pill gets the human step
        line; the words go to Merope as if typed, so the feature's own tool and every consent card run as usual."""
        from . import palette_features
        step = str(action.get("step") or "")
        if action.get("local"):          # the permission check: the same answer as merope.preflight
            self.broadcast("tier.step", {"tier": action["tier_badge"], "step": 1, "of": 1, "label": step[:80]})
            return {"checks": preflight.run(), "step": step}
        text = palette_features.run_text(action, params)
        if not text:                     # needs the user's words: the shell opens the Ask bar with this typed
            return {"prefill": action.get("prefill", ""), "open": "ask", "step": step}
        self.broadcast("tier.step", {"tier": action["tier_badge"], "step": 1, "of": 1, "label": step[:80]})
        return {**self.send_text(text), "step": step}

    def send_text(self, text: str) -> dict:
        """Text to Merope: the face bus's ask.send when she runs in this process, else the palette inbox."""
        if "ask.send" in self.handlers:
            return self.handlers["ask.send"]({"text": text})
        inbox = self.data_dir / "inbox" / "palette_prompts.jsonl"
        inbox.parent.mkdir(parents=True, exist_ok=True)
        with inbox.open("a", encoding="utf-8") as f:
            f.write(json.dumps({"text": text}) + "\n")
        return {"queued": True}

    def run_skill_async(self, skill_id: str, params: dict, dry_run: bool) -> str:
        task_id = uuid.uuid4().hex[:10]

        def work() -> None:
            try:
                res = self.router.run(self.store.get(skill_id), params, dry_run=dry_run)
                self.broadcast("task.finished", {"task_id": task_id, "ok": res.ok, "tier": res.tier,
                                                 "paused": res.paused, "error": res.error,
                                                 "escalations": res.escalations[-5:]})
            except Exception as e:
                self.broadcast("task.finished", {"task_id": task_id, "ok": False, "error": str(e)})
        threading.Thread(target=work, name=f"task-{task_id}", daemon=True).start()
        return task_id

    def handle(self, method: str, params: dict) -> Any:
        if method in self.handlers:
            try:
                return self.handlers[method](params)
            except (ValueError, KeyError) as e:
                raise RpcError(str(e), code=-32602) from None
        if method == "sys.ping":
            return {"pong": True}
        if method == "preflight.run":
            return preflight.run()
        if method == "palette.list_actions":
            return self.palette_actions()
        if method == "skill.list":
            return [{"id": s.id, "name": s.data["name"], "version": s.version} for s in self.store.all()]
        if method in ("skill.run", "palette.run"):
            aid = params.get("id") or params.get("action_id") or ""
            if aid == "merope.preflight":
                return {"checks": preflight.run()}
            if aid in ("prompt.send", "merope.quick_ask"):
                inbox = self.data_dir / "inbox" / "palette_prompts.jsonl"
                inbox.parent.mkdir(parents=True, exist_ok=True)
                with inbox.open("a", encoding="utf-8") as f:
                    f.write(json.dumps({"text": (params.get("params") or {}).get("text", "")}) + "\n")
                return {"queued": True}
            from .palette_features import BY_ID as FEATURE_ACTIONS
            if aid in FEATURE_ACTIONS:
                return self.run_feature(FEATURE_ACTIONS[aid], params.get("params") or {})
            if aid == "merope.discover":
                target = (params.get("params") or {}).get("target", "") or (params.get("params") or {}).get("text", "")
                if not target:
                    raise RpcError("discovery needs an app or task name", code=-32602)
                try:
                    from .discovery.registry_harvester import quick_search
                    return quick_search(target)          # local cache only, <50 ms (CLAUDE.md §1)
                except ImportError:
                    fn = self._discover_fn()
                    if not fn:
                        raise RpcError("discovery is not installed", code=-32601) from None
                    return fn(target)
            if aid == "merope.whatsapp_link":     # merope/wa_bridge.py; the same QR as Settings > Integrations
                from . import wa_bridge
                b = wa_bridge.get()
                ok, msg = b.link()
                return {"ok": ok, "message": msg, "status": b.status(), "qr_png": b.qr().get("png", "")}
            if aid == "merope.ax_action":
                return self.ax_action(params.get("params") or {}, bool(params.get("dry_run")))
            if aid == "merope.record_desktop":
                return self.record_desktop(params.get("params") or {}, bool(params.get("dry_run")))
            if aid.startswith("skill:"):
                aid = aid[6:]
            return {"task_id": self.run_skill_async(aid, params.get("params") or {}, bool(params.get("dry_run")))}
        if method == "task.abort":
            self.router.abort()
            if self.recorder is not None:          # Esc also ends a live recording, nothing is saved
                self.recorder[0].kill()
                self.recorder = None
            return {"ok": True}
        raise RpcError(f"unknown method {method}", code=-32601)

    def on_notification(self, method: str, params: dict) -> None:
        if method == "gate.confirm_reply":
            w = self._gates.get(str(params.get("gate_id")))
            if w:
                w[1].append(bool(params.get("ok")))
                w[0].set()


def serve(port: int = 0, token: str | None = None, data_dir: Path | None = None,
          on_ready: Any = None, orch: Orchestrator | None = None) -> None:
    """Serve until server.shutdown(). orch: an Orchestrator built by the caller (Merope's in-process one)."""
    from websockets.sync.server import serve as ws_serve

    orch = orch or Orchestrator(data_dir or Path(os.environ.get("MEROPE_DATA_DIR") or ROOT / "data"))

    def handler(ws: Any) -> None:
        authed = token is None
        for raw in ws:
            try:
                msg = json.loads(raw)
            except ValueError:
                continue
            mid, method, params = msg.get("id"), msg.get("method", ""), msg.get("params") or {}
            if method == "sys.hello":
                if params.get("protocol_version", "").split(".")[0] != PROTOCOL_VERSION.split(".")[0]:
                    ws.send(json.dumps(make_error(mid, {"code": -32014, "message": "protocol version mismatch"})))
                    return
                if token is not None and not hmac.compare_digest(str(params.get("token", "")), token):
                    ws.send(json.dumps(make_error(mid, {"code": -32012, "message": "bad token"})))
                    return
                authed = True
                with orch._clients_lock:
                    orch.clients.add(ws)
                ws.send(json.dumps(make_response(mid, {"protocol_version": PROTOCOL_VERSION, "role": "orchestrator",
                                                       "caps": ["router", "preflight", "palette"]
                                                       + (["motor"] if orch.motor else [])
                                                       + (["mcp"] if orch.mcp else [])
                                                       + (["api"] if orch.http else [])
                                                       + (["face"] if "face.hello" in orch.handlers else [])})))
                for fn in list(orch.on_connect):
                    try:
                        fn()
                    except Exception:  # noqa: BLE001
                        pass
                continue
            if not authed:
                ws.send(json.dumps(make_error(mid, {"code": -32012, "message": "say sys.hello first"})))
                return
            if mid is None:
                orch.on_notification(method, params)
                continue
            try:
                ws.send(json.dumps(make_response(mid, orch.handle(method, params)), default=str))
            except RpcError as e:
                ws.send(json.dumps(make_error(mid, e)))
            except Exception as e:
                ws.send(json.dumps(make_error(mid, {"code": -32000, "message": str(e)[:300]})))
        with orch._clients_lock:
            orch.clients.discard(ws)

    with ws_serve(handler, "127.0.0.1", port) as server:
        real_port = server.socket.getsockname()[1]
        print(f"MEROPE_ORCH_READY port={real_port}", flush=True)
        if on_ready:
            on_ready(real_port, server, orch)
        server.serve_forever()


def main() -> None:
    port = int(os.environ.get("MEROPE_ORCH_PORT") or 0)
    serve(port, os.environ.get("MEROPE_RPC_TOKEN"))


if __name__ == "__main__":
    main()
