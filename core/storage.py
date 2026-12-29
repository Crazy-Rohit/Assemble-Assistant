"""Looks at the disk for J.A.R.V.I.S.: what fills it, biggest / old / duplicate files, find by name. READ-ONLY: nothing
here changes, moves or deletes a file. One pass over your own files
answers most questions; program folders are only counted when you ask what fills the disk. Kept for 15 minutes.

Files that exist only in the cloud (OneDrive "online-only") count as 0 bytes and are never opened: reading one would
download it. Links to other folders are not followed, so nothing is counted twice."""
from __future__ import annotations

import ctypes
import hashlib
import heapq
import os
import re
import threading
import time
from collections import deque
from dataclasses import dataclass, field

from .text import norm

MB, GB = 1 << 20, 1 << 30
KEEP_SEC = 900
_CLOUD = 0x1000 | 0x40000 | 0x400000            # OFFLINE | RECALL_ON_OPEN | RECALL_ON_DATA_ACCESS
_LINKS = (0xA000000C, 0xA0000003)               # symlink, junction
_SYSTEM = {"windows": "Windows", "program files": "Apps", "program files (x86)": "Apps", "programdata": "Apps",
           "$recycle.bin": "Recycle Bin", "system volume information": "Windows", "recovery": "Windows",
           "$windows.~bt": "Windows", "$winreagent": "Windows", "perflogs": "Windows", "windows.old": "Windows",
           "msocache": "Apps", "onedrivetemp": "Windows", "config.msi": "Windows"}
_CODE = {".git", "node_modules", "site-packages", "__pycache__", ".venv", "venv", ".gradle", ".vscode", ".cache", ".conda",
         ".nuget", ".cargo", ".rustup", ".m2", ".android", "anaconda3", "miniconda3"}
KINDS = {k: name for name, exts in {
    "Videos": "mp4 mkv avi mov wmv flv webm m4v 3gp mpg mpeg ts",
    "Photos": "jpg jpeg png gif bmp heic webp tif tiff raw cr2 nef psd svg",
    "Music": "mp3 wav flac aac m4a ogg wma opus",
    "Documents": "pdf doc docx xls xlsx xlsm csv ppt pptx txt rtf odt ods epub md one",
    "Zip and setup files": "zip rar 7z gz tar iso msi exe msix cab",
    "AI models": "gguf safetensors onnx pt pth"}.items() for k in ("." + e for e in exts.split())}


def human(n: float) -> str:
    return f"{n / GB:.1f} GB" if n >= GB else f"{n / MB:.0f} MB" if n >= MB else f"{n / 1024:.0f} KB"


class Stopped(Exception):
    pass


@dataclass
class Scan:
    drive: str
    when: float = 0.0
    took: float = 0.0
    total: int = 0
    free: int = 0
    kinds: dict = field(default_factory=dict)       # "Videos" -> bytes
    folders: dict = field(default_factory=dict)     # path -> bytes with everything inside (upper levels only)
    files: list = field(default_factory=list)       # your own files of 1 MB and more: (bytes, modified, path)
    seen: int = 0
    denied: int = 0
    later: list = field(default_factory=list)       # program / code folders not counted yet
    complete: bool = False                          # program folders were looked at too
    partial: bool = False                           # ... but not all of them: that took too long


class _gentle:
    """Below-normal priority for this thread, so the laptop stays usable during a scan. (Windows' background mode also
    lowers the disk priority: on a busy laptop a scan then took over 5 minutes.)"""

    def __enter__(self):
        self._set(-1)

    def __exit__(self, *_exc):
        self._set(0)

    @staticmethod
    def _set(mode):
        try:
            k = ctypes.windll.kernel32
            k.GetCurrentThread.restype = ctypes.c_void_p
            k.SetThreadPriority(ctypes.c_void_p(k.GetCurrentThread()), mode)
        except Exception:
            pass


def _check(stop):
    if stop is not None and stop.is_set():
        raise Stopped


def _entries(path):
    try:
        with os.scandir(path) as it:
            yield from it
    except OSError:
        yield None


