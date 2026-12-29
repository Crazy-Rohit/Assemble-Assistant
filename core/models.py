"""One local model store: every model lives ONCE in models/, listed in models/manifest.json with its size and
SHA-256 fingerprint.

    python main.py models                  list models, sizes, which one is in use
    python main.py models verify           re-hash every file: changed / missing / unlisted / duplicate copies
    python main.py models install FILE     copy a .gguf (e.g. from Colab) into models/, register it, use it
    python main.py models use NAME         switch the fallback model to another registered .gguf

Never deletes anything and never overwrites a different file with the same name. Fully offline.
"""
from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime
from pathlib import Path

from .paths import ROOT

MODELS = ROOT / "models"
MANIFEST = MODELS / "manifest.json"
GGUF_MAGIC = b"GGUF"
CHUNK = 1 << 20


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(CHUNK), b""):
            h.update(block)
    return h.hexdigest()


def _dir_size(p: Path) -> int:
    return sum(f.stat().st_size for f in p.rglob("*") if f.is_file())


def human(n: int) -> str:
    return f"{n / 2**20:.0f} MB" if n < 2**30 else f"{n / 2**30:.2f} GB"


def load_manifest(path: Path = MANIFEST) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data.get("models"), dict) else {"models": {}}
    except (OSError, ValueError):
        return {"models": {}}


def save_manifest(data: dict, path: Path = MANIFEST) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


def scan(store: Path = MODELS) -> list[dict]:
    """Model entries on disk: *.gguf files (fallback LLM) and faster-whisper-* folders (speech)."""
    out = []
    if not store.is_dir():
        return out
    for p in sorted(store.iterdir()):
        if p.is_file() and p.suffix.lower() == ".gguf":
            out.append({"name": p.name, "kind": "llm", "path": p, "bytes": p.stat().st_size, "main": p})
        elif p.is_dir() and p.name.startswith("faster-whisper-") and (p / "model.bin").is_file():
            out.append({"name": p.name, "kind": "stt", "path": p, "bytes": _dir_size(p), "main": p / "model.bin"})
    return out


def is_gguf(path: Path) -> bool:
    try:
        with open(path, "rb") as f:
            return f.read(4) == GGUF_MAGIC
    except OSError:
        return False


def verify(store: Path = MODELS, manifest: Path = MANIFEST, register: bool = True) -> dict:
    """Hash everything. -> {ok, changed, missing, unlisted(registered now if register), duplicates, caches}."""
    data = load_manifest(manifest)
    listed = data["models"]
    rep = {"ok": [], "changed": [], "missing": [], "unlisted": [], "duplicates": [], "caches": []}
    seen: dict[str, str] = {}
    for m in scan(store):
        h = sha256(m["main"])
        if h in seen:
            rep["duplicates"].append((m["name"], seen[h]))
        seen[h] = m["name"]
        e = listed.get(m["name"])
        if e is None:
            rep["unlisted"].append(m["name"])
            if register:
                listed[m["name"]] = {"kind": m["kind"], "bytes": m["bytes"], "sha256": h,
                                     "added": datetime.now().isoformat(timespec="seconds"), "source": "found in models/"}
        elif e.get("sha256") != h:
            rep["changed"].append(m["name"])
        else:
            rep["ok"].append(m["name"])
    names = {m["name"] for m in scan(store)}
    rep["missing"] = [n for n in listed if n not in names]
    for c in list(store.glob("*/.cache")) + [Path.home() / ".cache" / "huggingface" / "hub"]:
        if c.is_dir():
            size = _dir_size(c)
            if size > 1 << 20:
                rep["caches"].append((str(c), size))
    if register and rep["unlisted"]:
        save_manifest(data, manifest)
    return rep


