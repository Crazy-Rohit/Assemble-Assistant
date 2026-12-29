"""Per-agent character voices, catchphrase clips and the Avengers entrance theme - all local files.

Folder convention (drop your own short clips in; nothing is downloaded, nothing ships with the project):

    voice/sfx/<agent>/*.wav          catchphrase clips (~0.5-2 s). One is picked at random and played right
                                     before that agent's spoken reply. When a clip plays, the reply skips the
                                     spoken catchphrase (the clip IS the catchphrase).
    voice/sfx/avengers/theme.wav     Avengers entrance theme (2-4 s), played with the 'avengers' effect
                                     (volume / cooldown in ui/effects.py EFFECT_CONFIG).
    models/piper/*.onnx (+ .onnx.json)  Piper voices. English: any en_*.onnx; Hindi: any hi_IN-*.onnx
                                     (e.g. hi_IN-pratham-medium). Per-agent model / speaker id below.

Fallback chain per reply: Piper voice for the agent (Hindi model for Devanagari text) -> pyttsx3 (Windows SAPI)
with the agent's rate and a pitch offset -> silent. A missing clip or voice file never raises.

Override any profile field in memory/config.json:
    "voice": {"profiles": {"thor": {"rate": 150, "pitch": -5, "piper_model": "en_GB-alan-medium.onnx"}}}
"""
from __future__ import annotations

import html
import io
import math
import random
import re
import tempfile
import threading
import time
import wave
from dataclasses import dataclass, fields, replace
from pathlib import Path
from types import SimpleNamespace

from core.paths import ROOT

SFX_DIR = ROOT / "voice" / "sfx"
PIPER_DIR = ROOT / "models" / "piper"
THEME_FILE = "theme.wav"
_DEVANAGARI = re.compile(r"[ऀ-ॿ]")
_ONECORE = r"HKEY_LOCAL_MACHINE\SOFTWARE\Microsoft\Speech_OneCore\Voices"
# natural pitch (median Hz) of the Windows voices: an agent speaks Hindi as deep as it speaks English
_NATURAL_HZ = {"david": 94, "mark": 146, "zira": 174, "hemant": 178, "kalpana": 216}
_HINDI_SAPI = ("hindi", "hi-in", "hi_in", "kalpana", "hemant", "swara", "madhur")


@dataclass(frozen=True)
class VoiceProfile:
    agent: str
    rate: int = 185                     # pyttsx3 words per minute
    pitch: float = 0.0                  # pyttsx3 fallback pitch offset in semitones (-6..+6)
    sapi_voice: str = ""                # part of a Windows voice name, e.g. "David", "Zira", "Mark"
    piper_model: str | None = None      # English Piper .onnx (in models/piper or absolute); None = first en_*.onnx
    piper_model_hi: str | None = None   # Hindi Piper .onnx; None = first hi_IN-*.onnx
    piper_speaker: int | None = None    # speaker id for multi-speaker Piper models (one model, ten voices)
    length_scale: float = 1.0           # Piper speed: >1 slower, <1 faster
    clip_volume: float = 1.0            # catchphrase clip volume 0..1
    level: float = 0.0                  # loudness in dB against the others (-8..+4)
    body: float = 0.0                   # 0..1 weight for deep voices, audible on small speakers (voice/voicefx.py)
    echo: float = 0.0                   # 0..1 short hall echo


PROFILES: dict[str, VoiceProfile] = {p.agent: p for p in (
    VoiceProfile("avengers", rate=175, pitch=-1.5, sapi_voice="David", piper_speaker=0, length_scale=1.05,
                 level=1.0, body=0.2, echo=0.15),
    VoiceProfile("iron_man", rate=195, pitch=0.0, sapi_voice="David", piper_speaker=1, length_scale=0.92,
                 level=0.5),
    VoiceProfile("thor", rate=160, pitch=-4.0, sapi_voice="David", piper_speaker=2, length_scale=1.12,
                 level=2.5, body=0.6, echo=0.3),
    VoiceProfile("spider_man", rate=205, pitch=3.0, sapi_voice="Mark", piper_speaker=3, length_scale=0.88,
                 level=0.0),
    VoiceProfile("vision", rate=165, pitch=-2.0, sapi_voice="Mark", piper_speaker=4, length_scale=1.1,
                 level=-4.0, echo=0.2),
    VoiceProfile("strange", rate=170, pitch=-1.0, sapi_voice="David", piper_speaker=5, length_scale=1.05,
                 level=-1.0, echo=0.35),
    VoiceProfile("hulk", rate=150, pitch=-6.0, sapi_voice="David", piper_speaker=6, length_scale=1.2,
                 level=4.0, body=1.0),
    VoiceProfile("jarvis", rate=178, pitch=-0.5, sapi_voice="Mark", piper_speaker=7, length_scale=0.95,
                 level=-2.0),
    VoiceProfile("captain", rate=178, pitch=-1.0, sapi_voice="Mark", piper_speaker=8, length_scale=1.0,
                 level=1.0, body=0.25),
    VoiceProfile("doom", rate=150, pitch=-5.0, sapi_voice="David", piper_speaker=9, length_scale=1.15,
                 level=2.0, body=0.7, echo=0.5),
)}
_FIELDS = {f.name for f in fields(VoiceProfile)} - {"agent"}