def _walk(s: Scan, todo: list, everything: bool, stop, progress, depth: int, workers: int,
          until: float = float("inf")) -> int:
    """Counts the folders in `todo` and all below them. Folders are read by a few threads, because nearly all the time is
    waiting for the disk. Program / code folders are left in s.later unless everything=True."""
    base, turn = s.drive.rstrip("\\/"), threading.Condition()
    busy, failed = [0], []
    if everything:                                           # upper levels first: big files are rarely deep down
        todo = deque(sorted(todo, key=lambda j: j[1]))

    def one(job, out: Scan, found: list):
        path, level, inside, own, up = job
        size = 0
        for e in _entries(path):
            if e is None:
                out.denied += 1
                continue
            try:
                st = e.stat(follow_symlinks=False)
                if e.is_dir(follow_symlinks=False):
                    if getattr(st, "st_reparse_tag", 0) in _LINKS:
                        continue
                    low = e.name.lower()
                    if level == 0 and _SYSTEM.get(low) == "Windows":
                        continue                              # not counted file by file: see finish()
                    kind = inside or (_SYSTEM.get(low) if level == 0 else "Apps" if low == "appdata" else None)
                    mine = own and kind is None and low not in _CODE
                    full = f"{base}\\{e.name}" if level == 0 else f"{path}\\{e.name}"
                    child = (full, level + 1, kind, mine, up + (full,) if level < depth else up)
                    (found if mine or everything else out.later).append(child)
                    continue
                out.seen += 1
                if st.st_file_attributes & _CLOUD or getattr(st, "st_reparse_tag", 0) in _LINKS:
                    continue
                n = st.st_size
                size += n
                kind = inside or ("Windows" if level == 0 and st.st_file_attributes & 4 else
                                  KINDS.get(os.path.splitext(e.name)[1].lower(), "Other files"))
                out.kinds[kind] = out.kinds.get(kind, 0) + n
                if own and n >= MB and kind != "Windows":
                    out.files.append((n, st.st_mtime, f"{base}\\{e.name}" if level == 0 else e.path))
            except OSError:
                out.denied += 1
        for p in up:
            out.folders[p] = out.folders.get(p, 0) + size

    def work():
        out = Scan(s.drive)
        try:
            with _gentle():
                while True:
                    with turn:
                        while not todo and busy[0] and not failed:
                            turn.wait(0.5)
                        if not todo or failed or (stop is not None and stop.is_set()) or time.monotonic() > until:
                            break
                        job = todo.popleft() if everything else todo.pop()
                        busy[0] += 1
                    found: list = []
                    try:
                        one(job, out, found)
                    finally:
                        with turn:
                            busy[0] -= 1
                            todo.extend(found)
                            s.seen += out.seen
                            out.seen = 0
                            turn.notify_all()
        except Exception as e:
            failed.append(e)
        with turn:
            s.denied += out.denied
            s.files += out.files
            s.later += out.later
            for mine, theirs in ((s.kinds, out.kinds), (s.folders, out.folders)):
                for k, v in theirs.items():
                    mine[k] = mine.get(k, 0) + v
            turn.notify_all()

    team = [threading.Thread(target=work, name=f"storage-{i}", daemon=True) for i in range(workers)]
    told = time.monotonic()
    for t in team:
        t.start()
    for t in team:
        while t.is_alive():
            t.join(0.5)
            if progress and time.monotonic() - told > 10:
                told = time.monotonic()
                progress(s.seen)
    _check(stop)
    if failed:
        raise failed[0]
    return len(todo)                                          # folders not reached in time


def scan(drive: str, stop=None, progress=None, everything: bool = True, depth: int = 5, workers: int = 4) -> Scan:
    """everything=False: only your own files, much faster (enough for biggest / old / duplicate files)."""
    drive = os.path.abspath(drive)
    s, t0 = Scan(drive, time.time()), time.monotonic()
    _walk(s, [(drive, 0, None, True, ())], False, stop, progress, depth, workers)
    s.took = time.monotonic() - t0
    return finish(s, stop, progress, depth, workers) if everything else s


