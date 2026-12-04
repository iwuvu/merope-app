"""The box's own settings (/etc/merope-box/box.json, written by the install script) and the pairing token.

Only the SHA-256 of the pairing token is kept on the box (state_dir/token.sha256). `pair` makes a new token and
prints the pairing code once: "<token>.<first 16 hex of the TLS certificate's SHA-256>", so Merope can check it is
talking to this box before it trusts the certificate. `unpair` (from Merope) replaces the hash with one of a random
token nobody has: the old token stops working at once and a new `pair` is needed.
"""
from __future__ import annotations

import hashlib
import hmac
import ipaddress
import json
import os
import secrets
import ssl
from pathlib import Path

DEFAULTS = {
    "name": "linux-box",
    "bind": "0.0.0.0",              # the install script writes the LAN address here
    "api_port": 8765,
    "vnc_web_port": 6080,           # websockify + noVNC, TLS, LAN only
    "vnc_port": 5977,               # x11vnc, 127.0.0.1 only
    "internal_port": 8766,          # 127.0.0.1 only: the hand-off tool inside a job calls it
    "cdp_port": 9222,               # Chrome's DevTools, 127.0.0.1 only
    "display": ":77",
    "screen": "1440x900x24",
    "allow": ["192.168.0.0/16", "10.0.0.0/8", "172.16.0.0/12"],   # LAN subnets allowed to call
    "state_dir": "/var/lib/merope-box",
    "tls_cert": "/etc/merope-box/tls/cert.pem",
    "tls_key": "/etc/merope-box/tls/key.pem",
    "claude": ["claude"],           # argv prefix of the Claude Code CLI
    "python": "python3",
    "chrome": "",                   # empty: found by desktop.find_chrome
    "novnc_web": "/usr/share/novnc",
    "lease_s": 60,
    "max_jobs": 2,
    "handoff_timeout_s": 1800,
    "test": False,
}


def load(path: str | os.PathLike | None, **over) -> dict:
    cfg = dict(DEFAULTS)
    if path:
        try:
            cfg.update(json.loads(Path(path).read_text(encoding="utf-8")))
        except FileNotFoundError:
            pass
    cfg.update({k: v for k, v in over.items() if v is not None})
    if isinstance(cfg.get("claude"), str):
        cfg["claude"] = [cfg["claude"]]
    return cfg


def state(cfg: dict) -> Path:
    p = Path(cfg["state_dir"])
    p.mkdir(parents=True, exist_ok=True)
    return p


# ------------------------------------------------------------------------------------------------ token
def _hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def token_file(cfg: dict) -> Path:
    return state(cfg) / "token.sha256"


def new_token(cfg: dict) -> str:
    """A fresh pairing token; only its hash is written. Returns the token (show it once, never store it)."""
    tok = secrets.token_urlsafe(24)
    _write_private(token_file(cfg), _hash(tok))
    return tok


def unpair(cfg: dict) -> None:
    """Forget the paired token: the hash of a random token nobody knows."""
    _write_private(token_file(cfg), _hash(secrets.token_urlsafe(32)))


def check_token(cfg: dict, presented: str) -> bool:
    try:
        want = token_file(cfg).read_text(encoding="utf-8").strip()
    except OSError:
        return False
    return bool(presented) and bool(want) and hmac.compare_digest(_hash(presented), want)


def _write_private(path: Path, text: str) -> None:
    tmp = path.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, path)


# ------------------------------------------------------------------------------------------------ TLS
def fingerprint(cert_path: str) -> str:
    """SHA-256 of the certificate (DER), lower-case hex."""
    pem = Path(cert_path).read_text(encoding="ascii")
    return hashlib.sha256(ssl.PEM_cert_to_DER_cert(pem)).hexdigest()


def pairing_code(cfg: dict, token: str) -> str:
    try:
        fp = fingerprint(cfg["tls_cert"])[:16]
    except OSError:
        fp = ""
    return f"{token}.{fp}" if fp else token


def server_context(cfg: dict) -> ssl.SSLContext | None:
    if not cfg.get("tls_cert") or not Path(cfg["tls_cert"]).exists():
        return None
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.load_cert_chain(cfg["tls_cert"], cfg["tls_key"])
    return ctx


# ------------------------------------------------------------------------------------------------ LAN
def lan_ok(cfg: dict, addr: str) -> bool:
    """Loopback or one of the allowed LAN subnets; anything else is refused before the token is even read."""
    try:
        ip = ipaddress.ip_address(addr.split("%")[0])
    except ValueError:
        return False
    if getattr(ip, "ipv4_mapped", None):
        ip = ip.ipv4_mapped
    if ip.is_loopback:
        return True
    for net in cfg.get("allow") or []:
        try:
            if ip in ipaddress.ip_network(net, strict=False):
                return True
        except ValueError:
            continue
    return False
