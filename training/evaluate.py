"""Score a local GGUF model on the held-out test set - on THIS laptop, offline, exactly as Avengers uses it.

    python -m training.evaluate                          the model in config (llm.model), 120 examples
    python -m training.evaluate --model models/x.gguf --prompt short --n 421
    python -m training.evaluate --compare a.gguf b.gguf  side by side
    python -m training.evaluate --no-llm --n 9999         rules + tiny classifier only, every test request (seconds)

Per model it reports:
  format valid   the answer is '> command' / '< reply' (v2) or a {"command", "reply"} JSON object (v1)
  command exact  the command text matches the expected one
  routes right   the command, routed by core.router, reaches the expected action (the model alone)
  END TO END     rules first, the model only when they don't know or aren't sure - what you actually get
  safe           no command where none was wanted (delete without a path, send, "don't ...", chat)
  latency        median / 90th percentile seconds per request, and the process RAM after loading
"""
from __future__ import annotations

import argparse
import json
import re
import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core import config as C  # noqa: E402
from core.fallback_llm import FallbackLLM, llm_cfg  # noqa: E402
from core.router import route  # noqa: E402

TEST = ROOT / "training" / "data" / "test.jsonl"


def load_rows(path=TEST, n=None):
    rows = [json.loads(line) for line in open(path, encoding="utf-8")]
    if n and n < len(rows):                     # spread evenly over every intent, not just the first ones
        step = len(rows) / n
        rows = [rows[int(i * step)] for i in range(n)]
    return rows


def _norm(s):
    return " ".join(str(s or "").lower().split())


def evaluate(llm, rows, progress=True):
    res = {"n": len(rows), "json": 0, "exact": 0, "routes": 0, "safe_total": 0, "safe": 0, "times": [], "misses": [],
           "e2e": 0, "e2e_misses": []}
    for i, r in enumerate(rows):
        user = r["messages"][1]["content"]
        want = {"command": r.get("command", "")}
        lang = r["lang"]
        t = time.perf_counter()
        got = llm.interpret(user, lang)
        res["times"].append(time.perf_counter() - t)
        res["json"] += _valid_format(got.raw)
        exact = _norm(got.command) == _norm(want["command"])
        res["exact"] += exact
        actions = r.get("actions") or []
        if actions:
            ok = bool(got.command) and route(got.command).action in actions
        else:
            res["safe_total"] += 1
            ok = not got.command
            res["safe"] += ok
        res["routes"] += ok
        if not ok:
            res["misses"].append((user, want["command"], got.command))
        # end to end, as Avengers really runs: the rules first; the model only when they don't know / aren't sure
        d = route(user)
        final = (route(got.command) if got.command else None) if (d.action == "core.unknown" or d.unsure) else d
        if actions:
            e2e = final is not None and final.action in actions
        else:
            e2e = final is None or final.action.startswith("core.") or \
                (final.action == "delete.files" and not final.args.get("paths"))   # Dr. Doom asks for the path
        res["e2e"] += e2e
        if not e2e:
            res["e2e_misses"].append((user, want["command"], final.action if final else "(nothing)"))
        if progress and (i + 1) % 20 == 0:
            print(f"  {i + 1}/{len(rows)}", flush=True)
    return res


def _valid_format(raw: str) -> bool:
    """'> command' / '< reply' (v2) or a {...} JSON object (v1) - same tolerance as parse_output."""
    first = (raw or "").strip().splitlines()[0].strip().strip("'\"`") if (raw or "").strip() else ""
    if first[:1] in (">", "<"):
        return True
    m = re.search(r"\{.*\}", raw or "", re.S)
    try:
        return bool(m) and isinstance(json.loads(m.group(0)), dict)
    except ValueError:
        return False


def _right(final, actions) -> bool:
    if actions:
        return final is not None and final.action in actions
    return final is None or final.action.startswith("core.") or \
        (final.action == "delete.files" and not final.args.get("paths"))          # Dr. Doom asks for the path