def finish(s: Scan, stop=None, progress=None, depth: int = 5, workers: int = 4, limit: float = 60) -> Scan:
    """Adds the program folders to a scan of your own files. A stopped finish() leaves s as it was. There can be half a
    million small program files, so after `limit` seconds it ends: "Apps, Windows and system files" is then one number (still exact:
    the used space minus your own files) and .partial is set."""
    import copy
    import shutil
    if s.complete:
        return s
    full, t0 = copy.deepcopy(s), time.monotonic()
    todo, full.later = full.later, []
    left = _walk(full, todo, True, stop, progress, depth, workers, t0 + limit)
    use = shutil.disk_usage(s.drive)
    full.total, full.free, full.complete = use.total, use.free, True
    full.partial = left > 0
    if full.partial:
        full.kinds = {k: v for k, v in s.kinds.items() if k not in ("Apps", "Windows", "Recycle Bin")}
    if os.path.dirname(s.drive) == s.drive:                   # Windows = what is left of the used space
        rest = use.total - use.free - sum(full.kinds.values())
        if rest > 0:
            name = "Apps, Windows and system files" if full.partial else "Windows"
            full.kinds[name] = full.kinds.get(name, 0) + rest
    full.took += time.monotonic() - t0
    return full


def big_folders(s: Scan, n: int = 10) -> list:
    """[(bytes, path)]: the folders that explain the space. A folder that is nearly all one subfolder, and the plain
    containers (Users, your own folder, AppData), are replaced by what is inside them."""
    kids: dict = {}
    for p, size in s.folders.items():
        kids.setdefault(os.path.dirname(p), []).append((size, p))
    home = os.path.normcase(os.path.expanduser("~"))
    box = {os.path.dirname(home), home, home + "\\appdata", home + "\\appdata\\local", home + "\\appdata\\roaming"}
    heap = [(-size, p) for size, p in kids.get(s.drive, [])]
    heapq.heapify(heap)
    out = []
    while heap and len(out) < n:
        size, p = heapq.heappop(heap)
        inner = kids.get(p, [])
        if inner and (os.path.normcase(p) in box or max(inner)[0] > 0.7 * -size) and \
                os.path.basename(p).lower() not in _SYSTEM:
            for ksize, kp in inner:
                heapq.heappush(heap, (-ksize, kp))
        else:
            out.append((-size, p))
    return out


def biggest(s: Scan, n: int = 20) -> list:
    return heapq.nlargest(n, s.files)


def old(s: Scan, days: int = 183, now: float | None = None) -> list:
    """Your files not changed for that long, biggest first."""
    limit = (now or time.time()) - days * 86400
    return sorted((f for f in s.files if f[1] < limit), reverse=True)


def _hash(path, stop, limit=None) -> bytes | None:
    try:
        if os.stat(path).st_file_attributes & _CLOUD:     # checked again right before opening
            return None
        h, left = hashlib.blake2b(digest_size=20), limit
        with open(path, "rb") as f:
            while True:
                _check(stop)
                block = f.read(MB if left is None else min(MB, left))
                if not block:
                    return h.digest()
                h.update(block)
                if left is not None:
                    left -= len(block)
    except OSError:
        return None


def duplicates(s: Scan, stop=None) -> list:
    """[(bytes, [paths])] of files whose CONTENT is the same, biggest waste first. Names do not matter."""
    by_size: dict = {}
    for n, _t, p in s.files:
        by_size.setdefault(n, []).append(p)
    out = []
    for n, paths in sorted(by_size.items(), reverse=True):
        if len(paths) < 2:
            continue
        groups = {None: paths}
        for limit in ((64 * 1024, None) if n > 64 * 1024 else (None,)):   # the start first: most stop there
            split: dict = {}
            for key, ps in groups.items():
                for p in ps:
                    h = _hash(p, stop, limit)
                    if h is not None:
                        split.setdefault((key, h), []).append(p)
            groups = {k: v for k, v in split.items() if len(v) > 1}
        for ps in groups.values():
            ids, single = set(), []
            for p in sorted(ps, key=len):                 # two names of one stored file waste nothing
                try:
                    st = os.stat(p)
                except OSError:
                    continue
                if (st.st_dev, st.st_ino) not in ids:
                    ids.add((st.st_dev, st.st_ino)); single.append(p)
            if len(single) > 1:
                out.append((n, single))
    return sorted(out, key=lambda g: -g[0] * (len(g[1]) - 1))


