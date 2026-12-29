"""One-time audio prep: MP3/M4A/WMA -> short PCM WAV that voice/wavplay.py can start instantly.

    python -m voice.prep_audio avengers_.mp3                       -> voice/sfx/avengers/theme.wav (4.0 s)
    python -m voice.prep_audio song.mp3 --start 1.5 --seconds 3.5   (pick the part you like)
    python -m voice.prep_audio clip.mp3 --out voice/sfx/hulk/smash.wav --seconds 2

Why a one-time conversion: playing MP3 directly (Windows MCI) takes ~1.4 s to start on this laptop, which would
break the sync with the animation; a WAV starts in < 10 ms. Decoding uses Windows' own Media Foundation
transcoder (WinRT, via PowerShell) - offline, no ffmpeg, no package. Leading silence is skipped automatically,
and the end gets a short fade-out so the cut never clicks.
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
import tempfile
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OUT = ROOT / "voice" / "sfx" / "avengers" / "theme.wav"

_PS = r"""
param([string]$src, [string]$dir, [string]$name)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$m = [System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 }
function AwaitOp($op, [Type]$t) { $g = ($m | Where-Object { $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0].MakeGenericMethod($t); $k = $g.Invoke($null, @($op)); $k.Wait(-1) | Out-Null; $k.Result }
function AwaitProg($op) { $g = ($m | Where-Object { $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncActionWithProgress`1' })[0].MakeGenericMethod([double]); $k = $g.Invoke($null, @($op)); $k.Wait(-1) | Out-Null }
[void][Windows.Storage.StorageFile, Windows.Storage, ContentType=WindowsRuntime]
[void][Windows.Media.Transcoding.MediaTranscoder, Windows.Media.Transcoding, ContentType=WindowsRuntime]
[void][Windows.Media.MediaProperties.MediaEncodingProfile, Windows.Media.MediaProperties, ContentType=WindowsRuntime]
$in = AwaitOp ([Windows.Storage.StorageFile]::GetFileFromPathAsync($src)) ([Windows.Storage.StorageFile])
$folder = AwaitOp ([Windows.Storage.StorageFolder]::GetFolderFromPathAsync($dir)) ([Windows.Storage.StorageFolder])
$out = AwaitOp ($folder.CreateFileAsync($name, [Windows.Storage.CreationCollisionOption]::ReplaceExisting)) ([Windows.Storage.StorageFile])
$prof = [Windows.Media.MediaProperties.MediaEncodingProfile]::CreateWav([Windows.Media.MediaProperties.AudioEncodingQuality]::High)
$prof.Audio.BitsPerSample = 16
$tc = New-Object Windows.Media.Transcoding.MediaTranscoder
$prep = AwaitOp ($tc.PrepareFileTranscodeAsync($in, $out, $prof)) ([Windows.Media.Transcoding.PrepareTranscodeResult])
if (-not $prep.CanTranscode) { throw "cannot decode: $($prep.FailureReason)" }
AwaitProg ($prep.TranscodeAsync())
"""


def decode_to_wav(src: Path, dst: Path) -> None:
    """Full-length decode with Windows Media Foundation (offline)."""
    with tempfile.TemporaryDirectory() as td:
        ps1 = Path(td) / "decode.ps1"
        ps1.write_text(_PS, encoding="utf-8")
        r = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(ps1),
                            str(src.resolve()), str(dst.parent.resolve()), dst.name],
                           capture_output=True, text=True, timeout=120)
        if r.returncode or not dst.is_file():
            raise RuntimeError(f"Windows could not decode {src.name}: {(r.stderr or r.stdout).strip()[-400:]}")


def _read_pcm(path: Path):
    """-> (channels, rate, width, frames). Handles WAVE_FORMAT_EXTENSIBLE PCM, which Python 3.11's wave refuses."""
    data = path.read_bytes()
    if data[:4] != b"RIFF" or data[8:12] != b"WAVE":
        raise ValueError("not a WAV file")
    i, fmt, pcm = 12, None, None
    while i + 8 <= len(data):
        cid, size = data[i:i + 4], int.from_bytes(data[i + 4:i + 8], "little")
        body = data[i + 8:i + 8 + size]
        if cid == b"fmt ":
            fmt = body
        elif cid == b"data":
            pcm = body
        i += 8 + size + (size & 1)
    if fmt is None or pcm is None:
        raise ValueError("WAV without fmt/data")
    tag, ch, rate = int.from_bytes(fmt[0:2], "little"), int.from_bytes(fmt[2:4], "little"), \
        int.from_bytes(fmt[4:8], "little")
    bits = int.from_bytes(fmt[14:16], "little")
    if tag == 0xFFFE:                                           # extensible: real format in the sub-GUID
        tag = int.from_bytes(fmt[24:26], "little")
    if tag != 1 or bits != 16:
        raise ValueError(f"unsupported WAV format tag={tag} bits={bits} (need 16-bit PCM)")
    return ch, rate, 2, pcm


def trim(pcm: bytes, ch: int, rate: int, start: float | None, seconds: float, fade: float = 0.6,
         silence: int = 600) -> tuple[bytes, float]:
    """Skip leading silence (or start at `start`), keep `seconds`, fade the end. -> (pcm, start_used)."""
    import array
    a = array.array("h", pcm)
    if sys.byteorder != "little":
        a.byteswap()
    frame = ch
    if start is None:                                           # first frame louder than `silence`
        first = next((k for k, s in enumerate(a) if abs(s) > silence), 0)
        start_f = max(0, first // frame - int(rate * 0.02))
    else:
        start_f = int(start * rate)
    n = int(seconds * rate)
    out = a[start_f * frame:(start_f + n) * frame]
    fade_n = min(len(out) // frame, int(fade * rate))
    total = len(out) // frame
    for f in range(total - fade_n, total):                       # linear fade-out (no click at the cut)
        g = (total - f) / float(fade_n or 1)
        for c in range(frame):
            out[f * frame + c] = int(out[f * frame + c] * g)
    for f in range(min(total, int(rate * 0.01))):                # 10 ms fade-in
        g = f / (rate * 0.01)
        for c in range(frame):
            out[f * frame + c] = int(out[f * frame + c] * g)
    if sys.byteorder != "little":
        out.byteswap()
    return out.tobytes(), start_f / float(rate)


def convert(src: Path, dst: Path = DEFAULT_OUT, start: float | None = None, seconds: float = 4.0) -> str:
    src, dst = Path(src), Path(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    full = dst.with_name(dst.stem + ".__full__.wav")
    try:
        decode_to_wav(src, full)
        ch, rate, width, pcm = _read_pcm(full)
    finally:
        if full.exists():
            os.unlink(full)
    total = len(pcm) / float(rate * ch * width)
    cut, used = trim(pcm, ch, rate, start, seconds)
    with wave.open(str(dst), "wb") as w:
        w.setnchannels(ch); w.setsampwidth(width); w.setframerate(rate)
        w.writeframes(cut)
    return (f"{src.name} ({total:.1f}s, {rate} Hz, {ch} ch) -> {dst} "
            f"[{used:.2f}s .. {used + len(cut) / float(rate * ch * width):.2f}s, fade-out 0.6s]")


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("src")
    p.add_argument("--out", default=str(DEFAULT_OUT))
    p.add_argument("--start", type=float, default=None, help="seconds into the song (default: skip silence)")
    p.add_argument("--seconds", type=float, default=4.0, help="length to keep (theme: 2-4 s)")
    a = p.parse_args(argv)
    try:
        print(convert(Path(a.src), Path(a.out), a.start, a.seconds))
        return 0
    except Exception as e:
        print(f"Could not convert: {e}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
