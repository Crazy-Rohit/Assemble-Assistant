"""Captain America's shield: hard rules that no agent, alias or permission level can bypass."""
from __future__ import annotations

import os
import re
from pathlib import Path

from .paths import ROOT

# action prefix -> the ONLY agent allowed to execute it
OWNERS = {"power.": "avengers", "delete.": "doom"}
# actions that may never be dispatched directly; only their dedicated gate may perform them
GATED = {"ui.send": "DraftGate (needs explicit 'Send'/'Bhej do')",
         "web.submit": "DraftGate (needs explicit 'Send'/'Bhej do')"}

HIGH, MEDIUM, ROUTINE, READ = "high", "medium", "routine", "read"
_OWN_GATE = ("power.", "delete.", "file.")   # these run their own mandatory preview/confirm gates
_ROUTINE = ("os.volume", "os.brightness", "os.screenshot", "os.window", "os.open_app",
            "ui.type_draft", "ui.format", "ui.select", "ui.edit", "web.tab", "memory.")
_READ = ("core.", "sys.", "intel.", "safety.", "os.apps", "ui.inspect")

# ---------------------------------------------------------------- login / password / submit shield
_LOGIN = re.compile(r"\b(sign[ -]?in|log[ -]?in|login|signin|sign[ -]?on|password|passcode|authenticat\w*|"
                    r"two[- ]factor|2fa|one[- ]time (code|password)|otp|verify (it'?s|your) (you|identity)|"
                    r"security check|captcha)\b", re.I)
_SENSITIVE_FIELD = re.compile(r"pass(word|code|wd|phrase)?\b|\bpin\b|\botp\b|cvv|cvc|card ?number|"
                              r"security code|secret|\bssn\b|social security|account number|iban", re.I)
_SUBMIT = re.compile(r"^\s*(sign[ -]?in|log[ -]?in|login|submit|send|send now|post|reply|reply all|publish|"
                     r"tweet|pay|pay now|place order|buy now|checkout|confirm (purchase|payment)|"
                     r"enter|return)\s*$", re.I)
PROTECTED_PROCESSES = frozenset({
    "explorer.exe", "csrss.exe", "winlogon.exe", "dwm.exe", "lsass.exe", "services.exe", "svchost.exe",
    "smss.exe", "wininit.exe", "fontdrvhost.exe", "sihost.exe", "python.exe", "pythonw.exe", "py.exe",
    "windowsterminal.exe", "conhost.exe", "openconsole.exe", "cmd.exe", "powershell.exe", "pwsh.exe"})


def looks_like_login(title: str | None) -> bool:
    return bool(title and _LOGIN.search(title))


def is_sensitive_field(name: str | None, is_password: bool = False) -> bool:
    return bool(is_password or (name and _SENSITIVE_FIELD.search(name)))


def is_submit_control(name: str | None) -> bool:
    """Buttons/keys that submit or send: only the DraftGate may trigger these."""
    return bool(name and _SUBMIT.match(name))


def is_protected_process(exe: str, pid: int | None = None) -> bool:
    return exe.lower() in PROTECTED_PROCESSES or (pid is not None and pid == os.getpid())


class SafetyViolation(Exception):
    pass


def owner_of(action: str) -> str | None:
    for prefix, agent in OWNERS.items():
        if action.startswith(prefix):
            return agent
    return None


def authorize(agent_key: str, action: str, agent_prefixes: tuple) -> None:
    """Called for EVERY dispatch. Raises SafetyViolation on any breach."""
    if action in GATED:
        raise SafetyViolation(f"'{action}' can only run through {GATED[action]}.")
    owner = owner_of(action)
    if owner is not None and owner != agent_key:
        raise SafetyViolation(f"'{action}' is {owner}-only; {agent_key} may not execute it.")
    if not action.startswith(tuple(agent_prefixes)):
        raise SafetyViolation(f"{agent_key} has no capability for '{action}'.")


def risk_of(action: str) -> str:
    if action.startswith(_OWN_GATE) or action in GATED:
        return HIGH
    if action.startswith(_READ):
        return READ
    if action.startswith(_ROUTINE):
        return ROUTINE
    return MEDIUM


def needs_generic_confirm(action: str, level: str) -> bool:
    """HIGH actions run their own non-negotiable gates; this covers the rest per permission level."""
    r = risk_of(action)
    if r in (HIGH, READ):
        return False
    return (level == "strict" and r in (MEDIUM, ROUTINE)) or (level == "balanced" and r == MEDIUM)


# ---------------------------------------------------------------- protected paths
def _n(p) -> str:
    return os.path.normcase(os.path.realpath(str(p))).rstrip("\\/")


def _protected_sets():
    env = os.environ
    home = Path(os.path.expanduser("~"))
    exact = {home, home.parent, Path(env.get("APPDATA", home / "AppData" / "Roaming")).parent,
             Path(env.get("APPDATA", home / "AppData" / "Roaming")),
             Path(env.get("LOCALAPPDATA", home / "AppData" / "Local")), ROOT}
    for name in ("Desktop", "Documents", "Downloads", "Pictures", "Videos", "Music", "OneDrive"):
        exact.add(home / name)
    tree = {Path(env.get(k)) for k in ("SystemRoot", "ProgramFiles", "ProgramFiles(x86)", "ProgramData") if env.get(k)}
    return {_n(p) for p in exact}, {_n(p) for p in tree}


def system_reason(path) -> str | None:
    """For NON-deleting file work (organize/rename): user folders are fine, system areas are not."""
    _exact, tree = _protected_sets()
    for candidate in {os.path.abspath(str(path)), os.path.realpath(str(path))}:
        c = os.path.normcase(candidate).rstrip("\\/")
        if len(c) <= 3 and c[1:2] == ":":
            return "drive root"
        if c.startswith("\\\\"):
            return "network/UNC path"
        if any(c == t or c.startswith(t + os.sep) for t in tree):
            return "system/program folder"
        if c == _n(ROOT) or c.startswith(_n(ROOT) + os.sep):
            return "the Avengers program folder itself"
    return None


def protected_reason(path) -> str | None:
    """Why this path must never be deleted, or None. Checks the literal AND the resolved (symlink-free) path."""
    exact, tree = _protected_sets()
    for candidate in {os.path.abspath(str(path)), os.path.realpath(str(path))}:
        c = os.path.normcase(candidate).rstrip("\\/")
        if len(c) <= 3 and c[1:2] == ":":
            return "drive root"
        if c.startswith("\\\\"):
            return "network/UNC path"
        for t in tree:
            if c == t or c.startswith(t + os.sep):
                return "system/program folder"
        for e in exact:
            if c == e:
                return "protected user/system folder (delete files inside it instead)"
            if e.startswith(c + os.sep):
                return "contains a protected folder"
        for t in tree:
            if t.startswith(c + os.sep):
                return "contains a system folder"
        if c.startswith(_n(ROOT) + os.sep):
            return "the Avengers program folder itself"
    return None
