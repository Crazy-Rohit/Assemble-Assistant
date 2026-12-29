"""Spider-Man / Spidey / Peter - universal multi-browser engine (Chrome, Edge, Brave, Vivaldi, Chromium, Firefox,
Opera, Opera GX + any other registered browser).

Never reads/types passwords, never submits logins: on a login/verification page Captain America raises a warning.
URLs are opened by passing them to the browser process (argument list, no shell, http/https only).
"""
from __future__ import annotations

import os
import subprocess
import time
from types import SimpleNamespace

from core import browsers as B
from core import safety, winapi
from core.logger import get_log
from core.roster import ROSTER
from core.sysctl import Keys
from core.types import Context, Decision, Result

from .base import Agent, choose

DEFAULT_WIN = SimpleNamespace(list_windows=winapi.list_windows, foreground=winapi.foreground, focus=winapi.focus)


def login_warning(title: str | None) -> str | None:
    if safety.looks_like_login(title):
        get_log().warning("login page detected; automation paused")
        return (f"{ROSTER['captain'].name}: Login/verification page detected ('{title[:60]}'). "
                f"I never type passwords or submit logins - please do that part yourself.")
    return None


class SpiderMan(Agent):
    key = "spider_man"

    def __init__(self, win=None, keys=None, detector=None, default_progid=None, launcher=None, sleep=time.sleep):
        self.win, self.keys = win or DEFAULT_WIN, keys or Keys()
        self.detector = detector or B.detect
        self.default_progid = default_progid          # None = read the registry
        self.launcher = launcher or (lambda args: subprocess.Popen(args, close_fds=True))
        self.sleep = sleep
        self._browsers = None

    def browsers(self) -> list:
        if self._browsers is None:
            self._browsers = self.detector()
        return self._browsers

    def describe(self, d, ctx):
        a = d.args
        who = a.get("browser") or "your active/default browser"
        prof = f" (profile '{a['profile']}')" if a.get("profile") else ""
        if d.action == "web.tab":
            return f"{a.get('op', '').replace('_', ' ')}{' ' + str(a['n']) if a.get('n') else ''} in {who}"
        if d.action == "web.search":
            return f"Searching '{a.get('query') or '?'}'{' on ' + a['engine'] if a.get('engine') else ''} in {who}{prof}"
        return f"Opening {a.get('url') or who}{prof}" + (f" in {who}" if a.get("url") else "")

    # ------------------------------------------------------------------ choosing browser & profile
    def pick_browser(self, requested: str | None):
        installed = self.browsers()
        if requested:
            b = next((x for x in installed if x.key == requested), None)
            if b is None:
                raise LookupError(f"{requested} isn't installed. Found: {', '.join(x.name for x in installed) or 'none'}")
            return b, "requested"
        if not installed:
            raise LookupError("no browser detected on this PC")
        fg = self.win.foreground()
        b = B.browser_of_window(installed, fg) if fg else None
        if b:
            return b, "active"
        for w in self.win.list_windows():
            b = B.browser_of_window(installed, w)
            if b:
                return b, "running"
        key = B.default_browser_key(installed, self.default_progid)
        b = next((x for x in installed if x.key == key), None)
        return (b, "system default") if b else (installed[0], "first installed")

    def pick_profile(self, ctx, b, query):
        if not query:
            return None
        if b.kind not in ("chromium", "firefox"):
            raise LookupError(f"{b.name} doesn't support profile switching from the command line")
        hits = B.find_profile(b, query)
        if not hits:
            names = ", ".join(p["name"] for p in b.profiles) or "none found"
            raise LookupError(f"no {b.name} profile matches '{query}'. Available: {names}")
        if len(hits) > 1:
            ctx.io.say(f"  Several {b.name} profiles match '{query}':")
            p = choose(ctx.io, hits, lambda p: f"{p['name']}  ({p['dir']})")
            if p is None:
                raise LookupError("no profile chosen - cancelled")
            return p
        return hits[0]

    def _online_ok(self, ctx, what) -> bool:
        if ctx.cfg.get("mode") != "offline":
            return True
        return ctx.io.confirm(f"  Offline mode: {what} uses the internet. Type 'confirm' to allow this once: ")

    # ------------------------------------------------------------------ execute
    def execute(self, d: Decision, ctx: Context) -> Result:
        a, live = d.args, ctx.live
        b, why = self.pick_browser(a.get("browser"))
        profile = self.pick_profile(ctx, b, a.get("profile"))
        label = b.name + (f" [{profile['name']}]" if profile else "") + f" ({why})"

        warn = login_warning((self.win.foreground() or SimpleNamespace(title="")).title)

        if d.action == "web.tab":
            op = a.get("op")
            keys = B.tab_keys(a["n"]) if op == "goto_tab" else B.KEYS[op]
            wins = B.windows_of(b, self.win.list_windows())
            if not wins:
                raise LookupError(f"{b.name} has no open window - say 'open {b.key}' first")
            if not live:
                return self._done(f"[DRY-RUN] would press {'+'.join(keys)} in {label}.", warn, simulated=True)
            if not self.win.focus(wins[0].hwnd):
                raise RuntimeError(f"couldn't bring {b.name} to the front; nothing pressed")
            self.keys.hotkey(*keys)
            return self._after(f"{op.replace('_', ' ').capitalize()} in {label}.")

        if d.action == "web.search":
            query = a.get("query")
            if not query:
                try:
                    query = ctx.io.ask("  Search for what? (blank = cancel): ").strip()
                except (EOFError, KeyboardInterrupt):
                    query = ""
                if not query:
                    return Result(True, "No search text - nothing opened.")
            url = B.search_url(a.get("engine") or "google", query)
        else:
            url = a.get("url")

        if url and not self._online_ok(ctx, f"opening {url}"):
            return Result(True, "Cancelled (offline mode) - nothing opened.")

        running = B.windows_of(b, self.win.list_windows())
        if not url and not profile and running:  # just bring the existing browser forward
            if not live:
                return self._done(f"[DRY-RUN] would focus {label}.", warn, simulated=True)
            ok = self.win.focus(running[0].hwnd)
            return self._after(f"Focused {label}." if ok else f"{b.name} is open but Windows refused focus.")

        args = B.launch_args(b, profile, url)
        if not live:
            shown = [os.path.basename(args[0])] + args[1:]
            return self._done(f"[DRY-RUN] would run: {' '.join(shown)}", warn, simulated=True)
        self.launcher(args)
        return self._after(f"Opened {url or b.name} in {label}.")

    def _done(self, msg, warn, simulated=False):
        return Result(True, msg + (f"\n   {warn}" if warn else ""), simulated=simulated)

    def _after(self, msg) -> Result:
        self.sleep(0.6)  # let the page/window settle, then check for a login screen
        fg = self.win.foreground()
        return self._done(msg, login_warning(fg.title if fg else None))
