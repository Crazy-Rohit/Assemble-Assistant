"""Hulk - file & batch worker: organize (by type/date) and bulk rename, with a MANDATORY preview + confirmation
(at every permission level) and an undo journal. Hulk has ZERO delete capability - deletes belong to Dr. Doom.
"""
from __future__ import annotations

import os
import re

from core import filecopy, fileops, safety, winapi
from core.text import CONFIRM_WORDS
from core.types import Context, Decision, Result

from .base import Agent

_KNOWN = {"downloads": "Downloads", "download": "Downloads", "desktop": "Desktop",
          "documents": "Documents", "document": "Documents", "pictures": "Pictures", "videos": "Videos",
          "music": "Music"}
PREVIEW_LINES = 15
SEARCH_FOLDERS = ("Downloads", "Desktop", "Documents")
BAD_NAME = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}


class Hulk(Agent):
    key = "hulk"

    def __init__(self, journal_dir=None, clipboard=None):
        self.journal_dir = journal_dir or fileops.LOG_DIR
        self.clipboard = clipboard            # tests inject a fake; default = the real Windows clipboard

    def describe(self, d, ctx):
        a = d.args
        what = ", ".join((a.get("names") or []) + [os.path.basename(p) for p in a.get("sources") or []]
                         + (a.get("folders") or [])) or "the files"
        to = f" into {a['dest']}" if a.get("dest") else " to the clipboard"
        return {"file.organize": f"Sorting files by {d.args.get('by', 'type')} (preview first, nothing deleted)",
                "file.rename": "Bulk renaming (preview first, never overwrites)",
                "file.undo": "Undoing my last batch (renames back, nothing deleted)",
                "file.copy": f"Copying {what}{to} (never overwrites)",
                "file.move": f"Moving {what}{to} (same drive only, undoable)",
                "file.paste": f"Pasting the clipboard files into {a.get('dest') or '?'} (never overwrites)",
                "file.mkdir": f"Creating the folder '{a.get('name') or '?'}'"}.get(
            d.action, "File & batch work (I never delete - that's Dr. Doom's job)")

    def _folder(self, d) -> str:
        folder = (d.args.get("paths") or [None])[0]
        if not folder:
            for w in (d.args.get("text") or "").split():
                if w in _KNOWN:
                    folder = os.path.join(os.path.expanduser("~"), _KNOWN[w]); break
        if not folder or not os.path.isdir(folder):
            raise LookupError("which folder? say Downloads/Desktop/Documents or give a full path in quotes")
        why = safety.system_reason(folder)
        if why:
            raise safety.SafetyViolation(f"won't reorganize '{folder}': {why}")
        return folder

    # ------------------------------------------------------------------ copy / move / paste / new folder
    @staticmethod
    def _place(v: str | None) -> str | None:
        """'Desktop' -> C:\\Users\\me\\Desktop; 'D:\\' and full paths stay as they are."""
        if not v:
            return None
        return v if os.path.isabs(v) else os.path.join(os.path.expanduser("~"), v)

    def _sources(self, a: dict) -> tuple[list[str], list[tuple[str, str]]]:
        """Full paths of what the user named. Bare file names are looked up in the 'from' folder, else in
        Downloads / Desktop / Documents; a name found in several places is NOT guessed."""
        found, missing = list(a.get("sources") or []), []
        found += [self._place(f) for f in a.get("folders") or []]
        where = [self._place(a["from"])] if a.get("from") else [self._place(f) for f in SEARCH_FOLDERS]
        for n in a.get("names") or []:
            hits = [os.path.join(w, n) for w in where if os.path.exists(os.path.join(w, n))]
            if len(hits) == 1:
                found.append(hits[0])
            elif hits:
                missing.append((n, f"found in {len(hits)} places - give the folder ('from Desktop') or a full path"))
            else:
                missing.append((n, f"not found in {', '.join(os.path.basename(w) for w in where)}"))
        return found, missing

    def _clipboard(self):
        return self.clipboard or winapi

    def _transfer(self, d: Decision, ctx: Context) -> Result:
        a, io = d.args, ctx.io
        mode = "move" if d.action == "file.move" else "copy"
        cut_word = "cut" if a.get("verb") == "cut" else mode
        if d.action == "file.paste":
            files, was_cut = self._clipboard().get_clipboard_files()
            if not files:
                return Result(False, "The clipboard has no files. Copy some first (in Explorer, or "
                                     "'copy report.pdf'), then say 'paste in Desktop'.")
            sources, missing, mode = files, [], ("move" if was_cut else "copy")
            cut_word = "cut" if was_cut else "copy"
        else:
            sources, missing = self._sources(a)
        dest = self._place(a.get("dest"))
        if not sources:
            why = "; ".join(f"{n}: {w}" for n, w in missing) or "name a file, e.g. 'copy report.pdf to Desktop'"
            return Result(False, f"Nothing to {cut_word} - {why}.")
        if not dest:                                            # no destination -> Windows clipboard
            for n, w in missing:
                io.say(f"    skip: {n} ({w})")
            label = ", ".join(os.path.basename(s.rstrip('\\/')) for s in sources[:5]) + \
                ("..." if len(sources) > 5 else "")
            if d.action == "file.paste":
                return Result(False, "Paste where? Say 'paste in Desktop' or give a folder path.")
            if not ctx.live:
                return Result(True, f"[DRY-RUN] would put {len(sources)} item(s) on the clipboard as "
                                    f"{'cut' if mode == 'move' else 'copied'}: {label}.", simulated=True)
            self._clipboard().set_clipboard_files(sources, cut=(mode == "move"))
            return Result(True, f"{'Cut' if mode == 'move' else 'Copied'} {len(sources)} item(s): {label}. "
                                f"Paste with Ctrl+V in Explorer, or say 'paste in <folder>'.")
        items, skipped, total = filecopy.plan(sources, dest, mode)
        skipped = missing + skipped
        io.say(f"  PREVIEW - {mode} {len(items)} item(s) ({filecopy.human(total)}) into {dest}, "
               f"{len(skipped)} skipped. Nothing is ever overwritten or deleted.")
        for t in items[:PREVIEW_LINES]:
            renamed = "" if os.path.basename(t.dst) == os.path.basename(t.src.rstrip('\\/')) else \
                f"  (as '{os.path.basename(t.dst)}' - name taken)"
            io.say(f"    {os.path.basename(t.src.rstrip(chr(92) + '/'))}"
                   f"{' [folder, ' + str(t.files) + ' files]' if t.is_dir else ''}{renamed}")
        if len(items) > PREVIEW_LINES:
            io.say(f"    ... and {len(items) - PREVIEW_LINES} more")
        for name, why in skipped[:5]:
            io.say(f"    skip: {os.path.basename(str(name).rstrip(chr(92) + '/'))} ({why})")
        if not items:
            return Result(not missing, "Nothing to do.")
        free = filecopy.free_bytes(dest)
        if mode == "copy" and free is not None and total > free - 200 * 1024 * 1024:
            return Result(False, f"Not enough space: need {filecopy.human(total)}, "
                                 f"{filecopy.human(max(free, 0))} free on {os.path.splitdrive(dest)[0] or dest}.")
        if not io.confirm(f"  Type 'confirm' to {mode} these {len(items)} item(s) (anything else cancels): ",
                          CONFIRM_WORDS):
            return Result(True, "Cancelled - no file was touched.")
        if not ctx.live:
            return Result(True, f"[DRY-RUN] would {mode} {len(items)} item(s) into {dest}. No file was touched.",
                          simulated=True)
        stop = ctx.abort_event.is_set if ctx.abort_event else None
        done, failed, _journal = filecopy.execute(items, mode, self.journal_dir, stop)
        tail = " Undo anytime: 'undo last organize'." if mode == "move" and done else ""
        return Result(not failed or bool(done),
                      f"Hulk {'moved' if mode == 'move' else 'copied'} {len(done)} item(s) into {dest}, "
                      f"{len(failed)} skipped.{tail}" + (f" First problem: {failed[0][1]}" if failed else ""))

    def _mkdir(self, d: Decision, ctx: Context) -> Result:
        a = d.args
        name = (a.get("name") or "").strip().rstrip(". ")
        if not name or BAD_NAME.search(name) or name.upper().split(".")[0] in RESERVED:
            raise ValueError("give the folder a valid name, e.g. 'new folder \"Projects\" on Desktop'")
        parent = self._place(a.get("parent")) or os.path.join(os.path.expanduser("~"), "Desktop")
        why = filecopy.dest_reason(parent)
        if why:
            raise safety.SafetyViolation(f"won't create a folder in '{parent}': {why}")
        path = os.path.join(parent, name)
        if os.path.lexists(path):
            return Result(False, f"'{name}' already exists in {parent} - nothing changed.")
        if not ctx.live:
            return Result(True, f"[DRY-RUN] would create the folder {path}.", simulated=True)
        os.makedirs(path, exist_ok=False)
        return Result(True, f"Created the folder {path}.")

    def execute(self, d: Decision, ctx: Context) -> Result:
        act, io = d.action, ctx.io
        if act in ("file.copy", "file.move", "file.paste"):
            return self._transfer(d, ctx)
        if act == "file.mkdir":
            return self._mkdir(d, ctx)
        if act == "file.generic" and "undo" in (d.args.get("text") or ""):
            act = "file.undo"
        if act == "file.undo":
            j = fileops.last_journal(self.journal_dir)
            if not j:
                return Result(True, "No Hulk batch to undo.")
            moves, skipped = fileops.plan_undo(j)
            title = f"Undo {j.name}"
        elif act == "file.organize":
            folder = self._folder(d)
            moves, skipped = fileops.plan_organize(folder, d.args.get("by", "type"))
            title = f"Organize {folder} by {d.args.get('by', 'type')}"
        elif act == "file.rename":
            spec = d.args.get("spec")
            if not spec:
                raise ValueError('say how to rename, e.g. rename files in "C:\\Pics" add prefix "trip_" / '
                                 'replace "IMG" with "Goa" / number as "photo" / lowercase')
            folder = self._folder(d)
            moves, skipped = fileops.plan_rename(folder, spec, d.args.get("ext"))
            title = f"Rename in {folder} ({spec['op']}{', only .' + d.args['ext'] if d.args.get('ext') else ''})"
        else:
            return Result(True, "Try: 'organize downloads', 'sort desktop by date', 'copy report.pdf to Desktop', "
                                "'move photos.zip from Downloads to Documents', 'paste in Desktop', "
                                "'new folder \"Projects\" on Desktop', "
                                'rename files in "C:\\Pics" add prefix "trip_", \'undo last organize\'.')

        io.say(f"  PREVIEW - {title}: {len(moves)} change(s), {len(skipped)} skipped")
        for m in moves[:PREVIEW_LINES]:
            io.say(f"    {os.path.basename(m.src)}  ->  {os.path.relpath(m.dst, os.path.dirname(m.src))}")
        if len(moves) > PREVIEW_LINES:
            io.say(f"    ... and {len(moves) - PREVIEW_LINES} more")
        for name, why in skipped[:5]:
            io.say(f"    skip: {os.path.basename(str(name))} ({why})")
        if not moves:
            return Result(True, "Nothing to change.")
        if not io.confirm(f"  Type 'confirm' to apply these {len(moves)} change(s) (anything else cancels): ",
                          CONFIRM_WORDS):
            return Result(True, "Cancelled - no file was touched.")
        if not ctx.live:
            return Result(True, f"[DRY-RUN] would apply {len(moves)} change(s). No file was touched.", simulated=True)
        stop = ctx.abort_event.is_set if ctx.abort_event else None
        done, failed, journal = fileops.execute(moves, self.journal_dir, stop)
        if act == "file.undo":
            fileops.mark_undone(j)
        tail = f" Undo anytime: 'undo last organize'." if journal and act != "file.undo" else ""
        return Result(not failed or bool(done),
                      f"Hulk smash complete: {len(done)} done, {len(failed)} skipped.{tail}"
                      + (f" First problem: {failed[0][1]}" if failed else ""))
