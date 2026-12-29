"""Microphone capture with a tiny energy-based endpointer (no extra VAD model = no extra RAM).

The mic stream is opened ONLY while recording (push-to-talk) and closed right after, so Windows' mic-in-use
indicator turns off and no audio is ever kept or written to disk.
"""
from __future__ import annotations

import math
import time
from array import array

RATE = 16000
FRAME_MS = 30
FRAME = RATE * FRAME_MS // 1000   # 480 samples


def rms(frame: bytes) -> float:
    a = array("h", frame)
    return math.sqrt(sum(x * x for x in a) / len(a)) if a else 0.0


class Endpointer:
    """Pure state machine: calibrate noise floor -> wait for speech -> stop after trailing silence."""

    def __init__(self, silence_ms=700, start_timeout_ms=5000, max_ms=8000, calib_ms=240, min_level=250.0,
                 ratio=3.0):
        self.silence_frames = silence_ms // FRAME_MS
        self.start_frames = start_timeout_ms // FRAME_MS
        self.max_frames, self.calib = max_ms // FRAME_MS, max(1, calib_ms // FRAME_MS)
        self.min_level, self.ratio = min_level, ratio
        self.n = self.quiet = 0
        self.floor_sum = 0.0
        self.started = False

    @property
    def threshold(self) -> float:
        floor = self.floor_sum / min(self.n, self.calib) if self.n else 0.0
        return max(self.min_level, floor * self.ratio)

    def feed(self, level: float) -> str:
        """-> 'calibrating' | 'waiting' | 'speech' | 'done' | 'timeout'"""
        self.n += 1
        if self.n <= self.calib:
            self.floor_sum += level
            return "calibrating"
        if not self.started:
            if level >= self.threshold:
                self.started = True
                return "speech"
            return "timeout" if self.n - self.calib >= self.start_frames else "waiting"
        self.quiet = self.quiet + 1 if level < self.threshold else 0
        if self.quiet >= self.silence_frames or self.n >= self.max_frames:
            return "done"
        return "speech"


class MicRecorder:
    def __init__(self, device=None):
        self.device = device

    def _sd(self):
        try:
            import sounddevice as sd
        except ImportError:
            from core.sysctl import Unavailable
            raise Unavailable("microphone needs: pip install sounddevice") from None
        return sd

    def record(self, stop_event=None, **endpoint_kw) -> bytes | None:
        """Blocking capture of ONE utterance. None = nothing said / cancelled."""
        from collections import deque
        sd = self._sd()
        ep, frames, preroll = Endpointer(**endpoint_kw), [], deque(maxlen=8)  # 240 ms kept so word onsets survive
        with sd.RawInputStream(samplerate=RATE, channels=1, dtype="int16", blocksize=FRAME, device=self.device) as s:
            while True:
                if stop_event is not None and stop_event.is_set():
                    return None
                data, _overflow = s.read(FRAME)
                chunk = bytes(data)
                state = ep.feed(rms(chunk))
                if state in ("speech", "done"):
                    if not frames:
                        frames.extend(preroll)
                    frames.append(chunk)
                else:
                    preroll.append(chunk)
                if state == "done":
                    break
                if state == "timeout":
                    return None
        return b"".join(frames) if frames else None


def pcm16_to_float(pcm: bytes):
    import numpy as np
    return np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768.0


def wait(sec: float):
    time.sleep(sec)
