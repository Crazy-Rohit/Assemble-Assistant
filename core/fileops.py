"""Hulk's engine: organize & bulk-rename. PLAN first (pure, read-only), EXECUTE only after confirmation.

ZERO-DELETE by construction: the only mutating calls in this module are os.makedirs and os.rename.
(os.rename on Windows refuses to overwrite an existing file, so a collision can never destroy data.)
A unit test scans this file to make sure no delete/overwrite primitive is ever introduced.
"""
from __future__ import annotations

import json
import os
import re
import stat
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .paths import LOG_DIR

MAX_ITEMS = 2000
MIN_AGE_SEC = 60  # files touched in the last minute may still be downloading / in use
PARTIAL = (".crdownload", ".part", ".partial", ".download", ".tmp", ".opdownload")
CATEGORIES = {
    "Images": "jpg jpeg png gif bmp webp svg heic tif tiff ico raw",
    "Documents": "pdf doc docx txt rtf odt md epub",
    "Spreadsheets": "xls xlsx xlsm csv ods",
    "Presentations": "ppt pptx odp key",
    "Videos": "mp4 mkv avi mov wmv webm flv m4v",
    "Audio": "mp3 wav flac aac ogg m4a wma opus",
    "Archives": "zip rar 7z tar gz bz2 xz iso",
    "Installers": "exe msi msix appx appxbundle",
    "Code": "py js ts html css json xml java c cpp h cs go rs php rb sh ps1 bat ipynb sql yml yaml",
}
_EXT2CAT = {e: c for c, exts in CATEGORIES.items() for e in exts.split()}
_RESERVED = {"con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)), *(f"lpt{i}" for i in range(1, 10))}
_BAD_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


@dataclass(frozen=True)
class Move:
    src: str
    dst: str


def valid_name(name: str) -> str | None:
    """None if OK, else the reason it's not a safe Windows file name."""
    if not name or name in (".", ".."):
        return "empty name"
    if _BAD_CHARS.search(name):
        return "contains a character Windows forbids"
    if name[-1] in " .":
        return "ends with a space or dot"
    if os.path.splitext(name)[0].lower() in _RESERVED:
        return "reserved Windows name"
    if len(name) > 200:
        return "name too long"
    return None


def _eligible_files(folder: str, now: float, min_age: float, ext_filter: str | None = None):
    files, skipped = [], []
    with os.scandir(folder) as it:
        for e in it:
            if not e.is_file(follow_symlinks=False):
                continue
            st = e.stat(follow_symlinks=False)
            attrs = getattr(st, "st_file_attributes", 0)
            if attrs & (stat.FILE_ATTRIBUTE_HIDDEN | stat.FILE_ATTRIBUTE_SYSTEM) if attrs else e.name.startswith("."):
                skipped.append((e.name, "hidden/system file")); continue
            if e.name.lower().endswith(PARTIAL):
                skipped.append((e.name, "unfinished download/temp")); continue
            if now - st.st_mtime < min_age:
                skipped.append((e.name, "changed in the last minute (may be in use)")); continue
            if ext_filter and os.path.splitext(e.name)[1].lower().lstrip(".") != ext_filter.lower().lstrip("."):
                continue
            files.append((e.name, st.st_mtime))
    files.sort(key=lambda t: t[0].lower())
    return files, skipped


def _unique(path: str, taken: set) -> str:
    base, ext = os.path.splitext(path)
    cand, n = path, 1
    while os.path.lexists(cand) or os.path.normcase(cand) in taken:
        cand = f"{base} ({n}){ext}"; n += 1
    return cand


def plan_organize(folder: str, by: str = "type", now: float | None = None, min_age: float = MIN_AGE_SEC):
    now = time.time() if now is None else now
    files, skipped = _eligible_files(folder, now, min_age)
    moves, taken = [], set()
    for name, mtime in files[:MAX_ITEMS]:
        if by == "date":
            cat = datetime.fromtimestamp(mtime).strftime("%Y-%m")
        else:
            cat = _EXT2CAT.get(os.path.splitext(name)[1].lower().lstrip("."), "Other")
        dst = _unique(os.path.join(folder, cat, name), taken)
        taken.add(os.path.normcase(dst))
        moves.append(Move(os.path.join(folder, name), dst))
    if len(files) > MAX_ITEMS:
        skipped.append((f"{len(files) - MAX_ITEMS} more files", f"over the {MAX_ITEMS}-item batch limit"))
    return moves, skipped


def new_stem(stem: str, spec: dict, index: int) -> str:
    op = spec["op"]
    if op == "replace":
        return stem.replace(spec["old"], spec["new"])
    if op == "prefix":
        return spec["text"] + stem
    if op == "suffix":
        return stem + spec["text"]
    if op == "lower":
        return stem.lower()
    if op == "upper":
        return stem.upper()
    if op == "sequence":
        return f"{spec.get('base', 'file')}_{spec.get('start', 1) + index:0{spec.get('width', 3)}d}"
    raise ValueError(f"unknown rename operation '{op}'")


def plan_rename(folder: str, spec: dict, ext_filter: str | None = None, now: float | None = None,
                min_age: float = MIN_AGE_SEC):
    now = time.time() if now is None else now
    files, skipped = _eligible_files(folder, now, min_age, ext_filter)
    moves, planned = [], set()
    for i, (name, _m) in enumerate(files[:MAX_ITEMS]):
        stem, ext = os.path.splitext(name)
        new = new_stem(stem, spec, i) + ext            # extension always preserved
        if new == name:
            continue
        why = valid_name(new)
        if why:
            skipped.append((name, f"new name '{new}' {why}")); continue
        src, dst = os.path.join(folder, name), os.path.join(folder, new)
        case_only = os.path.normcase(src) == os.path.normcase(dst)
        if (os.path.lexists(dst) and not case_only) or os.path.normcase(dst) in planned:
            skipped.append((name, f"'{new}' already exists - never overwriting")); continue
        planned.add(os.path.normcase(dst))
        moves.append(Move(src, dst))
    return moves, skipped


def execute(moves: list[Move], journal_dir: Path = LOG_DIR, should_stop=None):
    """should_stop(): Kill switch hook - checked before every move; finished moves stay journaled (undoable)."""
    done, skipped = [], []
    for i, m in enumerate(moves):
        if should_stop and should_stop():
            skipped.append((f"{len(moves) - i} remaining item(s)", "stopped by the Kill switch"))
            break
        case_only = os.path.normcase(m.src) == os.path.normcase(m.dst)
        if not os.path.lexists(m.src):
            skipped.append((m.src, "source vanished")); continue
        if os.path.lexists(m.dst) and not case_only:
            skipped.append((m.src, "destination appeared meanwhile - not overwriting")); continue
        os.makedirs(os.path.dirname(m.dst), exist_ok=True)
        try:
            os.rename(m.src, m.dst)
            done.append(m)
        except OSError as e:
            skipped.append((m.src, f"{type(e).__name__}: {e.strerror or e}"))
    journal = None
    if done:
        journal_dir.mkdir(parents=True, exist_ok=True)
        journal = journal_dir / f"hulk_journal_{datetime.now():%Y%m%d_%H%M%S_%f}.json"
        journal.write_text(json.dumps([[m.src, m.dst] for m in done], indent=1), encoding="utf-8")
    return done, skipped, journal


def last_journal(journal_dir: Path = LOG_DIR) -> Path | None:
    js = sorted(journal_dir.glob("hulk_journal_*.json"))
    return js[-1] if js else None


def plan_undo(journal: Path):
    moves, skipped = [], []
    for src, dst in reversed(json.loads(journal.read_text(encoding="utf-8"))):
        if not os.path.lexists(dst):
            skipped.append((dst, "no longer there"))
        elif os.path.lexists(src) and os.path.normcase(src) != os.path.normcase(dst):
            skipped.append((dst, "original name is taken again - never overwriting"))
        else:
            moves.append(Move(dst, src))
    return moves, skipped


def mark_undone(journal: Path) -> None:
    journal.rename(journal.with_name(journal.stem + ".undone.json"))
