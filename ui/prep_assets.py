"""One-time asset prep: source art in images/ -> clean 32-bit RGBA PNG sprites in ui/assets/icons/.

    python -m ui.prep_assets            # all agents
    python -m ui.prep_assets thor hulk  # just some
    python -m ui.prep_assets --sheet    # also write ui/assets/icons/_preview.png (sprites on a checkerboard)

Outputs per agent:  <name>.png (320x320 full-screen effect sprite = 256 logical px at 125% DPI)
                    <name>_<px>.png for the HUD: 48/60/72 (pill badge) and 64/80/96 (floating agent logo)
                    = 100/125/150 % DPI.
100% offline: AVIF is decoded by Pillow if it can, else by Windows' own WIC codec (PowerShell, no network).
Needs Pillow + numpy (both already installed). Runtime effects never import this module.
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np
from PIL import Image, ImageChops, ImageDraw, ImageFilter

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "images"
OUT = Path(__file__).resolve().parent / "assets" / "icons"
SPRITE_PX = 320
BADGE_PX = (48, 60, 72, 64, 80, 96)    # HUD pill badge 48 + floating agent logo 64, at 100/125/150 % DPI
NO_BADGE = {"iron_man_blast"}          # effect-only sprite (the HUD shows the arc reactor)


# ============================================================================ loading
def load(name: str) -> Image.Image:
    path = SRC / name
    if not path.exists():
        raise FileNotFoundError(path)
    try:
        return Image.open(path).convert("RGBA")
    except Exception:
        if path.suffix.lower() != ".avif":
            raise
    return _wic_decode(path)


def _wic_decode(path: Path) -> Image.Image:
    """AVIF without pillow-avif-plugin: Windows Imaging Component (built in, offline)."""
    tmp = Path(tempfile.gettempdir()) / f"avengers_{path.stem}.png"
    ps = ("Add-Type -AssemblyName PresentationCore;"
          f"$s=[IO.File]::OpenRead('{path}');"
          "$d=[Windows.Media.Imaging.BitmapDecoder]::Create($s,0,1);"
          "$e=New-Object Windows.Media.Imaging.PngBitmapEncoder;$e.Frames.Add($d.Frames[0]);"
          f"$o=[IO.File]::Create('{tmp}');$e.Save($o);$o.Close();$s.Close()")
    subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps], check=True,
                   capture_output=True, timeout=60)
    try:
        return Image.open(tmp).convert("RGBA")
    finally:
        tmp.unlink(missing_ok=True)


# ============================================================================ primitives (numpy, one-time)
def arr(im):
    return np.asarray(im.convert("RGBA")).astype(np.float32)


def img(a):
    return Image.fromarray(np.clip(a, 0, 255).astype(np.uint8), "RGBA")


def smooth(x, lo, hi):
    t = np.clip((x - lo) / max(1e-6, hi - lo), 0, 1)
    return t * t * (3 - 2 * t)


def crop(im, l, t, r, b):
    w, h = im.size
    return im.crop((int(l * w), int(t * h), int(r * w), int(b * h)))


def key_dark(im, lo=16, hi=120, unmix=True):
    """Black background -> transparent. Glows become translucent; colour is un-mixed from black (c / a)."""
    a = arr(im)
    m = a[..., :3].max(axis=2)
    alpha = smooth(m, lo, hi)
    if unmix:
        a[..., :3] = np.where(alpha[..., None] > 0.02, a[..., :3] / np.maximum(alpha[..., None], 0.02), 0)
    a[..., 3] = alpha * a[..., 3]
    return img(a)


def key_light(im, lo=6, hi=70):
    """White background -> transparent; colour un-mixed from white (watercolour washes stay soft)."""
    a = arr(im)
    ink = 255 - a[..., :3].min(axis=2)
    alpha = smooth(ink, lo, hi)
    al = np.maximum(alpha[..., None], 0.02)
    a[..., :3] = np.where(alpha[..., None] > 0.02, (a[..., :3] - (1 - al) * 255) / al, 0)
    a[..., 3] = alpha * a[..., 3]
    return img(a)


def background_mask(im, candidate: np.ndarray, min_area=0.004) -> np.ndarray:
    """Background = candidate pixels connected to the border, plus big enclosed candidate blobs."""
    h, w = candidate.shape
    lab = Image.fromarray(np.pad(candidate, 1, constant_values=True).astype(np.uint8) * 255, "L").copy()
    ImageDraw.floodfill(lab, (0, 0), 1)                         # everything connected to the frame
    step = max(4, int(min(w, h) / 80))
    for y in range(1, h + 1, step):                              # big enclosed blobs (e.g. inside the A of the logo)
        for x in range(1, w + 1, step):
            if lab.getpixel((x, y)) == 255:
                ImageDraw.floodfill(lab, (x, y), 2)
                area = lab.histogram()[2]
                ImageDraw.floodfill(lab, (x, y), 1 if area >= min_area * w * h else 3)
    out = np.asarray(lab)[1:-1, 1:-1]
    return out == 1


def cut(im, bg: np.ndarray, feather=1.2, shrink=1):
    """Apply a background mask with an anti-aliased, slightly eroded edge."""
    m = Image.fromarray((~bg).astype(np.uint8) * 255, "L")
    if shrink:
        m = m.filter(ImageFilter.MinFilter(2 * shrink + 1))
    m = m.filter(ImageFilter.GaussianBlur(feather))
    a = arr(im)
    a[..., 3] *= np.asarray(m, np.float32) / 255
    return img(a)


def vignette(im, cx=0.5, cy=0.5, rx=0.5, ry=0.5, inner=0.75):
    """Soft elliptical fade (circular mask when rx == ry on a square image)."""
    w, h = im.size
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    d = np.sqrt(((xx + 0.5) / w - cx) ** 2 / rx ** 2 + ((yy + 0.5) / h - cy) ** 2 / ry ** 2)
    a = arr(im)
    a[..., 3] *= 1 - smooth(d, inner, 1.0)
    return img(a)


def inpaint(im, mask: np.ndarray, radius=9):
    """Fill masked pixels from their neighbourhood (normalised blur) - removes text painted over art."""
    a = arr(im)
    known = (~mask).astype(np.float32)
    for _ in range(60):                                   # onion-peel: fill the hole from its rim inwards
        todo = known < 0.5
        if not todo.any():
            break
        den = _box(known, radius)
        ready = todo & (den > 0.08)
        for c in range(4):
            fill = _box(a[..., c] * known, radius) / np.maximum(den, 1e-3)
            a[..., c] = np.where(ready, fill, a[..., c])
        known = np.where(ready, 1.0, known)
    return img(a)


def _box(x, r):
    """Box blur via summed-area table (float, any size)."""
    p = np.pad(x, r + 1, mode="edge").cumsum(0).cumsum(1)
    k = 2 * r + 1
    h, w = x.shape
    s = p[k:k + h, k:k + w] - p[:h, k:k + w] - p[k:k + h, :w] + p[:h, :w]
    return s / (k * k)


def trim(im, pad=0.03, thresh=10):
    bbox = im.getchannel("A").point(lambda v: 255 if v > thresh else 0).getbbox()
    if bbox:
        im = im.crop(bbox)
    w, h = im.size
    side = int(max(w, h) * (1 + 2 * pad))
    sq = Image.new("RGBA", (side, side), (0, 0, 0, 0))
    sq.alpha_composite(im, ((side - w) // 2, (side - h) // 2))
    return sq


def finish(im, size=SPRITE_PX):
    im = trim(im)
    im = im.resize((size, size), Image.LANCZOS)
    a = arr(im)
    a[..., :3] *= (a[..., 3:] > 0)                                # zero colour under alpha 0 -> clean PNG
    return img(a)


# ============================================================================ per-image recipes
def r_avengers():
    im = crop(load("avengers.jpg"), 0.075, 0.075, 0.925, 0.925)            # drop white mat + black frame
    a = arr(im)
    bg = background_mask(im, a[..., :3].max(axis=2) < 48, min_area=0.002)
    return cut(im, bg, feather=1.0)


def r_iron_man():
    im = load("arc_reactor.jpg")
    w, h = im.size
    side = int(w * 0.86)
    im = im.crop(((w - side) // 2, (h - side) // 2, (w + side) // 2, (h + side) // 2))
    return vignette(key_dark(im, lo=14, hi=150), rx=0.5, ry=0.5, inner=0.80)


def r_iron_man_blast():
    im = crop(load("ironman_2.jpg"), 0.0, 0.02, 0.9, 0.62)                 # palm repulsor + helmet
    im = key_dark(im, lo=34, hi=120, unmix=False)
    return vignette(im, cx=0.45, cy=0.45, rx=0.58, ry=0.6, inner=0.5)


def r_thor():
    im = crop(load("thor_1.jpg"), 0.0, 0.17, 1.0, 0.82)                    # hammer + lightning; watermark gone
    a = arr(im)
    lum = a[..., :3] @ np.array([0.30, 0.59, 0.11], np.float32)
    bgc = np.median(lum[:20, :])                                           # background tone from the top band
    a[..., 3] *= smooth(lum, bgc + 6, bgc + 45)
    return vignette(img(a), cx=0.5, cy=0.52, rx=0.5, ry=0.5, inner=0.7)


def r_spider_man_swing():
    im = load("spiderman.jpg")
    a = arr(im)
    r, g, b = a[..., 0], a[..., 1], a[..., 2]
    red_bg = (r > 85) & (np.maximum(g, b) < 12)                            # the backdrop is pure red; the suit never is
    bg = background_mask(im, red_bg, min_area=0.0004)
    a = arr(cut(im, bg, feather=0.7, shrink=0))
    h, w = a.shape[:2]
    yy, xx = np.mgrid[0:h, 0:w]
    a[(xx > w * 0.60) & (yy < h * 0.55) & (yy < h * 0.55 - (xx - w * 0.60) * 0.10), 3] = 0   # baked-in web strand
    out = trim(crop(img(a), 0.28, 0.2, 0.73, 1.0), pad=0.02)
    return out.transpose(Image.FLIP_LEFT_RIGHT)                            # raised hand leads towards the right


def r_vision():
    im = crop(load("vision_2.jpg"), 0.10, 0.02, 0.96, 0.655)               # head + collar
    return vignette(key_dark(im, lo=10, hi=62, unmix=False), cx=0.5, cy=0.47, rx=0.5, ry=0.53, inner=0.62)


def r_strange():
    im = load("doctor_strange_1.jpg")
    w, h = im.size
    side = int(w * 0.98)
    cy = int(h * 0.495)
    im = im.crop(((w - side) // 2, cy - side // 2, (w + side) // 2, cy + side // 2))
    return vignette(key_dark(im, lo=16, hi=110), inner=0.82)               # circular: text is outside


def r_hulk():
    im = load("hulk_2.jpg")
    return key_light(im, lo=10, hi=80)


def r_jarvis():
    im = load("friday.avif")
    w, h = im.size
    side = int(min(w, h) * 0.96)
    im = im.crop(((w - side) // 2, (h - side) // 2, (w + side) // 2, (h + side) // 2))
    return vignette(key_dark(im, lo=14, hi=120), inner=0.85)


def r_captain():
    return load("captain.webp")                                            # already transparent


def r_doom():
    im = crop(load("doom_2.jpeg"), 0.0, 0.0, 1.0, 0.655)                   # cut the "DOCTOR DOOM" text
    a = arr(im)
    mx, mn = a[..., :3].max(axis=2), a[..., :3].min(axis=2)
    bg = background_mask(im, (mx < 46) | (mn > 200), min_area=0.03)        # black tee + white corners
    return cut(im, bg, feather=1.0)


RECIPES = {
    "avengers": r_avengers, "iron_man": r_iron_man, "iron_man_blast": r_iron_man_blast, "thor": r_thor,
    "spider_man_swing": r_spider_man_swing, "vision": r_vision, "strange": r_strange, "hulk": r_hulk,
    "jarvis": r_jarvis, "captain": r_captain, "doom": r_doom,
}


def write(name, im):
    OUT.mkdir(parents=True, exist_ok=True)
    sprite = finish(im)
    sprite.save(OUT / f"{name}.png", optimize=True)
    for px in () if name in NO_BADGE else BADGE_PX:
        sprite.resize((px, px), Image.LANCZOS).save(OUT / f"{name}_{px}.png", optimize=True)
    return sprite


def preview(sprites: dict):
    cell = 200
    cols = 6
    rows = (len(sprites) + cols - 1) // cols
    sheet = Image.new("RGBA", (cols * cell, rows * cell), (40, 40, 40, 255))
    d = ImageDraw.Draw(sheet)
    for i, (name, sp) in enumerate(sprites.items()):
        x, y = (i % cols) * cell, (i // cols) * cell
        for cy in range(0, cell, 16):
            for cx in range(0, cell, 16):
                if (cx + cy) // 16 % 2:
                    d.rectangle((x + cx, y + cy, x + cx + 15, y + cy + 15), fill=(70, 70, 70, 255))
        sheet.alpha_composite(sp.resize((cell - 20, cell - 20), Image.LANCZOS), (x + 10, y + 10))
        d.text((x + 4, y + 2), name, fill=(255, 255, 0, 255))
    sheet.save(OUT / "_preview.png")


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    sheet = "--sheet" in argv
    names = [a for a in argv if not a.startswith("--")] or list(RECIPES)
    done = {}
    for name in names:
        if name not in RECIPES:
            print(f"  ?  unknown asset '{name}' (known: {', '.join(RECIPES)})")
            continue
        try:
            done[name] = write(name, RECIPES[name]())
            print(f"  ok {name}.png  (+ badges {', '.join(map(str, BADGE_PX))})")
        except FileNotFoundError as e:
            print(f"  -- {name}: source missing ({e.filename}); the effect will use its drawn fallback")
        except Exception as e:                                             # one bad image never stops the rest
            print(f"  !! {name}: {type(e).__name__}: {e}")
    if sheet and done:
        preview(done)
        print(f"  preview -> {OUT / '_preview.png'}")
    return 0


if __name__ == "__main__":
    os.chdir(ROOT)
    raise SystemExit(main())
