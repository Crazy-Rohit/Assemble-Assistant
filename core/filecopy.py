"""Hulk's copy / move engine: PLAN first (read-only), EXECUTE only after the user confirms.

Rules that hold by construction:
  * NEVER overwrites: every destination name is made unique (" (1)", " (2)"...), and file data is written with
    exclusive create ('xb'), which fails rather than replace an existing file;
  * NEVER deletes: a move is a same-drive rename (os.rename). A move to ANOTHER drive would need "copy, then delete
    the original" - Hulk refuses that and suggests copy (deleting is Dr. Doom's job);
  * copies are written to '<name>.avengers-part' and renamed when complete, so a stopped copy is clearly marked;
  * system / program folders and the Avengers folder are refused; whole user folders (Desktop, Downloads...) and
    drive roots can't be moved; a folder can't be copied into itself;
  * moves are journaled in the same format as organize/rename, so "undo last" puts them back;
  * the Kill switch is checked between files (and between 1 MB chunks of a big file).
"""
from __future__ import annotations

import json
import os
import stat
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from . import safety
from .paths import LOG_DIR

MAX_ITEMS = 500              # top-level items per batch
MAX_FILES = 20000            # files inside copied folders
PART = ".avengers-part"
CHUNK = 1 << 20


@dataclass(frozen=True)
class Transfer:
    src: str
    dst: str
    is_dir: bool
    files: int
    size: int


def _drive(p: str) -> str:
    return os.path.splitdrive(os.path.abspath(p))[0].lower()


def _unique(path: str, taken: set, is_dir: bool = False) -> str:
    base, ext = (path, "") if is_dir else os.path.splitext(path)
    cand, n = path, 1
    while os.path.lexists(cand) or os.path.lexists(cand + PART) or os.path.normcase(cand) in taken:
        cand = f"{base} ({n}){ext}"; n += 1
    return cand


def _measure(path: str) -> tuple[int, int]:
    """(files, bytes) under a folder; symlinks / junctions are not followed."""
    files = size = 0
    for root, dirs, names in os.walk(path, followlinks=False):
        dirs[:] = [d for d in dirs if not os.path.islink(os.path.join(root, d))]
        for n in names:
            try:
                st = os.lstat(os.path.join(root, n))
            except OSError:
                continue
            if not stat.S_ISLNK(st.st_mode):
                files += 1; size += st.st_size
        if files > MAX_FILES:
            break
    return files, size


def dest_reason(folder: str) -> str | None:
    """Why this folder can't receive files, or None."""
    if not os.path.isdir(folder):
        return "folder not found"
    root = os.path.splitdrive(os.path.abspath(folder))
    if root[1] in ("\\", "/", "") and root[0]:                    # a drive root: fine unless it's the system drive
        sysdrive = os.environ.get("SystemDrive", "C:").lower()
        return "the Windows drive root" if root[0].lower() == sysdrive else None
    return safety.system_reason(folder)


def plan(sources: list[str], dest: str, mode: str = "copy"):
    """-> (transfers, skipped[(name, why)], total_bytes). mode: copy | move. Raises SafetyViolation for a bad dest."""
    if mode not in ("copy", "move"):
        raise ValueError("mode must be copy or move")
    dest = os.path.abspath(dest)
    why = dest_reason(dest)
    if why:
        raise safety.SafetyViolation(f"won't {mode} into '{dest}': {why}")
    exact, _tree = safety._protected_sets()
    out, skipped, taken, total, nfiles = [], [], set(), 0, 0
    for s in sources[:MAX_ITEMS]:
        src = os.path.abspath(s)
        name = os.path.basename(src.rstrip("\\/")) or src
        if not os.path.lexists(src):
            skipped.append((name, "not found")); continue
        if os.path.islink(src):
            skipped.append((name, "shortcut/link - skipped")); continue
        sw = safety.system_reason(src)
        if sw:
            skipped.append((name, sw)); continue
        is_dir = os.path.isdir(src)
        if mode == "move" and safety._n(src) in exact:
            skipped.append((name, "a whole user folder - won't move it")); continue
        if is_dir and (os.path.normcase(dest) + os.sep).startswith(os.path.normcase(src) + os.sep):
            skipped.append((name, "can't put a folder inside itself")); continue
        if mode == "move":
            if os.path.normcase(os.path.dirname(src)) == os.path.normcase(dest):
                skipped.append((name, "already in that folder")); continue
            if _drive(src) != _drive(dest):
                skipped.append((name, "another drive - moving would delete the original; say copy instead"))
                continue
        files, size = _measure(src) if is_dir else (1, os.path.getsize(src))
        if nfiles + files > MAX_FILES:
            skipped.append((name, f"over the {MAX_FILES}-file batch limit")); continue
        dst = _unique(os.path.join(dest, name), taken, is_dir)
        taken.add(os.path.normcase(dst))
        out.append(Transfer(src, dst, is_dir, files, size))
        total += size; nfiles += files
    if len(sources) > MAX_ITEMS:
        skipped.append((f"{len(sources) - MAX_ITEMS} more items", f"over the {MAX_ITEMS}-item limit"))
    return out, skipped, total


