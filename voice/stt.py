"""Local speech-to-text: faster-whisper (CTranslate2), CPU int8, loaded lazily and UNLOADED when idle.

* Model files must already be in models/ - local_files_only=True, so it can never download (netguard agrees).
* English decoding + a Hinglish vocabulary prompt keeps output in Roman script ("volume badhao", not Devanagari).
* cpu_threads=2 + below-normal process priority while decoding, so the laptop never freezes.
* Refuses to load when free RAM is too low (loading would push Windows into heavy swapping).
"""
from __future__ import annotations

import gc
import math
import os
import re
import threading
from dataclasses import dataclass
from pathlib import Path

from core.paths import ROOT
from core.sysctl import Unavailable

HINGLISH_PROMPT = ("Avengers voice commands in English and Hinglish: Iron Man, Thor, Spidey, Hulk, Doom, Vision, "
                   "Jarvis, Captain. volume badhao, awaaz kam karo, chrome kholo, notepad band karo, bhej do, "
                   "downloads saaf karo, screenshot lo, PC band kar do, new tab, brightness 70.")


def app_prompt(names) -> str:
    """The vocabulary plus app names. Helps with 'open ...' but makes other commands worse (measured), so it is only
    used for a second try."""
    said = [f"open {n}" if i % 2 == 0 and i < 4 else f"{n} kholo" if i < 2 else n for i, n in enumerate(names[:20])]
    return HINGLISH_PROMPT + (" " + ", ".join(said) + "." if said else "")


_UNITS = {"zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
          "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "fifteen": 15, "twenty": 20, "thirty": 30,
          "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90, "hundred": 100}
_HALLUCINATIONS = {"thank you", "thanks for watching", "thank you for watching", "you", "bye", "subtitles by"}


@dataclass
class Transcript:
    text: str
    confidence: float      # 0..1 (exp of mean token log-prob x speech probability)
    no_speech: float = 0.0

    @property
    def usable(self) -> bool:
        return bool(self.text) and self.no_speech < 0.6


def words_to_digits(text: str) -> str:
    """'volume forty five' -> 'volume 45'  (router's number parser wants digits)."""
    out, acc = [], None
    for w in text.split():
        lw = w.lower().strip(".,!?%")
        if lw in _UNITS:
            v = _UNITS[lw]
            acc = v if acc is None else (acc * 100 if v == 100 else acc + v)
            continue
        if acc is not None:
            out.append(str(acc)); acc = None
        out.append(w)
    if acc is not None:
        out.append(str(acc))
    return " ".join(out)


def clean(text: str) -> str:
    text = re.sub(r"\s+", " ", text).strip()
    if not re.search(r"\w", text) or text.lower().strip(" .!?") in _HALLUCINATIONS:   # Whisper on silence / noise
        return ""
    return words_to_digits(text)


def confidence_of(segments) -> tuple[float, float]:
    segs = list(segments)
    if not segs:
        return 0.0, 1.0
    lp = sum(s.avg_logprob for s in segs) / len(segs)
    ns = max(s.no_speech_prob for s in segs)
    return round(max(0.0, min(1.0, math.exp(lp) * (1.0 - ns))), 3), ns


class WhisperSTT:
    def __init__(self, model_dir: Path | None = None, size="tiny", cpu_threads=2, idle_unload_sec=120,
                 min_free_mb=300, free_ram=None, model_factory=None, language="en"):
        self.model_dir = Path(model_dir or ROOT / "models" / f"faster-whisper-{size}")
        # "en" = Roman-script Hinglish (best for commands); "hi" = Devanagari Hindi; "auto" = let Whisper decide.
        # Hindi / auto text that the rules don't understand goes to the local fallback model.
        self.language = None if language == "auto" else (language or "en")
        self.cpu_threads, self.idle, self.min_free_mb = cpu_threads, idle_unload_sec, min_free_mb
        self._free_ram = free_ram
        self._factory = model_factory
        self._model, self._timer, self._lock = None, None, threading.Lock()

    @property
    def loaded(self) -> bool:
        return self._model is not None

    def _load(self):
        if self._model is not None:
            return self._model
        if self._factory is None:
            if not (self.model_dir / "model.bin").exists():
                raise Unavailable(f"speech model missing: put a faster-whisper model in {self.model_dir} "
                                  f"(see README 'Phase 3 setup')")
            try:
                from faster_whisper import WhisperModel
            except ImportError:
                raise Unavailable("speech-to-text needs: pip install faster-whisper") from None
            self._factory = lambda: WhisperModel(str(self.model_dir), device="cpu", compute_type="int8",
                                                 cpu_threads=self.cpu_threads, num_workers=1, local_files_only=True)
        free = self._free_ram() if self._free_ram else None
        if free is not None and free < self.min_free_mb:
            raise Unavailable(f"only {free} MB RAM free - not loading the speech model (would freeze the laptop). "
                              f"Close some apps or use typed commands")
        self._model = self._factory()
        return self._model

    def unload(self):
        with self._lock:
            self._model = None
        gc.collect()

    def warm(self):
        """Load the model ahead of time (a question is being spoken; the answer comes next)."""
        with self._lock, _below_normal_priority():
            self._load()
        self._arm_idle_unload()

    def _arm_idle_unload(self):
        if self._timer:
            self._timer.cancel()
        if self.idle:
            self._timer = threading.Timer(self.idle, self.unload)
            self._timer.daemon = True
            self._timer.start()

    def transcribe(self, audio, prompt: str | None = None) -> Transcript:
        with self._lock, _below_normal_priority():
            model = self._load()
            segments, _info = model.transcribe(audio, language=self.language, beam_size=1, best_of=1,
                                               vad_filter=False, condition_on_previous_text=False,
                                               without_timestamps=True, temperature=0.0,
                                               initial_prompt=(prompt or HINGLISH_PROMPT) if self.language == "en" else None)
            segs = list(segments)
        self._arm_idle_unload()
        conf, ns = confidence_of(segs)
        return Transcript(clean(" ".join(s.text for s in segs)), conf, ns)


class _below_normal_priority:
    """Lower this process's priority while decoding so foreground apps stay smooth."""

    def __enter__(self):
        self._old = None
        if os.name == "nt":
            import ctypes
            self._k = k = ctypes.windll.kernel32
            k.GetCurrentProcess.restype = ctypes.c_void_p
            k.GetPriorityClass.argtypes = [ctypes.c_void_p]
            k.SetPriorityClass.argtypes = [ctypes.c_void_p, ctypes.c_uint]
            self._h = k.GetCurrentProcess()
            self._old = k.GetPriorityClass(self._h)
            k.SetPriorityClass(self._h, 0x4000)  # BELOW_NORMAL_PRIORITY_CLASS
        return self

    def __exit__(self, *exc):
        if self._old:
            self._k.SetPriorityClass(self._h, self._old)
        return False
