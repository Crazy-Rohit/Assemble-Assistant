"""Voice test: how well does Avengers HEAR you?  (Phase A - measure before changing anything)

    python -m training.voice_test record            # read 30 commands aloud, once (about 5 minutes)
    python -m training.voice_test score             # Whisper tiny vs base (whichever is in models/)
    python -m training.voice_test score --sizes tiny --prompt none   # try without the Hinglish hint
    python -m training.voice_test delete            # remove your recordings

Privacy: recordings are WAV files in training/voice_test/ on this PC only. Nothing is uploaded, nothing is
added to the Colab dataset (make_dataset never reads this folder). Delete them any time with `delete`.

Scoring: a command counts as HEARD RIGHT when the router makes the same decision from Whisper's text as from
the text you were asked to read. That is what matters for commands; word errors are shown too.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import time
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

DIR = ROOT / "training" / "voice_test"
RATE = 16000

# What you read aloud. A mix of what you will really say: Hinglish, English, numbers, agent names, apps.
PROMPTS = [
    "volume badhao", "awaaz thodi kam karo", "volume forty pe kar do", "mute kar do", "brightness seventy kar do",
    "screen ki roshni kam karo", "chrome kholo", "notepad band karo", "calculator chalu karo", "open vs code",
    "spotify band kar do", "screenshot lo", "new tab kholo", "is tab ko band karo",
    "youtube pe arijit singh ke gaane search karo", "google pe aaj ka mausam search karo",
    "saari windows minimize karo", "sab select karke copy karo", "paste kar do", "downloads folder organize karo",
    "Iron Man, chrome kholo", "Thor, volume sixty kar do", "Hulk, downloads ki files saaf karo",
    "Vision, battery kitni hai", "undo karo", "page refresh karo", "set volume to twenty five",
    "close all chrome windows", "take a screenshot please", "Avengers, kaise ho? ek joke sunao",
]
CHAT = {len(PROMPTS) - 1}          # chat lines: scored on words only (no command expected)


# ---------- recording ----------

def _save_wav(path: Path, pcm: bytes) -> None:
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(RATE); w.writeframes(pcm)


def _load_wav(path: Path):
    import numpy as np
    with wave.open(str(path), "rb") as w:
        pcm = w.readframes(w.getnframes())
    return np.frombuffer(pcm, dtype=np.int16).astype("float32") / 32768.0


def record(redo: bool = False, device=None, recorder=None, ask=input, say=print) -> int:
    from voice.audio import MicRecorder
    rec = recorder or MicRecorder(device=device)
    DIR.mkdir(parents=True, exist_ok=True)
    (DIR / "prompts.json").write_text(json.dumps(PROMPTS, ensure_ascii=False, indent=1), encoding="utf-8")
    say("Voice test - read each line aloud, the way you normally talk to Avengers.")
    say("Press Enter, wait a moment, then speak. It stops by itself after you stop talking.")
    say("  s + Enter = skip this line   r + Enter = redo the last one   q + Enter = quit (progress is kept)\n")
    i, done = 0, 0
    while i < len(PROMPTS):
        wav = DIR / f"{i:02d}.wav"
        if wav.exists() and not redo:
            i += 1
            continue
        a = ask(f"[{i + 1}/{len(PROMPTS)}]  say:  \"{PROMPTS[i]}\"   (Enter) ").strip().lower()
        if a == "q":
            break
        if a == "s":
            i += 1
            continue
        if a == "r" and i > 0:
            i -= 1
            (DIR / f"{i:02d}.wav").unlink(missing_ok=True)
            continue
        say("   listening...")
        pcm = rec.record(start_timeout_ms=6000, max_ms=9000)
        if not pcm:
            say("   heard nothing - try again (speak a little louder or closer)")
            continue
        _save_wav(wav, pcm)
        say(f"   saved ({len(pcm) / 2 / RATE:.1f} s)")
        done += 1
        i += 1
    have = len(list(DIR.glob("[0-9][0-9].wav")))
    say(f"\n{have}/{len(PROMPTS)} lines recorded in {DIR}. Next: python -m training.voice_test score")
    return 0


def delete(say=print) -> int:
    if DIR.exists():
        shutil.rmtree(DIR)
        say(f"Deleted {DIR}")
    else:
        say("No recordings.")
    return 0


# ---------- scoring ----------

def wer(ref: str, hyp: str) -> float:
    """Word error rate (lowercase, punctuation ignored, number words as digits: 'twenty five' == '25')."""
    import re
    from voice.stt import clean
    ref, hyp = clean(ref), clean(hyp)
    r = re.findall(r"[\w']+", ref.lower())
    h = re.findall(r"[\w']+", hyp.lower())
    d = list(range(len(h) + 1))
    for i in range(1, len(r) + 1):
        prev, d[0] = d[0], i
        for j in range(1, len(h) + 1):
            cur = min(d[j] + 1, d[j - 1] + 1, prev + (r[i - 1] != h[j - 1]))
            prev, d[j] = d[j], cur
    return d[len(h)] / max(1, len(r))


def _key(text: str):
    """The router's decision for a text, in a comparable form."""
    from core.router import route
    from voice.stt import clean
    d = route(clean(text))
    args = {k: (v.lower() if isinstance(v, str) else v) for k, v in sorted(d.args.items())
            if k not in ("text",)}                       # free text differs harmlessly ("Downloads" vs "downloads")
    return d.action, json.dumps(args, sort_keys=True, default=str)