def free_bytes(folder: str) -> int | None:
    try:
        import shutil as _sh
        return _sh.disk_usage(folder).free
    except Exception:
        return None


# --------------------------------------------------------------------------------------- execution
class Stopped(Exception):
    pass


def _copy_file(src: str, dst: str, stop) -> None:
    tmp = dst + PART
    with open(src, "rb") as fi, open(tmp, "xb") as fo:          # 'xb': never replaces anything
        while True:
            if stop and stop():
                raise Stopped(tmp)
            chunk = fi.read(CHUNK)
            if not chunk:
                break
            fo.write(chunk)
    st = os.stat(src)
    os.utime(tmp, ns=(st.st_atime_ns, st.st_mtime_ns))
    os.rename(tmp, dst)                                         # rename refuses to overwrite on Windows


def _copy_tree(src: str, dst: str, stop) -> int:
    n = 0
    os.makedirs(dst, exist_ok=False)
    for root, dirs, names in os.walk(src, followlinks=False):
        dirs[:] = [d for d in dirs if not os.path.islink(os.path.join(root, d))]
        rel = os.path.relpath(root, src)
        out = dst if rel == "." else os.path.join(dst, rel)
        os.makedirs(out, exist_ok=True)
        for name in names:
            p = os.path.join(root, name)
            if os.path.islink(p):
                continue
            _copy_file(p, os.path.join(out, name), stop)
            n += 1
    return n


def execute(items: list[Transfer], mode: str, journal_dir: Path = LOG_DIR, should_stop=None):
    """-> (done, skipped, journal). Moves are journaled (undoable); copies are listed in a copy log."""
    done, skipped = [], []
    for i, t in enumerate(items):
        if should_stop and should_stop():
            skipped.append((f"{len(items) - i} remaining item(s)", "stopped by the Kill switch"))
            break
        if not os.path.lexists(t.src):
            skipped.append((t.src, "source vanished")); continue
        if os.path.lexists(t.dst):
            skipped.append((t.src, "destination appeared meanwhile - not overwriting")); continue
        try:
            if mode == "move":
                os.rename(t.src, t.dst)
            elif t.is_dir:
                _copy_tree(t.src, t.dst, should_stop)
            else:
                _copy_file(t.src, t.dst, should_stop)
            done.append(t)
        except Stopped as e:
            skipped.append((t.src, f"stopped by the Kill switch - incomplete copy left as '{e}'"))
            break
        except OSError as e:
            skipped.append((t.src, f"{type(e).__name__}: {e.strerror or e}"))
    journal = None
    if done:
        journal_dir.mkdir(parents=True, exist_ok=True)
        stamp = f"{datetime.now():%Y%m%d_%H%M%S_%f}"
        if mode == "move":                                       # same format as organize -> 'undo last' works
            journal = journal_dir / f"hulk_journal_{stamp}.json"
            journal.write_text(json.dumps([[t.src, t.dst] for t in done], indent=1), encoding="utf-8")
        else:
            journal = journal_dir / f"hulk_copies_{stamp}.json"
            journal.write_text(json.dumps([[t.src, t.dst] for t in done], indent=1), encoding="utf-8")
    return done, skipped, journal


def human(n: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} GB"
