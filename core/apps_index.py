"""Universal local app index -> memory/apps_index.json.

Sources: Start Menu .lnk shortcuts (all-users + current user), Registry 'App Paths', built-in Windows tools,
and currently running windows. Launching only ever uses a target FROM THIS INDEX (never a raw user string),
started without a shell, so a spoken name can't inject a command.
"""
from __future__ import annotations

import difflib
import json
import os
import re
import subprocess
import time
from pathlib import Path

from .paths import MEMORY_DIR
from .text import norm

INDEX_PATH = MEMORY_DIR / "apps_index.json"
MAX_AGE_SEC = 24 * 3600
_SKIP_WORDS = ("uninstall", "readme", "read me", "help", "documentation", "release notes", "website",
               "license", "manual", "changelog", "what's new", "support")
_GENERIC = {"app", "application", "the", "my", "program", "software", "window", "ko", "wala", "wali"}

# Built-ins that have no Start Menu .lnk (or are UWP/URI-based)
BUILTINS = {
    "notepad": "notepad.exe", "calculator": "calc.exe", "paint": "mspaint.exe",
    "command prompt": "cmd.exe", "file explorer": "explorer.exe", "task manager": "taskmgr.exe",
    "settings": "ms-settings:", "control panel": "control.exe", "snipping tool": "ms-screenclip:",
    "registry editor": "regedit.exe",
}
# Common spoken short forms -> words that appear in real app names
ALIASES = {"vs code": "visual studio code", "vscode": "visual studio code", "ppt": "powerpoint",
           "calc": "calculator", "explorer": "file explorer", "cmd": "command prompt",
           "chrome": "google chrome", "word": "word", "excel": "excel", "edge": "microsoft edge",
           "terminal": "terminal", "whatsapp": "whatsapp", "teams": "teams"}


def _entry(name: str, target: str, source: str) -> dict:
    return {"name": name, "key": norm(name), "target": target, "source": source}


def scan_start_menu(dirs=None) -> list[dict]:
    if dirs is None:
        dirs = [Path(os.environ.get("ProgramData", r"C:\ProgramData")) / "Microsoft/Windows/Start Menu/Programs",
                Path(os.environ.get("APPDATA", "")) / "Microsoft/Windows/Start Menu/Programs"]
    out = []
    for d in dirs:
        if not os.path.isdir(d):
            continue
        for root, _dirs, files in os.walk(d):
            for f in files:
                if not f.lower().endswith(".lnk"):  # .url = web links, not apps
                    continue
                name = f[:-4]
                if any(w in name.lower() for w in _SKIP_WORDS):
                    continue
                out.append(_entry(name, os.path.join(root, f), "startmenu"))
    return out


def scan_app_paths(reader=None) -> list[dict]:
    """reader() -> iterable of (exe_name, path). Default reads HKLM+HKCU App Paths."""
    if reader is None:
        reader = _read_app_paths_registry
    out = []
    for exe, path in reader():
        if path and path.lower().endswith(".exe"):
            out.append(_entry(os.path.splitext(exe)[0], path, "apppaths"))
    return out


def _read_app_paths_registry():
    import winreg
    sub = r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths"
    for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
        try:
            with winreg.OpenKey(hive, sub) as key:
                for i in range(winreg.QueryInfoKey(key)[0]):
                    exe = winreg.EnumKey(key, i)
                    try:
                        with winreg.OpenKey(key, exe) as k:
                            val = winreg.QueryValueEx(k, "")[0]
                        yield exe, os.path.expandvars(str(val).strip().strip('"'))
                    except OSError:
                        continue
        except OSError:
            continue


def scan_running(windows) -> list[dict]:
    out = []
    for w in windows:
        if w.path and w.exe not in ("?", "explorer.exe", "applicationframehost.exe"):
            out.append(_entry(os.path.splitext(w.exe)[0], w.path, "running"))
    return out


def build(windows=(), start_dirs=None, reg_reader=None) -> dict:
    apps = scan_start_menu(start_dirs) + scan_app_paths(reg_reader) + \
        [_entry(n, t, "builtin") for n, t in BUILTINS.items()] + scan_running(windows)
    seen, uniq = set(), []
    for a in apps:
        k = (a["key"], a["target"].lower())
        if k not in seen:
            seen.add(k); uniq.append(a)
    return {"version": 1, "built": int(time.time()), "apps": uniq}


