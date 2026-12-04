"""Talks to the effects process (merope.fx): JSON commands on its stdin, JSON events back on its stdout."""
import collections
import json
import subprocess
import sys
import threading
import time

from .config import ROOT
from .oshelp import NO_WINDOW

QUIT_MARK = "[fx] quitting"     # the overlay prints this when it leaves on purpose (fx.QUIT_MARK)

STARLIGHT = "#9DB8FF"  # Merope's brand colour (merope/brand.py); overlay.color in config.json overrides it
FX_LOG = ROOT / "data" / "merope-fx.log"   # the overlay's own trace log (merope/fx.py TRACE_LOG)
STDERR_TAIL = 40      # lines of the overlay's stderr kept for the crash note
BACKOFF_CAP_S = 30.0
STABLE_S = 60.0       # a run this long resets the backoff


def restart_delay(attempt: int, base: float = 1.0, cap: float = BACKOFF_CAP_S) -> float:
    """Wait before restarting a crashed overlay: 1, 2, 4, 8, 16, 30, 30 ... seconds (attempt counts from 0)."""
    return min(cap, base * 2 ** max(0, min(int(attempt), 16)))


class FxClient:
    def __init__(self, color=STARLIGHT, clear_after_s=12, pen_sounds=True, on_event=None, popen=None,
                 sleep=time.sleep):
        self._lock = threading.Lock()
        self.on_event = on_event
        self._last_config = {}
        self._popen = popen or self._popen_fx
        self._sleep = sleep
        self._closing = False
        self._retired = set()     # processes we asked to quit (restart / close): their exit is not a crash
        self._attempt = 0         # crash restarts in a row (backoff)
        self.restarts = 0
        self.proc = self._spawn()
        self.config(color=color, clear_after_s=clear_after_s, pen_sounds=pen_sounds)

    @staticmethod
    def _popen_fx():
        # on a Mac through Merope.app's host, so the overlay has her identity for macOS privacy (mac_identity)
        from .mac_identity import python_cmd
        return subprocess.Popen(python_cmd() + ["-m", "merope.fx"], cwd=ROOT, stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8",
                                errors="replace", creationflags=NO_WINDOW)

    def _spawn(self):
        proc = self._popen()
        proc._fx_t0 = time.monotonic()
        proc._fx_tail = collections.deque(maxlen=STDERR_TAIL)
        err = threading.Thread(target=self._drain_stderr, args=(proc,), daemon=True)
        err.start()
        threading.Thread(target=self._read_events, args=(proc, err), daemon=True).start()
        return proc

    def _drain_stderr(self, proc):
        """Keep reading the overlay's stderr (so it can never fill and block it): last lines kept for a crash
        note, each line passed on to our own stderr as before."""
        if getattr(proc, "stderr", None) is None:
            return
        try:
            for line in proc.stderr:
                proc._fx_tail.append(line.rstrip("\n"))
                try:
                    sys.stderr.write(line)
                except (OSError, ValueError, AttributeError):
                    pass
        except (OSError, ValueError):
            pass

    def _exited(self, proc, err_thread=None):
        """The overlay's stdout closed: wait for it, and when it wasn't asked to leave, log it and start a new one
        after a backoff (1 s, 2 s, 4 s ... 30 s; back to 1 s after a run of 60 s or more)."""
        try:
            code = proc.wait()
        except Exception:  # noqa: BLE001
            code = None
        if self._closing or proc in self._retired or proc is not self.proc:
            self._retired.discard(proc)
            return
        if err_thread is not None:
            err_thread.join(1.0)
        if self._closing:
            return
        if code == 0 and any(QUIT_MARK in line for line in getattr(proc, "_fx_tail", [])):
            self._log_line("fxclient: overlay quit on purpose (code 0); not restarting")
            return
        ran = time.monotonic() - getattr(proc, "_fx_t0", time.monotonic())
        if ran >= STABLE_S:
            self._attempt = 0
        delay = restart_delay(self._attempt)
        self._attempt += 1
        self._log_crash(code, ran, list(getattr(proc, "_fx_tail", [])), delay)
        self._sleep(delay)
        with self._lock:
            if self._closing or proc is not self.proc:
                return
            self.proc = self._spawn()
            self.restarts += 1
        if self._last_config:
            self.config(**self._last_config)

    def begin_shutdown(self):
        """Main is quitting: from now on an overlay exit is never a crash to restart."""
        self._closing = True

    @staticmethod
    def _log_line(text):
        try:
            FX_LOG.parent.mkdir(parents=True, exist_ok=True)
            with open(FX_LOG, "a", encoding="utf-8") as f:
                f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + text + chr(10))
        except OSError:
            pass

    @staticmethod
    def _log_crash(code, ran, tail, delay):
        try:
            FX_LOG.parent.mkdir(parents=True, exist_ok=True)
            with open(FX_LOG, "a", encoding="utf-8") as f:
                f.write(time.strftime("%Y-%m-%d %H:%M:%S ")
                        + f"fxclient: overlay exited unexpectedly (code {code}) after {ran:.1f}s; "
                        f"restarting in {delay:g}s\n")
                for line in tail:
                    f.write(f"    stderr| {line}\n")
        except OSError:
            pass
        print(f"[fx] overlay exited (code {code}); restarting in {delay:g}s", file=sys.stderr, flush=True)

    def restart(self):
        """Stop the overlay process (if it still runs) and start a fresh one with the last config."""
        old = self.proc
        self._retired.add(old)
        with self._lock:
            try:
                if old.poll() is None:
                    old.stdin.write(json.dumps({"op": "quit"}) + "\n")
                    old.stdin.flush()
            except OSError:
                pass
        try:
            old.wait(2)
        except subprocess.TimeoutExpired:
            old.kill()
        with self._lock:
            self.proc = self._spawn()
        if self._last_config:
            self.config(**self._last_config)

    def send(self, **cmd):
        """Generic command for plugins, e.g. send(op="earcon", name="agent-done")."""
        self._send(**cmd)

    def _read_events(self, proc=None, err_thread=None):
        proc = proc or self.proc
        try:
            for line in proc.stdout:
                try:
                    ev = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if self.on_event:
                    try:
                        self.on_event(ev)
                    except Exception as e:  # noqa: BLE001
                        print(f"[fx] event handler: {e}", flush=True)
        except (OSError, ValueError):
            pass
        self._exited(proc, err_thread)

    def _send(self, **cmd):
        with self._lock:
            if self.proc.poll() is not None:
                return
            try:
                self.proc.stdin.write(json.dumps(cmd) + "\n")
                self.proc.stdin.flush()
            except OSError:
                pass

    def config(self, **kw):
        self._last_config.update(kw)
        self._send(op="config", **kw)

    def set_monitor(self, left, top, w, h):
        self._send(op="monitor", left=left, top=top, w=w, h=h)

    def draw(self, mark: dict):
        self._send(op="draw", mark=mark)

    def clear(self):
        self._send(op="clear")

    def figure(self, preset: str | None = None, parts: list | None = None, x=None, y=None, w=None, h=None,
               title: str = "", style: str = "studio", **extra):
        """3D figure mark (merope/fx3d.py) on the 0-1000 grid: a preset ("atom", "solar", "molecule") and/or
        parts [{shape, pos, size, rot, color, label, motion}]. x, y = top-left; omitted = a square on the right."""
        m = {"type": "figure", "style": style}
        for k, v in (("preset", preset), ("parts", parts), ("x", x), ("y", y), ("w", w), ("h", h), ("title", title)):
            if v not in (None, ""):
                m[k] = v
        m.update(extra)
        self.draw(m)

    def scroll_follow(self, on: bool = True):
        """Marks ride the page they were drawn on while it scrolls (overlay.scroll_follow, default on)."""
        self.config(scroll_follow=bool(on))

    def multi_color(self, on: bool = True):
        """One colour per pointed-at target in a turn (overlay.multi_color, default on)."""
        self.config(multi_color=bool(on))

    def state(self, s: str, label: str = ""):
        self._send(op="state", state=s, label=label)

    def level(self, v: float):
        self._send(op="level", v=round(float(v), 4))

    def say(self, text: str):
        self._send(op="say", text=text)

    def card(self, q: str, a: str):
        self._send(op="card", q=q, a=a)

    def earcon(self, name: str):
        self._send(op="earcon", name=name)

    def act(self, on: bool | None = None, kind: str | None = None, dur: float | None = None):
        """The buddy's cursor form (merope/fx_cursor.py): on=True/False around a drive or macro run,
        kind="click" (press + ripple) or "type" (caret for about dur seconds) per step."""
        cmd = {k: v for k, v in (("on", on), ("kind", kind), ("dur", dur)) if v is not None}
        self._send(op="act", **cmd)

    def halo(self, on: bool, rect=None, label: str = "", step: int = 0):
        """The control halo round the window she drives (rect = physical x, y, w, h; None = the cursor's screen)."""
        from .takeover import halo_cmd
        self._send(**halo_cmd(on, rect, label, step))

    def cursor_say(self, text: str):
        """A short line beside the cursor (callers throttle: takeover.CursorTalk)."""
        self._send(op="cursor_say", text=str(text or "")[:40])

    def dictation_live(self, text: str):
        """Dictation's live transcript chip beside the cursor ("" fades it)."""
        self._send(op="dictation_live", text=str(text or "")[-200:])

    def ptt(self, down: bool):
        self._send(op="ptt", down=bool(down))

    def job(self, id: str, title: str = "", state: str = "Working", detail: str | None = None,  # noqa: A002
            agent: dict | None = None):
        """state: Queued, Working, NeedsYou, Done, Failed or Stopped. agent: {key, name, color, role} (optional):
        the dock card shows a star in agent["color"] next to the name and uses the colour as its accent."""
        cmd = dict(op="job", id=id, title=title, state=state, detail=detail)
        if agent:
            cmd["agent"] = agent
        self._send(**cmd)

    def job_remove(self, id: str):  # noqa: A002
        self._send(op="job_remove", id=id)

    def hop(self):
        self._send(op="hop")

    def close(self):
        """Quit the overlay process; if it doesn't leave within 2 s, kill it and its launcher so no window stays."""
        self._closing = True
        self._retired.add(self.proc)
        self._send(op="quit")
        try:
            self.proc.wait(2)
        except subprocess.TimeoutExpired:
            try:
                from .restart import kill_tree
                import psutil
                kill_tree([psutil.Process(self.proc.pid)], wait=2)
            except Exception:  # noqa: BLE001
                self.proc.kill()
        except Exception:  # noqa: BLE001
            pass
