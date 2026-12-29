"""Tiny intent classifier: the fast middle layer between the rule router and the local LLM.

    router (exact rules, ~0 ms)  ->  THIS (~5 ms, ~5 MB)  ->  local LLM (only chat / anything this isn't sure of)

What it does: picks one of the trained intents ("open_app", "volume_up", "negation", "greet" ...) for a request the
rules did not understand or were unsure about, fills the intent's slots (app, folder, number, song...) and writes
ONE plain command ("open chrome", "volume up", "search arijit ke gaane on youtube"). That command is routed again by
core.router and then goes through every orchestrator gate, exactly like a command from the LLM: a guess still asks
yes/no first, power still needs its confirmation and countdown, delete stays Dr. Doom's with its own confirmation,
and nothing is ever sent. Reply-only intents (greetings, thanks, "don't...", "send this", delete without a path)
never act: they only answer.

When it is not sure (confidence below `min_conf`, a slot it cannot find, a command the router doesn't accept) it
returns None and the LLM gets the request as before.

Lightweight by design: numpy only, no network, nothing loaded until the first request that needs it. The model
file (models/avengers-intent.npz, made by `python -m training.train_intent`) holds hashed character/word n-gram
weights (int8) plus a small JSON with the intents, command templates, slot word lists and replies.
"""
from __future__ import annotations

import json
import re
import unicodedata
import zlib
from dataclasses import dataclass, field
from pathlib import Path

from .paths import ROOT

CLF_DEFAULTS = {
    "enabled": True,
    "model": "models/avengers-intent.npz",
    "min_conf": 0.45,         # below this the LLM decides (or, without one, the router's own decision stands)
    "danger_min_conf": 0.9,   # power / delete intents need more (they still have their own confirmations)
}

_KEEP = re.compile(r"[^0-9a-z\u0900-\u097f' ]+")
_DIGITS = re.compile(r"\d+")
_NUKTA = "\u093c"
_FILE = re.compile(r"\b[\w-]+\.[A-Za-z0-9]{2,5}\b")
_WINPATH = re.compile(r'[A-Za-z]:[\\/][^\s"\'<>|]*')
_QUOTED = re.compile(r'["“”](.+?)["“”]')
# words people add around any request (the training data adds the same ones); never part of a slot
FILLER = frozenset("""please pls plz avengers hey hi ok okay so zara jara bhai yaar yar na jaldi umm um uh acha achha
suno matlab arre ek baar kro karo kar krdo kardo do de dena the a an""".split())


def clean(text: str) -> str:
    """Lowercase; keep Latin letters, digits, Devanagari (with its vowel signs) and apostrophes. Nukta dropped and
    chandrabindu folded into anusvara, so 'ज़रा' / 'जरा' and 'हूँ' / 'हूं' (both common in speech-to-text) match."""
    t = unicodedata.normalize("NFC", (text or "").replace("’", "'")).lower()
    t = unicodedata.normalize("NFD", t).replace(_NUKTA, "").replace("\u0901", "\u0902")
    t = unicodedata.normalize("NFC", t)
    return " ".join(_KEEP.sub(" ", t).split())


def features(text: str) -> list[str]:
    """Word unigrams + bigrams and character 2-4-grams inside each word. Digits -> '0' (any number looks alike)."""
    words = _DIGITS.sub("0", clean(text)).split()
    out = [f"w:{w}" for w in words]
    out += [f"b:{a}_{b}" for a, b in zip(words, words[1:])]
    for w in words:
        p = f" {w} "
        out += [f"c:{p[i:i + n]}" for n in (2, 3, 4) for i in range(len(p) - n + 1)]
    return out or ["w:<empty>"]


def hashed(text: str, dim: int) -> dict[int, float]:
    """features -> {bucket: weight}, L2-normalised (the trainer uses exactly this)."""
    counts: dict[int, float] = {}
    for f in features(text):
        h = zlib.crc32(f.encode("utf-8")) % dim
        counts[h] = counts.get(h, 0.0) + 1.0
    norm = sum(v * v for v in counts.values()) ** 0.5
    return {k: v / norm for k, v in counts.items()}


