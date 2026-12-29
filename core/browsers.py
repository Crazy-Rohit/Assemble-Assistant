"""Multi-browser engine: detection, profiles, system default, URL safety, universal keyboard shortcuts.

Everything that touches the registry / disk is injectable so it can be unit-tested without real browsers.
Reads profile metadata only (names, folder ids): NEVER cookies, passwords, history or login data.
"""
from __future__ import annotations

import configparser
import json
import os
import re
import urllib.parse
from dataclasses import dataclass, field

from .text import norm


@dataclass(frozen=True)
class Spec:
    key: str
    name: str
    exe: str
    kind: str                      # chromium | firefox | opera | other
    data: tuple                    # (ENVVAR, relative user-data dir)
    progids: tuple
    installs: tuple                # ((ENVVAR, relative exe path), ...)
    words: tuple = ()              # spoken names


KNOWN = (
    Spec("chrome", "Google Chrome", "chrome.exe", "chromium", ("LOCALAPPDATA", r"Google\Chrome\User Data"),
         ("ChromeHTML",), (("ProgramFiles", r"Google\Chrome\Application\chrome.exe"),
                           ("ProgramFiles(x86)", r"Google\Chrome\Application\chrome.exe"),
                           ("LOCALAPPDATA", r"Google\Chrome\Application\chrome.exe")), ("chrome", "google chrome")),
    Spec("edge", "Microsoft Edge", "msedge.exe", "chromium", ("LOCALAPPDATA", r"Microsoft\Edge\User Data"),
         ("MSEdgeHTM",), (("ProgramFiles(x86)", r"Microsoft\Edge\Application\msedge.exe"),
                          ("ProgramFiles", r"Microsoft\Edge\Application\msedge.exe")), ("edge", "microsoft edge")),
    Spec("brave", "Brave", "brave.exe", "chromium", ("LOCALAPPDATA", r"BraveSoftware\Brave-Browser\User Data"),
         ("BraveHTML",), (("ProgramFiles", r"BraveSoftware\Brave-Browser\Application\brave.exe"),
                          ("LOCALAPPDATA", r"BraveSoftware\Brave-Browser\Application\brave.exe")), ("brave",)),
    Spec("vivaldi", "Vivaldi", "vivaldi.exe", "chromium", ("LOCALAPPDATA", r"Vivaldi\User Data"),
         ("VivaldiHTM",), (("LOCALAPPDATA", r"Vivaldi\Application\vivaldi.exe"),
                           ("ProgramFiles", r"Vivaldi\Application\vivaldi.exe")), ("vivaldi",)),
    Spec("chromium", "Chromium", "chrome.exe", "chromium", ("LOCALAPPDATA", r"Chromium\User Data"),
         ("ChromiumHTM",), (("LOCALAPPDATA", r"Chromium\Application\chrome.exe"),), ("chromium",)),
    Spec("firefox", "Mozilla Firefox", "firefox.exe", "firefox", ("APPDATA", r"Mozilla\Firefox"),
         ("FirefoxURL", "FirefoxHTML"), (("ProgramFiles", r"Mozilla Firefox\firefox.exe"),
                                         ("ProgramFiles(x86)", r"Mozilla Firefox\firefox.exe")), ("firefox",)),
    Spec("opera_gx", "Opera GX", "opera.exe", "opera", ("APPDATA", r"Opera Software\Opera GX Stable"),
         ("OperaGXStable",), (("LOCALAPPDATA", r"Programs\Opera GX\opera.exe"),), ("opera gx",)),
    Spec("opera", "Opera", "opera.exe", "opera", ("APPDATA", r"Opera Software\Opera Stable"),
         ("OperaStable",), (("LOCALAPPDATA", r"Programs\Opera\opera.exe"),), ("opera",)),
)
BROWSER_WORDS = sorted({w for s in KNOWN for w in s.words}, key=len, reverse=True)


@dataclass
class Browser:
    key: str
    name: str
    exe_path: str
    kind: str
    data_dir: str = ""
    progids: tuple = ()
    profiles: list = field(default_factory=list)


# ------------------------------------------------------------------ detection
def _expand(env, var, rel):
    base = env.get(var)
    return os.path.join(base, rel) if base else ""


