"""Settings > Models backend: pick a provider preset, edit its base URL / model / effort / API key, Fetch the
model list, Test with a screenshot, Save and use. (A port of the old Tk Models tab, gui._models_tab.)

QML name: the page's `backend`. The current provider follows voice switching ("switch to opus"): App.reload_provider
is wrapped (see watch_provider) so every switch bumps `current` and Config.revision.
"""
import threading
import time
import traceback

from PySide6.QtCore import Property, QObject, Signal, Slot

from .. import accounts
from .. import secrets as _secrets
from ..providers import PRESETS, make_provider, settings_for

CLAUDE_EFFORTS = ["low", "medium", "high", "xhigh", "max"]
OPENAI_EFFORTS = ["minimal", "low", "medium", "high"]
KIND_LABEL = {"openai": "OpenAI-compatible", "anthropic": "Anthropic SDK", "claude_cli": "Claude Code CLI",
              "codex_cli": "Codex CLI"}


def effort_field(s: dict) -> str:
    """Which settings key carries the reasoning effort for this preset ("" = none)."""
    if s["kind"] in ("anthropic", "claude_cli"):
        return "effort"
    if s["kind"] == "openai" and "reasoning_effort" in s:
        return "reasoning_effort"
    return ""


def form_for(cfg: dict, name: str, secrets=_secrets) -> dict:
    """Everything the Models page shows for one preset (port of gui._load_provider)."""
    s = settings_for(cfg, name)
    ef = effort_field(s)
    key_editable = bool(s.get("needs_key")) or s["id"] == "custom"
    try:
        key = secrets.get_key(s["id"]) if key_editable else ""
    except Exception:  # noqa: BLE001
        key = ""
    return {
        "name": name, "kind": s["kind"], "kindLabel": KIND_LABEL.get(s["kind"], s["kind"]), "id": s["id"],
        "note": s.get("note", ""), "baseUrl": s.get("base_url", ""), "baseEditable": s["kind"] == "openai",
        "model": s.get("model", ""), "effort": s.get(ef, "") if ef else "", "effortField": ef,
        "efforts": CLAUDE_EFFORTS if ef == "effort" else OPENAI_EFFORTS if ef else [],
        "key": key, "keyEditable": key_editable, "needsKey": bool(s.get("needs_key")), "hasKey": bool(key),
        "models": [s["model"]] if s.get("model") else [],
        "staticModels": s["kind"] == "claude_cli",
        "hasAccount": accounts.supported(s["kind"]),
    }


def collect(cfg: dict, name: str, form: dict, secrets=_secrets, store_key: bool = True):
    """(name, overrides) from the page's form; stores the API key (DPAPI) when it is editable (gui._collect)."""
    s = settings_for(cfg, name)
    form = dict(form or {})
    over = {"model": str(form.get("model", s.get("model", ""))).strip()}
    if s["kind"] == "openai":
        over["base_url"] = str(form.get("baseUrl", s.get("base_url", ""))).strip()
    ef = effort_field(s)
    if ef and form.get("effort"):
        over[ef] = str(form["effort"])
    if store_key and (s.get("needs_key") or s["id"] == "custom") and "key" in form:
        new = str(form.get("key") or "").strip()
        try:
            if new != (secrets.get_key(s["id"]) or ""):
                secrets.set_key(s["id"], new)
        except Exception:  # noqa: BLE001
            traceback.print_exc()
    return name, over


def temp_cfg(cfg: dict, name: str, over: dict) -> dict:
    prov = dict(cfg.get("providers", {}))
    prov[name] = {**prov.get(name, {}), **over}
    return {**cfg, "providers": prov}


def save_provider(app, name: str, form: dict, secrets=_secrets, reload=True) -> str:
    """Write the overrides, make it the current provider, save config, reload (gui._save_provider)."""
    name, over = collect(app.cfg, name, form, secrets)
    app.cfg.setdefault("providers", {}).setdefault(name, {}).update(over)
    app.cfg["provider"] = name
    app.save_config()
    if reload and hasattr(app, "reload_provider"):
        threading.Thread(target=app.reload_provider, daemon=True, name="reload-provider").start()
    return f"Using {name} · {over['model'] or 'no model set'}"


