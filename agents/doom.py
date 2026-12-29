"""Dr. Doom - the ONLY agent that deletes. Compulsory confirmation; Recycle Bin by default."""
from __future__ import annotations

import ctypes
import glob
import os
import shutil
from ctypes import wintypes

from core import safety
from core.text import CONFIRM_WORDS, norm
from core.types import Context, Decision, Result

from .base import Agent

MAX_ITEMS = 200
PERMANENT_PHRASE = "delete permanently"


class _SHFILEOPSTRUCTW(ctypes.Structure):
    _fields_ = [("hwnd", wintypes.HWND), ("wFunc", wintypes.UINT), ("pFrom", wintypes.LPCWSTR),
                ("pTo", wintypes.LPCWSTR), ("fFlags", ctypes.c_ushort), ("fAnyOperationsAborted", wintypes.BOOL),
                ("hNameMappings", ctypes.c_void_p), ("lpszProgressTitle", wintypes.LPCWSTR)]


def to_recycle_bin(paths: list[str]) -> None:
    """FOF_ALLOWUNDO | FOF_WANTNUKEWARNING | FOF_NOERRORUI. Deliberately NOT FOF_NOCONFIRMATION, so Windows
    asks again instead of silently deleting permanently if an item cannot go to the Recycle Bin."""
    op = _SHFILEOPSTRUCTW()
    op.wFunc = 3  # FO_DELETE
    op.pFrom = "\0".join(paths) + "\0"  # ctypes adds the 2nd terminating NUL
    op.fFlags = 0x0040 | 0x4000 | 0x0400
    rc = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))
    if rc != 0 or op.fAnyOperationsAborted:
        raise OSError(f"Recycle Bin operation failed or was aborted (code {rc}); nothing further was deleted")


def _size(p: str) -> int:
    if os.path.isfile(p):
        return os.path.getsize(p)
    total = 0
    for root, _d, files in os.walk(p):
        for f in files:
            try:
                total += os.path.getsize(os.path.join(root, f))
            except OSError:
                pass
    return total


class Doom(Agent):
    key = "doom"

    def describe(self, d, ctx):
        mode = "PERMANENTLY delete" if d.args.get("permanent") else "move to the Recycle Bin"
        return f"Preparing to {mode} the items you name - nothing happens without your confirmation"

    def execute(self, d: Decision, ctx: Context) -> Result:
        io = ctx.io
        raw = list(d.args.get("paths") or [])
        if not raw:
            try:
                ans = io.ask("  Which exact path(s)? (full path, e.g. C:\\Temp\\old.txt; blank = cancel): ")
            except (EOFError, KeyboardInterrupt):
                ans = ""
            from core.router import extract_paths
            raw = extract_paths(ans) or ([ans.strip('" ')] if ans.strip() else [])
        if not raw:
            return Result(True, "No path given - nothing was deleted.")

        targets: list[str] = []
        for r in raw:
            if not os.path.isabs(r) or not os.path.splitdrive(r)[0]:
                return Result(False, f"'{r}' is not a full path. Nothing was deleted.")
            expanded = glob.glob(r) if any(c in r for c in "*?") else [r]
            for t in expanded:
                why = safety.protected_reason(t)
                if why:
                    return Result(False, f"REFUSED '{t}': {why}. Nothing was deleted.")
                if os.path.lexists(t):
                    targets.append(os.path.abspath(t))
        targets = list(dict.fromkeys(targets))
        if not targets:
            return Result(True, "Nothing matched those paths - nothing was deleted.")
        if len(targets) > MAX_ITEMS:
            return Result(False, f"{len(targets)} items is over the safety limit of {MAX_ITEMS}. Narrow it down.")

        io.say(f"  Items to delete ({len(targets)}):")
        for t in targets[:10]:
            io.say(f"    - {t}  ({_size(t) / 1024:.0f} KB){'  [folder]' if os.path.isdir(t) else ''}")
        if len(targets) > 10:
            io.say(f"    ... and {len(targets) - 10} more")

        permanent = bool(d.args.get("permanent"))
        dest = "PERMANENTLY DELETE" if permanent else "move to the Recycle Bin"
        if not io.confirm(f"  Type 'confirm' to {dest} these {len(targets)} item(s) (anything else cancels): ",
                          CONFIRM_WORDS):
            return Result(True, "Deletion cancelled - nothing was changed.")
        if permanent and not io.confirm(f"  PERMANENT & unrecoverable. Type '{PERMANENT_PHRASE}' to proceed: ",
                                        frozenset({PERMANENT_PHRASE})):
            return Result(True, "Permanent deletion cancelled - nothing was changed.")

        if not ctx.live:
            return Result(True, f"[DRY-RUN] would {dest.lower()}: {len(targets)} item(s). Nothing was changed.",
                          simulated=True)
        if ctx.events:
            ctx.events("work", agent="doom", text=f"{'Erasing' if permanent else 'Recycling'} {len(targets)} item(s)...")
        if permanent:
            for t in targets:
                shutil.rmtree(t) if os.path.isdir(t) and not os.path.islink(t) else os.remove(t)
        else:
            to_recycle_bin(targets)
        return Result(True, f"Done: {len(targets)} item(s) {'permanently deleted' if permanent else 'moved to the Recycle Bin'}.")