def detect(env=None, exists=os.path.exists, start_menu_internet=None, profile_loader=None) -> list[Browser]:
    """Known browsers by install path + any other registered browser (StartMenuInternet)."""
    env = env if env is not None else os.environ
    found: list[Browser] = []
    taken: set[str] = set()
    for s in KNOWN:
        for var, rel in s.installs:
            p = _expand(env, var, rel)
            if p and exists(p) and os.path.normcase(p) not in taken:
                taken.add(os.path.normcase(p))
                found.append(Browser(s.key, s.name, p, s.kind, _expand(env, *s.data), s.progids))
                break
    for name, exe in (start_menu_internet() if start_menu_internet else _read_start_menu_internet()):
        if exe and exists(exe) and os.path.normcase(exe) not in taken:
            taken.add(os.path.normcase(exe))
            found.append(Browser(norm(name).replace(" ", "_"), name, exe, "other"))
    loader = profile_loader or load_profiles
    for b in found:
        b.profiles = loader(b)
    return found


def _read_start_menu_internet():
    try:
        import winreg
    except ImportError:
        return []
    out = []
    for hive, sub in ((winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Clients\StartMenuInternet"),
                      (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Clients\StartMenuInternet"),
                      (winreg.HKEY_CURRENT_USER, r"SOFTWARE\Clients\StartMenuInternet")):
        try:
            with winreg.OpenKey(hive, sub) as key:
                for i in range(winreg.QueryInfoKey(key)[0]):
                    name = winreg.EnumKey(key, i)
                    try:
                        with winreg.OpenKey(key, name + r"\shell\open\command") as k:
                            cmd = winreg.QueryValueEx(k, "")[0]
                        exe = cmd.split('"')[1] if cmd.startswith('"') else cmd.split(" ")[0]
                        try:
                            with winreg.OpenKey(key, name) as k2:
                                name = winreg.QueryValueEx(k2, "")[0] or name
                        except OSError:
                            pass
                        out.append((name, exe))
                    except (OSError, IndexError):
                        continue
        except OSError:
            continue
    return out


# ------------------------------------------------------------------ profiles (metadata only)
def chromium_profiles(data_dir: str) -> list[dict]:
    try:
        with open(os.path.join(data_dir, "Local State"), encoding="utf-8") as f:
            cache = json.load(f)["profile"]["info_cache"]
        return [{"dir": d, "name": v.get("name", d)} for d, v in sorted(cache.items())]
    except Exception:
        return []


def firefox_profiles(ff_dir: str) -> list[dict]:
    ini = os.path.join(ff_dir, "profiles.ini")
    cp = configparser.ConfigParser(interpolation=None)
    try:
        if not cp.read(ini, encoding="utf-8"):
            return []
    except configparser.Error:
        return []
    install_defaults = {cp[s].get("Default", "") for s in cp.sections() if s.startswith("Install")}
    out = []
    for s in cp.sections():
        if s.startswith("Profile") and cp[s].get("Name"):
            path = cp[s].get("Path", "")
            out.append({"name": cp[s]["Name"], "dir": path,
                        "default": cp[s].get("Default") == "1" or path in install_defaults})
    return out


def load_profiles(b: Browser) -> list[dict]:
    if b.kind == "chromium" and b.data_dir:
        return chromium_profiles(b.data_dir)
    if b.kind == "firefox" and b.data_dir:
        return firefox_profiles(b.data_dir)
    return []  # Opera / unknown browsers: no supported profile switching


def find_profile(b: Browser, query: str) -> list[dict]:
    q = norm(query)
    exact = [p for p in b.profiles if q in (norm(p["name"]), norm(p["dir"]))]
    if exact:
        return exact
    return [p for p in b.profiles if q and (q in norm(p["name"]) or q in norm(p["dir"]))]


# ------------------------------------------------------------------ choosing a browser
def default_browser_key(browsers: list[Browser], progid: str | None = None) -> str | None:
    if progid is None:
        progid = _read_https_progid()
    if not progid:
        return None
    for b in browsers:
        if any(progid.startswith(p) for p in b.progids):
            return b.key
    return None


def _read_https_progid() -> str | None:
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\Shell\Associations"
                                                      r"\UrlAssociations\https\UserChoice") as k:
            return winreg.QueryValueEx(k, "ProgId")[0]
    except (OSError, ImportError):
        return None


def by_word(browsers: list[Browser], text: str) -> Browser | None:
    """The browser named in the (normalized) text, if any. Longest name wins ('opera gx' over 'opera')."""
    for w in BROWSER_WORDS:
        if re.search(rf"\b{re.escape(w)}\b", text):
            spec = next(s for s in KNOWN if w in s.words)
            return next((b for b in browsers if b.key == spec.key), None) or Browser(spec.key, spec.name, "", spec.kind)
    return None


def windows_of(b: Browser, windows) -> list:
    p = os.path.normcase(b.exe_path) if b.exe_path else ""
    exe = os.path.basename(b.exe_path).lower() if b.exe_path else ""
    return [w for w in windows if (p and w.path and os.path.normcase(w.path) == p) or (not w.path and w.exe == exe)]


def browser_of_window(browsers: list[Browser], w) -> Browser | None:
    for b in browsers:
        if windows_of(b, [w]):
            return b
    return None


# ------------------------------------------------------------------ URLs, search, launch args
_TLDS = "com|org|net|in|io|dev|ai|edu|gov|co|app|me|tv|us|uk|info|biz|xyz|so|gg|ly|news|blog|site|online|tech"
_DOMAIN = re.compile(rf"^(www\.)?[a-z0-9-]+(\.[a-z0-9-]+)*\.({_TLDS})(:\d+)?(/\S*)?$", re.I)
SITES = {"youtube": "https://www.youtube.com", "gmail": "https://mail.google.com",
         "google": "https://www.google.com", "github": "https://github.com", "wikipedia": "https://www.wikipedia.org",
         "linkedin": "https://www.linkedin.com", "chatgpt": "https://chatgpt.com", "claude": "https://claude.ai",
         "canva": "https://www.canva.com", "whatsapp": "https://web.whatsapp.com"}
ENGINES = {"google": "https://www.google.com/search?q={}", "youtube": "https://www.youtube.com/results?search_query={}",
           "bing": "https://www.bing.com/search?q={}", "duckduckgo": "https://duckduckgo.com/?q={}",
           "wikipedia": "https://en.wikipedia.org/w/index.php?search={}"}


def normalize_url(s: str) -> str | None:
    """http(s) only. Rejects javascript:, file:, data:, chrome:// and anything starting with '-' (flag injection)."""
    s = (s or "").strip().strip("\"'")
    if re.match(r"^https?://", s, re.I):
        url = s
    elif _DOMAIN.match(s):
        url = "https://" + s
    else:
        return None
    p = urllib.parse.urlsplit(url)
    if p.scheme.lower() not in ("http", "https") or not p.hostname or re.search(r"[\s\"<>\x00-\x1f]", url):
        return None
    return url


def search_url(engine: str | None, query: str) -> str | None:
    tpl = ENGINES.get(engine or "")
    return tpl.format(urllib.parse.quote_plus(query)) if tpl else None


def launch_args(b: Browser, profile: dict | None = None, url: str | None = None) -> list[str]:
    if not b.exe_path:
        raise ValueError(f"{b.name} is not installed")
    if url is not None and normalize_url(url) != url:
        raise ValueError("refusing a non-http(s) URL")
    args = [b.exe_path]
    if profile:
        if b.kind == "chromium":
            args.append(f"--profile-directory={profile['dir']}")
        elif b.kind == "firefox":
            args += ["-P", profile["name"]]
        else:
            raise ValueError(f"{b.name} does not support profile switching")
    if url:
        args += (["-new-tab", url] if b.kind == "firefox" else [url])
    return args


# Universal shortcuts: identical in Chrome, Edge, Brave, Vivaldi, Opera, Firefox.
KEYS = {"new_tab": ("ctrl", "t"), "close_tab": ("ctrl", "w"), "reopen_tab": ("ctrl", "shift", "t"),
        "next_tab": ("ctrl", "tab"), "prev_tab": ("ctrl", "shift", "tab"), "last_tab": ("ctrl", "9"),
        "back": ("alt", "left"), "forward": ("alt", "right"), "refresh": ("f5",), "address_bar": ("ctrl", "l"),
        "new_window": ("ctrl", "n")}


def tab_keys(n: int) -> tuple:
    if not 1 <= n <= 8:
        raise ValueError("tab number must be 1-8 (use 'last tab' for the last one)")
    return ("ctrl", str(n))
