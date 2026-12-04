"""Local speech-to-text with faster-whisper. Tries the GPU, falls back to CPU.

macOS: ctranslate2 has no CUDA (and no Metal) build there, so "auto" goes straight to the CPU with int8
(Apple Silicon runs "small" comfortably faster than real time); device "cuda" is ignored."""
import os
import sys
from pathlib import Path

import numpy as np


# The CPU model when the device is "auto": large-v3-turbo is too slow on a CPU, so a Mac (always CPU, int8) and a
# PC without a working GPU load "small". This is the intended Mac model; the Mac setup (scripts/setup_mac.sh)
# pre-downloads first_model(...) so the app never fetches another ~480 MB on its first start.
CPU_AUTO_MODEL = "small"


def device_attempts(model: str, device: str = "auto", sys_platform: str | None = None) -> list:
    """[(model, device, compute_type)] to try in order for this OS. Pure (tests)."""
    mac = (sys_platform or sys.platform) == "darwin"
    attempts = []
    if device in ("auto", "cuda") and not mac:
        attempts.append((model, "cuda", "float16"))
    if device in ("auto", "cpu") or (mac and device == "cuda"):
        attempts.append((CPU_AUTO_MODEL if device != "cpu" else model, "cpu", "int8"))
    return attempts


def first_model(stt_cfg: dict | None, sys_platform: str | None = None) -> str:
    """The model the app loads first with this config: what a setup script must pre-download. Pure (tests)."""
    cfg = stt_cfg or {}
    attempts = device_attempts(cfg.get("model", "large-v3-turbo"), cfg.get("device", "auto"), sys_platform)
    return attempts[0][0] if attempts else cfg.get("model", "large-v3-turbo")


def _add_cuda_dll_dirs():
    if not hasattr(os, "add_dll_directory"):   # not Windows: nothing to add
        return
    # pip's nvidia-cublas-cu12 / nvidia-cudnn-cu12 put DLLs here; ctranslate2 needs them on the path.
    base = Path(sys.prefix) / "Lib" / "site-packages" / "nvidia"
    for sub in ("cublas", "cudnn"):
        d = base / sub / "bin"
        if d.is_dir():
            os.add_dll_directory(str(d))
            os.environ["PATH"] = str(d) + os.pathsep + os.environ.get("PATH", "")


class Transcriber:
    def __init__(self, model: str = "large-v3-turbo", device: str = "auto", language: str | None = None):
        from faster_whisper import WhisperModel

        _add_cuda_dll_dirs()
        self.language = language
        self.model = None
        attempts = device_attempts(model, device)
        last = None
        for name, dev, ctype in attempts:
            try:
                m = WhisperModel(name, device=dev, compute_type=ctype)
                # a tiny warm-up run surfaces missing CUDA kernels/DLLs now, not mid-conversation
                list(m.transcribe(np.zeros(16000, dtype=np.float32), language="en")[0])
                self.model, self.desc = m, f"{name} on {dev} ({ctype})"
                break
            except Exception as e:  # noqa: BLE001
                last = e
                print(f"[stt] [MER-E0201] {name} on {dev} failed: {e}", flush=True)
        if self.model is None:
            print(f"[stt] [MER-E0202] no speech-to-text backend worked: {last}", flush=True)
            raise RuntimeError(f"no speech-to-text backend worked: {last}")

    def transcribe(self, audio: np.ndarray, initial_prompt: str | None = None) -> str:
        """initial_prompt: custom words/names to bias recognition (dictation word list)."""
        if audio.size < 16000 * 0.3:
            return ""
        segments, _ = self.model.transcribe(audio, language=self.language, vad_filter=True, beam_size=1,
                                            initial_prompt=initial_prompt or None)
        return " ".join(s.text.strip() for s in segments).strip()
