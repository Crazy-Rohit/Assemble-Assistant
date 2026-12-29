"""Agent registry."""
from .avengers import Avengers
from .captain import Captain
from .doom import Doom
from .jarvis import Jarvis
from .hulk import Hulk
from .iron_man import IronMan
from .spider_man import SpiderMan
from .strange import Strange
from .thor import Thor
from .vision import Vision


def build_agents(**overrides) -> dict:
    """overrides: agent instances by key (tests inject agents wired to fake backends)."""
    agents = {a.key: a for a in (Avengers(), Vision(), Strange(), Jarvis(), Captain(), Doom())}
    for key, cls in (("iron_man", IronMan), ("thor", Thor), ("spider_man", SpiderMan), ("hulk", Hulk)):
        agents[key] = overrides.pop(key, None) or cls()
    agents.update(overrides)
    agents["jarvis"].web = agents["spider_man"]            # "Jarvis, search the news"
    return agents
