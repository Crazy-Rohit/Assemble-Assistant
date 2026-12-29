"""Portable paths: everything lives under the project folder (copy the folder = move the assistant).

In the packaged build (PyInstaller, `sys.frozen`), the folder is the one holding Avengers.exe, so models/,
memory/, logs/ and voice/sfx/ sit next to the .exe exactly as they sit next to main.py in the source tree.
"""
import sys
from pathlib import Path

FROZEN = bool(getattr(sys, "frozen", False))
ROOT = Path(sys.executable).resolve().parent if FROZEN else Path(__file__).resolve().parent.parent
MEMORY_DIR = ROOT / "memory"
LOG_DIR = ROOT / "logs"
CONFIG_PATH = MEMORY_DIR / "config.json"
LOG_PATH = LOG_DIR / "avengers.log"
DEFAULTS_PATH = ROOT / "defaults.json"        # packaged build only: settings a fresh install starts with