def _rss_mb() -> float:
    try:
        import psutil
        return psutil.Process().memory_info().rss / 2**20
    except Exception:
        return 0.0


def score_size(size: str, items: list[tuple[int, str, Path]], prompt: str = "default", language="en",
               stt_factory=None, load_wav=None, say=print) -> dict:
    from voice import stt as S
    load_wav = load_wav or _load_wav
    if prompt == "none":
        S_prompt, S.HINGLISH_PROMPT = S.HINGLISH_PROMPT, ""
    try:
        before = _rss_mb()
        t0 = time.perf_counter()
        m = (stt_factory or (lambda: S.WhisperSTT(size=size, idle_unload_sec=0, min_free_mb=0,
                                                  language=language)))()
        m._load()
        load_s = time.perf_counter() - t0
        rows, heard, cmd_n, wers, secs = [], 0, 0, [], []
        for i, ref, wav in items:
            audio = load_wav(wav)
            t = time.perf_counter()
            tr = m.transcribe(audio)
            secs.append(time.perf_counter() - t)
            w = wer(ref, tr.text)
            wers.append(w)
            ok = None
            if i not in CHAT:
                ok = _key(tr.text) == _key(ref)
                heard += ok
                cmd_n += 1
            rows.append({"i": i, "ref": ref, "got": tr.text, "conf": tr.confidence, "wer": round(w, 3), "ok": ok,
                         "sec": round(secs[-1], 2)})
        peak = _rss_mb()
        m.unload()
    finally:
        if prompt == "none":
            S.HINGLISH_PROMPT = S_prompt
    secs_sorted = sorted(secs)
    return {"size": size, "prompt": prompt, "n": len(items), "load_s": round(load_s, 1),
            "heard_right": round(100 * heard / max(1, cmd_n), 1), "commands": cmd_n,
            "wer": round(100 * sum(wers) / max(1, len(wers)), 1),
            "median_s": round(secs_sorted[len(secs) // 2], 2) if secs else 0,
            "p90_s": round(secs_sorted[min(len(secs) - 1, int(len(secs) * 0.9))], 2) if secs else 0,
            "ram_mb": round(max(0.0, peak - before), 0), "rows": rows}


def score(sizes=None, prompt="default", language="en", say=print) -> int:
    prompts = PROMPTS
    if (DIR / "prompts.json").exists():
        prompts = json.loads((DIR / "prompts.json").read_text(encoding="utf-8"))
    items = [(i, p, DIR / f"{i:02d}.wav") for i, p in enumerate(prompts) if (DIR / f"{i:02d}.wav").exists()]
    if not items:
        say("No recordings yet. First run: python -m training.voice_test record")
        return 1
    sizes = sizes or [s for s in ("tiny", "base", "small") if (ROOT / "models" / f"faster-whisper-{s}" / "model.bin").exists()]
    if not sizes:
        say("No Whisper model in models/ (see README 'Phase 3 setup').")
        return 1
    reports = []
    for size in sizes:
        if not (ROOT / "models" / f"faster-whisper-{size}" / "model.bin").exists():
            say(f"skip {size}: models/faster-whisper-{size} is missing")
            continue
        say(f"Whisper {size} (prompt: {prompt}) on {len(items)} recordings...")
        r = score_size(size, items, prompt, language)
        reports.append(r)
        say(f"\n== Whisper {size}  (hint prompt: {prompt}, language: {language})")
        say(f"  HEARD RIGHT   {r['heard_right']:5.1f}%   <- the command came out the same ({r['commands']} commands)")
        say(f"  word errors   {r['wer']:5.1f}%")
        say(f"  time          median {r['median_s']}s, p90 {r['p90_s']}s per command   | load {r['load_s']}s")
        say(f"  extra RAM     ~{r['ram_mb']:.0f} MB while loaded")
        for row in r["rows"]:
            if row["ok"] is False or (row["ok"] is None and row["wer"] > 0.3):
                say(f"   miss: said {row['ref']!r:48} heard {row['got']!r}")
    out = DIR / "report.json"
    out.write_text(json.dumps(reports, ensure_ascii=False, indent=1), encoding="utf-8")
    say(f"\nFull report: {out}")
    return 0


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="Record yourself once, then measure how well Whisper hears you.")
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("record", help="read 30 commands aloud (saved only on this PC)")
    r.add_argument("--redo", action="store_true", help="record every line again")
    r.add_argument("--device", type=int, default=None, help="microphone device number (default: Windows default)")
    s = sub.add_parser("score", help="transcribe the recordings with each Whisper model and score them")
    s.add_argument("--sizes", nargs="+", choices=("tiny", "base", "small"))
    s.add_argument("--prompt", choices=("default", "none"), default="default", help="Hinglish hint prompt on/off")
    s.add_argument("--language", choices=("en", "hi", "auto"), default="en")
    sub.add_parser("delete", help="delete your recordings")
    a = p.parse_args(argv)
    if a.cmd == "record":
        return record(a.redo, a.device)
    if a.cmd == "score":
        return score(a.sizes, a.prompt, a.language)
    return delete()


if __name__ == "__main__":
    sys.exit(main())