def current_of(cfg: dict) -> dict:
    name = cfg.get("provider", "Local (Ollama)")
    s = settings_for(cfg, name)
    return {"name": name, "model": s.get("model", ""), "kind": s["kind"]}


def watch_provider(app):
    """Wrap app.reload_provider so voice switching ("use opus") shows on the Models page at once."""
    orig = getattr(app, "reload_provider", None)
    if orig is None or getattr(orig, "_merope_watched", False):
        return

    def reload_provider(*a, **k):
        try:
            return orig(*a, **k)
        finally:
            app.ui(_provider_changed, app)
    reload_provider._merope_watched = True
    app.reload_provider = reload_provider


def _provider_changed(app):
    app.config_bridge.notify("provider")
    b = app.pages._backends.get("models") if getattr(app, "pages", None) else None
    if b is not None:
        b.currentChanged.emit()


class ProvidersBackend(QObject):
    currentChanged = Signal()
    busyChanged = Signal()
    status = Signal(str, str)               # (text, tone: info | success | danger)
    fetched = Signal(str, "QVariantList")   # (preset name, model ids)
    account = Signal(str, "QVariantMap")    # (preset name, accounts.status(...))

    def __init__(self, app, secrets=_secrets, parent=None):
        super().__init__(parent)
        self.app = app
        self.secrets = secrets
        self._busy = ""
        self._seen = current_of(app.cfg)
        app.config_bridge.changed.connect(self._cfg_changed)

    def _cfg_changed(self, key):
        if key.startswith("provider"):
            now = current_of(self.app.cfg)
            if now != self._seen:
                self._seen = now
                self.currentChanged.emit()

    # ---- properties
    def _get_presets(self):
        return list(PRESETS)

    presets = Property("QVariantList", _get_presets, constant=True)

    def _get_current(self):
        return current_of(self.app.cfg)

    current = Property("QVariantMap", _get_current, notify=currentChanged)

    def _get_busy(self):
        return self._busy

    busy = Property(str, _get_busy, notify=busyChanged)   # "", "fetch", "test", "save", "signin" or "signout"

    def _set_busy(self, v):
        self._busy = v
        self.busyChanged.emit()

    # ---- slots
    @Slot(str, result="QVariantMap")
    def load(self, name):
        return form_for(self.app.cfg, name or current_of(self.app.cfg)["name"], self.secrets)

    @Slot(str, "QVariantMap", result=str)
    def save(self, name, form):
        msg = save_provider(self.app, name, dict(form or {}), self.secrets)
        self.app.config_bridge.notify("provider")
        self._seen = current_of(self.app.cfg)
        self.currentChanged.emit()
        self.status.emit(msg, "success")
        return msg

    @Slot(str, "QVariantMap")
    def fetch(self, name, form):
        name, over = collect(self.app.cfg, name, dict(form or {}), self.secrets)
        tmp = temp_cfg(self.app.cfg, name, over)
        self._set_busy("fetch")
        self.status.emit("Fetching models…", "info")

        def run():
            try:
                models = make_provider(tmp, name).list_models()
                msg = (f"{len(models)} models. Pick one, then Save and use." if models
                       else "This provider doesn't list models. Type the model name.")
                self.app.ui(self._done_fetch, name, list(models), msg, "info")
            except Exception as e:  # noqa: BLE001
                self.app.ui(self._done_fetch, name, [], f"Couldn't list models: {_short(e)}", "danger")
        threading.Thread(target=run, daemon=True, name="models-fetch").start()

    def _done_fetch(self, name, models, msg, tone):
        self._set_busy("")
        self.fetched.emit(name, models)
        self.status.emit(msg, tone)

    @Slot(str, "QVariantMap")
    def test(self, name, form):
        """One screenshot turn with the form's settings (gui._test): first-text and total time, or the error."""
        name, over = collect(self.app.cfg, name, dict(form or {}), self.secrets)
        tmp = temp_cfg(self.app.cfg, name, over)
        self._set_busy("test")
        self.status.emit("Testing with a screenshot…", "info")
        guard = getattr(self.app, "capture_guard", None)

        def run():
            from .. import capture
            from ..protocol import system_for
            p = None
            try:
                ctx = guard() if guard else None
                if ctx is not None:
                    with ctx:
                        shot = capture.grab("lean")
                else:
                    shot = capture.grab("lean")
                t0 = time.perf_counter()
                first, out = None, ""
                p = make_provider(tmp, name)
                for piece in p.stream(system_for(p.s.get("coords", "pixels")), [],
                                      "In one short sentence, what's on my screen?", shot.images):
                    first = first or time.perf_counter() - t0
                    out += piece
                total = time.perf_counter() - t0
                said = " ".join(ln.split(":", 1)[-1].strip() for ln in out.splitlines() if ln.strip())[:200]
                msg, tone = f"Works. First words in {first or 0:.1f} s, done in {total:.1f} s. “{said}”", "success"
            except Exception as e:  # noqa: BLE001
                msg, tone = f"That didn't work: {_short(e)}", "danger"
            finally:
                if p is not None:
                    try:
                        p.close()
                    except Exception:  # noqa: BLE001
                        pass
            self.app.ui(self._done_test, msg, tone)
        threading.Thread(target=run, daemon=True, name="models-test").start()

    def _done_test(self, msg, tone):
        self._set_busy("")
        self.status.emit(msg, tone)

    # ---- subscription sign-in (Claude / ChatGPT through their official CLIs, see merope/accounts.py)
    def _kind(self, name):
        return settings_for(self.app.cfg, name)["kind"]

    @Slot(str)
    def checkAccount(self, name):
        kind = self._kind(name)
        if not accounts.supported(kind):
            return
        threading.Thread(target=lambda: self.app.ui(self._emit_account, name, accounts.status(kind)),
                         daemon=True, name="account-status").start()

    def _emit_account(self, name, st):
        self.account.emit(name, st)

    @Slot(str)
    def signIn(self, name):
        kind = self._kind(name)
        if not accounts.supported(kind):
            return
        try:
            if kind == "claude_cli" and hasattr(self.app, "open_login"):
                self.app.open_login(kind)      # the shared sign-in window (paste field, Terminal fallback)
                msg = "Finish signing in in the Sign in to Claude window."
            else:
                msg = accounts.sign_in(kind)
        except Exception as e:  # noqa: BLE001
            self.status.emit(_short(e), "danger")
            return
        self.status.emit(msg, "info")
        self._set_busy("signin")

        def poll():   # up to 10 minutes: covers an npm install plus the browser sign-in
            st = None
            for _ in range(200):
                time.sleep(3)
                st = accounts.status(kind)
                if st["signedIn"]:
                    break
            self.app.ui(self._done_signin, name, kind, st)
        threading.Thread(target=poll, daemon=True, name="account-signin").start()

    def _done_signin(self, name, kind, st):
        self._set_busy("")
        self.account.emit(name, st)
        if st and st["signedIn"]:
            self.status.emit(f"{st['detail']}. Click Save and use to answer with it.", "success")
            if self.app.cfg.get("provider") == name and hasattr(self.app, "reload_provider"):
                threading.Thread(target=self.app.reload_provider, daemon=True, name="reload-provider").start()
        else:
            self.status.emit("The sign-in didn't finish. Click Sign in to try again.", "danger")

    @Slot(str)
    def signOut(self, name):
        kind = self._kind(name)
        if not accounts.supported(kind):
            return
        self._set_busy("signout")

        def run():
            st = accounts.sign_out(kind)
            self.app.ui(self._done_signout, name, st)
        threading.Thread(target=run, daemon=True, name="account-signout").start()

    def _done_signout(self, name, st):
        self._set_busy("")
        if self.app.cfg.get("provider") == name and hasattr(self.app, "reload_provider"):
            threading.Thread(target=self.app.reload_provider, daemon=True, name="reload-provider").start()
        self.account.emit(name, st)
        self.status.emit("Signed out." if not st["signedIn"] else "Couldn't sign out.",
                         "info" if not st["signedIn"] else "danger")


def _short(e) -> str:
    s = str(e).strip().replace("\n", " ")
    return (s[:220] + "…") if len(s) > 220 else (s or e.__class__.__name__)
