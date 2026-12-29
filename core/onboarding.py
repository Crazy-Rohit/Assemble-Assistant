"""6-question first-run wizard. Re-asks on invalid input, aborts cleanly on EOF/Ctrl+C WITHOUT saving."""
from __future__ import annotations

import re
from datetime import datetime, timezone

from . import config, sysinfo

_BAD_APP = re.compile(r'[&|;<>^%"`$\\/]')


class WizardAborted(Exception):
    pass


def _ask(io, prompt, check, default=None):
    while True:
        try:
            raw = io.ask(prompt).strip()
        except (EOFError, KeyboardInterrupt):
            raise WizardAborted from None
        if not raw and default is not None:
            raw = default
        try:
            return check(raw)
        except ValueError as e:
            io.say(f"  ! {e}")


def _choice(options):
    def f(raw):
        r = raw.lower()
        if r not in options:
            raise ValueError(f"choose one of: {', '.join(options)}")
        return r
    return f


def _yesno(raw):
    r = raw.lower()
    if r in ("y", "yes", "haan", "ha"):
        return True
    if r in ("n", "no", "nahi"):
        return False
    raise ValueError("answer yes or no")


def _apps(raw):
    apps = [a.strip() for a in raw.split(",") if a.strip()]
    if len(apps) > 15:
        raise ValueError("max 15 apps")
    for a in apps:
        if _BAD_APP.search(a) or len(a) > 40:
            raise ValueError(f"'{a}': use plain app names only (no paths or symbols)")
    return apps


def run_wizard(io, scan=sysinfo.scan, profiles=sysinfo.chrome_profiles) -> dict:
    io.say("\n=== Avengers first-run setup (6 quick questions) ===")
    io.say("Everything is saved locally; nothing leaves this PC.\n")

    io.say("Q1/6  Wake word & language")
    wake = _ask(io, "  Wake word [avengers assemble]: ",
                lambda r: r.lower() if 2 <= len(r) <= 40 else (_ for _ in ()).throw(ValueError("2-40 characters")),
                default="avengers assemble")
    lang = _ask(io, f"  Language ({'/'.join(config.LANGS)}) [hinglish]: ", _choice(config.LANGS), default="hinglish")

    io.say("\nQ2/6  Hardware scan")
    hw = scan()
    for k, v in hw.items():
        io.say(f"    {k}: {v}")
    hw_ok = _ask(io, "  Is this correct? (yes/no) [yes]: ", _yesno, default="yes")

    io.say("\nQ3/6  Top daily apps")
    apps = _ask(io, "  Comma-separated names, e.g. Chrome, Word, VS Code [none]: ", _apps, default="")

    io.say("\nQ4/6  Browser profiles")
    found = profiles()
    chosen = []
    if not found:
        io.say("    No Chrome profiles detected (skipping).")
    else:
        for i, p in enumerate(found, 1):
            io.say(f"    {i}. {p['name']}  ({p['dir']})")

        def pick(raw):
            r = raw.lower()
            if r in ("none", ""):
                return []
            if r == "all":
                return list(found)
            try:
                idx = sorted({int(x) for x in r.replace(" ", "").split(",")})
                return [found[i - 1] for i in idx if 1 <= i <= len(found)] if all(1 <= i <= len(found) for i in idx) \
                    else (_ for _ in ()).throw(ValueError("number out of range"))
            except ValueError:
                raise ValueError("enter numbers like 1,2 or 'all' or 'none'") from None
        chosen = _ask(io, "  Profiles to use (e.g. 1,2 / all / none) [1]: ", pick, default="1")

    io.say("\nQ5/6  Default mode")
    io.say("    offline = zero network access, ever.  hybrid = online only when a task explicitly needs it.")
    mode = _ask(io, "  Mode (offline/hybrid) [offline]: ", _choice(config.MODES), default="offline")

    io.say("\nQ6/6  Permission level")
    io.say("    strict   = confirm every state-changing action")
    io.say("    balanced = confirm risky actions (files, browser, closing apps)")
    io.say("    trusted  = routine actions run without asking")
    io.say("    NOTE: shutdown/restart/sleep, deletion and sending ALWAYS require confirmation at every level.")
    level = _ask(io, "  Level (strict/balanced/trusted) [balanced]: ", _choice(config.LEVELS), default="balanced")

    cfg = {"version": config.VERSION, "created": datetime.now(timezone.utc).isoformat(timespec="seconds"),
           "wake_word": wake, "language": lang, "hardware": hw, "hardware_confirmed": hw_ok,
           "top_apps": apps, "browser_profiles": chosen, "mode": mode,
           "permission_level": level, "startup_delay_sec": 10}
    config.validate(cfg)
    return cfg
