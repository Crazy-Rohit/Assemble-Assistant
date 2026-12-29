"""Tiny non-blocking WAV player: Windows winmm waveOut through ctypes - no extra packages, no network.

Why not winsound: winsound plays ONE sound per process (a catchphrase clip would cut the Avengers theme), has no
volume and cannot reliably cut a synchronous sound from another thread. Here:
  * every play() opens its own waveOut stream; Windows mixes them, so sounds never cut each other;
  * volume and a pitch factor are applied in memory (pitch = playback-rate change, used by the pyttsx3 fallback);
  * play() returns at once; Sound.stop() is instant (waveOutReset); the device is closed and the buffer freed as
    soon as the sound ends, by a short-lived daemon thread (nothing keeps running between sounds: 0 % idle CPU).
Supports PCM WAV, 8/16/24/32-bit, mono/stereo (volume scaling for 8/16-bit; other widths play at full volume).
"""
from __future__ import annotations

import ctypes
import io
import os
import threading
import wave
from pathlib import Path

WAVE_MAPPER = 0xFFFFFFFF
WHDR_DONE = 0x1
MAX_SECONDS = 30.0          # never load a huge file by mistake


class AudioError(RuntimeError):
    pass


class _WFX(ctypes.Structure):
    _fields_ = [("wFormatTag", ctypes.c_ushort), ("nChannels", ctypes.c_ushort), ("nSamplesPerSec", ctypes.c_uint),
                ("nAvgBytesPerSec", ctypes.c_uint), ("nBlockAlign", ctypes.c_ushort),
                ("wBitsPerSample", ctypes.c_ushort), ("cbSize", ctypes.c_ushort)]


class _HDR(ctypes.Structure):
    _fields_ = [("lpData", ctypes.c_void_p), ("dwBufferLength", ctypes.c_uint), ("dwBytesRecorded", ctypes.c_uint),
                ("dwUser", ctypes.c_size_t), ("dwFlags", ctypes.c_uint), ("dwLoops", ctypes.c_uint),
                ("lpNext", ctypes.c_void_p), ("reserved", ctypes.c_size_t)]


_winmm = None


def _api():
    global _winmm
    if _winmm is None:
        if os.name != "nt":
            raise AudioError("sound playback is Windows-only")
        w = ctypes.WinDLL("winmm")
        H = ctypes.c_void_p
        w.waveOutOpen.argtypes = [ctypes.POINTER(H), ctypes.c_uint, ctypes.POINTER(_WFX), ctypes.c_size_t,
                                  ctypes.c_size_t, ctypes.c_uint]
        for name in ("waveOutPrepareHeader", "waveOutWrite", "waveOutUnprepareHeader"):
            getattr(w, name).argtypes = [H, ctypes.POINTER(_HDR), ctypes.c_uint]
        w.waveOutReset.argtypes = w.waveOutClose.argtypes = [H]
        for name in ("waveOutOpen", "waveOutPrepareHeader", "waveOutWrite", "waveOutUnprepareHeader",
                     "waveOutReset", "waveOutClose"):
            getattr(w, name).restype = ctypes.c_uint
        _winmm = w
    return _winmm


# --------------------------------------------------------------------------------------------- decoding
def read_wav(src, volume: float = 1.0, max_seconds: float = MAX_SECONDS):
    """-> (channels, sample_rate, sample_width, pcm_bytes). src: path or bytes. Volume 0..1 applied in memory."""
    f = io.BytesIO(src) if isinstance(src, (bytes, bytearray)) else open(Path(src), "rb")
    with f, wave.open(f, "rb") as w:
        ch, sr, sw = w.getnchannels(), w.getframerate(), w.getsampwidth()
        frames = w.readframes(min(w.getnframes(), int(sr * max_seconds)))
    return ch, sr, sw, scale(frames, sw, volume)