@dataclass
class Guess:
    intent: str
    confidence: float
    command: str = ""             # plain command for core.router ('' = reply-only / not found)
    reply: str = ""               # what to say (reply-only intents)
    kind: str = "command"         # command | reply
    why_not: str = ""             # why no command was produced (slot missing...) - for logs
    top: list = field(default_factory=list)   # [(intent, p)] best three, for logs / learning


class IntentClassifier:
    def __init__(self, cfg: dict | None = None, loader=None):
        self.cfg = {**CLF_DEFAULTS, **((cfg or {}).get("classifier") or {})}
        self._loader = loader         # tests: () -> (W, scale, bias, meta)
        self._m = None

    # ------------------------------------------------------------------ loading
    @property
    def path(self) -> Path:
        p = Path(self.cfg["model"])
        return p if p.is_absolute() else ROOT / p

    def available(self) -> bool:
        return bool(self.cfg.get("enabled")) and (self._loader is not None or self.path.is_file())

    def _load(self):
        if self._m is None:
            if self._loader is not None:
                W, scale, bias, meta = self._loader()
            else:
                import numpy as np
                with np.load(self.path, allow_pickle=False) as z:
                    W, scale, bias = z["W"], z["scale"], z["bias"]
                    meta = json.loads(bytes(z["meta"]).decode("utf-8"))
            self._m = (W, scale, bias, meta)
        return self._m

    @property
    def meta(self) -> dict:
        return self._load()[3]

    # ------------------------------------------------------------------ prediction
    def scores(self, text: str) -> list[tuple[str, float]]:
        """[(intent, probability)] best first."""
        import numpy as np
        W, scale, bias, meta = self._load()
        h = hashed(text, int(meta["dim"]))
        idx = np.fromiter(h.keys(), dtype=np.int64, count=len(h))
        val = np.fromiter(h.values(), dtype=np.float32, count=len(h))
        z = (val @ W[idx].astype(np.float32)) * scale + bias
        z = np.exp(z - z.max())
        p = z / z.sum()
        order = np.argsort(-p)
        return [(meta["labels"][i], float(p[i])) for i in order]

    def guess(self, text: str, lang: str = "english", consider: int = 6) -> Guess:
        """What matters is the final command, not the intent's name: 'open_app' and 'chain' both mean "open chrome"
        for "chrome kholo", so the probabilities of the best few intents that give the SAME command are added up.
        A reply-only intent counts on its own; an intent whose slots can't be filled can't win."""
        ranked = self.scores(text)
        groups: dict[tuple, list] = {}             # key -> [summed p, first intent, command, why_not]
        for intent, p in ranked[:consider]:
            spec = self.meta["intents"][intent]
            if spec.get("cmd"):
                command, why = self.fill(spec, text)
                key = ("cmd", command.lower()) if command else ("missing", intent)
            else:
                command, why, key = "", "", ("reply", intent)
            if key in groups:
                groups[key][0] += p
            else:
                groups[key] = [p, intent, command, why]
        conf, intent, command, why = max(groups.values(), key=lambda v: v[0])
        if command == "" and self.meta["intents"][intent].get("cmd"):
            conf = ranked[0][1] if ranked[0][0] == intent else conf
        g = Guess(intent, conf, command=command, why_not=why, top=[(k, round(p, 3)) for k, p in ranked[:3]])
        spec = self.meta["intents"][intent]
        if not spec.get("cmd"):
            replies = spec.get("replies") or {}
            g.kind, g.reply = "reply", replies.get(lang) or replies.get("english") or ""
        return g

    def decide(self, text: str, lang: str = "english") -> Guess | None:
        """A guess good enough to use, or None (= let the LLM / the router's own decision handle it)."""
        g = self.guess(text, lang)
        floor = self.cfg["danger_min_conf"] if self.meta["intents"][g.intent].get("danger") else self.cfg["min_conf"]
        if g.confidence < floor:
            return None
        if g.kind == "command" and not g.command:
            return None
        return g

    # ------------------------------------------------------------------ slots
    def fill(self, spec: dict, text: str) -> tuple[str, str]:
        """-> (command, '') or ('', why not)."""
        cmd, slots = spec["cmd"], spec.get("slots") or []
        if "\\" in cmd:                                  # a path command: only the user's own, real path
            paths = _WINPATH.findall(text)
            if not paths:
                return "", "no file path in the request"
            return re.sub(r"[A-Za-z]:\\\S*", lambda _m: paths[0], cmd, count=1), ""
        lex, words = self.meta["lex"], set(spec.get("words") or ())
        used: list[tuple[int, int]] = []           # character spans in clean(text) already taken by a slot
        c = clean(text)
        vals: dict[str, str] = {}
        closed = [s for s in slots if s in lex]
        # two folders in one request (move X from A to B): 'se/from' marks the source
        if "src" in closed and "dest" in closed:
            hits = _all_hits(c, lex["src"])
            if len(hits) < 2:
                return "", "needs two folders (from / to)"
            hits.sort()
            hits = hits[:2]

            def is_src(h):
                return bool(re.match(r"\s*(se|से)(?![\w\u0900-\u097f])", c[h[1]:]) or re.search(r"\b(from|of)\s*$", c[:h[0]]))
            marked = [h for h in hits if is_src(h)]
            a = marked[0] if len(marked) == 1 else hits[0]
            b = hits[1] if a is hits[0] else hits[0]
            vals["src"], vals["dest"] = a[2], b[2]
            used += [(a[0], a[1]), (b[0], b[1])]
            closed = [s for s in closed if s not in ("src", "dest")]
        for s in closed:
            hit = _best_hit(c, lex[s], used)
            if not hit and s == "n":
                m = _DIGITS.search(c)
                hit = (m.start(), m.end(), m.group(0)) if m else None
            if not hit:
                return "", f"no {s} found"
            vals[s] = hit[2]
            used.append((hit[0], hit[1]))
        if "file" in slots:
            names = _FILE.findall(text)
            if not names:
                return "", "no file name found"
            vals["file"] = names[0]
            fc = clean(names[0])
            i = c.find(fc)
            if i >= 0:
                used.append((i, i + len(fc)))
        free = [s for s in slots if s not in vals]
        if len(free) > 1:
            return "", f"several free slots {free}"
        if free:
            q = _QUOTED.findall(text)
            value = q[0].strip() if q else _leftover(text, c, used, words)
            if free[0] == "msg" and not q and ":" in text:
                value = text.split(":", 1)[1].strip(" .!?")
            if not value:
                return "", f"no {free[0]} found"
            vals[free[0]] = value
        try:
            return cmd.format(**vals), ""
        except (KeyError, IndexError) as e:
            return "", f"template slot {e}"


