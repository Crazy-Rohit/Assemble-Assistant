"""Optional always-listening wake word (offline, Vosk small model, ~50 MB RAM).

CPU saver: audio is fed to the recognizer ONLY while the room is louder than the tracked noise floor; in silence
the loop just computes a 30 ms RMS and sleeps on the stream. The phrase comes from memory/config.json and is
matched fuzzily, so names missing from Vosk's vocabulary ("avengers") still work. The short names "Avengers" and
"Jarvis" work too. A name only counts at the START of what you say, so talking about it does nothing. When the command
follows in the same breath ("Jarvis, volume 40"), that same recording goes to the speech model. 'stop' / 'cancel' heard
here trigger the Kill switch (aborts a power countdown hands-free).
"""
from __future__ import annotations

import difflib
import json
import re
import threading
from collections import deque
from pathlib import Path

from core.paths import ROOT
from core.sysctl import Unavailable
from core.text import STOP_WORDS, norm

from .audio import FRAME, RATE, rms

DEFAULT_MODEL = ROOT / "models" / "vosk-model-small-en-in-0.4"


def matches_wake(heard: str, phrase: str, threshold: float = 0.75) -> bool:
    h, p = norm(heard), norm(phrase)
    if not h or not p:
        return False
    if p in h:
        return True
    hw, n = h.split(), len(p.split())
    for i in range(max(1, len(hw) - n + 1)):
        if difflib.SequenceMatcher(None, " ".join(hw[i:i + n]), p).ratio() >= threshold:
            return True
    return False


# What Vosk writes when a name is said (measured). A fixed list: a loose match would also wake on "java is ..." / "service".
NAMES = {"jarvis": re.compile(r"(?:jarvis|jarvish|jervis|jarves|jar vis|chavis)(?:'s)?\b"),
         "avengers": re.compile(r"(?:avengers?(?: is)?|avenge|a (?:ventures?|vengers?|avengers?))\b(?: assembled?\b| a symbol\b)?")}
_HEY = re.compile(r"^(?:(?:hey|hi|hello|ok|okay|the|a|and|oh)\s+)(?=\S)")
_NOTHING = {"please", "the", "a", "uh", "um", "huh", "hey", "yeah", "is", "to"}


def after_name(heard: str, phrase: str = "", names=("avengers", "jarvis")):
    """None = no name at the start; else (name, the words after it - '' when only the name was said)."""
    h = norm(heard)
    for text in dict.fromkeys((h, _HEY.sub("", h))):
        for n in names:
            m = NAMES[n].match(text) if n in NAMES else re.match(re.escape(norm(n)) + r"\b", text)
            if m:
                rest = [w for w in text[m.end():].split() if w not in _NOTHING]
                return n, " ".join(rest)
    p = norm(phrase)
    k = len(p.split())
    if p and matches_wake(" ".join(h.split()[:k + 1]), p):
        return p, ""
    return None


def is_stop(heard: str) -> bool:
    h = norm(heard)
    words = h.split()
    return h in STOP_WORDS or (0 < len(words) <= 3 and words[0] in ("stop", "cancel", "abort", "ruko", "ruk"))


MAX_FRAMES = 330               # ~10 s: longer than any command, so it is a conversation or noise


class WakeListener(threading.Thread):
    """on_wake(name, rest, pcm, own): rest = words after the name, pcm = that utterance, own = Avengers itself was
    speaking when it began."""

    def __init__(self, phrase: str, on_wake, on_stop, model_dir: Path = DEFAULT_MODEL, device=None,
                 names=("avengers", "jarvis"), speaking=None):
        super().__init__(name="wake-word", daemon=True)
        self.phrase, self.on_wake, self.on_stop = phrase, on_wake, on_stop
        self.model_dir, self.device, self.names = Path(model_dir), device, tuple(names)
        self.speaking = speaking or (lambda: False)
        self.paused = threading.Event()
        self._quit = threading.Event()
        self.error: str | None = None

    @staticmethod
    def available(model_dir: Path = DEFAULT_MODEL) -> str | None:
        """None if usable, else why not."""
        if not Path(model_dir).is_dir():
            return f"wake-word model missing ({model_dir.name} in models/)"
        try:
            import importlib.util
            if not all(importlib.util.find_spec(m) for m in ("vosk", "sounddevice")):
                raise ImportError
        except ImportError:
            return "wake word needs: pip install vosk sounddevice"
        return None

    def run(self):
        why = self.available(self.model_dir)
        if why:
            self.error = why
            return
        import sounddevice as sd
        import vosk
        vosk.SetLogLevel(-1)
        model = vosk.Model(str(self.model_dir))
        while not self._quit.is_set():
            if self.paused.is_set():
                self._quit.wait(0.1)
                continue
            try:
                with sd.RawInputStream(samplerate=RATE, channels=1, dtype="int16", blocksize=FRAME,
                                       device=self.device) as s:
                    self.error = None
                    self.listen(lambda: bytes(s.read(FRAME)[0]), vosk.KaldiRecognizer(model, RATE))
            except Exception as e:
                self.error = str(e)
                self._quit.wait(2.0)

    def listen(self, read, rec) -> None:
        """Until paused / stopped, or until a name was heard. read() -> the next 30 ms of sound (None = no more)."""
        floor, pre, said, quiet, own = 300.0, deque(maxlen=10), [], 0, False
        while not self._quit.is_set() and not self.paused.is_set():
            chunk = read()
            if chunk is None:
                return
            lvl = rms(chunk)
            loud = lvl > max(250.0, floor * 2.5)
            if not said:
                floor = 0.95 * floor + 0.05 * lvl              # track room noise while idle
                pre.append(chunk)
                if loud:
                    said, quiet, own = list(pre), 0, bool(self.speaking())
                    for c in pre:
                        rec.AcceptWaveform(c)
                continue
            rec.AcceptWaveform(chunk)
            said.append(chunk)
            quiet = 0 if loud else quiet + 1
            if len(said) >= MAX_FRAMES:                        # the room got louder (fan, TV): learn the new level
                floor = max(floor, sorted(rms(c) for c in said[-100:])[50] / 2)
            elif quiet < 27:                                   # ~0.8 s of quiet: utterance finished
                continue
            text, pcm = self._text(rec), b"".join(said)
            said = []
            pre.clear()
            if is_stop(text):
                self.on_stop()
                continue
            hit = after_name(text, self.phrase, self.names)
            if hit and len(pcm) < MAX_FRAMES * FRAME * 2:
                self.paused.set()                              # release the mic; the engine lets us go on later
                self.on_wake(hit[0], hit[1], pcm, own)
                return

    @staticmethod
    def _text(rec) -> str:
        return json.loads(rec.FinalResult()).get("text", "")

    def stop(self):
        self._quit.set()