def scale(pcm: bytes, width: int, volume: float) -> bytes:
    volume = max(0.0, min(1.0, float(volume)))
    if volume >= 0.999 or width not in (1, 2) or not pcm:
        return pcm
    try:                                                 # stdlib C code: ~1 ms for 4 s, no numpy import (RAM)
        import warnings
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", DeprecationWarning)
            import audioop
        if width == 2:
            return audioop.mul(pcm, 2, volume)
        return audioop.bias(audioop.mul(audioop.bias(pcm, 1, -128), 1, volume), 1, 128)
    except ImportError:                                  # Python 3.13+ removed audioop
        pass
    try:
        import numpy as np
        if width == 2:
            a = np.frombuffer(pcm, dtype="<i2").astype(np.float32) * volume
            return a.astype("<i2").tobytes()
        a = (np.frombuffer(pcm, dtype=np.uint8).astype(np.float32) - 128) * volume + 128
        return a.astype(np.uint8).tobytes()
    except ImportError:                                  # stdlib path (slower, still < 0.1 s for a 4 s clip)
        import array
        if width == 2:
            a = array.array("h", pcm)
            return array.array("h", (int(s * volume) for s in a)).tobytes()
        return bytes(int((b - 128) * volume + 128) for b in pcm)


def duration_of(path) -> float:
    try:
        with wave.open(str(path), "rb") as w:
            return w.getnframes() / float(w.getframerate() or 1)
    except Exception:
        return 0.0


# --------------------------------------------------------------------------------------------- playback
class Sound:
    """Handle of one playing sound. stop() from any thread; wait() returns True if it ended by itself."""

    def __init__(self, duration: float):
        self.duration = duration
        self._stop = threading.Event()
        self._done = threading.Event()
        self.stopped = False

    @property
    def done(self) -> bool:
        return self._done.is_set()

    def stop(self) -> None:
        self.stopped = True
        self._stop.set()

    def wait(self, timeout: float | None = None) -> bool:
        self._done.wait(timeout)
        return self._done.is_set() and not self.stopped


class _WaveOutSound(Sound):
    def __init__(self, ch, sr, sw, pcm, rate_factor=1.0):
        super().__init__(len(pcm) / float(sr * ch * sw) / max(0.25, rate_factor))
        api = _api()
        rate = int(sr * max(0.25, min(4.0, rate_factor)))
        fmt = _WFX(1, ch, rate, rate * ch * sw, ch * sw, sw * 8, 0)
        self._h = ctypes.c_void_p()
        rc = api.waveOutOpen(ctypes.byref(self._h), WAVE_MAPPER, ctypes.byref(fmt), 0, 0, 0)
        if rc:
            raise AudioError(f"no audio output device (waveOutOpen error {rc})")
        self._buf = ctypes.create_string_buffer(pcm, len(pcm))
        self._hdr = _HDR(ctypes.cast(self._buf, ctypes.c_void_p), len(pcm), 0, 0, 0, 0, None, 0)
        size = ctypes.sizeof(_HDR)
        if api.waveOutPrepareHeader(self._h, ctypes.byref(self._hdr), size) or \
                api.waveOutWrite(self._h, ctypes.byref(self._hdr), size):
            api.waveOutClose(self._h)
            raise AudioError("could not start playback")
        threading.Thread(target=self._reap, name="wav-reap", daemon=True).start()

    def _reap(self):
        api, size = _api(), ctypes.sizeof(_HDR)
        try:
            self._stop.wait(self.duration + 0.1)
            for _ in range(100):                                  # wait for the driver's DONE flag (<= 1 s)
                if self._stop.is_set() or self._hdr.dwFlags & WHDR_DONE:
                    break
                self._stop.wait(0.01)
            api.waveOutReset(self._h)                             # instant cut if stopped early
            api.waveOutUnprepareHeader(self._h, ctypes.byref(self._hdr), size)
            api.waveOutClose(self._h)
        finally:
            self._buf = None
            self._done.set()


def play(src, volume: float = 1.0, rate_factor: float = 1.0, max_seconds: float = MAX_SECONDS) -> Sound:
    """Start playing a WAV (path or bytes) and return at once. Raises AudioError / OSError / wave.Error."""
    ch, sr, sw, pcm = read_wav(src, volume, max_seconds)
    if not pcm:
        raise AudioError("empty sound")
    return _WaveOutSound(ch, sr, sw, pcm, rate_factor)