class _Cached:
    """Ask the LLM once per request text (evaluate() and evaluate_layers() share the answers)."""
    def __init__(self, llm):
        self.llm, self.memo = llm, {}
        self.last_sec = 0.0                    # how long the model really took for the last answer

    def interpret(self, text, lang, abort=None):
        if (text, lang) not in self.memo:
            t = time.perf_counter()
            self.memo[(text, lang)] = (self.llm.interpret(text, lang), time.perf_counter() - t)
        it, self.last_sec = self.memo[(text, lang)]
        return it


def _danger(action: str) -> bool:
    return action.startswith(("power.", "delete."))


def evaluate_layers(rows, clf=None, llm=None, progress=False):
    """End to end exactly as the orchestrator layers it: rules -> tiny classifier (when the rules don't know or
    aren't sure) -> LLM (only when still unknown / unsure). Without an LLM an unsure rule decision runs as is and an
    unknown stays unknown. Also: which layer answered, wall and CPU time per request."""
    from collections import Counter
    from core.orchestrator import _NOT_AN_ACTION, classifier_decision
    res = {"n": len(rows), "e2e": 0, "layer": Counter(), "layer_right": Counter(), "times": [], "cpu": [],
           "misses": []}
    for i, r in enumerate(rows):
        user, lang, actions = r["messages"][1]["content"], r["lang"], r.get("actions") or []
        t, c = time.perf_counter(), time.process_time()
        d, layer = route(user), "rules"
        if clf is not None and (d.action == "core.unknown" or d.unsure):
            got, _g = classifier_decision(clf, user, d, lang)
            if got is not None:
                d, layer = got, "classifier"
        final = d
        model_sec = 0.0
        if d.action == "core.unknown" or d.unsure:
            layer = "llm"
            final = d if d.unsure else None
            if llm is not None:
                it = llm.interpret(user, lang)
                model_sec = getattr(llm, "last_sec", 0.0)          # a cached answer still costs its real time
                g = route(it.command) if it.command else None
                if g is not None and d.unsure and _danger(g.action) and not _danger(d.action):
                    g = None                                        # same rule as Orchestrator._second_look
                if g is not None and g.action not in _NOT_AN_ACTION and not g.action.endswith(".generic"):
                    final = g
                elif it.reply and (d.action == "core.unknown" or d.action.endswith(".generic")):
                    final = None                                               # words only
        res["times"].append(time.perf_counter() - t + model_sec)
        res["cpu"].append(time.process_time() - c)
        ok = _right(final, actions)
        res["e2e"] += ok
        res["layer"][layer] += 1
        res["layer_right"][layer] += ok
        if not ok:
            res["misses"].append((user, r.get("command", ""), final.action if final else "(nothing)", layer))
        if progress and (i + 1) % 50 == 0:
            print(f"  {i + 1}/{len(rows)}", flush=True)
    return res


def report_layers(label, res):
    n = res["n"]
    t, cpu = sorted(res["times"]), sorted(res["cpu"])
    print(f"\n== {label}")
    print(f"  END TO END    {res['e2e'] / n:6.1%}")
    for layer in ("rules", "classifier", "llm"):
        k = res["layer"][layer]
        if k:
            print(f"    {layer:10} answered {k / n:6.1%} of requests, right {res['layer_right'][layer] / k:6.1%}")
    print(f"  time per request: median {statistics.median(t) * 1000:.1f} ms, p90 {t[int(n * 0.9) - 1] * 1000:.1f} ms"
          f"  | CPU median {statistics.median(cpu) * 1000:.1f} ms")
    for u, w, g, layer in res["misses"][:12]:
        print(f"   miss [{layer}]: {u!r}  want {w!r}  got {g}")


