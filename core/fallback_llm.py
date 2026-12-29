"""Hindi-friendly fallback brain: a small LOCAL model, used ONLY when the rule router finds no match.

Flow (orchestrator):  router.route(text) -> 'core.unknown'  ->  FallbackLLM.interpret(text)  ->
    {"command": "<plain English command>", "reply": "<short reply>"}
    * command  -> routed AGAIN through core.router, then the normal orchestrator path: safety.authorize,
                  voice-confidence floor, Dr. Doom's delete confirmation, Draft-First (never sends), Avengers-only
                  power with confirm + countdown. A guessed action also needs an explicit yes/no first
                  (see orchestrator), so a misunderstanding can never act on its own.
    * no command -> the reply is shown and spoken (Hindi / Hinglish / English, see reply_language).

Lightweight by design:
    * nothing is imported or loaded until the first unmatched command (idle cost: 0 MB, 0 % CPU);
    * free RAM is checked BEFORE loading (the GGUF is memory-mapped; it needs ~file size + KV cache);
    * the model is unloaded after `idle_unload_sec` (default 120 s) without use;
    * generation streams token by token and stops at once on Stop / Kill (ctx.abort_event);
    * llama-cpp-python runs fully in-process: it opens no sockets and only ever reads the local file
      (Llama(model_path=...), never from_pretrained) - netguard stays on.

Optional dependency:  pip install llama-cpp-python
Model file (local):   models/qwen2.5-1.5b-instruct-q4_k_m.gguf
"""
from __future__ import annotations

import gc
import json
import re
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from .logger import get_log
from .paths import ROOT
from .sysctl import Unavailable

LLM_DEFAULTS = {
    "enabled": True,
    "model": "models/qwen2.5-1.5b-instruct-q4_k_m.gguf",
    "idle_unload_sec": 120,
    "min_free_mb": None,          # None = model file size + 350 MB headroom
    "n_ctx": None,                # None = 384 for the one-line prompt (v2 models), 1024 otherwise
    "threads": 4,
    "max_tokens": None,           # None = 96 for the one-line prompt, 160 otherwise
    "temperature": 0.2,
    "prompt": "full",             # "short" (v1, JSON) / "line" (v2) for fine-tuned Avengers models (set by `models`)
    "grammar": False,             # "line" prompt: lock the output to '> command' / '< reply' (llama.cpp grammar).
                                  # Off by default: +0.5 s per answer on this i3 (150k-token vocabulary checks)
}
LINE_CTX, LINE_MAX_TOKENS = 384, 96
REPLY_LANGS = ("hinglish", "hindi", "english")
_DEVANAGARI = re.compile(r"[\u0900-\u097F]")
HEADROOM_MB = 350
MAX_COMMAND_CHARS = 200

# Canonical commands the rule router is guaranteed to understand (tests check every one of them routes).
COMMAND_EXAMPLES = (
    "open chrome", "close notepad", "minimize chrome", "volume 40", "mute", "brightness 60", "take a screenshot",
    "open youtube", "search cricket score on google", "new tab", "system status", "organize downloads",
    "rename files in downloads", "delete C:\\Users\\me\\Downloads\\old.txt", "shutdown pc", "restart pc", "sleep",
    'type "hello" in notepad', "click ok", "remember to drink water", "help",
)

_STYLE = {
    "hindi": "Write \"reply\" in natural, polite, short HINDI in Devanagari script (one or two sentences).",
    "hinglish": "Write \"reply\" in short, friendly HINGLISH (Hindi in Roman script mixed with English).",
    "english": "Write \"reply\" in short, friendly English.",
}


def has_devanagari(text: str) -> bool:
    return bool(_DEVANAGARI.search(text or ""))


def reply_language(text: str, cfg: dict) -> str:
    """Hindi script in the request -> Hindi reply. Otherwise config reply_language (default: the wizard language)."""
    if has_devanagari(text):
        return "hindi"
    lang = (cfg or {}).get("reply_language") or (cfg or {}).get("language") or "hinglish"
    return lang if lang in REPLY_LANGS else "hinglish"


def llm_cfg(cfg: dict) -> dict:
    return {**LLM_DEFAULTS, **((cfg or {}).get("llm") or {})}


SHORT_PROMPT = ("You are Avengers, an offline Windows assistant. Answer with one JSON object "
                "{\"command\": string, \"reply\": string}. Reply language: %s.")


LINE_PROMPT = ("You are Avengers, an offline Windows assistant. Reply language: %s. Answer in one line: "
               "'> command' to act, or '< reply' to only answer.")
