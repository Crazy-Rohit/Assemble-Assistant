"""One-time art: Thor's war hammer, ray-marched in 3D -> ui/assets/icons/thor_hammer.png + thor_hammer_glow.png.

    python -m ui.hammer_art          (about half a minute; needs numpy, which the app itself never loads)

Own design: bevelled steel head, leather-wrapped grip, pommel with a loop, and the old Norse rune "thurisaz" (Thor).
The glow (rune and grooves) is a second picture, so the effect can flare it by changing one opacity."""
from __future__ import annotations

from pathlib import Path

import numpy as np
from PIL import Image, ImageFilter

OUT = Path(__file__).resolve().parent / "assets" / "icons"
PX, SS = 640, 2
R2 = 2 ** 0.5
RUNE = (((-.17, -.36), (-.17, .36)), ((-.17, .20), (.17, 0)), ((.17, 0), (-.17, -.20)))


def _seg2(x, y, a, b):
    bx, by = b[0] - a[0], b[1] - a[1]
    h = np.clip(((x - a[0]) * bx + (y - a[1]) * by) / (bx * bx + by * by), 0, 1)
    return np.hypot(x - a[0] - bx * h, y - a[1] - by * h)


def carving(p):
    """Distance on the broad faces to the carved lines: the rune, and a frame of straight lines round it."""
    x, y = p[:, 0], p[:, 1]
    d = np.minimum.reduce([_seg2(x, y, a, b) for a, b in RUNE])
    frame = np.abs(np.maximum(np.abs(x) / 1.0 + np.abs(y) * 0.9, np.maximum(np.abs(x), np.abs(y) * 1.05)) - 0.50)
    return d, frame


def head(p):
    a = np.abs(p)
    box = np.maximum.reduce([a[:, 0] - 1.02, a[:, 1] - .60, a[:, 2] - .60])
    d = np.maximum.reduce([box, (a[:, 0] + a[:, 1] - 1.36) / R2, (a[:, 0] + a[:, 2] - 1.36) / R2, (a[:, 1] + a[:, 2] - 1.10) / R2])
    groove = np.maximum(np.abs(a[:, 0] - .66) - .022, -(d + .035))
    d = np.maximum(d, -groove)
    rune, frame = carving(p)
    cut = np.minimum(rune - .034, frame - .013)
    return np.maximum(d, -np.maximum(cut, np.maximum(-(d + .03), .3 - a[:, 2])))


def grip(p):
    r = np.hypot(p[:, 0], p[:, 2])
    turn = np.arctan2(p[:, 2], p[:, 0]) + p[:, 1] * 24
    rad = .150 + .026 * np.sqrt(np.abs(np.sin(turn / 2)))
    return np.maximum(r - rad, np.abs(p[:, 1] - 1.35) - .92) * .7


def fittings(p):
    r = np.hypot(p[:, 0], p[:, 2])
    y = p[:, 1]
    collar = np.maximum(r - .25 + np.maximum(0, y - .68) * .5, np.abs(y - .68) - .11)
    pommel = np.maximum.reduce([r - .235, np.abs(y - 2.34) - .12, (r + np.abs(y - 2.34) - .30) / R2])
    ring = np.hypot(np.hypot(p[:, 0], (y - 2.60) * .85) - .17, p[:, 2]) - .035
    return np.minimum(np.minimum(collar, pommel), ring)


def scene(p):
    parts = np.stack([head(p), grip(p), fittings(p)])
    return parts.min(0), parts.argmin(0)


def _noise(p, f):
    return (np.sin(p[:, 0] * f + 1.3 * np.sin(p[:, 1] * f * 1.7)) * np.sin(p[:, 1] * f * 1.1 + 2 * np.sin(p[:, 2] * f * .9))
            * np.sin(p[:, 2] * f * 1.3 + p[:, 0] * f * .4))


def _unit(v):
    return v / np.maximum(1e-6, np.linalg.norm(v, axis=-1, keepdims=True))


def _sky(d):
    """What polished steel mirrors: a dark hall, a cold window above, a blue flash on the right."""
    up = np.clip(d[:, 1] * .5 + .5, 0, 1)[:, None]
    c = (1 - up) * np.array([.05, .06, .09]) + up * np.array([.42, .50, .62])
    win = np.exp(-((d[:, 1] - .62) / .16) ** 2)[:, None] * np.array([.75, .85, 1.0])
    side = np.clip(d @ _unit(np.array([.9, .15, .1])), 0, 1)[:, None] ** 6 * np.array([.25, .62, 1.25])
    floor = np.exp(-((d[:, 1] + .35) / .10) ** 2)[:, None] * np.array([.20, .24, .32])
    return c + win + side + floor


