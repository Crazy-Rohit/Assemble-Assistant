"""Pure HUD state (no tkinter) - everything the view draws comes from here, so it is unit-testable."""
from __future__ import annotations

import re
from dataclasses import dataclass, field

# (primary, secondary) accent per agent - same palette as ui/effects.py EFFECT_CONFIG
# (secondaries are the readable-on-dark variant where the effect colour is too dark for text)
ACCENTS = {
    "avengers": ("#8B5CF6", "#F59E0B"),   # purple / gold
    "iron_man": ("#00F0FF", "#FACC15"),   # arc cyan / gold
    "thor": ("#60A5FA", "#E0F2FE"),       # electric blue / ice white
    "spider_man": ("#EF4444", "#2563EB"), # crimson / royal blue
    "vision": ("#F59E0B", "#14B8A6"),     # mind-stone gold / teal
    "strange": ("#F97316", "#10B981"),    # mystic orange / emerald
    "hulk": ("#22C55E", "#86EFAC"),       # gamma green
    "jarvis": ("#38BDF8", "#FB923C"),     # sky cyan / orange
    "captain": ("#EF4444", "#E2E8F0"),    # vibranium red / silver
    "doom": ("#10B981", "#DC2626"),       # doom emerald / warning crimson
}
ERROR_ACCENT = ("#F59E0B", "#FBBF24")     # every error is Avengers amber
HEALTH_COLORS = {"green": "#00E676", "yellow": "#FFD600", "red": "#FF1744"}
MIC_LABELS = {"ptt": "Press\nto talk", "wake": "Always\nlistening", "muted": "Mic off", "off": "No mic"}
NAMES = {"avengers": "AVENGERS", "iron_man": "IRON MAN", "thor": "THOR", "spider_man": "SPIDER-MAN",
         "vision": "VISION", "strange": "DOCTOR STRANGE", "hulk": "HULK", "jarvis": "J.A.R.V.I.S.",
         "captain": "CAPTAIN AMERICA", "doom": "DR. DOOM"}


_TYPE_IT = re.compile(r"^type '[^']*' to (.+?)(?:\s*\([^()]*\))?\s*:?$", re.I)
_TAIL = re.compile(r"\s*\((?:yes/no|anything else cancels)\)\s*:?\s*$|\s*:\s*$", re.I)


def question(text: str) -> str:
    """Console prompt -> card question: "Type 'confirm' to move these 3 items (anything else cancels):"
    becomes "Move these 3 items?" (the card has YES / NO buttons instead)."""
    t = re.sub(r"^\[[^]]*\]\s*", "", " ".join(text.split()))         # "[strict mode] Proceed?" -> "Proceed?"
    head, sep, rest = t.rpartition(". Type ")
    m = _TYPE_IT.match("type " + rest if sep else t)
    if m:
        body = m.group(1).strip()
        return (head + ". " if sep else "") + body[:1].upper() + body[1:].rstrip("?. ") + "?"
    return _TAIL.sub("", t)


def clamp_anchor(right, top, w, h, sw, sh):
    """Keep a window (anchored by its RIGHT edge and top, physical px) fully on the screen."""
    return int(min(max(right, w), sw)), int(min(max(top, 0), max(0, sh - h)))


def load_pos(path, sw, sh):
    """Saved HUD spot -> (right, top), or None. A position from a bigger screen is pulled back on-screen."""
    try:
        import json
        d = json.loads(path.read_text(encoding="utf-8"))
        return clamp_anchor(int(d["right"]), int(d["top"]), 0, 0, sw, sh)
    except Exception:
        return None


def save_pos(path, right, top):
    try:
        import json
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"right": int(right), "top": int(top)}), encoding="utf-8")
        tmp.replace(path)
        return True
    except Exception:
        return False


@dataclass
class Modal:
    kind: str                 # confirm | ask
    text: str
    severity: str = "normal"  # normal | danger


@dataclass
class HudModel:
    agent: str = "avengers"
    catchphrase: str = "Standing by."
    status: str = "Standing by."
    recent: list = field(default_factory=list)   # last lines the agent said (details under the YES / NO question)
    plan: str = ""                   # what the agent is about to do (shown on the permission card)
    ok: bool = True
    health: str = "green"
    health_text: str = ""
    mic: str = "off"
    meeting: str | None = None       # the other app that is using the mic (a call)
    meeting_ok: bool = False         # you allowed listening during this call
    activity: str | None = None      # listening | thinking | working | None
    draft_pending: bool = False
    modal: Modal | None = None
    notice: str | None = None
    history: list = field(default_factory=list)

    @property
    def accent(self) -> tuple:
        if not self.ok:
            return ERROR_ACCENT          # errors are always Avengers amber
        return ACCENTS.get(self.agent, ACCENTS["avengers"])

    @property
    def animating(self) -> bool:
        """The pulse only runs while something is happening -> zero redraw CPU when idle."""
        return self.activity is not None or self.modal is not None

    def show_agent(self, agent, catchphrase, plan):
        self.agent, self.catchphrase, self.ok = agent, catchphrase, True
        self.status = self.plan = plan
        self.activity = "working"
        self.recent = []

    def show_result(self, agent, ok, message):
        self.agent, self.ok = agent, ok
        if not ok:
            self.catchphrase = "Standing by."
        self.status, self.activity = message, None
        self.history = (self.history + [(agent, ok, message)])[-20:]

    def open_modal(self, kind, text, severity="normal"):
        self.modal = Modal(kind, text, severity)

    def close_modal(self):
        self.modal = None

    def set_health(self, level, sample=None):
        self.health = level if level in HEALTH_COLORS else "green"
        if sample:
            parts = [f"Processor {sample['cpu']:.0f}%" if sample.get("cpu") is not None else None,
                     f"Memory {sample['ram']}%" if sample.get("ram") is not None else None,
                     (f"Battery {sample['battery']}%{' (charging)' if sample.get('charging') else ''}"
                      if sample.get("battery") is not None else None)]
            self.health_text = "  ".join(p for p in parts if p)
