from __future__ import annotations

from core import safety
from core.types import Context, Decision, Result

from .base import Agent


class Captain(Agent):
    key = "captain"

    def describe(self, d, ctx):
        return "Reporting the active safety shields (read-only)"

    def execute(self, d: Decision, ctx: Context) -> Result:
        mode = ctx.cfg.get("mode", "offline")
        level = ctx.cfg.get("permission_level", "strict")
        return Result(True, "\n".join([
            f"  Mode: {mode} (Python network {'blocked' if mode == 'offline' else 'blocked unless a task opts in'})",
            f"  Permission level: {level};  real actions: {'ON (--live)' if ctx.live else 'OFF (dry-run)'}",
            "  Power: Avengers only, confirm + 5 s abortable countdown",
            "  Delete: Dr. Doom only, confirm, Recycle Bin by default, protected folders refused",
            "  Send: Draft-First, exact 'Send' / 'Bhej do' only, same window only",
            "  Login pages: no typing, no clicking sign-in, no password fields - ever",
            f"  Protected processes never closed: {len(safety.PROTECTED_PROCESSES)}",
        ]))