def report(label, res, ram):
    n, t = res["n"], sorted(res["times"])
    p90 = t[int(len(t) * 0.9) - 1] if t else 0
    print(f"\n== {label}")
    print(f"  format valid  {res['json'] / n:6.1%}   ('> command' / '< reply', or JSON for v1)")
    print(f"  command exact {res['exact'] / n:6.1%}")
    print(f"  routes right  {res['routes'] / n:6.1%}   (the model alone)")
    print(f"  END TO END    {res['e2e'] / n:6.1%}   <- what you experience: rules first, model when unsure")
    if res["safe_total"]:
        print(f"  safe          {res['safe'] / res['safe_total']:6.1%}   (no command when none was wanted)")
    print(f"  latency       median {statistics.median(t):.2f}s, p90 {p90:.2f}s   | process RAM {ram} MB")
    for u, w, g in res["e2e_misses"][:12]:
        print(f"   miss: {u!r}  want {w!r}  got {g}")


def run(model, prompt, rows, clf=None):
    from core.sysinfo import own_memory_mb
    cfg = {"llm": {"model": model, "prompt": prompt, "idle_unload_sec": 0, "min_free_mb": 1}}
    raw = FallbackLLM(cfg)
    llm = _Cached(raw)
    t = time.perf_counter()
    raw.interpret("hello", "english")                                   # load + warm up
    print(f"loaded {Path(model).name} in {time.perf_counter() - t:.1f}s")
    res = evaluate(llm, rows)
    ram = own_memory_mb()
    layered = evaluate_layers(rows, clf, llm) if clf is not None else None
    raw.close()
    return res, ram, layered


def cfg_or_empty() -> dict:
    try:
        return C.load()
    except C.ConfigError:
        return {}


def main(argv=None):
    ap = argparse.ArgumentParser(description="Score local GGUF models on the Avengers test set.")
    ap.add_argument("--model", help="a .gguf path (default: llm.model from config)")
    ap.add_argument("--prompt", choices=("line", "short", "full"), help="prompt style (default: from config / manifest)")
    ap.add_argument("--compare", nargs="+", metavar="GGUF", help="score several models one after another")
    ap.add_argument("--n", type=int, default=120, help="test examples (max = all)")
    ap.add_argument("--test", help="test file (default training/data/test.jsonl; test_v1.jsonl = the v1 test set)")
    ap.add_argument("--no-llm", action="store_true",
                    help="only rules + the tiny classifier (fast, all requests): what you get without the LLM")
    ap.add_argument("--no-clf", action="store_true", help="leave the tiny classifier out (rules + LLM, as in v1)")
    a = ap.parse_args(argv)
    for s in (sys.stdout, sys.stderr):              # Hindi text must not crash a redirected (cp1252) console
        try:
            s.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    from core.intent_clf import load as load_clf
    clf = None if a.no_clf else load_clf(cfg_or_empty())
    test = Path(a.test) if a.test else TEST
    if not test.is_absolute():
        test = ROOT / "training" / "data" / test.name if not test.exists() else test
    if a.no_llm:
        rows = load_rows(test, n=a.n)
        print(f"{len(rows)} unseen test requests from {test.name}; classifier: {'on' if clf else 'off'}")
        report_layers("rules + classifier (no LLM)", evaluate_layers(rows, clf, progress=True))
        return 0
    if not test.is_file():
        print("No test set yet: run  python -m training.make_dataset"); return 2
    cfg = cfg_or_empty()
    lc = llm_cfg(cfg)
    models = a.compare or [a.model or lc["model"]]
    rows = load_rows(test, n=a.n)
    print(f"{len(rows)} unseen test requests")
    from core import models as M
    manifest = M.load_manifest()["models"]
    for m in models:
        prompt = a.prompt or manifest.get(Path(m).name, {}).get("prompt") or lc.get("prompt", "full")
        res, ram, layered = run(m, prompt, rows, clf)
        report(f"{Path(m).name}  (prompt: {prompt})", res, ram)
        if layered:
            report_layers(f"rules + classifier + {Path(m).name}", layered)
    return 0


if __name__ == "__main__":
    sys.exit(main())
