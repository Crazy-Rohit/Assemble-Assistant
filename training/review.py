"""Turn your real requests into training examples (local, interactive).

    python -m training.review          go through new notes in logs/learn.jsonl
    python -m training.review --list   just show what's saved in training/my_examples.jsonl

  * a guessed command you answered YES to is saved automatically (you already confirmed it);
  * for everything else you see the request and what happened, and type:
        Enter         keep the suggested command (if one is shown)
        a command     the right one, e.g.  volume 30   /   open chrome   (it must be one Avengers understands)
        -             no command (it was chat / nothing to do)
        s             skip for now          q   save and quit
Saved examples go into the next training round only with  python -m training.make_dataset --mine
(then they ARE uploaded to Colab inside avengers_data.zip - your choice).
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core import learn  # noqa: E402
from core.fallback_llm import has_devanagari  # noqa: E402
from core.router import route  # noqa: E402

MINE = ROOT / "training" / "my_examples.jsonl"
DONE = ROOT / "training" / ".reviewed"          # how many learn.jsonl lines were already reviewed
_NOT = ("core.unknown", "core.noop", "core.refuse", "core.wake", "core.chat")


def user_lang(text: str) -> str:
    return "hi" if has_devanagari(text) else "hl"


def routable(cmd: str) -> bool:
    d = route(cmd)
    return d.action not in _NOT and not d.action.endswith(".generic") and not d.unsure


def load_mine(path: Path = MINE) -> list[dict]:
    try:
        with open(path, encoding="utf-8") as f:
            return [json.loads(line) for line in f if line.strip()]
    except OSError:
        return []


def save(rows: list[dict], path: Path = MINE) -> None:
    have = {(r["user"].lower(), r["command"]) for r in load_mine(path)}
    with open(path, "a", encoding="utf-8") as f:
        for r in rows:
            if (r["user"].lower(), r["command"]) not in have:
                have.add((r["user"].lower(), r["command"]))
                f.write(json.dumps(r, ensure_ascii=False) + "\n")


def candidates(notes: list[dict]):
    """-> (auto-accepted examples, items to ask about). Latest note per text wins."""
    auto, ask, latest = [], [], {}
    for n in notes:
        if n.get("text"):
            latest.setdefault(n["text"].lower(), []).append(n)
    for text_l, ns in latest.items():
        text = ns[-1]["text"]
        answers = [n for n in ns if n["kind"] == "answer"]
        if answers and answers[-1].get("accepted") and routable(answers[-1]["command"]):
            auto.append({"user": text, "command": answers[-1]["command"], "lang": user_lang(text), "source": "yes"})
            continue
        suggestion = next((n.get("command") for n in reversed(ns) if n.get("command")), "")
        if answers and not answers[-1].get("accepted"):
            suggestion = ""                                   # you said no to it -> don't suggest it again
        what = "; ".join(f"{n['kind']}" + (f" -> {n['command']!r}" if n.get("command") else "")
                         + (" (you said NO)" if n["kind"] == "answer" and not n.get("accepted") else "") for n in ns)
        ask.append({"text": text, "suggestion": suggestion if suggestion and routable(suggestion) else "", "what": what})
    return auto, ask


def main(argv=None, inp=input, out=print):
    ap = argparse.ArgumentParser(description="Review learned requests into training examples.")
    ap.add_argument("--list", action="store_true")
    a = ap.parse_args(argv)
    if a.list:
        rows = load_mine()
        for r in rows:
            out(f"  {r['user']!r} -> {r['command'] or '(no command)'}")
        out(f"{len(rows)} example(s) in {MINE}")
        return 0
    notes = learn.read()
    start = int(DONE.read_text()) if DONE.is_file() else 0
    new = notes[start:]
    if not new:
        out("Nothing new to review. Use Avengers for a while, then come back.")
        return 0
    auto, ask = candidates(new)
    saved = list(auto)
    if auto:
        out(f"{len(auto)} guess(es) you confirmed with YES were saved automatically.")
    for i, item in enumerate(ask, 1):
        out(f"\n[{i}/{len(ask)}] You said: {item['text']!r}")
        out(f"   what happened: {item['what']}")
        if item["suggestion"]:
            out(f"   suggestion: {item['suggestion']}")
        while True:
            ans = inp("   right command (Enter=suggestion, -=none, s=skip, q=quit): ").strip()
            if ans.lower() == "q":
                ask = ask[:i - 1]
                break
            if ans.lower() == "s":
                break
            if ans == "" and item["suggestion"]:
                ans = item["suggestion"]
            if ans == "-":
                saved.append({"user": item["text"], "command": "", "lang": user_lang(item["text"]), "source": "review"})
                break
            if ans and routable(ans):
                saved.append({"user": item["text"], "command": ans, "lang": user_lang(item["text"]), "source": "review"})
                break
            out("   Avengers doesn't understand that command exactly - try e.g. 'open chrome', 'volume 30'.")
        if ans.lower() == "q":
            break
    save(saved)
    DONE.write_text(str(len(notes)))
    out(f"\nSaved {len(saved)} example(s) to {MINE}. Include them next time with:  "
        f"python -m training.make_dataset --mine")
    return 0


if __name__ == "__main__":
    sys.exit(main())
