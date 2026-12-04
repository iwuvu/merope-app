"""The box's screen: Xvfb, a window manager, Chrome with a persistent profile, x11vnc and websockify + noVNC.

All five run as children of the box agent (one systemd unit, one user) and are restarted if they exit:

    Xvfb :77 -screen 0 1440x900x24 -nolisten tcp          the display (no TCP)
    openbox                                               a small window manager
    chrome --user-data-dir=<state>/chrome-profile         sign-ins stay in the box; DevTools on 127.0.0.1 only
           --remote-debugging-address=127.0.0.1 --remote-debugging-port=9222
    x11vnc -localhost -rfbport 5977 -rfbauth <file>        the screen, localhost only, with a password
    websockify --ssl-only --cert --key --web /usr/share/novnc <lan>:6080 127.0.0.1:5977
                                                          noVNC over TLS for Merope's viewer (LAN only)

The VNC password is random (8 characters, the VNC limit), kept in state_dir/vnc.pass (0600) and handed to Merope
only over the authenticated API (GET /screen); unpair makes a new one.
"""
from __future__ import annotations

import glob
import os
import secrets
import shutil
import string
import subprocess
import threading
import time
from pathlib import Path

RESTART_S = 3.0


def find_chrome(cfg: dict) -> str:
    if cfg.get("chrome"):
        return cfg["chrome"]
    for name in ("google-chrome-stable", "google-chrome", "chromium", "chromium-browser"):
        p = shutil.which(name)
        if p:
            return p
    home = Path(cfg["state_dir"]) / "home"
    hits = sorted(glob.glob(str(home / ".cache/ms-playwright/chromium-*/chrome-linux*/chrome")))
    return hits[-1] if hits else ""


class Desktop:
    def __init__(self, cfg: dict, popen=subprocess.Popen):
        self.cfg = cfg
        self.popen = popen
        self.state = Path(cfg["state_dir"])
        self.procs: dict[str, subprocess.Popen] = {}
        self.started: dict[str, float] = {}
        self._stop = threading.Event()
        self.pass_file = self.state / "vnc.pass"
        self.auth_file = self.state / "vnc.auth"

    # ------------------------------------------------------------------ the parts
    def commands(self) -> dict[str, list[str]]:
        c = self.cfg
        prof = self.state / "chrome-profile"
        prof.mkdir(parents=True, exist_ok=True)
        cmds = {
            "xvfb": ["Xvfb", c["display"], "-screen", "0", c["screen"], "-nolisten", "tcp"],
            "wm": ["openbox"],
            "vnc": ["x11vnc", "-display", c["display"], "-localhost", "-rfbport", str(c["vnc_port"]), "-rfbauth",
                    str(self.auth_file), "-forever", "-shared", "-noxdamage", "-quiet"],
            "novnc": ["websockify", "--ssl-only", "--cert", c["tls_cert"], "--key", c["tls_key"], "--web",
                      c["novnc_web"], f"{c['bind']}:{c['vnc_web_port']}", f"127.0.0.1:{c['vnc_port']}"],
        }
        chrome = find_chrome(c)
        if chrome:
            cmds["chrome"] = [chrome, f"--user-data-dir={prof}", "--remote-debugging-address=127.0.0.1",
                              f"--remote-debugging-port={c['cdp_port']}", "--no-first-run",
                              "--no-default-browser-check", "--start-maximized", "--password-store=basic"]
        return cmds

    def _env(self):
        env = dict(os.environ)
        env["DISPLAY"] = self.cfg["display"]
        return env

    def start(self):
        if self.cfg.get("test"):
            return self
        self.ensure_password()
        threading.Thread(target=self._supervise, daemon=True, name="box-desktop").start()
        return self

    def _supervise(self):
        order = ["xvfb", "wm", "chrome", "vnc", "novnc"]
        while not self._stop.is_set():
            cmds = self.commands()
            for name in order:
                if name not in cmds:
                    continue
                p = self.procs.get(name)
                if p is None or p.poll() is not None:
                    if p is not None and time.monotonic() - self.started.get(name, 0) < RESTART_S:
                        continue
                    try:
                        self.procs[name] = self.popen(cmds[name], env=self._env(), stdin=subprocess.DEVNULL,
                                                      stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                                      start_new_session=True)
                        self.started[name] = time.monotonic()
                    except OSError as e:
                        print(f"[box] can't start {name}: {e}", flush=True)
                    if name == "xvfb":
                        time.sleep(0.8)
            self._stop.wait(2.0)

    def stop(self):
        self._stop.set()
        for p in self.procs.values():
            try:
                p.terminate()
            except OSError:
                pass

    # ------------------------------------------------------------------ the viewer's password
    def ensure_password(self):
        if not self.pass_file.exists() or not self.auth_file.exists():
            self.rotate_vnc_password()

    def rotate_vnc_password(self):
        if self.cfg.get("test"):
            return
        pw = "".join(secrets.choice(string.ascii_letters + string.digits) for _ in range(8))
        fd = os.open(self.pass_file, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(pw)
        subprocess.run(["x11vnc", "-storepasswd", pw, str(self.auth_file)], capture_output=True, timeout=20)
        try:
            os.chmod(self.auth_file, 0o600)
        except OSError:
            pass
        p = self.procs.get("vnc")
        if p is not None and p.poll() is None:
            p.terminate()          # the supervisor restarts it with the new password

    # ------------------------------------------------------------------ status
    def status(self) -> dict:
        alive = {n: (p.poll() is None) for n, p in self.procs.items()}
        return {"display": alive.get("xvfb", False), "window_manager": alive.get("wm", False),
                "chrome": alive.get("chrome", False), "vnc": alive.get("vnc", False) and alive.get("novnc", False),
                "chrome_found": bool(find_chrome(self.cfg)), "claude": bool(shutil.which(self.cfg["claude"][0])),
                "claude_signed_in": claude_signed_in(self.cfg)}

    def screen(self) -> dict:
        st = self.status()
        try:
            pw = self.pass_file.read_text().strip()
        except OSError:
            pw = ""
        return {"ready": bool(st["vnc"] and pw), "port": int(self.cfg["vnc_web_port"]), "password": pw,
                "path": "websockify"}


def claude_signed_in(cfg: dict) -> bool:
    """A best guess without running the CLI: its credentials file exists in the box user's home."""
    home = Path(os.environ.get("HOME") or (Path(cfg["state_dir"]) / "home"))
    return (home / ".claude" / ".credentials.json").exists() or (home / ".claude.json").exists()
