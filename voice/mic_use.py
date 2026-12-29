"""Is another app using the microphone right now (a Meet / Zoom / Teams call)? Windows keeps this in the registry for its
own microphone icon: "last used, stopped at" is 0 while an app has the mic open. Only app names and times are read,
never any sound."""
from __future__ import annotations

import os
import sys
import threading
import time

KEY = r"Software\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore\microphone"
_NAMES = {"msedge": "Edge", "ms-teams": "Teams", "msteams": "Teams", "obs64": "OBS", "chrome": "Chrome"}


def _entries():
    """[(registry name, start, stop)] of every app that ever used the mic. Times are Windows FILETIMEs."""
    import winreg as R

    def read(parent, path):
        try:
            with R.OpenKey(parent, path) as k:
                names = [R.EnumKey(k, i) for i in range(R.QueryInfoKey(k)[0])]
                for n in names:
                    if n == "NonPackaged":
                        yield from read(k, n)
                        continue
                    try:
                        with R.OpenKey(k, n) as a:
                            yield n, R.QueryValueEx(a, "LastUsedTimeStart")[0], R.QueryValueEx(a, "LastUsedTimeStop")[0]
                    except OSError:
                        pass
        except OSError:
            pass
    return list(read(R.HKEY_CURRENT_USER, KEY))


def _boot_filetime() -> int:
    import ctypes
    ctypes.windll.kernel32.GetTickCount64.restype = ctypes.c_uint64
    up = ctypes.windll.kernel32.GetTickCount64() / 1000
    return int((time.time() - up + 11644473600) * 1e7)


def friendly(name: str) -> str:
    stem = name.split("#")[-1].split("_")[0]
    stem = stem[:-4] if stem.lower().endswith(".exe") else stem.split(".")[-1]
    return _NAMES.get(stem.lower(), stem[:1].upper() + stem[1:])


def others(entries=None, boot=None, own=None) -> list[str]:
    """Names of the other apps that have the mic open. An entry left open by a crash before the last start of
    Windows does not count."""
    try:
        entries = _entries() if entries is None else entries
        boot = _boot_filetime() if boot is None else boot
        own = own or {os.path.normcase(p) for p in (sys.executable, getattr(sys, "_base_executable", None)) if p}
        return [friendly(n) for n, start, stop in entries
                if start and not stop and start > boot and os.path.normcase(n.replace("#", "\\")) not in own]
    except Exception:                                    # not Windows / no rights: we simply cannot tell
        return []


class MicWatch(threading.Thread):
    """Calls on_change(app name | None) when another app starts / stops using the mic. ~0.1 ms every 2 s."""

    def __init__(self, on_change, look=others, every: float = 2.0, calm: int = 2):
        super().__init__(name="mic-watch", daemon=True)
        self.on_change, self.look, self.every, self.calm = on_change, look, every, calm
        self.app: str | None = None
        self._free = 0
        self._quit = threading.Event()

    def step(self) -> None:
        found = self.look()
        if found:
            self._free = 0
            if self.app is None:
                self.app = found[0]
                self.on_change(self.app)
        elif self.app is not None:
            self._free += 1
            if self._free >= self.calm:                  # really over, not just switching microphones
                self.app, self._free = None, 0
                self.on_change(None)

    def run(self):
        while not self._quit.wait(self.every):
            try:
                self.step()
            except Exception:
                pass

    def stop(self):
        self._quit.set()
