"""Read-only hardware scan using only the stdlib + ctypes (no psutil, no WMI, no subprocess)."""
from __future__ import annotations

import ctypes
import os
import platform
import shutil
from ctypes import wintypes

_GB = 1024 ** 3


class _MEM(ctypes.Structure):
    _fields_ = [("dwLength", wintypes.DWORD), ("dwMemoryLoad", wintypes.DWORD),
                ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]


class _PWR(ctypes.Structure):
    _fields_ = [("ACLineStatus", ctypes.c_ubyte), ("BatteryFlag", ctypes.c_ubyte),
                ("BatteryLifePercent", ctypes.c_ubyte), ("SystemStatusFlag", ctypes.c_ubyte),
                ("BatteryLifeTime", wintypes.DWORD), ("BatteryFullLifeTime", wintypes.DWORD)]


def _cpu_name() -> str:
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as k:
            return winreg.QueryValueEx(k, "ProcessorNameString")[0].strip()
    except Exception:
        return platform.processor() or "unknown"


def scan() -> dict:
    rel = platform.release()
    try:  # Python reports Windows 11 as release "10"; builds >= 22000 are Windows 11
        if rel == "10" and int(platform.version().split(".")[2]) >= 22000:
            rel = "11"
    except (IndexError, ValueError):
        pass
    info = {"os": f"{platform.system()} {rel} ({platform.version()})",
            "cpu": _cpu_name(), "logical_cores": os.cpu_count()}
    if os.name == "nt":
        m = _MEM(); m.dwLength = ctypes.sizeof(m)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m)):
            info["ram_total_gb"] = round(m.ullTotalPhys / _GB, 1)
            info["ram_free_gb"] = round(m.ullAvailPhys / _GB, 1)
            info["ram_used_percent"] = int(m.dwMemoryLoad)
        p = _PWR()
        if ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(p)):
            has_batt = p.BatteryFlag != 128 and p.BatteryLifePercent != 255
            info["battery_percent"] = int(p.BatteryLifePercent) if has_batt else None
            info["on_ac_power"] = p.ACLineStatus == 1
    drive = os.path.splitdrive(os.path.abspath(os.sep))[0] + os.sep
    du = shutil.disk_usage(drive)
    info["disk_total_gb"], info["disk_free_gb"] = round(du.total / _GB, 1), round(du.free / _GB, 1)
    return info


class CpuSampler:
    """System-wide CPU % from GetSystemTimes deltas: one syscall per sample, no psutil, no subprocess."""

    def __init__(self):
        self._last = self._times()

    @staticmethod
    def _times():
        if os.name != "nt":
            return None
        idle, kern, user = wintypes.FILETIME(), wintypes.FILETIME(), wintypes.FILETIME()
        if not ctypes.windll.kernel32.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kern), ctypes.byref(user)):
            return None
        f = lambda t: (t.dwHighDateTime << 32) | t.dwLowDateTime
        return f(idle), f(kern), f(user)  # kernel time includes idle time

    def percent(self) -> float | None:
        now = self._times()
        if now is None or self._last is None:
            self._last = now
            return None
        di, dk, du = (now[i] - self._last[i] for i in range(3))
        self._last = now
        total = dk + du
        return round(max(0.0, min(100.0, (total - di) * 100.0 / total)), 1) if total > 0 else 0.0


def health_sample(cpu: CpuSampler | None = None, with_disk: bool = True) -> dict:
    """Cheap live sample for Vision's monitor (RAM/battery are single syscalls; disk optional)."""
    s: dict = {"cpu": cpu.percent() if cpu else None}
    if os.name == "nt":
        m = _MEM(); m.dwLength = ctypes.sizeof(m)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m)):
            s["ram"] = int(m.dwMemoryLoad)
            s["ram_free_mb"] = int(m.ullAvailPhys / 1024 ** 2)
        p = _PWR()
        if ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(p)):
            has = p.BatteryFlag != 128 and p.BatteryLifePercent != 255
            s["battery"] = int(p.BatteryLifePercent) if has else None
            s["charging"] = p.ACLineStatus == 1
    if with_disk:
        du = shutil.disk_usage(os.path.splitdrive(os.path.abspath(os.sep))[0] + os.sep)
        s["disk_free_gb"] = round(du.free / _GB, 1)
    return s


def free_ram_mb() -> int | None:
    return health_sample(None, with_disk=False).get("ram_free_mb")


def own_memory_mb() -> float | None:
    """Working set of this Python process (to prove the tiny footprint)."""
    if os.name != "nt":
        return None

    class PMC(ctypes.Structure):
        _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
                    ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                    ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t), ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                    ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t)]
    c = PMC(); c.cb = ctypes.sizeof(c)
    k32, ps = ctypes.windll.kernel32, ctypes.windll.psapi
    k32.GetCurrentProcess.restype = wintypes.HANDLE
    ps.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(PMC), wintypes.DWORD]
    ok = ps.GetProcessMemoryInfo(k32.GetCurrentProcess(), ctypes.byref(c), c.cb)
    return round(c.WorkingSetSize / 1024 ** 2, 1) if ok else None


def chrome_profiles() -> list[dict]:
    """Reads Chrome's local 'Local State' JSON (no browser launch, no network)."""
    import json
    base = os.path.join(os.environ.get("LOCALAPPDATA", ""), "Google", "Chrome", "User Data", "Local State")
    try:
        with open(base, encoding="utf-8") as f:
            cache = json.load(f)["profile"]["info_cache"]
        return [{"dir": d, "name": v.get("name", d)} for d, v in sorted(cache.items())]
    except Exception:
        return []