# The one-line output of v2 models: '> open chrome' (a command) or '< Theek hai, nahi karta.' (words only).
# About 5-10 tokens for a command instead of 25-40 for the JSON, so the answer comes several times sooner.
LINE_GRAMMAR = r"""root ::= act | say
act ::= "> " [^\n<>]{1,150}
say ::= "< " [^\n]{1,300}
"""


def chatml(messages: list[dict]) -> str:
    """The prompt exactly as training/build_notebook.py writes it for EVERY base model (Qwen2.5 and Qwen3), so
    training and use never drift and Qwen3 never starts a <think> block."""
    out = "".join(f"<|im_start|>{m['role']}\n{m['content']}<|im_end|>\n" for m in messages)
    return out + "<|im_start|>assistant\n"


def system_prompt(lang: str, style: str = "full") -> str:
    """style 'full' = rules + examples (any stock model). 'short' = the fine-tuned Avengers model, which learned
    the rules in training: ~25 tokens instead of ~250, so it answers several seconds sooner on a laptop CPU.
    training/make_dataset.py builds its examples with this same function, so training and use never drift."""
    if style == "short":
        return SHORT_PROMPT % (lang if lang in REPLY_LANGS else "hinglish")
    if style == "line":
        return LINE_PROMPT % (lang if lang in REPLY_LANGS else "hinglish")
    ex = "; ".join(COMMAND_EXAMPLES)
    return ("You are Avengers, an offline Windows desktop assistant. The user may write English, Hindi or Hinglish. "
            "Answer ONLY with one JSON object: {\"command\": string, \"reply\": string}.\n"
            "\"command\": if the user wants the computer to DO something, rewrite it as ONE short plain-English "
            f"command in this style: {ex}. Otherwise use \"\". Never invent file paths; never chain commands; "
            "never write 'send'.\n"
            f"{_STYLE.get(lang, _STYLE['hinglish'])} If there is a command, the reply says what you understood. "
            "No markdown.")


@dataclass
class Interpretation:
    command: str          # '' = nothing to do, just reply
    reply: str
    language: str
    raw: str = ""


def parse_output(raw: str, lang: str) -> Interpretation:
    """'> command' / '< reply' (v2) or the first {...} JSON block (v1). Anything else becomes a plain reply
    (never a command)."""
    raw = (raw or "").strip()
    command, reply = "", raw
    m = re.search(r"\{.*\}", raw, re.S)
    first = raw.splitlines()[0].strip().lstrip("'\"`").rstrip("'\"`") if raw else ""
    if first.startswith(">"):
        command, reply = first[1:].strip(), ""
    elif first.startswith("<"):
        reply = first[1:].strip()
    elif m:
        try:
            obj = json.loads(m.group(0))
            if isinstance(obj, dict):
                command = obj.get("command") if isinstance(obj.get("command"), str) else ""
                reply = obj.get("reply") if isinstance(obj.get("reply"), str) else ""
        except json.JSONDecodeError:
            reply = re.sub(r"[{}\"]", "", raw)
    command = " ".join(command.split())
    if len(command) > MAX_COMMAND_CHARS or "\n" in command:
        command = ""
    reply = re.sub(r"\s+", " ", reply).strip()[:400]
    return Interpretation(command, reply, lang, raw)


def _free_ram_mb() -> int | None:
    try:
        from .sysinfo import free_ram_mb
        return free_ram_mb()
    except Exception:
        return None