def natural_hz(name: str) -> int | None:
    return next((hz for k, hz in _NATURAL_HZ.items() if k in (name or "").lower()), None)


def hindi_shift(english_voice: str, hindi_voice: str) -> tuple[float, float]:
    """Semitones that bring the Hindi voice to the pitch of the agent's English voice -> (by the voice itself, by
    playback). The voice can do 5 without sounding dull, so it takes as much as it can. Unknown voice: no change."""
    en, hi = natural_hz(english_voice), natural_hz(hindi_voice)
    if not en or not hi:
        return 0.0, 0.0
    total = 12 * math.log2(en / hi)
    own = max(-5.0, min(5.0, total))
    return own, total - own


def is_hindi(text: str) -> bool:
    return bool(_DEVANAGARI.search(text or ""))


def profile_for(agent: str | None, overrides: dict | None = None) -> VoiceProfile:
    """Built-in profile + config overrides (unknown keys ignored, bad values never crash)."""
    base = PROFILES.get(agent or "avengers", PROFILES["avengers"])
    ov = (overrides or {}).get(base.agent) or {}
    clean = {k: v for k, v in ov.items() if k in _FIELDS}
    try:
        return replace(base, **clean)
    except Exception:
        return base


# ------------------------------------------------------------------------------------------- clips
def list_clips(agent: str, sfx_dir: Path = SFX_DIR) -> list[Path]:
    d = Path(sfx_dir) / (agent or "")
    if not agent or not d.is_dir():
        return []
    return sorted(p for p in d.glob("*.wav") if p.is_file() and p.name.lower() != THEME_FILE)


def find_clip(agent: str | None, sfx_dir: Path = SFX_DIR, rng=random) -> Path | None:
    """A random catchphrase clip for the agent, or None (folder missing / empty / only the theme)."""
    clips = list_clips(agent or "", sfx_dir)
    return rng.choice(clips) if clips else None


def theme_file(sfx_dir: Path = SFX_DIR, name: str | None = None) -> Path:
    if name:
        p = Path(name)
        return p if p.is_absolute() else ROOT / p
    return Path(sfx_dir) / "avengers" / THEME_FILE


# ------------------------------------------------------------------------------------------- theme
def _default_play(path, volume, max_seconds):
    from .wavplay import play
    return play(path, volume=volume, max_seconds=max_seconds)


class ThemeCue:
    """Avengers entrance theme: non-blocking, never overlapping, at most once per cooldown, cut by stop()."""

    def __init__(self, path: Path, volume: float = 0.8, cooldown_sec: float = 30.0, max_sec: float = 4.0,
                 play=None, clock=time.monotonic):
        self.path, self.volume = Path(path), max(0.0, min(1.0, float(volume)))
        self.cooldown, self.max_sec = max(0.0, float(cooldown_sec)), float(max_sec)
        self._play, self._clock = play or _default_play, clock
        self._last: float | None = None
        self._sound = None
        self._lock = threading.Lock()
        self.errors: list[str] = []
        self.started = 0

    @property
    def playing(self) -> bool:
        s = self._sound
        return s is not None and not s.done

    def ready(self) -> bool:
        return self._last is None or self._clock() - self._last >= self.cooldown

    def trigger(self, force: bool = False) -> bool:
        """-> True if the theme started now. Skipped when muted, missing, still playing or within the cooldown.
        force=True ("Avengers assemble", an explicit call): ignores the cooldown and restarts the theme from the
        top so it is in sync with the animation - it still never plays twice at once."""
        with self._lock:
            if self.volume <= 0 or not self.path.is_file():
                return False
            if force:
                if self._sound is not None:
                    self._sound.stop()                 # restart, never overlap
                    self._sound = None
            elif self.playing or not self.ready():
                return False
            try:
                self._sound = self._play(self.path, self.volume, self.max_sec)
            except Exception as e:                 # no audio device / bad file: effects carry on silently
                self.errors.append(f"theme: {type(e).__name__}: {e}")
                del self.errors[:-10]
                return False
            self._last = self._clock()
            self.started += 1
            return True

    def stop(self) -> None:
        with self._lock:
            s, self._sound = self._sound, None
        if s is not None:
            s.stop()


