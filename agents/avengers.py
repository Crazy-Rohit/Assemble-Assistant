from __future__ import annotations

from core import power
from core.roster import ROSTER
from core.types import Context, Decision, Result

from .base import Agent


class Avengers(Agent):
    key = "avengers"

    def describe(self, d, ctx):
        if d.action.startswith("power."):
            kind = d.action.split(".")[1]
            return f"Preparing to {kind} the PC: open-work check, explicit confirmation, 5s abortable countdown"
        return {"core.wake": "All agents standing by", "core.help": "Listing the roster",
                "core.noop": "Standing down", "core.refuse": "Refusing an unsafe combined command",
                "core.unknown": "Could not match that to an agent",
                "core.chat": "Answering",
                "core.assemble": "Assembling the team"}.get(d.action, d.action)

    def execute(self, d: Decision, ctx: Context) -> Result:
        if d.action.startswith("power."):
            return power.run_power(d.action.split(".")[1], ctx)
        if d.action == "core.help":
            return Result(True, "\n".join(f"  {s.name:<16} {s.role}" for s in ROSTER.values()))
        if d.action in ("core.noop", "core.refuse"):
            return Result(True, d.note)
        if d.action == "core.assemble":                   # cinematic greeting: no action of any kind
            return Result(True, "Avengers assembled. All agents standing by.")
        if d.action == "core.chat":                       # fallback model's reply: words only, no action
            return Result(True, d.args.get("reply") or "...")
        if d.action == "core.unknown":
            return Result(True, "I couldn't tell what you want. Try e.g. 'downloads clean karo', "
                                "'volume badhao', 'pc shutdown kar do', or say 'help'.")
        return Result(True, "Avengers online. All agents standing by.")

    # ---- error handling: every failure from every agent comes here
    def report(self, source: str, problem: str) -> Result:
        name = ROSTER[source].name if source in ROSTER else source
        return Result(False, f"{name} reported a problem: {problem}. No further action was taken.")