def save(index: dict, path: Path = INDEX_PATH) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(index, indent=1, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


def load(path: Path = INDEX_PATH) -> dict | None:
    try:
        idx = json.loads(Path(path).read_text(encoding="utf-8"))
        return idx if isinstance(idx.get("apps"), list) else None
    except (OSError, ValueError, AttributeError):
        return None


def is_stale(index: dict | None) -> bool:
    return not index or time.time() - index.get("built", 0) > MAX_AGE_SEC


# ------------------------------------------------------------------ name resolution
_SOURCE_RANK = {"startmenu": 0, "apppaths": 1, "builtin": 2, "running": 3}


def clean_query(q: str) -> str:
    words = [w for w in norm(q).split() if w not in _GENERIC]
    q = " ".join(words)
    return ALIASES.get(q, q)


def score(query: str, key: str) -> float:
    if not query or not key:
        return 0.0
    if key == query:
        return 100.0
    qt, kt = query.split(), key.split()
    if key.startswith(query + " ") or key.startswith(query):
        return 85.0
    if all(t in kt for t in qt):
        return 75.0 - min(len(kt) - len(qt), 10)  # fewer extra words = better
    if all(any(k.startswith(t) for k in kt) for t in qt):
        return 60.0
    if len(query) >= 4 and query in key:  # 'word' in 'winword'
        return 50.0
    r = difflib.SequenceMatcher(None, query, key).ratio()
    return r * 55.0 if r >= 0.78 else 0.0


def resolve(index: dict, query: str) -> list[dict]:
    """Best matches first; empty if nothing plausible. Caller decides on ambiguity."""
    q = clean_query(query)
    scored = [(score(q, a["key"]), a) for a in index.get("apps", [])]
    scored = [(s, a) for s, a in scored if s > 0]
    scored.sort(key=lambda t: (-t[0], _SOURCE_RANK.get(t[1]["source"], 9), len(t[1]["key"])))
    out, seen = [], set()
    for s, a in scored:
        if a["key"] in seen:
            continue
        seen.add(a["key"]); out.append({**a, "score": s})
    return out


# What people say -> a word in the app's name. Offered first when a name was half heard, and told to the speech model.
SPOKEN = {"Word": "word", "Excel": "excel", "PowerPoint": "powerpoint", "VS Code": "visual studio code", "Chrome": "google chrome",
          "Edge": "microsoft edge", "YouTube": "youtube", "Gmail": "gmail", "WhatsApp": "whatsapp", "Notepad": "notepad", "Calculator": "calculator",
          "Paint": "paint", "Settings": "settings", "File Explorer": "file explorer", "Teams": "ms teams", "Zoom": "zoom workplace",
          "Outlook": "outlook", "OneNote": "onenote", "Spotify": "spotify", "Android Studio": "android studio", "Telegram": "telegram",
          "Task Manager": "task manager", "GitHub Desktop": "github desktop", "PyCharm": "pycharm", "Firefox": "firefox", "VLC": "vlc media player"}


def spoken_names(index: dict | None) -> list[str]:
    """The well-known apps that are on this PC."""
    keys = {a["key"] for a in (index or {}).get("apps", [])}
    return [n for n, key in SPOKEN.items() if any(k == key or k.startswith(key + " ") for k in keys)]


def _sound(s: str) -> str:
    """Roughly how it sounds: vowels and a soft r / h / w are often lost or swapped by the speech model."""
    s = norm(s).replace("ph", "f").replace("ck", "k").replace("x", "ks").replace("q", "k").replace("z", "s").replace("v", "w")
    s = re.sub(r"c(?=[eiy])", "s", s).replace("c", "k")
    s = "".join(ch for i, ch in enumerate(s) if ch not in "aeiouyhr " or (i == 0 and ch in "aeiouyhr"))
    return re.sub(r"(.)\1+", r"\1", "a" + s[1:] if s[:1] in "aeiouy" else s)


def sounds_like(index: dict | None, query: str, floor: float = 0.69) -> list[dict]:
    """Installed apps whose name sounds like a misheard one, best first (at most 3). Only ever used to ask, never to open."""
    q = clean_query(query)
    if len(q) < 3 or not index:
        return []
    ratio = lambda a, b: difflib.SequenceMatcher(None, a, b, autojunk=False).ratio()
    hits = []
    for name in spoken_names(index):
        n = norm(name)
        s = 0.45 * ratio(q.replace(" ", ""), n.replace(" ", "")) + 0.55 * ratio(_sound(q), _sound(n))
        if s >= floor:
            hits.append((s, name))
    return [{**resolve(index, name)[0], "name": name, "score": s} for s, name in sorted(hits, reverse=True)[:3]]


def is_ambiguous(matches: list[dict]) -> bool:
    return len(matches) > 1 and matches[0]["score"] < 100 and matches[0]["score"] - matches[1]["score"] < 5


def launch(entry: dict, starter=None) -> None:
    """Shortcut/URI -> ShellExecute (os.startfile). .exe -> Popen with an argument LIST, no shell."""
    target = entry["target"]
    if starter:
        return starter(target)
    if target.lower().endswith(".exe") and os.path.isabs(target):
        subprocess.Popen([target], close_fds=True)
    else:
        os.startfile(target)  # .lnk or ms-settings: style URI or a bare system exe name


def match_windows(query: str, windows) -> list:
    """Running windows whose exe name or title contains every query word (Z-order kept)."""
    q = clean_query(query)
    toks = q.split()
    if not toks:
        return []
    hits = []
    for w in windows:
        hay = norm(os.path.splitext(w.exe)[0] + " " + w.title)
        if all(t in hay for t in toks):
            hits.append(w)
    if not hits and q != norm(query):  # alias expansion missed; try raw words
        return match_windows_raw(query, windows)
    return hits


def match_windows_raw(query: str, windows) -> list:
    toks = [t for t in norm(query).split() if t not in _GENERIC]
    return [w for w in windows if toks and all(t in norm(os.path.splitext(w.exe)[0] + " " + w.title) for t in toks)]