def render(px=PX, ss=SS):
    n = px * ss
    yaw, pitch, roll = np.radians(-34), np.radians(17), np.radians(-14)
    fwd = -np.array([np.sin(yaw) * np.cos(pitch), np.sin(pitch), np.cos(yaw) * np.cos(pitch)])
    right = _unit(np.cross(fwd, [0, 1, 0])); up = np.cross(right, fwd)
    right, up = right * np.cos(roll) + up * np.sin(roll), up * np.cos(roll) - right * np.sin(roll)
    centre = np.array([0, .95, 0])
    g = (np.arange(n) + .5) / n * 2 - 1
    u, v = np.meshgrid(g * 2.02, -g * 2.02)
    eye = centre - fwd * 9
    aim = centre + u.reshape(-1, 1) * right + v.reshape(-1, 1) * up
    rays = _unit(aim - eye)
    t, hit = np.full(n * n, 6.0), np.zeros(n * n, bool)
    live = np.arange(n * n)
    for _ in range(90):
        d, _m = scene(eye + rays[live] * t[live, None])
        hit[live[d < .0012]] = True
        t[live] += np.maximum(d * .85, .0004)
        live = live[(d >= .0012) & (t[live] < 12)]
        if not len(live):
            break
    ids = np.flatnonzero(hit)
    p, ray = eye + rays[ids] * t[ids, None], rays[ids]
    _d, mat = scene(p)
    e = .0025
    nrm = _unit(np.stack([scene(p + o)[0] - scene(p - o)[0] for o in np.eye(3) * e], 1))
    steel = mat != 1
    bump = np.stack([_noise(p + s, 5) * .030 + _noise(p * 1.3 + s, 47) * .010 for s in (0, 5, 9)], 1)
    nrm = _unit(nrm + bump * steel[:, None])
    ao = np.ones(len(p))
    for h in (.05, .12, .25, .45):
        ao -= np.clip(h - scene(p + nrm * h)[0], 0, h) * .75
    ao = np.clip(ao, .15, 1)[:, None]
    key, rim = _unit(np.array([-.35, .75, .65])), _unit(np.array([.95, .25, -.25]))
    dif = np.clip(nrm @ key, 0, 1)[:, None]
    ref = ray - 2 * (ray * nrm).sum(1, keepdims=True) * nrm
    fres = np.clip(1 + (ray * nrm).sum(1), 0, 1)[:, None] ** 4
    spec = np.clip(ref @ key, 0, 1)[:, None]
    wear = np.clip(.92 + .12 * _noise(p, 5) + .10 * _noise(p, 37), .5, 1.2)[:, None]
    metal = np.array([.40, .435, .49]) * wear
    col = metal * (_sky(ref) * 1.25 + dif ** 1.5 * .75 + .02) + spec ** 60 * 1.2 + fres * np.array([.25, .55, 1.0])
    grain = np.clip(.85 + .25 * _noise(p, 40), .5, 1.2)[:, None]
    leather = np.array([.36, .19, .10]) * grain * (dif * 1.5 + .28) + spec ** 14 * .16 + fres * np.array([.12, .3, .6])
    col = np.where(steel[:, None], col, leather) * ao
    col += np.clip(nrm @ rim, 0, 1)[:, None] ** 2 * np.array([.12, .42, .95]) * .75
    rune, frame = carving(p)
    face = (mat == 0) & (np.abs(p[:, 2]) > .5)
    lit = np.where(face, np.maximum(np.clip((.036 - rune) / .012, 0, 1), np.clip((.013 - frame) / .006, 0, 1) * .45), 0)
    band = (mat == 0) & (np.abs(np.abs(p[:, 0]) - .66) < .022)
    lit = np.maximum(lit, band * .40)[:, None]
    col = col * (1 - lit * .75) + lit * np.array([.10, .30, .50])
    col = np.clip(1 - np.exp(-col * 1.55), 0, 1) ** 1.12
    rgba = np.zeros((n * n, 4), np.float32)
    rgba[ids, :3], rgba[ids, 3] = col, 1
    glow = np.zeros((n * n), np.float32)
    glow[ids] = lit[:, 0]
    small = lambda a, m: Image.fromarray((np.clip(a, 0, 1) * 255 + .5).astype(np.uint8), m)
    im = small(rgba.reshape(n, n, 4), "RGBA").resize((px, px), Image.LANCZOS)
    g = small(glow.reshape(n, n), "L").resize((px, px), Image.LANCZOS)
    halo = np.asarray(g, np.float32) / 255
    soft = sum(np.asarray(g.filter(ImageFilter.GaussianBlur(px * r)), np.float32) / 255 * w for r, w in ((.006, .9), (.02, 1.0), (.05, .9)))
    a = np.clip(halo + soft, 0, 1)
    tint = np.array([.38, .72, 1.0]) + np.clip(halo[..., None] * 1.1, 0, 1) * np.array([.55, .25, 0])
    return im, small(np.dstack([np.clip(tint, 0, 1), a]), "RGBA")


def main():
    im, glow = render()
    for name, pic in (("thor_hammer", im), ("thor_hammer_glow", glow)):
        pic.save(OUT / f"{name}.png", optimize=True)
        print(f"  ok {name}.png  {pic.size[0]} px, {(OUT / f'{name}.png').stat().st_size // 1024} KB")


if __name__ == "__main__":
    main()