def _all_hits(c: str, forms: list) -> list[tuple[int, int, str]]:
    out = []
    for form, value in forms:
        for m in re.finditer(rf"(?<![\w\u0900-\u097f]){re.escape(form)}(?![\w\u0900-\u097f])", c):
            out.append((m.start(), m.end(), value))
    # a longer form wins over a shorter one inside it ('vs code' over 'code')
    out.sort(key=lambda h: (h[0], -(h[1] - h[0])))
    keep = []
    for h in out:
        if not any(h[0] < k[1] and k[0] < h[1] for k in keep):
            keep.append(h)
    return keep


def _best_hit(c: str, forms: list, used: list) -> tuple[int, int, str] | None:
    for h in _all_hits(c, forms):
        if not any(h[0] < u[1] and u[0] < h[1] for u in used):
            return h
    return None


def _leftover(raw: str, c: str, used: list, words: set) -> str:
    """The words of the request that are not template words, fillers or another slot (original spelling kept)."""
    taken = {w for a, b in used for w in c[a:b].split()}
    keep = []
    for tok in raw.split():
        k = clean(tok)
        if not k or k in words or k in FILLER or k in taken:
            continue
        keep.append(tok.strip(".,!?;:।\"'“”"))
    return " ".join(t for t in keep if t)


def load(cfg: dict | None = None) -> IntentClassifier | None:
    """The configured classifier if its model file exists, else None."""
    c = IntentClassifier(cfg)
    return c if c.available() else None
