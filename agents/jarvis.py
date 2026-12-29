"""J.A.R.V.I.S. - looks through your files and storage (core/storage.py). He only looks: deleting stays Dr. Doom's job.

The short answer is spoken; the full lists go into one Excel report that never leaves this PC."""
from __future__ import annotations

import os
import re
import time

from core import safety, storage, terminal
from core.paths import ROOT
from core.storage import human
from core.text import CONFIRM_WORDS, norm
from core.types import Context, Decision, Result

from .base import Agent

OUTPUT = ROOT / "agents_output" / "Terminal Result.txt"
REPORT = ROOT / "agents_output" / "Storage Report.xlsx"
# opened directly; anything else (programs, scripts, shortcuts, unknown) is only shown in its folder
SAFE = {k for k, name in storage.KINDS.items() if name in ("Videos", "Photos", "Music", "Documents")} - {".svg", ".xlsm"}
_NUMBER = {w: i for i, ws in enumerate(("one ek pehla pehli first", "two do doosra dusra doosri dusri second to too",
                                        "three teen teesra tisra teesri third", "four char chaar chautha fourth for",
                                        "five paanch panch fifth"), 1) for w in ws.split()}
SHOWN = 6                          # result lines in the speech bubble
HELP = ("I can look through your files and storage. Try: 'storage kahan bhara hai', 'sabse badi files dikhao', "
        "'duplicate files dhoondo', 'purani files dikhao', 'resume dhoondo', 'kaunsi app zyada RAM le rahi hai', "
        "'mera IP address', or 'terminal me ipconfig chalao'.")


def pick(answer: str, names: list) -> int | None:
    """'2', 'two', 'doosra', or part of a name -> index, else None."""
    words = norm(answer).split()
    for w in words:
        n = int(w) if w.isdigit() else _NUMBER.get(w)
        if n and 1 <= n <= len(names) and len(words) <= 3:
            return n - 1
    hits = [i for i, n in enumerate(names) if norm(answer) and norm(answer) in norm(n)]
    return hits[0] if len(hits) == 1 else None


