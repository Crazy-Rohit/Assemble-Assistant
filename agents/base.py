from __future__ import annotations

from core import apps_index
from core.roster import ROSTER
from core.types import Context, Decision, Result

# Windows that host Avengers' own console: never auto-picked (typing there would feed Avengers itself)
CONSOLE_HOSTS = {"windowsterminal.exe", "cmd.exe", "powershell.exe", "pwsh.exe", "conhost.exe",
                 "openconsole.exe", "python.exe", "pythonw.exe", "py.exe"}
SHELL_NOISE = {"textinputhost.exe", "applicationframehost.exe", "searchhost.exe", "startmenuexperiencehost.exe",
               "shellexperiencehost.exe", "widgets.exe", "lockapp.exe"}


class Agent:
    key = ""

    @property
    def spec(self):
        return ROSTER[self.key]

    @property
    def prefixes(self) -> tuple:
        return self.spec.prefixes

    def describe(self, d: Decision, ctx: Context) -> str:
        """The '[What I am about to do]' part."""
        return f"{self.spec.role} - {d.action}"

    def execute(self, d: Decision, ctx: Context) -> Result:
        return Result(True, f"[stub] '{d.action}' routed correctly; this agent's real skills arrive in a later phase.",
                      simulated=True)


def choose(io, items: list, label, prompt="  Number (blank = cancel): "):
    """Numbered choice. EOF / blank / anything invalid = cancel (returns None)."""
    for i, it in enumerate(items, 1):
        io.say(f"    {i}. {label(it)}")
    try:
        ans = io.ask(prompt).strip()
    except (EOFError, KeyboardInterrupt):
        return None
    return items[int(ans) - 1] if ans.isdigit() and 1 <= int(ans) <= len(items) else None


def pick_window(io, windows: list, target: str | None, purpose: str):
    """Named target -> topmost matching window. No target -> ALWAYS ask (never guess the focused window)."""
    if target:
        hits = apps_index.match_windows(target, windows)
        if not hits:
            raise LookupError(f"no open window matches '{target}' - open it first (e.g. 'open {target}')")
        return hits[0]
    cands = [w for w in windows if w.exe not in CONSOLE_HOSTS and w.exe not in SHELL_NOISE][:9]
    if not cands:
        raise LookupError("no app window is open to work in")
    io.say(f"  Which window should I {purpose}?")
    w = choose(io, cands, lambda w: f"{w.title[:70]}  [{w.exe}]")
    if w is None:
        raise LookupError("no window chosen - cancelled")
    return w
