"""Iron Man / Stark - universal app & OS control (any installed app, any window). Power is NOT here (Avengers only)."""
from __future__ import annotations

import re
from types import SimpleNamespace

from core import apps_index, safety, winapi
from core.sysctl import Audio, Display, Screenshots
from core.types import Context, Decision, Result

from .base import CONSOLE_HOSTS, SHELL_NOISE, Agent, choose

DEFAULT_WIN = SimpleNamespace(list_windows=winapi.list_windows, foreground=winapi.foreground,
                              focus=winapi.focus, show=winapi.show, close=winapi.close, snap=winapi.snap)
_SHOW = {"minimize": winapi.SW_MINIMIZE, "maximize": winapi.SW_MAXIMIZE, "restore": winapi.SW_RESTORE}


class IronMan(Agent):
    key = "iron_man"

    def __init__(self, win=None, audio=None, display=None, shots=None, index_path=apps_index.INDEX_PATH,
                 starter=None, reg_reader=None, start_dirs=None):
        self.win = win or DEFAULT_WIN
        self.audio, self.display, self.shots = audio or Audio(), display or Display(), shots or Screenshots()
        self.index_path, self.starter = index_path, starter
        self.reg_reader, self.start_dirs = reg_reader, start_dirs

    # ------------------------------------------------------------------ describe
    def describe(self, d, ctx):
        a = d.args
        return {
            "os.volume": f"Volume: {a.get('op')} {a.get('level', a.get('step', ''))}".strip(),
            "os.brightness": f"Brightness: {a.get('op')} {a.get('level', a.get('step', ''))}".strip(),
            "os.screenshot": "Taking a screenshot (saved locally in logs/)",
            "os.apps": "Scanning Start Menu, App Paths and running windows",
            "os.open_app": f"Opening '{a.get('app') or '?'}'",
            "os.window": f"Window: {a.get('op')} '{a.get('app') or '?'}'",
            "os.close_app": f"Politely closing '{a.get('app') or '?'}' (apps may still ask to save)",
        }.get(d.action, super().describe(d, ctx))

    # ------------------------------------------------------------------ index
    def index(self, rebuild=False) -> dict:
        idx = None if rebuild else apps_index.load(self.index_path)
        if apps_index.is_stale(idx):
            idx = apps_index.build(self.win.list_windows(), self.start_dirs, self.reg_reader)
            apps_index.save(idx, self.index_path)
        return idx

    def find_app(self, ctx, name: str) -> dict:
        matches = apps_index.resolve(self.index(), name)
        if not matches:  # maybe installed since the last scan
            matches = apps_index.resolve(self.index(rebuild=True), name)
        if not matches:
            raise LookupError(f"no installed app matches '{name}' (say 'rescan apps' after installing something)")
        if apps_index.is_ambiguous(matches):
            ctx.io.say(f"  '{name}' matches several apps:")
            pick = choose(ctx.io, matches[:6], lambda m: f"{m['name']}  ({m['source']})")
            if pick is None:
                raise LookupError("no app chosen - cancelled")
            return pick
        return matches[0]

    def knows(self, name: str, guess: bool = True) -> bool:
        """Is an app of that name open or installed? Looks only at the saved list, so it is instant."""
        idx = apps_index.load(self.index_path)
        return not idx or bool(apps_index.match_windows(name, self.win.list_windows()) or apps_index.resolve(idx, name) or
                               guess and apps_index.sounds_like(idx, name))

    @staticmethod
    def did_you_mean(ctx, heard: str, near: list[dict]) -> dict | None:
        """'open wide' -> "Did you mean Word?" -> the app, or None."""
        from .jarvis import pick
        names = [m["name"] for m in near]
        question = f"Did you mean {' or '.join(names)}?"
        send = getattr(ctx, "events", None)
        if send:
            send("card", card={"agent": "iron_man", "title": f"I heard '{heard}'", "headline": question, "ask": True,
                               "sub": "Say yes or no, or click the app" if len(near) == 1 else "Say the name or the number, or click it",
                               "rows": [{"name": n} for n in names]})
        try:
            answer = (ctx.io.ask(question) or "").strip()
        except (EOFError, KeyboardInterrupt):
            return None
        words = set(re.findall(r"\w+", answer.lower()))
        if words & {"no", "nahi", "nahin", "nope", "cancel", "mat", "stop"}:
            return None
        n = pick(answer, names)
        if n is None and len(near) == 1 and words & {"yes", "yeah", "yep", "haan", "han", "ha", "ji", "ok", "okay", "right", "sahi"}:
            n = 0
        return near[n] if n is not None else None

    def _app(self, ctx, d) -> str:
        name = d.args.get("app")
        if not name:
            try:
                name = ctx.io.ask("  Which app? (blank = cancel): ").strip()
            except (EOFError, KeyboardInterrupt):
                name = ""
        if not name:
            raise LookupError("no app named - cancelled")
        return name

    # ------------------------------------------------------------------ execute
    def execute(self, d: Decision, ctx: Context) -> Result:
        a, live, dry = d.args, ctx.live, "[DRY-RUN] would "
        act = d.action

        if act in ("os.volume", "os.brightness"):
            dev, what = (self.audio, "volume") if act == "os.volume" else (self.display, "brightness")
            op = a.get("op", "get")
            if op == "get":
                v = dev.get()
                return Result(True, f"{what.capitalize()} is {v}%." if v is not None else f"Couldn't read {what}.")
            if op == "set" and not 0 <= a["level"] <= 100:
                raise ValueError(f"{what} must be 0-100")
            plan = {"set": f"set {what} to {a.get('level')}%", "up": f"raise {what} by {a.get('step')}%",
                    "down": f"lower {what} by {a.get('step')}%", "mute": "mute", "unmute": "unmute"}[op]
            if not live:
                return Result(True, dry + plan + ".", simulated=True)
            if op in ("mute", "unmute"):
                exact = dev.mute(op == "mute")
                if getattr(dev, "app_mute", None):
                    return Result(True, "Speakers muted for all apps - agents can still talk." if op == "mute"
                                  else "Sound is back.")
                return Result(True, f"{op.capitalize()}d." if exact else "Toggled mute (media key; install pycaw for exact mute).")
            if op == "set":
                v = dev.set(a["level"])
            else:
                cur = dev.get()
                delta = a["step"] if op == "up" else -a["step"]
                v = dev.set(max(0, min(100, cur + delta))) if cur is not None else dev.step(delta)
            return Result(True, f"{what.capitalize()} now {v}%." if v is not None else f"{what.capitalize()} adjusted.")

        if act == "os.screenshot":
            if not live:
                return Result(True, dry + "save a full-screen PNG to logs/.", simulated=True)
            return Result(True, f"Saved {self.shots.capture()}")

        if act == "os.apps":
            idx = self.index(rebuild=True)
            by = {}
            for e in idx["apps"]:
                by[e["source"]] = by.get(e["source"], 0) + 1
            sample = ", ".join(sorted({e["name"] for e in idx["apps"] if e["source"] == "startmenu"})[:12])
            return Result(True, f"Indexed {len(idx['apps'])} apps {by}. e.g. {sample} ...")

        if act == "os.open_app":
            name = self._app(ctx, d)
            running = apps_index.match_windows(name, self.win.list_windows())
            if ctx.source == "voice" and not running and not apps_index.resolve(self.index(), name):      # misheard?
                near = apps_index.sounds_like(self.index(), name)
                if near:
                    meant = self.did_you_mean(ctx, name, near)
                    if meant is None:
                        return Result(True, "Okay, nothing was opened.")
                    name = meant["name"]
                    running = apps_index.match_windows(name, self.win.list_windows())
            if running:
                w = running[0]
                if not live:
                    return Result(True, dry + f"focus the already-open '{w.title}'.", simulated=True)
                return Result(True, f"Focused '{w.title}'." if self.win.focus(w.hwnd) else
                              f"'{w.title}' is open but Windows refused to bring it forward.")
            try:
                entry = self.find_app(ctx, name)
            except LookupError:
                if ctx.source != "voice" or ctx.confidence >= 0.5:
                    raise
                return Result(False, f"I heard '{name}', but no app has that name. Please say the app name again")
            if not live:
                return Result(True, dry + f"launch '{entry['name']}' ({entry['source']}).", simulated=True)
            apps_index.launch(entry, self.starter)
            return Result(True, f"Launched '{entry['name']}'.")

        if act == "os.window" and a.get("op") == "minimize_all":
            wins = [w for w in self.win.list_windows() if w.exe not in CONSOLE_HOSTS and w.exe not in SHELL_NOISE]
            if not live:
                return Result(True, dry + f"minimize {len(wins)} window(s) (Avengers' own console stays).",
                              simulated=True)
            n = sum(1 for w in wins if self.win.show(w.hwnd, winapi.SW_MINIMIZE))
            return Result(True, f"Minimized {n} window(s).")

        if act in ("os.window", "os.close_app"):
            name = self._app(ctx, d)
            wins = apps_index.match_windows(name, self.win.list_windows())
            if not wins:
                raise LookupError(f"'{name}' has no open window")
            if act == "os.close_app":
                targets = wins if a.get("all") else wins[:1]
                for w in targets:
                    if safety.is_protected_process(w.exe, w.pid):
                        raise safety.SafetyViolation(f"won't close '{w.title}' ({w.exe}): protected system/Avengers process")
                titles = "; ".join(t.title[:50] for t in targets)
                if not live:
                    return Result(True, dry + f"ask {len(targets)} window(s) to close: {titles}", simulated=True)
                n = sum(1 for w in targets if self.win.close(w.hwnd))
                return Result(True, f"Asked {n} window(s) to close ({titles}). Unsaved work will prompt in the app.")
            w, op = wins[0], a.get("op", "focus")
            if not live:
                return Result(True, dry + f"{op.replace('_', ' ')} '{w.title}'.", simulated=True)
            if op == "focus":
                ok = self.win.focus(w.hwnd)
            elif op.startswith("snap_"):
                ok = self.win.snap(w.hwnd, op.split("_")[1])
            else:
                ok = self.win.show(w.hwnd, _SHOW[op])
            return Result(ok, f"{op.replace('_', ' ').capitalize()}: '{w.title}'." if ok else
                          f"Windows refused to {op} '{w.title}'.")

        return Result(True, "Try: 'open <any app>', 'minimize <app>', 'snap <app> left', 'close <app>', "
                            "'volume 40', 'mute', 'brightness 70', 'screenshot', 'rescan apps'.")
