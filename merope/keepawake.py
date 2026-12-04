"""Keep the computer awake while a routine job runs (HeyClicky's RoutineKeepAwake), then let it sleep again.

    with keepawake.hold("routine: Morning news"):
        run the job

Windows: SetThreadExecutionState(ES_SYSTEM_REQUIRED | ES_CONTINUOUS) on the calling thread, cleared with
ES_CONTINUOUS when the hold ends. The request belongs to that thread, so enter and leave the hold on the thread that
runs the job (jobs.JobManager._run_safe does). The display may still turn off; only system sleep is held off.
macOS: `caffeinate -i -w <Merope's pid>` (an idle-sleep assertion that also ends by itself if Merope dies), stopped
when the hold ends. Elsewhere: nothing.
"""
import os
import subprocess
import sys
import threading

ES_CONTINUOUS = 0x80000000
ES_SYSTEM_REQUIRED = 0x00000001


class Hold:
    def __init__(self, reason: str = "", platform: str | None = None, kernel32=None, popen=None):
        self.reason = reason
        self.platform = platform or sys.platform
        self._kernel32 = kernel32
        self._popen = popen or subprocess.Popen
        self._proc = None
        self._thread = None
        self.active = False

    def _k32(self):
        if self._kernel32 is None:
            import ctypes
            self._kernel32 = ctypes.windll.kernel32
        return self._kernel32

    def __enter__(self):
        try:
            if self.platform == "win32":
                self._thread = threading.get_ident()
                self.active = bool(self._k32().SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED))
            elif self.platform == "darwin":
                self._proc = self._popen(["caffeinate", "-i", "-w", str(os.getpid())],
                                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                         stdin=subprocess.DEVNULL)
                self.active = True
        except Exception as e:  # noqa: BLE001 - staying awake is a nicety, never a reason to fail the job
            print(f"[keepawake] couldn't hold sleep off: {type(e).__name__}: {e}", flush=True)
            self.active = False
        return self

    def __exit__(self, *exc):
        try:
            if self.platform == "win32" and self.active:
                self._k32().SetThreadExecutionState(ES_CONTINUOUS)
            elif self._proc is not None:
                self._proc.terminate()
                try:
                    self._proc.wait(timeout=2)
                except Exception:  # noqa: BLE001
                    self._proc.kill()
        except Exception as e:  # noqa: BLE001
            print(f"[keepawake] couldn't release: {type(e).__name__}: {e}", flush=True)
        self.active = False
        self._proc = None
        return False


def hold(reason: str = "") -> Hold:
    return Hold(reason)
