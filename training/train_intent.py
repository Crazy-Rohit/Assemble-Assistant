"""Train the tiny intent classifier (core/intent_clf.py) on THIS laptop - seconds, offline, no Colab.

    python -m training.train_intent                  train on training/data (make_dataset first), save the model
    python -m training.train_intent --dim 16 --c 10   hashing size 2^16, regularisation C=10

Reads training/data/train.jsonl + val.jsonl (the same data the LLM is fine-tuned on), learns a logistic regression
on hashed word / character n-grams, quantises it to int8 and writes models/avengers-intent.npz (a few MB) with the
intents' command templates, slot word lists and replies inside. Scores on the held-out test phrasings at the end.

Your own requests (training/my_examples.jsonl) are NOT used: the model file goes into the release package.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.intent_clf import clean, hashed  # noqa: E402

DATA = ROOT / "training" / "data"
OUT = ROOT / "models" / "avengers-intent.npz"
CLOSED = ("app", "site", "f", "dest", "src", "browser", "city", "style", "side", "btn", "n")


def read(path: Path) -> list[dict]:
    return [json.loads(line) for line in open(path, encoding="utf-8") if line.strip()]


def build_meta(dim: int) -> dict:
    """Intents, command templates, slot word lists and replies, straight from training/make_dataset.py."""
    from training import make_dataset as M
    intents, lex = {}, {}
    for it in M.INTENTS:
        cmd = it["cmd"]
        slots = re.findall(r"\{(\w+)\}", cmd)
        train_t = M.train_templates(it)                         # template words from TRAIN phrasings only
        words = set()
        for _lang, t in train_t:
            words |= set(clean(re.sub(r"\{\w+\}", " ", t)).split())
        replies = {lang: r[0] for lang, r in it["replies"].items() if r and "{" not in r[0]}
        actions = sorted(it["action"] or [])
        intents[it["key"]] = {"cmd": cmd, "slots": slots, "words": sorted(words), "actions": actions,
                              "danger": any(a.startswith(("power.", "delete.")) for a in actions),
                              "replies": replies if not cmd else {}}
        for name, values in it["slots"].items():
            if name not in CLOSED:
                continue
            table = lex.setdefault(name, {})
            for v in values:
                for form in (v["cmd"], v.get("en"), v.get("hl"), v.get("hi")):
                    f = clean(form or "")
                    if f:
                        table.setdefault(f, v["cmd"])
    lex["src"] = lex.get("src") or lex.get("dest", {})
    return {"version": M.VERSION, "dim": dim, "labels": sorted(intents), "intents": intents,
            "lex": {k: sorted(v.items(), key=lambda kv: -len(kv[0])) for k, v in lex.items()}}


def matrix(rows: list[dict], dim: int):
    from scipy.sparse import csr_matrix
    data, idx, ptr = [], [], [0]
    for r in rows:
        h = hashed(r["messages"][1]["content"], dim)
        idx += list(h.keys())
        data += list(h.values())
        ptr.append(len(idx))
    return csr_matrix((data, idx, ptr), shape=(len(rows), dim), dtype="float32")


def train(dim_bits=16, C=10.0, verbose=True):
    import numpy as np
    from sklearn.linear_model import LogisticRegression
    dim = 1 << dim_bits
    meta = build_meta(dim)
    rows = [r for r in read(DATA / "train.jsonl") + read(DATA / "val.jsonl") if r["intent"] in meta["intents"]]
    labels = meta["labels"]
    y = np.array([labels.index(r["intent"]) for r in rows])
    t = time.perf_counter()
    X = matrix(rows, dim)
    clf = LogisticRegression(C=C, max_iter=2000)
    clf.fit(X, y)
    W = clf.coef_.T.astype("float32")                                   # dim x classes
    scale = np.abs(W).max(axis=0) / 127.0
    scale[scale == 0] = 1.0
    W8 = np.round(W / scale).astype("int8")
    if verbose:
        print(f"trained on {len(rows)} requests, {len(labels)} intents, 2^{dim_bits} features, C={C} "
              f"in {time.perf_counter() - t:.1f}s")
    return W8, scale.astype("float32"), clf.intercept_.astype("float32"), meta


def save(W8, scale, bias, meta, out=OUT):
    import numpy as np
    out.parent.mkdir(parents=True, exist_ok=True)
    blob = np.frombuffer(json.dumps(meta, ensure_ascii=False).encode("utf-8"), dtype="uint8")
    np.savez_compressed(out, W=W8, scale=scale, bias=bias, meta=blob)
    return out


def score(model_loader, path: Path, verbose=True) -> dict:
    """Intent accuracy, and end to end without any LLM (rules first, then the classifier)."""
    from core.intent_clf import IntentClassifier
    from training.evaluate import evaluate_layers, load_rows
    clf = IntentClassifier({}, loader=model_loader)
    rows = load_rows(path)
    hit = sum(clf.scores(r["messages"][1]["content"])[0][0] == r["intent"] for r in rows)
    res = evaluate_layers(rows, clf=clf)
    if verbose:
        print(f"  {path.name}: intent right {hit / len(rows):.1%}  |  end to end (rules + classifier, no LLM) "
              f"{res['e2e'] / res['n']:.1%}  | still needs the LLM {res['layer']['llm'] / res['n']:.1%}")
    return {"intent": hit / len(rows), **res}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--dim", type=int, default=16, help="hashing size as a power of two (default 16 = 65,536)")
    ap.add_argument("--c", type=float, default=10.0, help="inverse regularisation (bigger = fits the data closer)")
    ap.add_argument("--out", default=str(OUT))
    a = ap.parse_args(argv)
    if not (DATA / "train.jsonl").is_file():
        print("No training data yet: run  python -m training.make_dataset"); return 2
    W8, scale, bias, meta = train(a.dim, a.c)
    out = save(W8, scale, bias, meta, Path(a.out))
    print(f"saved {out}  ({out.stat().st_size // 1024} KB)")
    loader = lambda: (W8, scale, bias, meta)                    # noqa: E731
    for name in ("test.jsonl", "test_v1.jsonl"):
        if (DATA / name).is_file():
            score(loader, DATA / name)
    return 0


if __name__ == "__main__":
    sys.exit(main())