class Jarvis(Agent):
    key = "jarvis"

    def __init__(self, web=None, opener=None, reveal=None, drive=None, report=REPORT, roots=None, output=OUTPUT):
        self.output = output
        self.web = web                                    # Spider-Man: "Jarvis, search the news"
        self._open = opener or os.startfile
        self._reveal = reveal or self._show_in_folder
        self.drive, self.report, self.roots = drive or os.environ.get("SystemDrive", "C:") + "\\", report, roots
        self._scan: storage.Scan | None = None
        self._dupes = None

    def describe(self, d, ctx):
        return {"intel.storage": "Checking what fills your storage", "intel.big": "Looking for your biggest files",
                "intel.dupes": "Looking for duplicate files", "intel.old": "Looking for old files",
                "intel.find": f"Looking for {d.args.get('words') or d.args.get('kind') or 'the file'} on this laptop",
                "intel.run": "Running " + (d.args.get("cmd") or "a terminal command that only looks"),
                "intel.report": "Opening the storage report", "intel.search": "Searching the web"
                }.get(d.action, "Standing by")

    def execute(self, d: Decision, ctx: Context) -> Result:
        do = {"intel.storage": self._storage, "intel.big": self._big, "intel.dupes": self._duplicates, "intel.old": self._old,
              "intel.find": self._find, "intel.report": self._open_report, "intel.run": self._terminal, "intel.search": self._web}.get(d.action)
        if do is None:
            return Result(True, HELP)
        try:
            with storage._gentle():
                return do(d, ctx)
        except (storage.Stopped, terminal.Stopped):
            return Result(True, "Stopped looking. Nothing was changed.")

    # ------------------------------------------------------------------ storage
    def _look(self, d, ctx, everything=False) -> storage.Scan:
        s = self._scan
        if s is None or d.args.get("fresh") or time.time() - s.when > storage.KEEP_SEC:
            s, self._dupes = None, None
        if s is None or (everything and not s.complete):
            ctx.io.say("  Looking through your storage. This can take a minute or two; say 'ruko' to stop.")

        def progress(n):
            ctx.io.say(f"  {n:,} files checked so far...")
        if s is None:
            s = self._scan = storage.scan(self.drive, ctx.abort_event, progress, everything=False)
        if everything and not s.complete:
            s = self._scan = storage.finish(s, ctx.abort_event, progress)
        return s

    def _done(self, ctx, s, text) -> Result:
        """Adds the report; a report that cannot be written never loses the answer."""
        if not ctx.live:
            return Result(True, text + " [DRY-RUN: no report written]", simulated=True)
        try:
            self._write(s)
            return Result(True, text + " For the full list say: Jarvis, open the report.")
        except PermissionError:
            return Result(True, text + " The Excel report is open right now, so I could not update it. Close it and ask again.")
        except (OSError, ImportError) as e:
            ctx.io.say(f"  (report not written: {e})")
            return Result(True, text + " I could not write the Excel report.")

    def _lines(self, ctx, rows):
        for i, r in enumerate(rows, 1):
            ctx.io.say(f"    {i}. {r}")

    def _storage(self, d, ctx):
        s = self._look(d, ctx, everything=True)
        kinds = sorted(s.kinds.items(), key=lambda k: -k[1])
        folders = storage.big_folders(s)
        ctx.io.say("  By type: " + ", ".join(f"{k} {human(n)}" for k, n in kinds if n > 100 * storage.MB))
        self._lines(ctx, (f"{human(n):>9}  {p}" for n, p in folders))
        if s.partial:
            ctx.io.say("  (Program folders were only counted for a minute, so theirs can be bigger than shown.)")
        top = ", ".join(f"{k} {human(n)}" for k, n in kinds[:3])
        where = f" The biggest folder is {os.path.basename(folders[0][1])}, {human(folders[0][0])}." if folders else ""
        return self._done(ctx, s, f"{human(s.free)} is free of {human(s.total)}. Most space goes to {top}.{where}")

    def _big(self, d, ctx):
        s = self._look(d, ctx)
        files = storage.biggest(s)
        if not files:
            return Result(True, "I found no file of your own bigger than 1 MB.")
        self._lines(ctx, (f"{human(n):>9}  {p}" for n, _t, p in files))
        first = ", ".join(f"{os.path.basename(p)}, {human(n)}" for n, _t, p in files[:3])
        return self._done(ctx, s, f"Your biggest files: {first}. Together the top {len(files)} use "
                                  f"{human(sum(f[0] for f in files))}.")

    def _old(self, d, ctx):
        s, days = self._look(d, ctx), int(d.args.get("days") or 183)
        files = storage.old(s, days)
        age = f"{round(days / 365)} years" if days >= 730 else f"{round(days / 30.5)} months" if days >= 45 else f"{days} days"
        if not files:
            return Result(True, f"No file of 1 MB or more has been unchanged for {age}.")
        self._lines(ctx, (f"{human(n):>9}  {time.strftime('%d-%m-%Y', time.localtime(t))}  {p}" for n, t, p in files[:20]))
        return self._done(ctx, s, f"{len(files)} files were not changed for {age}. They use {human(sum(f[0] for f in files))}. "
                                  f"The biggest is {os.path.basename(files[0][2])}, {human(files[0][0])}. Not changed does not "
                                  f"mean not needed, so check before you remove one.")

    def _duplicates(self, d, ctx):
        s = self._look(d, ctx)
        if self._dupes is None:
            ctx.io.say("  Comparing the files that have the same size...")
            self._dupes = storage.duplicates(s, ctx.abort_event)
        g = self._dupes
        if not g:
            return Result(True, "No duplicates: none of your files of 1 MB or more exists twice.")
        for n, paths in g[:10]:
            ctx.io.say(f"    {human(n)} x {len(paths)}: " + " | ".join(paths[:3]))
        return self._done(ctx, s, f"{len(g)} files exist more than once. The extra copies use {human(storage.wasted(g))}. "
                                  f"The biggest is {os.path.basename(g[0][1][0])}.")

    # ------------------------------------------------------------------ the report
    def _write(self, s) -> None:
        from openpyxl import Workbook                      # only loaded when a report is written
        from openpyxl.styles import Font, PatternFill
        wb = Workbook()
        wb.remove(wb.active)

        def sheet(title, head, rows, widths, link=None, note=""):
            ws = wb.create_sheet(title)
            if note:
                ws.append([note]); ws.append([])
            ws.append(head)
            top = ws.max_row
            for c in ws[top]:
                c.font, c.fill = Font(bold=True, color="FFFFFF"), PatternFill("solid", fgColor="1F3A5F")
            for row in rows:
                ws.append([None if isinstance(v, str) else v for v in row])
                for c, v in zip(ws[ws.max_row], row):
                    if isinstance(v, str):                 # a file named "=..." must stay text, never a formula
                        c.value = "".join(ch for ch in v if ch >= " ")
                        c.data_type = "s"
                if link is not None and isinstance(row[link], str) and ws.max_row < 3000:
                    c = ws.cell(ws.max_row, link + 1)
                    c.hyperlink = os.path.dirname(row[link]) if link else row[link]
                    c.font = Font(color="0563C1", underline="single")
            ws.freeze_panes = ws.cell(top + 1, 1)
            for i, w in enumerate(widths):
                ws.column_dimensions["ABCDEF"[i]].width = w

        def mb(n):
            return round(n / storage.MB, 1)

        def day(t):
            return time.strftime("%Y-%m-%d", time.localtime(t))
        if s.complete:
            sheet("Summary", ["What", "Size (GB)"],
                  [("Free", round(s.free / storage.GB, 1)), ("Whole drive", round(s.total / storage.GB, 1))] +
                  [(k, round(n / storage.GB, 2)) for k, n in sorted(s.kinds.items(), key=lambda k: -k[1])], (30, 14),
                  note=f"Checked {time.strftime('%d-%m-%Y %H:%M', time.localtime(s.when))}." +
                       (" Program folders were only counted for a minute: they can be bigger than shown." if s.partial else ""))
            sheet("Big folders", ["Size (GB)", "Folder"],
                  [(round(n / storage.GB, 2), p) for n, p in storage.big_folders(s, 25)], (12, 100), 1)
        sheet("Biggest files", ["Size (MB)", "Last changed", "File"],
              [(mb(n), day(t), p) for n, t, p in storage.biggest(s, 100)], (12, 14, 110), 2)
        sheet("Old files", ["Size (MB)", "Last changed", "File"],
              [(mb(n), day(t), p) for n, t, p in storage.old(s)[:1000]], (12, 14, 110), 2,
              note="Not changed for 6 months or more. Not changed does not mean not needed.")
        if self._dupes is not None:
            sheet("Duplicates", ["Group", "Size (MB)", "File"],
                  [(i, mb(n), p) for i, (n, ps) in enumerate(self._dupes[:500], 1) for p in ps], (8, 12, 110), 2,
                  note="Files in one group have exactly the same content.")
        self.report.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.report.with_suffix(".tmp.xlsx")
        try:
            wb.save(tmp)
            os.replace(tmp, self.report)
        finally:
            tmp.unlink(missing_ok=True)

    def _open_report(self, d, ctx):
        if not self.report.is_file():
            return Result(True, "There is no report yet. Ask me: 'storage kahan bhara hai'.")
        if not ctx.live:
            return Result(True, f"[DRY-RUN] would open {self.report}", simulated=True)
        self._open(str(self.report))
        return Result(True, "Opening the storage report.")

    # ------------------------------------------------------------------ terminal
    def _terminal(self, d, ctx):
        """Runs also in dry-run: these commands change nothing."""
        try:
            head, out = terminal.answer(d.args, ctx.abort_event)
        except terminal.NotAllowed as e:
            return Result(True, f"I did not run '{d.args['cmd'][:60]}': {e}. I only run commands that look and change nothing.\n"
                                f"For example: {terminal.EXAMPLES}")
        except (OSError, TimeoutError) as e:
            return Result(False, f"the command did not work: {e}")
        rows = [r.strip() for r in out.split("\n") if r.strip()]
        for r in rows[:60]:
            ctx.io.say("    " + r)
        if not rows:
            return Result(True, f"{head} nothing was found.")
        if len(rows) == 1:
            return Result(True, f"{head} {rows[0]}")
        if len(rows) <= SHOWN:
            return Result(True, "\n".join([head, *rows]))
        if ctx.live:                                       # too long for a bubble: the whole text opens in Notepad
            self.output.parent.mkdir(parents=True, exist_ok=True)
            self.output.write_text(f"{head}\n\n{out}\n", encoding="utf-8-sig")
            self._open(str(self.output))
        return Result(True, "\n".join([head, *rows[:SHOWN - 1], f"... {len(rows) - SHOWN + 1} more lines" +
                                       (" are open in Notepad" if ctx.live else "")]))

    # ------------------------------------------------------------------ find a file
    @staticmethod
    def _show_in_folder(path):
        import subprocess
        subprocess.Popen(f'explorer.exe /select,"{path}"')  # a Windows path can never contain a quote

    def _find(self, d, ctx):
        words = d.args.get("words", "")
        hits = storage.find(words, self.roots, storage.exts_of(d.args.get("kind")), ctx.abort_event)
        what = (words + " " + (d.args.get("kind") or "")).strip()
        if not hits:
            return Result(True, f"I found no file with '{what}' in its name.")
        path = hits[0]
        if len(hits) > 1:
            top = hits[:5]
            rows = [f"{i}. {os.path.basename(p)[:44]} ({os.path.basename(os.path.dirname(p))[:18]})" for i, p in enumerate(top, 1)]
            self._lines(ctx, hits[:20])
            try:
                ans = ctx.io.ask(f"I found {len(hits)}{'+' if len(hits) >= 200 else ''} files. Which number should I open?\n"
                                 + "\n".join(rows))
            except (EOFError, KeyboardInterrupt):
                ans = ""
            i = pick(ans, [os.path.basename(p) for p in top])
            if i is None:
                return Result(True, f"I found {len(hits)} files for '{what}' and opened none.")
            path = top[i]
        name, safe = os.path.basename(path), os.path.splitext(path)[1].lower() in SAFE
        if not ctx.live:
            return Result(True, f"[DRY-RUN] would {'open' if safe else 'show'} {path}", simulated=True)
        ctx.io.say(f"  {path}")
        (self._open if safe else self._reveal)(path)
        return Result(True, f"Opening {name}." if safe else f"{name} is a program or special file, so I only show you its folder.")

    # ------------------------------------------------------------------ the web is Spider-Man's
    def _web(self, d, ctx):
        q = d.args.get("query") or re.sub(r"^\W*(?:hey )?jarvis\W*", "", d.args.get("text", ""), flags=re.I)
        if not self.web or not q:
            return Result(True, HELP)
        go = Decision("spider_man", "web.search", "asked through Jarvis",
                      {"browser": None, "profile": None, "engine": None, "query": q})
        safety.authorize("spider_man", go.action, self.web.prefixes)
        if safety.needs_generic_confirm(go.action, ctx.cfg.get("permission_level", "strict")) and not ctx.io.confirm(
                "  Search the web for this? (yes/no): ", CONFIRM_WORDS):
            return Result(True, "Cancelled - nothing was changed.")
        return self.web.execute(go, ctx)
