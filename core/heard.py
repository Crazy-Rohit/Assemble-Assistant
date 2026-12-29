"""What the speech model usually writes when you say a command -> the command (voice only, never typed text).

Every entry was really heard for that command and means nothing else as a command. A repair may never turn something
into a shutdown, restart, sleep or delete, and text you are dictating is left alone."""
from __future__ import annotations

import re

_FIX = [(re.compile(p, re.I), to) for p, to in (
    (r"\b(?:note pad|no pad|node pad|noe ?pad|nutpad|rootpad|not pad)\b", "notepad"),
    (r"\bnew (?:te|tap|tip|pheb|teb)\b(?=$|\s+(?:kholo|khol|open)\b)", "new tab"),
    (r"^(?:anadu|and ?loo|and a do|andru|an do|and do) (?:karo|kar do)$", "undo karo"),
    (r"^new kad(?:o|or|u)$", "mute kar do"),
    (r"\b(?:green|chrome|screen) ?(?:shot|short) (?=lo\b|le lo\b)", "screenshot "),
    (r"^volume (?:keep no high|good nahi|kit na hai|kitna high)$", "volume kitna hai"),
    (r"\bavaa?z\b", "awaaz"),
    (r"^(?:hey )?(?:jervis|jarves|jarwis|javis|jar vis|charvis|chavis)\b", "jarvis"),
    (r"^switch to (?:hending|vimdi|hindy|hindi)$", "switch to hindi"),
    (r"^(?:indie|indi|hindi) me (?:back|bak) karo$", "hindi me baat karo"),
    (r"^avenger'?s? assembled?$", "avengers assemble"),
    # 'write ... in notepad' is often heard as 'Right-...'; only with a text app at the end, never 'right click ...'
    (r"^((?:avengers?|thor)[\s,]+)?right\b(?!\W*(?:click|side|half|arrow|now)\b)[\s,\-]+"
     r"(?=\S.*\b(?:in|into) (?:the |my )?(?:notepad|word|excel|powerpoint|outlook|onenote)$)", r"\1write "),
)]


def _danger(action: str) -> bool:
    return action.startswith(("power.", "delete."))


def fix(text: str) -> str:
    """The repaired command, or `text` itself when nothing needs repair."""
    bare = text.strip().rstrip(" .,!?")
    new = bare
    for rx, to in _FIX:
        new = rx.sub(to, new)
    if new == bare:
        return text
    from .router import route
    if route(bare).action == "ui.type_draft" or _danger(route(new).action):
        return text
    return new
