"""Power control (Avengers only): open-work check -> explicit confirmation -> 5s abortable countdown -> act.

Fail-closed everywhere: unknown state, EOF, Ctrl+C, a stop word, Esc or the abort event all mean NO.
"""
from __future__ import annotations

import ctypes
import math
import os
import subprocess
import sys
import threading
import time
from ctypes import wintypes

from .text import CONFIRM_WORDS, STOP_WORDS, norm
from .types import Result

COUNTDOWN_SECONDS = 5
FORCE_PHRASE = "confirm anyway"

WORK_APPS = {"winword.exe", "excel.exe", "powerpnt.exe", "code.exe", "notepad.exe", "notepad++.exe",
             "onenote.exe", "acrobat.exe", "acrord32.exe", "photoshop.exe", "illustrator.exe",
             "sublime_text.exe", "devenv.exe", "pycharm64.exe", "idea64.exe", "canva.exe", "obs64.exe"}
SHELL_NOISE = {"explorer.exe", "textinputhost.exe", "applicationframehost.exe", "searchhost.exe",
               "startmenuexperiencehost.exe", "shellexperiencehost.exe", "systemsettings.exe", "widgets.exe"}


# ------------------------------------------------------------------ open-window scan
def list_open_windows():
    """[(exe, title)] for visible top-level windows, or None if it cannot be determined (-> fail closed)."""
    if os.name != "nt":
        return None
    try:
        u, k = ctypes.windll.user32, ctypes.windll.kernel32
        k.OpenProcess.restype = wintypes.HANDLE
        k.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        k.CloseHandle.argtypes = [wintypes.HANDLE]
        k.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
                                                 ctypes.POINTER(wintypes.DWORD)]
        out = []
        proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

        def exe_of(pid):
            h = k.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
            if not h:
                return "?"
            try:
                buf, size = ctypes.create_unicode_buffer(520), wintypes.DWORD(520)
                return os.path.basename(buf.value) if k.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)) else "?"
            finally:
                k.CloseHandle(h)

        def cb(hwnd, _):
            if u.IsWindowVisible(hwnd):
                n = u.GetWindowTextLengthW(hwnd)
                if n > 0:
                    t = ctypes.create_unicode_buffer(n + 1)
                    u.GetWindowTextW(hwnd, t, n + 1)
                    pid = wintypes.DWORD()
                    u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                    out.append((exe_of(pid.value).lower(), t.value))
            return True

        u.EnumWindows(proc(cb), 0)
        return out
    except Exception:
        return None


def assess(windows):
    """-> (at_risk, other, unknown). at_risk = work apps or titles that look dirty."""
    if windows is None:
        return [], [], True
    risky, other = [], []
    for exe, title in windows:
        if exe in SHELL_NOISE or title in ("Program Manager", "Settings"):
            continue
        t = title.lower()
        dirty = title.startswith("*") or title.rstrip().endswith("*") or "●" in title or "unsaved" in t
        (risky if exe in WORK_APPS or dirty or exe == "?" else other).append(f"{exe}: {title}")
    return risky, other, False


# ------------------------------------------------------------------ abortable countdown
def console_poller():
    """Non-blocking keyboard watcher: typing 'stop'/'cancel' (no Enter needed) or Esc aborts."""
    if os.name != "nt" or not sys.stdin.isatty():
        return lambda: False
    import msvcrt
    buf: list[str] = []

    def poll() -> bool:
        while msvcrt.kbhit():
            ch = msvcrt.getwch()
            if ch == "\x1b":
                return True
            if ch in ("\x00", "\xe0"):
                msvcrt.getwch(); continue
            if ch in ("\r", "\n"):
                if norm("".join(buf)) in STOP_WORDS:
                    return True
                buf.clear()
            elif ch == "\x08":
                if buf: buf.pop()
            else:
                buf.append(ch)
                if norm("".join(buf)) in STOP_WORDS:
                    return True
        return False
    return poll


def countdown(io, seconds, poll, sleep=time.sleep, step=0.1) -> bool:
    """True = completed, False = aborted. Ctrl+C also aborts."""
    shown = None
    try:
        for i in range(int(round(seconds / step))):
            elapsed = i * step
            sec = math.ceil(seconds - elapsed - 1e-9)
            if sec != shown:
                io.say(f"  {sec}...  (type or say 'Stop' / 'Cancel' to abort)")
                shown = sec
            if poll(elapsed):
                return False
            sleep(step)
        return not poll(seconds)
    except KeyboardInterrupt:
        return False


def make_poll(abort_after=None, event: threading.Event | None = None, console=None):
    console = console or console_poller()

    def poll(elapsed: float) -> bool:
        return bool((event and event.is_set()) or (abort_after is not None and elapsed >= abort_after) or console())
    return poll


# ------------------------------------------------------------------ real actions
def _suspend():
    ctypes.windll.powrprof.SetSuspendState(0, 0, 0)  # 0,0,0 = sleep (not hibernate), respect apps


COMMANDS = {"shutdown": ["shutdown", "/s", "/t", "0"], "restart": ["shutdown", "/r", "/t", "0"], "sleep": None}


def real_executor(kind: str) -> None:
    cmd = COMMANDS[kind]
    _suspend() if cmd is None else subprocess.run(cmd, check=True)


# ------------------------------------------------------------------ the full flow
def run_power(kind: str, ctx) -> Result:
    if kind not in COMMANDS:
        return Result(False, f"Unknown power action '{kind}'. Nothing was done.")
    io, opts = ctx.io, ctx.power_opts

    # 1. open / unsaved work check
    provider = opts.get("windows", list_open_windows)
    risky, other, unknown = assess(provider())
    if unknown:
        io.say("Could not verify whether you have unsaved work - treating it as UNSAFE.")
    for line in risky:
        io.say(f"  ! possibly unsaved: {line}")
    if other:
        io.say(f"  (other open windows: {len(other)})")

    # 2. explicit confirmation (stricter phrase when work may be lost)
    strict = bool(risky or unknown)
    if strict:
        prompt = f"Type '{FORCE_PHRASE}' to {kind} and risk losing work (anything else cancels): "
        ok = io.confirm(prompt, accept=frozenset({FORCE_PHRASE}))
    else:
        ok = io.confirm(f"Confirm {kind}? Type 'confirm' / 'yes' / 'haan' (anything else cancels): ", CONFIRM_WORDS)
    if not ok:
        return Result(True, f"{kind.capitalize()} cancelled - nothing was changed.")

    # 3. 5-second abortable countdown
    io.say(f"{kind.capitalize()} in {COUNTDOWN_SECONDS} seconds.")
    poll = make_poll(opts.get("abort_after"), ctx.abort_event, opts.get("console"))
    if not countdown(io, COUNTDOWN_SECONDS, poll, opts.get("sleep", time.sleep)):
        return Result(True, f"{kind.capitalize()} ABORTED during countdown - nothing was changed.")

    # 4. act (dry-run unless --live)
    if not ctx.live:
        return Result(True, f"[DRY-RUN] would execute: {' '.join(COMMANDS[kind] or ['SetSuspendState(sleep)'])}",
                      simulated=True)
    (opts.get("executor") or real_executor)(kind)
    return Result(True, f"{kind.capitalize()} command issued.")