class FallbackLLM:
    """Thread-safe, lazy, self-unloading wrapper around llama-cpp-python. Tests inject `model_factory`."""

    def __init__(self, cfg: dict | None = None, model_factory=None, free_ram=None, clock=time.monotonic):
        self.c = llm_cfg(cfg or {})
        p = Path(self.c["model"])
        self.model_path = p if p.is_absolute() else ROOT / p
        self._factory, self._free_ram, self._clock = model_factory, free_ram or _free_ram_mb, clock
        self._factory_is_fake = model_factory is not None          # tests: no llama.cpp grammar object
        self._gram = None
        self._model, self._timer = None, None
        self._lock = threading.Lock()
        self.last_error: str | None = None
        self.calls = 0
        self.log = get_log()

    # -------------------------------------------------------------- state
    @property
    def enabled(self) -> bool:
        return bool(self.c.get("enabled", True))

    @property
    def loaded(self) -> bool:
        return self._model is not None

    @property
    def line(self) -> bool:
        return self.c.get("prompt") == "line"

    @property
    def n_ctx(self) -> int:
        return int(self.c.get("n_ctx") or (LINE_CTX if self.line else 1024))

    @property
    def max_tokens(self) -> int:
        return int(self.c.get("max_tokens") or (LINE_MAX_TOKENS if self.line else 160))

    def _grammar(self):
        """The one-line grammar (built once), or None if off / unavailable (the parser still never trusts junk)."""
        if not (self.line and self.c.get("grammar")) or self._factory_is_fake:
            return None
        if self._gram is None:
            try:
                from llama_cpp import LlamaGrammar
                self._gram = LlamaGrammar.from_string(LINE_GRAMMAR, verbose=False)
            except Exception as e:                  # an old llama-cpp: run without the lock
                self.log.info("llm grammar unavailable: %s", e)
                self._gram = False
        return self._gram or None

    def need_mb(self) -> int:
        if self.c.get("min_free_mb"):
            return int(self.c["min_free_mb"])
        size = self.model_path.stat().st_size // 2**20 if self.model_path.is_file() else 1000
        return size + HEADROOM_MB

    def _load(self):
        if self._model is not None:
            return self._model
        if self._factory is None:
            if not self.model_path.is_file():
                raise Unavailable(f"local model missing: put {self.model_path.name} in {self.model_path.parent}")
            try:
                from llama_cpp import Llama
            except ImportError:
                raise Unavailable("the fallback model needs: pip install llama-cpp-python") from None
            c, path, n_ctx = self.c, str(self.model_path), self.n_ctx
            self._factory = lambda: Llama(model_path=path, n_ctx=n_ctx, n_threads=int(c["threads"]),
                                          n_gpu_layers=0, use_mmap=True, verbose=False)
        free, need = self._free_ram(), self.need_mb()
        if free is not None and free < need:
            raise Unavailable(f"only {free} MB RAM free, the local model needs about {need} MB - "
                              f"close some apps and try again")
        t = self._clock()
        self._model = self._factory()
        self.log.info("fallback llm loaded in %.1fs", self._clock() - t)
        return self._model

    def unload(self) -> None:
        with self._lock:
            model, self._model = self._model, None
        if model is not None:
            close = getattr(model, "close", None)
            if callable(close):
                try:
                    close()
                except Exception:
                    pass
            del model
            gc.collect()
            self.log.info("fallback llm unloaded (idle)")

    def _arm_idle_unload(self):
        if self._timer:
            self._timer.cancel()
        idle = self.c.get("idle_unload_sec") or 0
        if idle:
            self._timer = threading.Timer(float(idle), self.unload)
            self._timer.daemon = True
            self._timer.start()

    def close(self):
        if self._timer:
            self._timer.cancel()
        self.unload()

    # -------------------------------------------------------------- the one public call
    def interpret(self, text: str, lang: str, abort=None) -> Interpretation:
        """Raises Unavailable (missing package / model / RAM) - the caller falls back to 'I didn't understand'."""
        if not self.enabled:
            raise Unavailable("the fallback model is disabled in config (llm.enabled)")
        text = (text or "").strip()[:500]
        msgs = [{"role": "system", "content": system_prompt(lang, self.c.get("prompt", "full"))},
                {"role": "user", "content": text}]
        try:
            from voice.stt import _below_normal_priority as _prio
        except Exception:                      # pragma: no cover - voice package always ships with the project
            import contextlib
            _prio = contextlib.nullcontext
        with self._lock, _prio():
            model = self._load()
            self.calls += 1
            out = []
            if self.line:
                # v2: our own ChatML prompt (same as training), greedy, one line, grammar-locked
                kw = {"grammar": self._grammar()} if self._grammar() is not None else {}
                stream = model.create_completion(prompt=chatml(msgs), max_tokens=self.max_tokens, temperature=0.0,
                                                 stop=["<|im_end|>", "\n"], stream=True, **kw)
            else:
                stream = model.create_chat_completion(messages=msgs, max_tokens=self.max_tokens,
                                                      temperature=float(self.c["temperature"]), stream=True)
            for chunk in stream:
                if abort is not None and abort.is_set():
                    close = getattr(stream, "close", None)
                    if callable(close):
                        close()
                    raise InterruptedError("stopped")
                choice = (chunk.get("choices") or [{}])[0]
                if "text" in choice:                                         # create_completion
                    out.append(choice.get("text") or "")
                else:
                    out.append((choice.get("delta") or {}).get("content") or "")
        self._arm_idle_unload()
        return parse_output("".join(out), lang)