# ------------------------------------------------------------------------------------------- speech backend
class ProfiledBackend:
    """Speaks one reply with the agent's voice. Lives on the TTS thread (SAPI/COM is thread-bound).

    speak_as() blocks until the sentence ends or stop() is called (stop is instant: everything
    plays through wavplay)."""

    def __init__(self, overrides: dict | None = None, piper_dir: Path = PIPER_DIR, play=None):
        self.overrides, self.piper_dir = overrides or {}, Path(piper_dir)
        self._play = play
        self._voices: dict[str, object] = {}         # piper model path -> PiperVoice (max 2 kept)
        self._sapi = None
        self._sapi_voices = None
        self._sound = None
        self._cut = threading.Event()
        self.notes: list[str] = []
        self.engine_used = ""

    # ---- protocol used by Speaker
    def speak(self, text):
        self.speak_as(text, None)

    def stop(self):
        self._cut.set()
        s = self._sound
        if s is not None:
            s.stop()

    def speak_as(self, text: str, agent: str | None) -> None:
        self._cut.clear()
        prof, hindi = profile_for(agent, self.overrides), is_hindi(text)
        model = self._piper_model(prof, hindi)
        if model is not None:
            try:
                return self._speak_piper(text, model, prof)
            except Exception as e:
                self._note(f"Piper voice failed ({type(e).__name__}: {e}) - using Windows voice")
        try:
            self._speak_sapi(text, prof, hindi)
        except Exception as e:
            self._note(f"Windows voice failed ({type(e).__name__}: {e}) - reply shown as text only")
            self.engine_used = "silent"

    def can_speak_hindi(self) -> bool:
        prof = PROFILES["avengers"]
        if self._piper_model(prof, True) is not None:
            return True
        try:
            self._engine()
            return self._pick_voice(prof, True) is not None
        except Exception:
            return False

    # ---- piper
    def _resolve(self, name: str | None) -> Path | None:
        if not name:
            return None
        p = Path(name)
        p = p if p.is_absolute() else self.piper_dir / p
        return p if p.is_file() else None

    def _piper_model(self, prof: VoiceProfile, hindi: bool) -> Path | None:
        try:
            import piper  # noqa: F401
        except ImportError:
            return None
        wanted = prof.piper_model_hi if hindi else prof.piper_model
        p = self._resolve(wanted)
        if p is None and wanted:
            self._note(f"Piper voice '{wanted}' not found in {self.piper_dir} - using the default voice")
        if p is None and self.piper_dir.is_dir():
            pat = "hi_IN-*.onnx" if hindi else "en_*.onnx"
            found = sorted(self.piper_dir.glob(pat))
            if not found and not hindi:
                found = [m for m in sorted(self.piper_dir.glob("*.onnx")) if not m.name.startswith("hi_")]
            p = found[0] if found else None
        return p

    def _voice(self, model: Path):
        key = str(model)
        if key not in self._voices:
            from piper import PiperVoice
            if len(self._voices) >= 2:                       # keep RAM small: drop the oldest voice
                self._voices.pop(next(iter(self._voices)))
            self._voices[key] = PiperVoice.load(key)
        return self._voices[key]

    def _speak_piper(self, text, model: Path, prof: VoiceProfile):
        voice = self._voice(model)
        n_spk = int(getattr(getattr(voice, "config", None), "num_speakers", 1) or 1)
        spk = prof.piper_speaker if prof.piper_speaker is not None and prof.piper_speaker < n_spk else None
        buf = io.BytesIO()
        with wave.open(buf, "wb") as w:
            try:                                             # piper-tts >= 1.3
                from piper import SynthesisConfig
                voice.synthesize_wav(text, w, syn_config=SynthesisConfig(speaker_id=spk,
                                                                         length_scale=prof.length_scale))
            except ImportError:                              # piper-tts 1.2
                voice.synthesize(text, w, speaker_id=spk, length_scale=prof.length_scale)
        self.engine_used = "piper"
        self._play_and_wait(buf.getvalue(), 1.0, 1.0)

    # ---- Windows SAPI voices (installed with pyttsx3)
    # The voice is called directly: pyttsx3's own event loop can hang for good, or end at once without a sound,
    # from the second sentence on.
    def _engine(self):
        if self._sapi is None:
            import pyttsx3  # noqa: F401                     (not installed = no Windows voices)
            import comtypes.client
            comtypes.CoInitialize()
            self._sapi = comtypes.client.CreateObject("SAPI.SpVoice")
            self._default_voice = self._sapi.Voice
            tokens = list(self._sapi.GetVoices())
            try:                                             # voices added in Windows Settings (Mark, Hindi...)
                cat = comtypes.client.CreateObject("SAPI.SpObjectTokenCategory")
                cat.SetId(_ONECORE, False)
                tokens += list(cat.EnumerateTokens())
            except Exception as e:
                self._note(f"extra Windows voices not readable ({type(e).__name__})")
            self._sapi_voices = [SimpleNamespace(name=t.GetDescription(), id=t.Id, token=t) for t in tokens]
        return self._sapi

    def _pick_voice(self, prof: VoiceProfile, hindi: bool):
        def label(v):
            return f"{getattr(v, 'name', '')} {getattr(v, 'id', '')} {getattr(v, 'languages', '')}".lower()
        vs = self._sapi_voices or []
        if hindi:
            hits = [v for v in vs if any(k in label(v) for k in _HINDI_SAPI)]
            hits.sort(key=lambda v: not any(k in label(v) for k in ("hemant", "madhur")))      # male voice first
            if not hits:
                self._note("no Hindi Windows voice installed (Settings > Time & language > Speech > add Hindi), "
                           "or add a Piper hi_IN voice - Hindi replies may be silent")
            return hits[0] if hits else None
        if prof.sapi_voice:
            hits = [v for v in vs if prof.sapi_voice.lower() in label(v)]
            return hits[0] if hits else None
        return None

    def _speak_sapi(self, text, prof: VoiceProfile, hindi: bool):
        e = self._engine()
        v = self._pick_voice(prof, hindi)
        e.Voice = v.token if v is not None else self._default_voice
        pitch, say, flags = max(-6.0, min(6.0, float(prof.pitch))), text, 16
        keep = 1.0                                           # flags 16 = plain text, never SAPI XML
        if hindi and v is not None:
            en = self._pick_voice(prof, False)
            own, rest = hindi_shift(en.name if en else self._default_voice.GetDescription(), v.name)
            pitch, keep = pitch + rest, 2 ** (rest / 12.0)
            if own:                                          # 8 = XML (the text itself is escaped); 2 steps = 1 semitone
                say, flags = f'<pitch absmiddle="{round(own * 2)}">{html.escape(text, quote=False)}</pitch>', 8
        factor = 2 ** (pitch / 12.0)                         # pitch by playback rate...
        wpm = max(60.0, prof.rate / factor)                  # ...with speaking rate compensated
        e.Rate = max(-10, min(10, int(math.log(wpm / 156.63, 1.11))))
        self.engine_used = "sapi"
        tmp = Path(tempfile.gettempdir()) / f"avengers_tts_{threading.get_ident()}.wav"
        try:
            import comtypes.client
            stream = comtypes.client.CreateObject("SAPI.SpFileStream")
            stream.Open(str(tmp), 3)                         # 3 = create for writing
            try:
                e.AudioOutputStream = stream
                e.Speak(say, flags)
            finally:
                stream.Close()
            data = tmp.read_bytes()
            try:
                from .voicefx import colour
                data = colour(data, factor, prof.level, prof.body, prof.echo, keep)
            except Exception as e:                           # plain voice is better than no voice
                self._note(f"voice colouring skipped ({type(e).__name__}: {e})")
            self._play_and_wait(data, 1.0, factor)
        finally:
            tmp.unlink(missing_ok=True)

    # ---- shared
    def _play_and_wait(self, data: bytes, volume: float, rate_factor: float):
        if self._cut.is_set():
            return
        play = self._play
        if play is None:
            from .wavplay import play
        self._sound = play(data, volume=volume, rate_factor=rate_factor)
        try:
            while not self._sound.wait(0.05):
                if self._cut.is_set() or self._sound.done:
                    break
        finally:
            if self._cut.is_set():
                self._sound.stop()
            self._sound = None

    def _note(self, msg: str):
        if msg not in self.notes:
            self.notes.append(msg)
            try:
                from core.logger import get_log
                get_log().warning("tts: %s", msg)
            except Exception:
                pass
