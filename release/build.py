"""Build the Avengers Beta package: one folder + installer scripts, zipped.

    python -m release.build                    # Whisper tiny (smallest, fastest)
    python -m release.build --whisper base     # Whisper base instead (more accurate, slower, +65 MB)
    python -m release.build --skip-pyinstaller # re-pack models/scripts only (after a first full build)

Output: build/Avengers-Beta-<version>.zip  (unzip on the other PC, double-click "Install Avengers.cmd").

Personal files are NEVER packed: memory/ (your config, apps, HUD position), logs/, training data, voice
recordings. The other PC runs its own setup wizard on first start. The build fails if any of them slip in.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import zipfile
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PKG = ROOT / "release"
BUILD = ROOT / "build"
DIST = BUILD / "dist"
APP = DIST / "Avengers"
VERSION = f"0.9-beta.{date.today():%Y%m%d}"

LLM = "avengers-qwen0.5b-v1-q4_k_m.gguf"
CLF = "avengers-intent.npz"          # tiny intent classifier (python -m training.train_intent)
FORBIDDEN = ("config.json", "apps_index.json", "hud_pos.json", "muted_apps.json", "learn.jsonl", "avengers.log",
             "my_examples.jsonl", ".reviewed")
FORBIDDEN_DIRS = ("voice_test", "logs")


def say(msg: str) -> None:
    print(msg, flush=True)


def make_icon() -> Path:
    ico = PKG / "avengers.ico"
    src = ROOT / "ui" / "assets" / "icons" / "avengers.png"
    if not ico.exists() and src.exists():
        from PIL import Image
        Image.open(src).convert("RGBA").save(ico, sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64),
                                                         (128, 128), (256, 256)])
    return ico


def run_pyinstaller() -> None:
    say("[1/5] PyInstaller (a few minutes)...")
    cmd = [sys.executable, "-m", "PyInstaller", str(PKG / "avengers.spec"), "--noconfirm", "--clean",
           "--distpath", str(DIST), "--workpath", str(BUILD / "work"), "--log-level", "WARN"]
    subprocess.run(cmd, cwd=ROOT, check=True)


def sha256(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def copy_runtime(whisper: str) -> None:
    say("[2/5] models, sounds, defaults...")
    for d in ("models", "voice", "memory"):
        shutil.rmtree(APP / d, ignore_errors=True)
    shutil.copytree(ROOT / "voice" / "sfx", APP / "voice" / "sfx", ignore=shutil.ignore_patterns("README.md"))
    (APP / "memory").mkdir()
    models = APP / "models"
    models.mkdir()
    src_llm = ROOT / "models" / LLM
    if not src_llm.exists():
        raise SystemExit(f"missing models/{LLM} - install the fine-tuned model first (python main.py models ...)")
    shutil.copy2(src_llm, models / LLM)
    wdir = f"faster-whisper-{whisper}"
    if not (ROOT / "models" / wdir / "model.bin").exists():
        raise SystemExit(f"missing models/{wdir}")
    shutil.copytree(ROOT / "models" / wdir, models / wdir, ignore=shutil.ignore_patterns(".cache", "README.md"))
    clf = ROOT / "models" / CLF
    if not clf.exists():
        raise SystemExit(f"missing models/{CLF} - train it first (python -m training.train_intent)")
    shutil.copy2(clf, models / CLF)
    # A clean manifest: only what is shipped, without this PC's file paths.
    man = {"models": {
        LLM: {"kind": "llm", "bytes": (models / LLM).stat().st_size, "sha256": sha256(models / LLM), "prompt": "short"},
        CLF: {"kind": "intent", "bytes": (models / CLF).stat().st_size, "sha256": sha256(models / CLF)},
        wdir: {"kind": "stt", "bytes": sum(p.stat().st_size for p in (models / wdir).rglob("*") if p.is_file())},
    }}
    (models / "manifest.json").write_text(json.dumps(man, indent=1), encoding="utf-8")
    defaults = {"llm": {"model": f"models/{LLM}", "prompt": "short"}, "voice": {"stt_model": whisper},
                "classifier": {"model": f"models/{CLF}"}}
    (APP / "defaults.json").write_text(json.dumps(defaults, indent=1), encoding="utf-8")
    (APP / "VERSION.txt").write_text(VERSION + "\n", encoding="utf-8")


def privacy_check() -> None:
    say("[3/5] privacy check (no personal files in the package)...")
    bad = [p for p in APP.rglob("*") if (p.is_file() and p.name in FORBIDDEN and "models" not in p.parts
                                          and "_internal" not in p.parts)
           or (p.is_dir() and p.name in FORBIDDEN_DIRS)]
    bad += [p for p in (APP / "memory").rglob("*") if p.is_file()]
    if bad:
        raise SystemExit("personal files found in the package - not building:\n  " + "\n  ".join(map(str, bad)))


def stage_installer() -> Path:
    say("[4/5] installer scripts...")
    stage = BUILD / "Avengers-Beta"
    shutil.rmtree(stage, ignore_errors=True)
    stage.mkdir(parents=True)
    shutil.copytree(APP, stage / "Avengers")
    for f in ("install.ps1", "uninstall.ps1"):
        shutil.copy2(PKG / f, stage / "Avengers" / f)
    shutil.copy2(PKG / "Install Avengers.cmd", stage / "Install Avengers.cmd")
    shutil.copy2(PKG / "README-Beta.txt", stage / "README-Beta.txt")
    return stage


def make_zip(stage: Path) -> Path:
    say("[5/5] zip...")
    out = BUILD / f"Avengers-Beta-{VERSION}.zip"
    out.unlink(missing_ok=True)
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for p in sorted(stage.rglob("*")):
            if p.is_file():
                z.write(p, Path("Avengers-Beta") / p.relative_to(stage))
    return out


def size_mb(p: Path) -> float:
    if p.is_file():
        return p.stat().st_size / 2**20
    return sum(f.stat().st_size for f in p.rglob("*") if f.is_file()) / 2**20


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--whisper", choices=("tiny", "base"), default="tiny")
    ap.add_argument("--skip-pyinstaller", action="store_true")
    a = ap.parse_args(argv)
    make_icon()
    if not a.skip_pyinstaller or not (APP / "Avengers.exe").exists():
        run_pyinstaller()
    copy_runtime(a.whisper)
    privacy_check()
    stage = stage_installer()
    z = make_zip(stage)
    say(f"\nDone: {z}")
    say(f"  app folder {size_mb(APP):.0f} MB   zip {size_mb(z):.0f} MB   sha256 {sha256(z)}")
    say("  Copy the zip to the other PC (USB/drive), unzip, double-click 'Install Avengers.cmd'.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
