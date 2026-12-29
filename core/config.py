"""Local JSON config: validated on load, atomically written, never leaves the machine."""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

from .paths import CONFIG_PATH, DEFAULTS_PATH

VERSION = 1
MODES = ("offline", "hybrid")
LEVELS = ("strict", "balanced", "trusted")
LANGS = ("english", "hindi", "hinglish")


class ConfigError(Exception):
    pass


def validate(cfg: dict) -> dict:
    if not isinstance(cfg, dict):
        raise ConfigError("config is not an object")
    checks = [
        (cfg.get("version") == VERSION, "bad version"),
        (isinstance(cfg.get("wake_word"), str) and 2 <= len(cfg["wake_word"]) <= 40, "bad wake_word"),
        (cfg.get("language") in LANGS, "bad language"),
        (isinstance(cfg.get("hardware"), dict), "bad hardware"),
        (isinstance(cfg.get("hardware_confirmed"), bool), "bad hardware_confirmed"),
        (isinstance(cfg.get("top_apps"), list) and all(isinstance(a, str) for a in cfg["top_apps"]), "bad top_apps"),
        (isinstance(cfg.get("browser_profiles"), list), "bad browser_profiles"),
        (cfg.get("mode") in MODES, "bad mode"),
        (cfg.get("permission_level") in LEVELS, "bad permission_level"),
        (isinstance(cfg.get("startup_delay_sec"), int) and 5 <= cfg["startup_delay_sec"] <= 10,
         "startup_delay_sec must be 5-10"),
        # optional (older configs simply don't have them)
        (cfg.get("talk_language", "english") in ("auto", "hindi", "english"), "talk_language must be auto, hindi or english"),
        (cfg.get("reply_language", "hinglish") in LANGS, "reply_language must be hinglish, hindi or english"),
        (isinstance(cfg.get("llm", {}), dict), "bad llm block"),
    ]
    for ok, msg in checks:
        if not ok:
            raise ConfigError(msg)
    return cfg


VOICE_DEFAULTS = {"mode": "ptt", "hotkey": "ctrl+shift+a", "stt_model": "tiny", "danger_min_confidence": 0.75,
                  "tts": True, "idle_unload_sec": 120,
                  "follow_sec": 30,          # "wake" mode: this long after a reply no name is needed (0 = always needed)
                  "stt_language": "en",      # "en" (Roman Hinglish, best for commands) | "hi" (Devanagari) | "auto"
                  "sfx": True,               # play voice/sfx/<agent>/*.wav catchphrase clips before replies
                  "profiles": {}}            # per-agent overrides, see voice/tts_profiles.py


def voice_cfg(cfg: dict) -> dict:
    """Phase 3 voice settings (optional 'voice' block in config.json; old configs keep working)."""
    v = {**VOICE_DEFAULTS, "wake_word": cfg.get("wake_word", "avengers assemble"), **(cfg.get("voice") or {})}
    if v["mode"] not in ("ptt", "wake", "muted"):
        v["mode"] = "ptt"
    v["danger_min_confidence"] = min(0.99, max(0.6, float(v["danger_min_confidence"])))  # can't be disabled
    return v


def with_defaults(cfg: dict, path: Path = DEFAULTS_PATH) -> dict:
    """A fresh install starts from defaults.json (shipped with the packaged build: which model, prompt style,
    voice model). The wizard's answers always win; a missing or broken defaults file changes nothing."""
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError):
        return cfg
    if not isinstance(d, dict):
        return cfg
    out = dict(cfg)
    for k, v in d.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = {**v, **out[k]}
        elif k not in out:
            out[k] = v
    return out


def exists(path: Path = CONFIG_PATH) -> bool:
    return Path(path).is_file()


def load(path: Path = CONFIG_PATH) -> dict:
    try:
        with open(path, encoding="utf-8") as f:
            return validate(json.load(f))
    except (OSError, json.JSONDecodeError) as e:
        raise ConfigError(str(e)) from e


def save(cfg: dict, path: Path = CONFIG_PATH) -> None:
    validate(cfg)
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(cfg, f, indent=2, ensure_ascii=False)
            f.flush(); os.fsync(f.fileno())
        os.replace(tmp, path)  # atomic: never a half-written config
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def quarantine(path: Path = CONFIG_PATH) -> Path:
    """Move a corrupt config aside (kept for inspection) so the wizard can re-run."""
    bad = Path(path).with_suffix(".bad.json")
    os.replace(path, bad)
    return bad