def wasted(groups) -> int:
    return sum(n * (len(ps) - 1) for n, ps in groups)


# ------------------------------------------------------------------ find by name
def known_folder(name: str) -> str:
    """Desktop / Personal (= Documents), also when OneDrive has moved them."""
    try:
        import winreg as R
        with R.OpenKey(R.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders") as k:
            return os.path.expandvars(R.QueryValueEx(k, name)[0])
    except OSError:
        return os.path.join(os.path.expanduser("~"), {"Personal": "Documents"}.get(name, name))


def places() -> list:
    home = os.path.expanduser("~")
    first = [known_folder("Desktop"), known_folder("Personal"), os.path.join(home, "Downloads"),
             os.path.join(home, "Documents"), home]
    drives = [f"{c}:\\" for c in "CDEFGH" if os.path.isdir(f"{c}:\\") and ctypes.windll.kernel32.GetDriveTypeW(f"{c}:\\") == 3]
    return list(dict.fromkeys(p for p in first + drives if os.path.isdir(p)))


def find(words: str, roots=None, exts=(), stop=None, most: int = 200, sec: float = 25.0) -> list:
    """Files whose name has every word, best first. Your own folders only (no Windows / program / code folders)."""
    want = norm(words).replace("_", " ").split()
    if not want and not exts:
        return []
    hits, done, end = [], set(), time.monotonic() + sec
    for root in roots or places():
        todo = [os.path.abspath(root)]
        while todo and time.monotonic() < end and len(hits) < most:
            _check(stop)
            path = todo.pop()
            key = os.path.normcase(path)
            if key in done:
                continue
            done.add(key)
            for e in _entries(path):
                if e is None:
                    continue
                try:
                    low = e.name.lower()
                    if e.is_dir(follow_symlinks=False):
                        if low not in _CODE and low not in _SYSTEM and low != "appdata" and \
                                getattr(e.stat(follow_symlinks=False), "st_reparse_tag", 0) not in _LINKS:
                            todo.append(e.path)
                        continue
                    stem, ext = os.path.splitext(low)
                    if (exts and ext not in exts) or ext in (".lnk", ".tmp") or low.startswith("~$"):
                        continue
                    name = re.sub(r"[^\w]+|_", " ", stem)
                    if all(w in name for w in want):
                        whole = sum(w in name.split() for w in want)
                        hits.append((whole, name.strip() == " ".join(want), e.stat().st_mtime, e.path))
                except OSError:
                    continue
    return [h[3] for h in sorted(hits, key=lambda h: h[:3], reverse=True)]


# ------------------------------------------------------------------ what was asked?
_ACT = re.compile(r"\b(delete|remove|erase|trash|hata\w*|mita\w*|organi[sz]e|sort|saaf|clean|safai|rename|move|copy|paste|"
                  r"cut|make|new|naya|nayi|create|bana\w*|type|write|likho|bhejo|send|upload|download|close|band)\b")
_WEB = re.compile(r"\b(google|youtube|online|internet|web|website|browser|chrome|edge|tabs?|amazon|flipkart|news|weather|"
                  r"mausam)\b")
_FILE = re.compile(r"\b(files?|documents?|pdf|resume|cv|marksheet|certificate|invoice|aadhaa?r|pan card)\b"
                   r"|^(?=.*\b(?:my|mer[aei])\b).*\b(photos?|images?|pictures?|videos?|excel|ppt|presentation)\b")
_FIND = re.compile(r"\b(find|search|look for|locate|dh(?:oo|u)n?dh?o?|dhundho|dhoondho|khojo?|kaha+n? (?:hai|he|h|rakh\w*)|where is|"
                   r"where are)\b")
_STORAGE = re.compile(r"\b(storage|disk|space|jagah|jageh|c drive|d drive|drive)\b")
_WHY = re.compile(r"\b(kaha+n?|kis\w*|kaun\w*|kya|where|what|which|analy[sz]\w*|analysis|bhar\w*|full|kha\w*|taking|using|"
                  r"used|usage|zyada|details?|report|breakdown|check|scan|dikhao|show|batao)\b")
_EXT = {"pdf": (".pdf",), "excel": (".xlsx", ".xls", ".xlsm", ".csv"), "ppt": (".ppt", ".pptx"),
        "presentation": (".ppt", ".pptx"), "word file": (".docx", ".doc"), "photo": (".jpg", ".jpeg", ".png", ".heic", ".webp"),
        "image": (".jpg", ".jpeg", ".png", ".heic", ".webp"), "video": (".mp4", ".mkv", ".mov", ".avi", ".webm")}
_NOISE = set("""jarvis find search look for locate where is are my mera meri mere the a an file files document documents wala
wali naam name ka ki ke ko se please dhundo dhundho dhoondo dhoondho dhoond dhundh dhoondh khojo khoj kaha kahan hai he h rakha
rakhi open kholo khol karo kar do me mein in on laptop computer pc and aur dikhao show batao named called ek of from hain
to mujhe sab all which kis folder photo photos image images picture pictures video videos""".split())


def parse(text: str, named: bool = False):
    """(action, args) when the request is about files / storage on this PC, else None. named = "Jarvis, ..."."""
    t = norm(text)
    if _WEB.search(t) or "google drive" in t:
        return None
    if named and re.search(r"\breport\b", t) and re.search(r"\b(open|kholo?|dikhao|show)\b", t):
        return "intel.report", {}
    if _ACT.search(t):
        return None
    fresh = {"fresh": True} if re.search(r"\b(again|dobara|phir se|fresh|rescan)\b", t) else {}
    files = re.search(r"\b(files?|documents?|photos?|videos?)\b", t)
    if files and re.search(r"\b(duplicates?|dublicates?|duplicate|same|ek jais[aei]|do baar)\b", t):
        return "intel.dupes", fresh
    if files and re.search(r"\b(old|older|oldest|purani|purane|purana|unused)\b", t):
        m = re.search(r"(\d+) ?(din|days?|mahin\w*|months?|saal|sal|years?)", t)
        days = 183
        if m:
            days = max(1, int(m[1])) * (1 if m[2][0] == "d" else 30.5 if m[2].startswith("m") else 365)
        return "intel.old", {"days": int(days), **fresh}
    if re.search(r"\b(bad[aei]|big|biggest|large|largest|heavy|heaviest|bhari)\b", t):
        if files:
            return "intel.big", fresh
        if re.search(r"\bfolders?\b", t):
            return "intel.storage", fresh
    if _STORAGE.search(t) and not _FIND.sub("", t).startswith("open"):
        if named or (_WHY.search(t) and re.search(r"\b(kaha+n?|where|kis\w*|kaun\w*|which|analy\w*|bhar\w*|full kyu\w*|kha\w*|"
                                                  r"taking|using|breakdown|details?)\b", t)):
            return "intel.storage", fresh
    if _FIND.search(t) and (named or _FILE.search(t)) and not re.search(r"\b(who|what) is\b", t):
        kind = next((k for k in _EXT if re.search(rf"\b{k}s?\b", t)), None)
        skip = set(kind.split()) | {kind + "s"} if kind else set()
        words = " ".join(w for w in t.split() if w not in _NOISE and w not in skip)
        if words or kind:
            return "intel.find", {"words": words, **({"kind": kind} if kind else {})}
    return None


def exts_of(kind: str | None) -> tuple:
    return _EXT.get(kind or "", ())
