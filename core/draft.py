"""Draft-First, Send-Later: text is typed, then NOTHING is sent until an explicit, exact 'Send' / 'Bhej do'.

Only DraftGate.confirm() can call the backend's press_send(). No agent holds a reference to it.
"""
from __future__ import annotations

import time

from .text import norm
from .types import Result

SEND_PHRASES = frozenset({"send", "send it", "send now", "please send", "bhej do", "bhej de", "bhejo",
                          "bhej dijiye", "send kar do"})
DISCARD_PHRASES = frozenset({"discard", "discard draft", "delete draft", "cancel draft", "clear draft", "rehne do"})
TTL_SECONDS = 120


class SimulatedBackend:
    """Phase 1 stand-in. Phase 2 replaces it with real UI automation behind the same two methods."""

    def __init__(self, say):
        self._say = say

    def type_text(self, target: str, text: str, meta: dict | None = None) -> dict:
        self._say(f"  [simulated] typed {len(text)} chars into {target} (NOT sent)")
        return dict(meta or {})

    def press_send(self, target: str, meta: dict | None = None) -> None:
        self._say(f"  [simulated] pressed Enter / Send in {target}")


class DraftGate:
    def __init__(self, backend, ttl: float = TTL_SECONDS, clock=time.monotonic):
        self._backend, self._ttl, self._clock = backend, ttl, clock
        self._pending: tuple[str, dict, float] | None = None  # (target, meta incl. window, staged_at)

    @staticmethod
    def is_send(utterance: str) -> bool:
        return norm(utterance) in SEND_PHRASES  # exact match only: "don't send" / "send me the file" never match

    @staticmethod
    def is_discard(utterance: str) -> bool:
        return norm(utterance) in DISCARD_PHRASES

    @property
    def has_pending(self) -> bool:
        if self._pending and self._clock() - self._pending[2] > self._ttl:
            self._pending = None  # stale drafts expire: focus may have moved
        return self._pending is not None

    def stage(self, target: str, text: str, meta: dict | None = None) -> Result:
        if not text or not text.strip():
            return Result(False, "Nothing to type - the draft text was empty.")
        self._pending = None            # a new draft always replaces the old one and needs a fresh 'Send'
        meta = self._backend.type_text(target, text, meta)   # may raise (login screen, password field...)
        self._pending = (target, meta or {}, self._clock())
        return Result(True, f"Draft typed in {target}. NOT sent. Say 'Send' / 'Bhej do' to send, or 'discard'.")

    def invalidate(self) -> bool:
        had = self._pending is not None
        self._pending = None
        return had

    def confirm(self, utterance: str) -> Result:
        if not self.is_send(utterance):
            return Result(False, "Not a send confirmation - draft stays unsent.")
        if not self.has_pending:
            return Result(True, "Nothing is drafted (or it expired) - nothing was sent.")
        target, meta, _ = self._pending
        self._pending = None            # consume first: one confirmation = one send, never two
        self._backend.press_send(target, meta)
        return Result(True, f"Sent in {target}.")