def install(src: str | Path, store: Path = MODELS, manifest: Path = MANIFEST, prompt: str = "short",
            free_bytes=None) -> tuple[str, bool]:
    """Copy a .gguf into the store (never overwriting) and register it. -> (name, copied?)."""
    src = Path(src).expanduser()
    if not src.is_file():
        raise FileNotFoundError(f"file not found: {src}")
    if not is_gguf(src):
        raise ValueError(f"{src.name} is not a GGUF model file")
    store.mkdir(parents=True, exist_ok=True)
    dst = store / src.name
    h = sha256(src)
    data = load_manifest(manifest)
    for name, e in data["models"].items():                     # one instance: same bytes already stored?
        if e.get("sha256") == h and (store / name).is_file():
            data["models"][name]["prompt"] = prompt
            save_manifest(data, manifest)
            return name, False
    copied = False
    if dst.exists():
        if sha256(dst) != h:
            raise FileExistsError(f"a different {dst.name} is already in {store} - rename the new file first")
    elif src.resolve() != dst.resolve():
        free = free_bytes(store) if free_bytes else _free(store)
        if free is not None and free < src.stat().st_size + (200 << 20):
            raise OSError(f"not enough disk space in {store}: need {human(src.stat().st_size)}")
        part = dst.with_name(dst.name + ".part")
        with open(src, "rb") as fi, open(part, "xb") as fo:
            for block in iter(lambda: fi.read(CHUNK), b""):
                fo.write(block)
        os.rename(part, dst)
        if sha256(dst) != h:
            raise OSError("the copy does not match the original (disk error?) - kept as is for inspection")
        copied = True
    data["models"][dst.name] = {"kind": "llm", "bytes": dst.stat().st_size, "sha256": h, "prompt": prompt,
                                "added": datetime.now().isoformat(timespec="seconds"), "source": str(src)}
    save_manifest(data, manifest)
    return dst.name, copied


def parts_of(target: Path) -> list[Path]:
    """<file>.part00, .part01 ... next to <file>, in order (made by `split -d` in the Colab notebook)."""
    target = Path(target)
    found = [p for p in target.parent.glob(target.name + ".part*") if p.name[len(target.name) + 5:].isdigit()]
    return sorted(found, key=lambda p: int(p.name[len(target.name) + 5:]))


def join(target: str | Path) -> tuple[Path, str, bool | None]:
    """Join <target>.partNN into <target> (never overwriting) and check it against a manifest.json beside it.
    -> (path, sha256, matches manifest? - None when there is no manifest entry)."""
    target = Path(target).expanduser()
    parts = parts_of(target)
    if not parts:
        raise FileNotFoundError(f"no parts found: {target.name}.part00, .part01 ... in {target.parent}")
    nums = [int(p.name[len(target.name) + 5:]) for p in parts]
    if nums != list(range(len(parts))):
        missing = sorted(set(range(max(nums) + 1)) - set(nums))
        raise FileNotFoundError(f"part(s) missing: {', '.join(f'.part{n:02d}' for n in missing)} - download them too")
    if target.exists():
        raise FileExistsError(f"{target} already exists - not overwriting it (rename or move it first)")
    tmp = target.with_name(target.name + ".joining")
    with open(tmp, "xb") as fo:
        for p in parts:
            with open(p, "rb") as fi:
                for block in iter(lambda: fi.read(CHUNK), b""):
                    fo.write(block)
    h = sha256(tmp)
    expected = None
    man = target.parent / "manifest.json"
    if man.is_file():
        try:
            expected = json.loads(man.read_text(encoding="utf-8")).get("files", {}).get(target.name)
        except (OSError, ValueError):
            expected = None
    if expected and expected != h:
        raise ValueError(f"joined file does not match manifest.json (sha256 {h[:12]}... vs {expected[:12]}...): "
                         f"a part is broken or incomplete - download it again. Kept as {tmp.name} for inspection")
    os.rename(tmp, target)
    return target, h, (None if expected is None else True)


def trained_prompt(gguf: str | Path) -> str | None:
    """The prompt style the Colab notebook recorded for this file in the manifest.json beside it ('line' for v2,
    'short' for v1), or None if it isn't recorded."""
    gguf = Path(gguf).expanduser()
    try:
        data = json.loads((gguf.parent / "manifest.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    p = (data.get("prompt") or {}).get(gguf.name) if isinstance(data.get("prompt"), dict) else data.get("prompt")
    return p if p in ("line", "short", "full") else None


def _free(p: Path):
    try:
        import shutil
        return shutil.disk_usage(p).free
    except Exception:
        return None


def use(cfg: dict, name: str, store: Path = MODELS, manifest: Path = MANIFEST) -> dict:
    """-> updated cfg (caller saves it): the fallback model becomes models/<name> with its trained prompt style."""
    path = store / name
    if not path.is_file() or not is_gguf(path):
        raise FileNotFoundError(f"no GGUF model named {name} in {store}")
    e = load_manifest(manifest)["models"].get(name, {})
    llm = dict(cfg.get("llm") or {})
    rel = os.path.relpath(path, ROOT) if str(path).startswith(str(ROOT)) else str(path)
    llm.update({"model": rel.replace("\\", "/"), "prompt": e.get("prompt", "full")})
    return {**cfg, "llm": llm}
