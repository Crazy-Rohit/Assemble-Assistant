"""Light colouring of one spoken sentence, in memory: loudness, weight ("body") and a short echo.

Laptop speakers play almost nothing below ~150 Hz, so a voice at 70 Hz sounds faint there. body adds the overtones
of those lows (150-600 Hz), which the ear hears as a deep voice. Needs numpy; without it the voice stays plain."""
from __future__ import annotations

import io
import wave

BASE_RMS = 0.12                     # loudness at level 0 dB (-18.5 dBFS while speaking)


def _band(np, x, sr, lo, hi):
    f = np.fft.rfftfreq(len(x), 1 / sr)
    gate = 1 / (1 + (f / hi) ** 8) * (1 - 1 / (1 + (f / max(lo, 1e-3)) ** 8) if lo else 1)
    return np.fft.irfft(np.fft.rfft(x) * gate, len(x))


def _loudness(np, x, sr):
    n = max(1, int(sr * 0.04))
    r = np.sqrt((x[:len(x) // n * n].reshape(-1, n) ** 2).mean(axis=1)) if len(x) >= n else np.abs(x)
    r = r[r > 0.02]
    return float(np.sqrt((r ** 2).mean())) if len(r) else 0.0


def _keep_tone(np, x, sr, r):
    """Playing at speed r moves the whole voice, also the vowel tones that make words clear. This moves those tones
    the other way first (per 46 ms frame: smooth spectrum envelope E(f) -> E(f * r)), so only the pitch changes."""
    n = 1024 if sr >= 16000 else 512
    hop, win, cut = n // 4, np.hanning(n + 1)[:n], int(sr * 0.0022)
    pad = np.concatenate([np.zeros(n), x, np.zeros(2 * n)])
    at = np.arange(0, len(pad) - n, hop)
    spec = np.fft.rfft(pad[at[:, None] + np.arange(n)] * win, axis=1)
    cep = np.fft.irfft(np.log(np.abs(spec) + 1e-4), axis=1)
    cep[:, cut:n - cut + 1] = 0
    env = np.fft.rfft(cep, axis=1).real
    k = np.minimum(np.arange(env.shape[1]) * r, env.shape[1] - 1)
    lo = k.astype(int); hi = np.minimum(lo + 1, env.shape[1] - 1)
    gain = np.clip(env[:, lo] * (1 - (k - lo)) + env[:, hi] * (k - lo) - env, -2.5, 2.5)
    frames = np.fft.irfft(spec * np.exp(gain), axis=1) * win
    out = np.zeros(len(pad))
    for i, f in zip(at, frames):
        out[i:i + n] += f
    return (out[n:n + len(x)] / 1.5).astype(np.float32)             # 1.5 = overlap sum of win squared


def colour(data: bytes, factor: float = 1.0, level: float = 0.0, body: float = 0.0, echo: float = 0.0,
           keep: float = 1.0) -> bytes:
    """WAV bytes -> WAV bytes. keep = the part of factor that must change only the pitch, not the tone. factor = playback-rate factor used later (so Hz / seconds are the heard ones);
    level in dB (0 = same for everyone), body and echo 0..1."""
    try:
        import numpy as np
    except ImportError:
        return data
    with wave.open(io.BytesIO(data)) as w:
        ch, sw, sr0, raw = w.getnchannels(), w.getsampwidth(), w.getframerate(), w.readframes(w.getnframes())
    if ch != 1 or sw != 2 or len(raw) < 400:
        return data
    x, sr = np.frombuffer(raw, "<i2").astype(np.float32) / 32768, sr0 * factor
    if keep != 1.0:
        x = _keep_tone(np, x, sr0, keep)
    if body > 0:
        low = _band(np, x, sr, 0, 170)
        peak = float(np.abs(low).max()) or 1.0
        x = x + body * 1.2 * peak * _band(np, np.tanh(5 * low / peak + 0.6), sr, 150, 600)
    if echo > 0:
        x = np.concatenate([x, np.zeros(int(sr * 0.35), np.float32)])
        dry = x.copy()
        for sec, g in ((0.043, 0.5), (0.071, 0.4), (0.113, 0.3), (0.167, 0.2), (0.241, 0.12)):
            k = int(sec * sr)
            x[k:] += echo * g * dry[:-k]
    now = _loudness(np, x, sr)
    if now:
        x = x * (BASE_RMS * 10 ** (level / 20) / now)
    a = np.abs(x)
    x = np.where(a > 0.7, np.sign(x) * (0.7 + 0.25 * np.tanh((a - 0.7) / 0.25)), x)       # soft limit, never clips
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(sr0)
        w.writeframes((x * 32767).astype("<i2").tobytes())
    return out.getvalue()
