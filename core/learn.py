"""Learn from real use - LOCAL ONLY. Appends one JSON line per request the rules could not handle confidently:

    {"ts", "kind": unknown | fallback | second_look | answer, "text", ...}

  unknown      no rule matched and no model answered        -> needs your label
  fallback     the model interpreted an unmatched request   -> its command (and whether it routed)
  second_look  the rules matched but were unsure; the model's view
  answer       you said yes / no to a guessed command       -> a free, reliable label

`python -m training.review` turns these into training/my_examples.jsonl; `python -m training.make_dataset --mine`
adds them to the next training round. The file never leaves this PC unless you upload a dataset built with --mine.
Turn off with "learn": false in config.json. Capped at MAX_BYTES (older lines are kept; new ones are skipped).
"""
from __future__ import annotations

import json
import threading
from datetime import datetime
from pathlib import Path

from .paths import LOG_DIR

LEARN_FILE = LOG_DIR / "learn.jsonl"
MAX_BYTES = 5 * 2**20
_lock = threading.Lock()


def record(path: Path | None = None, **entry) -> bool:
    path = Path(path or LEARN_FILE)
    try:
        with _lock:
            path.parent.mkdir(parents=True, exist_ok=True)
            if path.exists() and path.stat().st_size > MAX_BYTES:
                return False
            entry = {"ts": datetime.now().isoformat(timespec="seconds"), **entry}
            with open(path, "a", encoding="utf-8") as f:
                f.write(json.dumps(entry, ensure_ascii=False) + "\n")
        return True
    except OSError:
        return False                       # learning must never break a command


def read(path: Path | None = None) -> list[dict]:
    path = Path(path or LEARN_FILE)
    out = []
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                try:
                    out.append(json.loads(line))
                except ValueError:
                    pass
    except OSError:
        pass
    return out
