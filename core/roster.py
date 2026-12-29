"""Single source of truth: the 10 agents, their aliases, catchphrases and action prefixes.

Catchphrases (final, locked): the primary one is printed and shown on the HUD every time; spoken replies rotate
primary -> alternates (see spoken_catchphrase). A clip in voice/sfx/<agent>/*.wav replaces the spoken line.
Avengers' own "sound" is the entrance theme (voice/sfx/avengers/theme.wav); its spoken line is "Avengers Assemble!"
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class AgentSpec:
    key: str
    name: str
    aliases: tuple
    catchphrase: str
    prefixes: tuple  # action namespaces this agent may execute
    role: str
    alts: tuple = ()  # alternate spoken catchphrases


ROSTER: dict[str, AgentSpec] = {s.key: s for s in (
    AgentSpec("avengers", "Avengers", ("avengers",), "Avengers Assemble!",
              ("core.", "power."), "Core orchestrator, power control, error handling"),
    AgentSpec("iron_man", "Iron Man", ("iron man", "ironman", "stark"), "I'm Iron Man.",
              ("os.",), "OS & system control: apps, volume, brightness, screenshots, window focus"),
    AgentSpec("thor", "Thor", ("thor",), "Bring me the task!",
              ("ui.",), "Precision UI & Office: Word, VS Code chat box, Canva", ("Bring me Thanos!",)),
    AgentSpec("spider_man", "Spider-Man", ("spider man", "spiderman", "spidey", "peter"),
              "Your friendly neighborhood Spider-Man!", ("web.",), "Browser & web flow: Chrome profiles, tabs, sites"),
    AgentSpec("vision", "Vision", ("vision",), "I am Vision.",
              ("sys.",), "System analyzer: CPU/RAM/disk/battery"),
    AgentSpec("strange", "Doctor Strange", ("doctor strange", "dr strange", "strange"),
              "Time and memory aligned.", ("memory.",), "Memory & routines"),
    AgentSpec("hulk", "Hulk", ("hulk",), "Hulk smash!", ("file.",), "File & batch worker (never deletes)"),
    AgentSpec("jarvis", "J.A.R.V.I.S", ("jarvis", "j.a.r.v.i.s", "jarvish", "friday"), "Scanning now, sir.", ("intel.",), "Finds files, checks storage"),
    AgentSpec("captain", "Captain America", ("captain america", "captain", "caps"),
              "Shield up. You're safe.", ("safety.",), "Safety & privacy shield"),
    AgentSpec("doom", "Dr. Doom", ("doctor doom", "dr doom", "doom", "victor"),
              "Doom awaits your decree.", ("delete.",), "Deletion specialist (Recycle Bin by default)"),
)}


def agent_for_action(action: str) -> str | None:
    for spec in ROSTER.values():
        if action.startswith(spec.prefixes):
            return spec.key
    return None


def spoken_catchphrase(agent: str, n: int) -> str:
    """The n-th spoken catchphrase for an agent: primary, then each alternate, then primary again..."""
    s = ROSTER[agent]
    lines = (s.catchphrase, *s.alts)
    return lines[n % len(lines)]
