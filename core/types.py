from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class Decision:
    agent: str
    action: str
    reason: str = ""
    args: dict = field(default_factory=dict)
    note: str = ""            # shown to the user, e.g. "Power control is Avengers-only"
    explicit_agent: str | None = None
    guessed: str = ""         # set when the local fallback model interpreted the request (its plain command)
    unsure: str = ""          # router matched a rule but the request looks like more than it parsed (why) ->
                              # the local model gets a second look (see orchestrator); without a model it runs as is


@dataclass
class Result:
    ok: bool
    message: str
    simulated: bool = False


@dataclass
class Context:
    io: Any
    cfg: dict
    live: bool = False                      # False = dry-run: nothing destructive is ever executed
    gate: Any = None                        # DraftGate
    power_opts: dict = field(default_factory=dict)
    abort_event: Any = None                 # threading.Event; voice layer / HUD Stop button sets it
    events: Any = None                      # callable(kind, **data) -> HUD / TTS (None in plain CLI)
    source: str = "typed"                   # typed | voice | ui  (who issued the CURRENT command)
    confidence: float = 1.0                 # STT confidence for voice commands
    danger: str | None = None               # set while a power/delete action from VOICE awaits confirmation
