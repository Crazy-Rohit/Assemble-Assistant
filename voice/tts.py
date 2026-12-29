"""Offline text-to-speech on ONE worker thread with a queue.

Backends (first available): Piper (natural voice; models/piper/*.onnx + pip install piper-tts) -> pyttsx3
(Windows SAPI5 voices, tiny) -> silent (prints only). stop() clears the queue and cuts the current sentence.

Phase 5: say(text, agent=..., catchphrase=...) speaks with that agent's character voice (voice/tts_profiles.py)
and first plays a random catchphrase clip from voice/sfx/<agent>/ if there is one (then the spoken catchphrase
is skipped). Clip + sentence are both cut at once by stop().
"""
from __future__ import annotations

import queue
import re
import threading
import time

MAX_CHARS = 160


def speech_for(catchphrase: str | None, message: str, ok: bool = True) -> str:
    """Concise spoken form of '[Catchphrase] -> [Action] -> [Result]': catchphrase + first sentence of the result."""
    msg = message.replace("[DRY-RUN] would", "Dry run: would").replace("[DRY-RUN]", "Dry run:")
    msg = re.sub(r"[A-Za-z]:\\[^\s'\"]+", "that path", msg)        # never read long paths aloud
    msg = re.sub(r"https?://\S+", "the link", msg)
    msg = re.sub(r"\s+", " ", msg.split("\n")[0]).strip()
    first = re.split(r"(?<=[.!?।])\s", msg, maxsplit=1)[0]
    text = f"{catchphrase} {first}" if catchphrase else first
    return text if len(text) <= MAX_CHARS else text[:MAX_CHARS - 3].rsplit(" ", 1)[0] + "..."


class _Silent:
    def speak(self, text):
        pass

    def stop(self):
        pass


def pick_backend(prefer: str = "auto", profiles: dict | None = None):
    """-> (backend_factory, name). Factories run inside the TTS thread (SAPI/COM is thread-bound).
    Piper / pyttsx3 go through ProfiledBackend (per-agent voices, Hindi voice, pitch/rate, graceful fallback)."""
    from .tts_profiles import PIPER_DIR, ProfiledBackend
    piper_models = sorted(PIPER_DIR.glob("*.onnx")) if PIPER_DIR.is_dir() else []
    name = "silent"
    if prefer in ("auto", "piper") and piper_models:
        try:
            import piper  # noqa: F401
            name = "piper"
        except ImportError:
            pass
    if name == "silent" and prefer in ("auto", "pyttsx3", "piper"):
        try:
            import pyttsx3  # noqa: F401
            name = "pyttsx3"
        except ImportError:
            pass
    if name == "silent":
        return _Silent, "silent"
    return (lambda: ProfiledBackend(profiles)), name


class Speaker(threading.Thread):
    def __init__(self, backend_factory=None, enabled: bool = True, profiles: dict | None = None,
                 sfx: bool = True, sfx_dir=None, play_clip=None):
        super().__init__(name="tts", daemon=True)
        factory, self.name_ = (backend_factory, "custom") if backend_factory else pick_backend(profiles=profiles)
        self._factory, self.enabled = factory, enabled
        self.muted = False                  # 'Avengers chup ho jao' (session.mute_agents)
        self.sfx, self._sfx_dir, self._play_clip = sfx, sfx_dir, play_clip
        self.profiles = profiles or {}
        self.q: queue.Queue = queue.Queue()
        self._idle = threading.Event(); self._idle.set()
        self._backend = None
        self._speaking = False
        self._last_said = -1e9
        self._gen = 0                       # bumped by stop(): anything older is dropped / cut
        self._clip = None                   # currently playing catchphrase clip (wavplay.Sound)
        self.spoken: list[str] = []
        self.clips: list[str] = []          # clip file names played (diagnostics / tests)
        self.errors: list[str] = []

    def say(self, text: str, agent: str | None = None, catchphrase: str | None = None, clip: bool = True,
            english: str | None = None) -> None:
        """clip=False: never play the catchphrase clip (questions, the second half of a reply).
        english: spoken instead when text is Hindi but this PC has no Hindi voice."""
        if self.enabled and text and not self.muted:
            self._idle.clear()
            self._last_said = time.monotonic()
            self.q.put((text, agent, catchphrase, self._gen, clip, english))

    def stop(self) -> None:
        """Kill switch: drop everything queued and cut the current clip + sentence at once."""
        self._gen += 1
        try:
            while True:
                if self.q.get_nowait() is None:     # keep a pending close() request
                    self.q.put(None)
                    break
        except queue.Empty:
            pass
        clip = self._clip
        if clip is not None:
            clip.stop()
        if self._backend:
            self._backend.stop()
        if self.q.empty() and not self._speaking:   # if a sentence is mid-flight, run() sets idle when it ends
            self._idle.set()

    def wait_idle(self, timeout: float = 15.0) -> bool:
        """Used before opening the mic, so Avengers never hears its own voice."""
        return self._idle.wait(timeout)

    def just_spoke(self, sec: float = 2.0) -> bool:
        """Speaking now or a moment ago: what the mic hears may be Avengers itself."""
        return not self._idle.is_set() or time.monotonic() - self._last_said < sec

    def _speaks(self, text: str) -> bool:
        from .tts_profiles import is_hindi
        can = getattr(self._backend, "can_speak_hindi", None)
        return not is_hindi(text) or can is None or can()

    # ---- catchphrase clip (voice/sfx/<agent>/*.wav)
    def _play_catchphrase(self, agent: str, gen: int) -> bool:
        """-> True if a clip played to the end. Missing folder/clip/audio device -> False, never raises."""
        from .tts_profiles import SFX_DIR, find_clip, profile_for
        clip = find_clip(agent, self._sfx_dir or SFX_DIR)
        if clip is None:
            return False
        try:
            play = self._play_clip
            if play is None:
                from .wavplay import play
            self._clip = play(clip, volume=profile_for(agent, self.profiles).clip_volume, max_seconds=4.0)
            if gen != self._gen:                    # stop() arrived while it was starting
                self._clip.stop()
                return False
            self.clips.append(clip.name)
            ended = self._clip.wait(6.0)
            return ended and gen == self._gen
        except Exception as e:
            self.errors.append(f"clip {clip.name}: {type(e).__name__}: {e}")
            del self.errors[:-10]
            return False
        finally:
            self._clip = None

    def run(self):
        try:
            self._backend = self._factory()
        except Exception:
            self._backend = _Silent()
        while True:
            item = self.q.get()
            if item is None:
                break
            text, agent, catchphrase, gen, clip, english = item
            if gen != self._gen:                    # queued before a stop()
                if self.q.empty() and not self._speaking:
                    self._idle.set()
                continue
            self._speaking = True
            try:
                if english and not self._speaks(text):
                    text = english
                if agent and clip and self.sfx and self._play_catchphrase(agent, gen) and catchphrase \
                        and text.startswith(catchphrase):
                    text = text[len(catchphrase):].strip()      # the clip already said it
                if text and gen == self._gen:
                    speak_as = getattr(self._backend, "speak_as", None)
                    if speak_as and agent:
                        speak_as(text, agent)
                    else:
                        self._backend.speak(text)
                    self.spoken.append(text)
            except Exception as e:
                self.errors.append(f"tts: {type(e).__name__}: {e}")
                del self.errors[:-10]
            finally:
                self._speaking = False
                self._last_said = time.monotonic()
            if self.q.empty():
                self._idle.set()

    def close(self):
        self.q.put(None)
