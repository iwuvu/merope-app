"""API keys encrypted with Windows DPAPI (readable only by your Windows account), like HeyClicky's auth.bin.

macOS: the login Keychain through the `keyring` package (one generic password per provider, service "Merope"),
same get_key / set_key API. A Mac starts fresh: nothing is migrated from a Windows secrets.bin.
"""
import ctypes
import ctypes.wintypes as wt
import json
import os
import sys

from .config import ROOT

PATH = ROOT / "secrets.bin"

ENV_FALLBACK = {
    "openai": "OPENAI_API_KEY",
    "anthropic": "ANTHROPIC_API_KEY",
    "gemini": "GEMINI_API_KEY",
    "openrouter": "OPENROUTER_API_KEY",
}


class _Blob(ctypes.Structure):
    _fields_ = [("cbData", wt.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]


def _crypt(data: bytes, protect: bool) -> bytes:
    crypt32, kernel32 = ctypes.windll.crypt32, ctypes.windll.kernel32
    buf = ctypes.create_string_buffer(data, len(data))
    inp = _Blob(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
    out = _Blob()
    fn = crypt32.CryptProtectData if protect else crypt32.CryptUnprotectData
    ok = fn(ctypes.byref(inp), None, None, None, None, 0x1, ctypes.byref(out))  # CRYPTPROTECT_UI_FORBIDDEN
    if not ok:
        raise OSError("DPAPI call failed")
    try:
        return ctypes.string_at(out.pbData, out.cbData)
    finally:
        kernel32.LocalFree(out.pbData)


KEYCHAIN_SERVICE = "Merope"


def backend_name(sys_platform: str | None = None) -> str:
    """"dpapi" (Windows) or "keychain" (macOS, the keyring package)."""
    return "keychain" if (sys_platform or sys.platform) == "darwin" else "dpapi"


def _keyring():
    import keyring
    return keyring


def _load() -> dict:
    if not PATH.exists():
        return {}
    try:
        return json.loads(_crypt(PATH.read_bytes(), protect=False).decode())
    except Exception:  # noqa: BLE001
        return {}


def get_key(provider_id: str) -> str:
    if backend_name() == "keychain":
        try:
            key = _keyring().get_password(KEYCHAIN_SERVICE, provider_id) or ""
        except Exception as e:  # noqa: BLE001 - no keyring / a locked keychain: fall back to the environment
            print(f"[secrets] keychain read failed: {e}", flush=True)
            key = ""
        if not key and provider_id in ENV_FALLBACK:
            key = os.environ.get(ENV_FALLBACK[provider_id], "")
        return key
    key = _load().get(provider_id, "")
    if not key and provider_id in ENV_FALLBACK:
        key = os.environ.get(ENV_FALLBACK[provider_id], "")
    return key


def set_key(provider_id: str, key: str):
    if backend_name() == "keychain":
        kr = _keyring()
        if key:
            kr.set_password(KEYCHAIN_SERVICE, provider_id, key)
        else:
            try:
                kr.delete_password(KEYCHAIN_SERVICE, provider_id)
            except Exception:  # noqa: BLE001 - keyring.errors.PasswordDeleteError: there was none
                pass
        return
    data = _load()
    if key:
        data[provider_id] = key
    else:
        data.pop(provider_id, None)
    PATH.write_bytes(_crypt(json.dumps(data).encode(), protect=True))
