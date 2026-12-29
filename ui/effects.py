"""Full-screen, click-through 2.5D agent effects ("Google Easter egg" style) - no 3D engine, no GPU.

How it stays light on an i3 / 8 GB laptop
-----------------------------------------
* Every effect is a few small *panes*: borderless, topmost, layered, click-through Win32 windows
  (WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW). Mouse and keyboard always go to the
  app underneath, and the panes never take focus.
* A pane's pixels live in a DIB section that Pillow draws into DIRECTLY (premultiplied BGRA), so a frame costs no
  conversion or copy. Moving or fading a pane only changes its position/opacity (no pixel upload at all), so
  slides, fades, shakes and the Dr. Doom pulse are almost free.
* Depth comes from pre-scaled zoom easing, drop shadows, rim glows, 2D rotation, motion trails and alpha fades.
* One player thread renders at ~30 FPS for 1.0-1.5 s, then destroys its panes and frees every frame/cache.
  Between effects it sleeps on a Condition: 0.0 % CPU, no windows, no bitmaps.
* Stop / Kill / hotkey -> cancel(): the running effect is torn down on its next tick (<= 1 frame).

Thread model: all Win32 windows are created, updated and destroyed on the player thread. Public methods are
thread-safe and never block the caller (router, orchestrator, voice and tkinter keep running).

Tune everything (durations, sizes, positions, anchors, colours) in EFFECT_CONFIG below.
"""
from __future__ import annotations

import math
import random
import threading
import time
from pathlib import Path

ICON_DIR = Path(__file__).resolve().parent / "assets" / "icons"

# ===================================================================================================== CONFIG
# Positions are fractions of the screen; sizes are LOGICAL px (x1.25 at 125 % DPI);
# anchors are fractions of the sprite image (0,0 = top-left, 1,1 = bottom-right). Durations in seconds.
EFFECT_CONFIG: dict = {
    "enabled": True,
    "fps": 30,
    "time_scale": 1.0,          # >1 = faster (tests)
    "repeat_speed": 1.6,        # the same agent again within repeat_sec plays this much faster
    "repeat_sec": 60,
    "max_hold_sec": 180,        # Dr. Doom border auto-clears after this, whatever happens
    # Avengers entrance theme: starts on the first frame of the 'avengers' effect (with the centre glow).
    # Never overlaps itself, plays at most once per cooldown, is cut at once by Stop / Kill / hotkey.
    # Not played for the amber error variant. Missing file = silent effect.
    "theme": "voice/sfx/avengers/theme.wav",
    "theme_volume": 0.7,        # 0.0 (off) .. 1.0
    "theme_cooldown_sec": 30,
    "theme_max_sec": 4.0,       # longer files are cut to this
    # Docking: near the end of every effect the agent's logo pops and flies into the HUD logo spot
    # (top-right by default, or wherever you dragged it). "dock_at" per agent = when the flight starts.
    "dock": {"enabled": True, "flight": 0.55, "pop": 0.12, "arc": 70, "settle": 0.22,
             "default_target": (-68, 68, 64),    # used without a HUD: (x from right edge, y, size) logical px
             # Exits: instead of flying into the HUD, these agents leave the screen their own way. The value is the
             # screen point they head for (fractions; outside 0..1 = off-screen) or "vanish" (shrink + fade in
             # place). Agents not listed (Avengers, assemble) fly home into the HUD logo spot.
             "exit_flight": 0.6, "exit_arc": 40, "exit_scale": 0.7,
             "exits": {"iron_man": (0.50, -0.25),     # straight up, like a rocket
                       "thor": (-0.15, -0.20),        # up-left, pulled by the hammer
                       "spider_man": (1.20, -0.15),   # lets go, off past the top-right
                       "vision": "vanish",            # phases out where he is
                       "strange": (-0.15, 1.20),      # down-left into a portal
                       "hulk": (0.50, 1.25),          # leaps out the bottom
                       "jarvis": (1.20, 1.15),        # down-right
                       "captain": (-0.25, 0.55),      # left, like a thrown shield
                       "doom": "vanish"}},            # dissolves into the smoke
    "logo_art": {"spider_man": "spider_man_swing", "assemble": "avengers"},   # logo file when it differs from the key
    "agents": {
        "avengers": {"duration": 1.5, "sprite": "avengers", "size": 220, "center": (0.5, 0.45),
                     "colors": ("#8B5CF6", "#F59E0B"), "error_color": "#F59E0B", "hold": (0.8, 1.2),
                     "dock_at": 1.15},
        "iron_man": {"duration": 1.75, "dock_at": 1.2, "sprite": "iron_man_blast", "size": 270, "target": (0.5, 0.5),   # where the blast goes off
                     "hand_anchor": (0.31, 0.43),                       # palm repulsor in iron_man_blast.png
                     "fallback_sprite": "iron_man", "fallback_anchor": (0.5, 0.5),
                     "blast": 520, "colors": ("#00F0FF", "#FFFFFF", "#FACC15")},      # blast = size of the fireball
        "thor": {"duration": 1.9, "dock_at": 1.5, "sprite": "thor", "size": 210, "center": (0.5, 0.46), "flickers": 3,
                 "hammer": 340, "spin": 210,                            # big 3D hammer (ui/hammer_art.py), degrees it turns in the fall
                 "bolt_width": 360, "colors": ("#60A5FA", "#E0F2FE")},
        "spider_man": {"duration": 1.9, "dock_at": 1.45, "sprite": "spider_man_swing", "size": 230,
                       "hand_anchor": (0.95, 0.25),                     # raised hand in spider_man_swing.png
                       "web_shot": 0.13, "swap": 0.78,                  # sec: line flight time; second line fires
                       "anchors": ((0.40, 0.0), (0.93, 0.0)),           # where the lines stick
                       "legs": (((-0.06, 0.90), (0.26, 1.04), (0.50, 0.42)),       # swing 1: start, pull, end
                                ((0.50, 0.42), (0.74, 0.86), (0.93, 0.24))),       # swing 2
                       "colors": ("#EF4444", "#2563EB", "#F8FAFC")},
        "vision": {"duration": 1.85, "dock_at": 1.3, "alert_duration": 2.2, "sprite": "vision", "size": 270,
                   "light_anchor": (0.5, 0.25),                         # forehead light in vision.png
                   "center": (0.5, 0.5), "colors": ("#F59E0B", "#14B8A6"), "alert_color": "#EF4444"},
        "strange": {"duration": 1.8, "dock_at": 1.3, "sprite": "strange", "size": 260, "center": (0.5, 0.45), "spin_dps": 160,
                    "colors": ("#F97316", "#10B981")},
        "hulk": {"duration": 1.6, "dock_at": 1.2, "sprite": "hulk", "size": 270, "bottom_margin": 46, "fall": 0.38,
                 "shake_px": 7, "shake_ms": 220, "colors": ("#22C55E", "#14532D")},
        "jarvis": {"duration": 1.7, "dock_at": 1.2, "sprite": "jarvis", "size": 230, "center": (0.5, 0.45), "spin_dps": 220,
                   "colors": ("#38BDF8", "#FB923C")},
        "captain": {"duration": 1.75, "dock_at": 1.3, "sprite": "captain", "size": 180,
                    "path": ((0.0, 1.12, 0.30), (0.42, 0.0, 0.52), (0.84, 1.0, 0.70), (1.2, 0.46, 0.48)),  # sec, x, y
                    "colors": ("#EF4444", "#E2E8F0", "#1D4ED8")},
        "doom": {"fade_in": 0.6, "dock_at": 1.7, "sprite": "doom", "size": 190, "center": (0.5, 0.5), "border": 64,
                 "box": (430, 128), "embers": 16, "far_embers": 16, "smoke": 7, "runes": 6, "held_y": 0.27,          # magic box size, particles (0 = none)
                 "work_max": 2.6,           # after Confirm: leaves by then, so a Windows dialog is never hidden
                 "pulse_hz": 1.1, "colors": ("#10B981", "#DC2626")},
        # "Avengers assemble" signature cinematic (python main.py effect-demo assemble):
        #   0.0-1.2 s  the 9 agent logos fly in from corners/edges, accelerating, to a ring round the centre
        #   1.0-2.2 s  avengers.png pops in at the centre IN FRONT; the 9 merge behind it (shrink + fade) while a
        #              purple-gold glow ring expands;  2.2 s+ hold, then (dock_at) the emblem flies to the HUD spot.
        # The theme restarts at 0.0 s regardless of theme_cooldown_sec (explicit call).
        "assemble": {"duration": 3.5, "dock_at": 2.6, "sprite": "avengers", "size": 240, "center": (0.5, 0.46),
                     "logo_size": 112, "converge": (0.0, 1.2), "merge": (1.2, 2.1), "emblem_in": (0.95, 1.35),
                     "ring_radius": 1.15,          # x emblem size: where the 9 logos gather before merging
                     "merge_scale": 0.35, "glow": 0.75, "rings": 3, "theme": True,
                     "colors": ("#8B5CF6", "#F59E0B"),
                     # start point of every logo, as screen fractions (outside the screen = off-screen start)
                     "spawn": {"iron_man": (-0.06, -0.10), "thor": (0.50, -0.14), "spider_man": (1.06, -0.10),
                               "vision": (1.10, 0.50), "jarvis": (1.06, 1.10), "captain": (0.62, 1.16),
                               "hulk": (-0.06, 1.10), "strange": (-0.10, 0.50), "doom": (0.30, 1.16)}},
    },
}

ALIASES = {
    "avengers": "avengers", "core": "avengers", "error": "avengers",
    "iron_man": "iron_man", "ironman": "iron_man", "iron man": "iron_man", "stark": "iron_man", "tony": "iron_man",
    "thor": "thor",
    "spider_man": "spider_man", "spiderman": "spider_man", "spider-man": "spider_man", "spider man": "spider_man",
    "spidey": "spider_man", "peter": "spider_man",
    "vision": "vision",
    "strange": "strange", "doctor_strange": "strange", "doctor strange": "strange", "dr strange": "strange",
    "hulk": "hulk",
    "jarvis": "jarvis", "j.a.r.v.i.s": "jarvis", "j.a.r.v.i.s.": "jarvis", "friday": "jarvis",
    "captain": "captain", "captain_america": "captain", "captain america": "captain", "caps": "captain",
    "cap": "captain",
    "doom": "doom", "dr_doom": "doom", "dr doom": "doom", "dr. doom": "doom", "doctor doom": "doom",
    "victor": "doom",
    "assemble": "assemble", "avengers assemble": "assemble", "avengers_assemble": "assemble",
}
AGENTS = ("avengers", "iron_man", "thor", "spider_man", "vision", "strange", "hulk", "jarvis", "captain", "doom")
HEALTH = {"green": "#22C55E", "yellow": "#FACC15", "red": "#EF4444"}


def resolve_agent(name) -> str | None:
    return ALIASES.get(str(name or "").strip().lower().replace("-", "_").replace("_", " ")) or \
        ALIASES.get(str(name or "").strip().lower())


# ===================================================================================================== maths
def clamp(x, a=0.0, b=1.0):
    return a if x < a else b if x > b else x


def seg(t, a, b):
    """0..1 progress of t through [a, b]."""
    return clamp((t - a) / (b - a)) if b > a else float(t >= b)


def ease_out(x):
    return 1 - (1 - x) ** 3


def ease_in(x):
    return x * x * x


def ease_in_out(x):
    return 4 * x * x * x if x < 0.5 else 1 - (-2 * x + 2) ** 3 / 2


def ease_back(x, s=1.6):
    x -= 1
    return 1 + x * x * ((s + 1) * x + s)


def lerp(a, b, t):
    return a + (b - a) * t


def bezier(p0, p1, p2, u):
    return ((1 - u) ** 2 * p0[0] + 2 * (1 - u) * u * p1[0] + u * u * p2[0],
            (1 - u) ** 2 * p0[1] + 2 * (1 - u) * u * p1[1] + u * u * p2[1])


# ===================================================================================================== pixels
# Every pane / layer image holds PREMULTIPLIED BGRA bytes in a Pillow "RGBA"-labelled image (exactly what
# UpdateLayeredWindow wants). Colours therefore go through ink(); sprites through Sprite (premultiplied once).
def _rgb(hexc):
    h = hexc.lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def ink(hexc, a=1.0):
    r, g, b = _rgb(hexc)
    a = clamp(a)
    return int(b * a + .5), int(g * a + .5), int(r * a + .5), int(255 * a + .5)


def _Image():
    from PIL import Image
    return Image


def fade(im, o):
    """Scale a premultiplied image's opacity (all four channels)."""
    if o >= 0.999:
        return im
    lut = [int(i * max(0.0, o) + .5) for i in range(256)]
    return im.point(lut * 4)


def _clip(dst, src, x, y):
    W, H = dst.size
    w, h = src.size
    x, y = int(round(x)), int(round(y))
    x0, y0, x1, y1 = max(0, x), max(0, y), min(W, x + w), min(H, y + h)
    if x1 <= x0 or y1 <= y0:
        return None, None
    if (x0, y0, x1, y1) != (x, y, x + w, y + h):
        src = src.crop((x0 - x, y0 - y, x1 - x, y1 - y))
    return src, (x0, y0, x1, y1)


def over(dst, src, cx, cy):
    """Premultiplied 'over' of src centred at (cx, cy)."""
    from PIL import ImageChops
    Image = _Image()
    src, box = _clip(dst, src, cx - src.size[0] / 2, cy - src.size[1] / 2)
    if src is None:
        return
    inv = ImageChops.invert(src.getchannel("A"))
    under = ImageChops.multiply(dst.crop(box), Image.merge("RGBA", (inv, inv, inv, inv)))
    dst.paste(ImageChops.add(under, src), box)


def add(dst, src, cx, cy):
    """Additive light (glows, flashes) centred at (cx, cy)."""
    from PIL import ImageChops
    src, box = _clip(dst, src, cx - src.size[0] / 2, cy - src.size[1] / 2)
    if src is not None:
        dst.paste(ImageChops.add(dst.crop(box), src), box)


def stretch(im, w, h=None):
    """Resize a premultiplied picture. Pillow's own resize takes 'RGBA' for straight alpha, which leaves bands and hard
    rims in soft light."""
    Image = _Image()
    size = max(2, int(w)), max(2, int(w if h is None else h))
    out = Image.frombytes("RGBa", im.size, im.tobytes()).resize(size, Image.BILINEAR)
    return Image.frombytes("RGBA", size, out.tobytes())


_RADIAL_BASE = None


def radial(px, hexc, power=1.6):
    """Soft round glow (premultiplied), px wide."""
    global _RADIAL_BASE
    Image = _Image()
    px = max(2, int(px))
    if px > 400:                                             # a big glow has no detail: colour it small, then stretch
        return stretch(radial(320, hexc, power), px)
    if _RADIAL_BASE is None:
        _RADIAL_BASE = Image.radial_gradient("L")            # 256x256: 0 at centre, ~180 at r=128, 255 in corners
    a = _RADIAL_BASE.resize((px, px), Image.BILINEAR).point(
        [int(255 * max(0.0, 1 - v / 178) ** power) for v in range(256)])
    r, g, b = _rgb(hexc)
    return Image.merge("RGBA", (a.point([(v * b + 127) // 255 for v in range(256)]),
                                a.point([(v * g + 127) // 255 for v in range(256)]),
                                a.point([(v * r + 127) // 255 for v in range(256)]), a))


def _strokes(width, soft=3.4):
    """(line width, opacity, is core) from the widest, faintest stroke to the core. Neighbouring strokes differ only a
    little, so the glow has no bands and the edge no visible steps - without the cost of a blur."""
    core = max(1.0, width * 0.5)
    outer, n = max(core + 4, width * soft), 8
    return [(lerp(outer, core + 2, i / (n - 1)), 0.03 + 0.62 * (i / (n - 1)) ** 2.2, False) for i in range(n)] + \
        [(core + 1, 0.85, None), (core, 1.0, True)]


def _stroke_ink(hexc, core, mid, a):
    if mid is None:                                                          # between glow and core: half of each
        return tuple((x + y) // 2 for x, y in zip(ink(hexc, a), ink(core, a)))
    return ink(core if mid else hexc, a)


def glow_lines(draw, items, hexc, core="#FFFFFF", soft=3.4):
    """items = [(points, width, alpha)]. All lines are drawn stroke by stroke together: where two cross, the faint
    edge of one never cuts through the core of the other."""
    items = [([(int(x), int(y)) for x, y in pts], _strokes(w, soft), a) for pts, w, a in items if len(pts) > 1 and a > 0.01]
    for i in range(10):
        for pts, st, alpha in items:
            w, a, mid = st[i]
            draw.line(pts, fill=_stroke_ink(hexc, core, mid, a * alpha), width=max(1, int(round(w))), joint="curve")


def glow_line(draw, pts, hexc, width, alpha=1.0, core="#FFFFFF"):
    glow_lines(draw, [(pts, width, alpha)], hexc, core)


def glow_ring(draw, cx, cy, rx, ry, hexc, width, alpha=1.0, core=None):
    if rx < 1 or ry < 1 or alpha <= 0.01:
        return
    for w, a, mid in _strokes(width, 2.6):
        w = max(1, int(round(w)))
        draw.ellipse((cx - rx - w / 2, cy - ry - w / 2, cx + rx + w / 2, cy + ry + w / 2),
                     outline=_stroke_ink(hexc, core or hexc, mid, a * alpha), width=w)


def edge_strip(w, h, side, hexc, strength=1.0):
    """Static gradient strip glowing from a screen edge inwards (premultiplied)."""
    Image = _Image()
    g = Image.linear_gradient("L")                       # 0 at top -> 255 at bottom
    g = {"top": g.transpose(Image.FLIP_TOP_BOTTOM), "bottom": g,
         "left": g.transpose(Image.FLIP_TOP_BOTTOM).transpose(Image.ROTATE_90),
         "right": g.transpose(Image.ROTATE_90)}[side]
    a = g.resize((max(1, w), max(1, h)), Image.BILINEAR).point([int(255 * strength * (v / 255) ** 2.2)
                                                                for v in range(256)])
    r, gg, b = _rgb(hexc)
    return Image.merge("RGBA", (a.point([v * b // 255 for v in range(256)]),
                                a.point([v * gg // 255 for v in range(256)]),
                                a.point([v * r // 255 for v in range(256)]), a))


class Sprite:
    """A transparent PNG prepared once per effect: resized to physical px, premultiplied, BGR-ordered.
    get(scale, angle, opacity) returns a ready-to-composite image; small LRU of rotated/scaled frames that is
    dropped with the effect."""

    def __init__(self, img, px: int, rot_step: float = 3.0):
        Image = _Image()
        img = img.convert("RGBA")
        if img.size != (px, px):
            img = img.resize((px, px), Image.LANCZOS)
        prem = img.convert("RGBa")
        self.base = Image.frombytes("RGBa", prem.size, prem.tobytes("raw", "BGRa"))   # premul, BGR order
        self.px, self.rot_step = px, rot_step
        self.round = False                  # True = circular art: turning it never needs a bigger picture
        self._cache: dict = {}

    def get(self, scale=1.0, angle=0.0, opacity=1.0):
        Image = _Image()
        px = max(2, int(round(self.px * scale)))
        a = (round(angle / self.rot_step) * self.rot_step) % 360 if angle else 0
        key = (px, a)
        im = self._cache.get(key)
        if im is None:
            im = self.base if px == self.px else self.base.resize((px, px), Image.BILINEAR)
            if a:
                im = im.rotate(a, Image.BILINEAR, expand=not self.round)
            im = Image.frombytes("RGBA", im.size, im.tobytes())                       # relabel, no conversion
            if len(self._cache) > 40:
                self._cache.pop(next(iter(self._cache)))
            self._cache[key] = im
        return fade(im, opacity)

    def alpha(self, scale=1.0):
        return self.get(scale).getchannel("A")

    def free(self):
        self._cache.clear()
        self.base = None


# Logos cut out of a dark picture have see-through dark parts: on a white window they look torn. These get a dark body
# behind them, in their own shape: (gap to close, faintest pixel that counts, drop loose specks) or "disc". The PNG files
# stay as they are.
SOLID = {"iron_man_blast": (0.24, 20, False), "iron_man": "disc", "thor": (0.24, 30, False), "doom": (0.24, 40, True),
         "vision": (0.10, 60, False), "avengers": (0.12, 40, False), "jarvis": "disc", "strange": "disc"}


_BODIES: dict = {}


def _body(img, name, how):
    """-> 96 px masks (dark body, area where the picture itself may show or None), worked out once per logo."""
    if name in _BODIES:
        return _BODIES[name]
    from PIL import ImageDraw, ImageFilter
    Image, n, pad, keep = _Image(), 96, 24, None
    box, m = (pad, pad, pad + n, pad + n), Image.new("L", (n + 2 * pad, n + 2 * pad), 0)
    if how == "disc":
        e = pad + n * 0.06
        ImageDraw.Draw(m).ellipse((e, e, 2 * pad + n - e, 2 * pad + n - e), fill=255)
    else:
        gap, faint, tidy = how
        r = int(gap * n) // 2 * 2 + 1
        a = img.getchannel("A").resize((n, n), Image.BOX).point([255 * (v > faint) for v in range(256)])
        m.paste(a, (pad, pad))
        m = m.filter(ImageFilter.MedianFilter(5)).filter(ImageFilter.MaxFilter(r)).filter(ImageFilter.MinFilter(r))
        ImageDraw.floodfill(m, (0, 0), 128)                       # what the outside cannot reach is a hole: fill it
        m = m.point([255 * (v != 128) for v in range(256)])
        if tidy:
            keep = m.filter(ImageFilter.MaxFilter(5)).filter(ImageFilter.GaussianBlur(1)).crop(box)
        m = m.filter(ImageFilter.GaussianBlur(4)).point([255 * (v > 140) for v in range(256)])       # round corners
    _BODIES[name] = m.filter(ImageFilter.GaussianBlur(1.5)).crop(box), keep
    return _BODIES[name]


def solid(img, name: str):
    """Straight-alpha RGBA logo with its dark body filled in (unchanged when it needs none)."""
    how = SOLID.get(name)
    if how is None:
        return img
    Image = _Image()
    body, keep = _body(img, name, how)
    out = Image.new("RGBA", img.size, (10, 13, 20, 255))
    out.putalpha(body.resize(img.size, Image.BICUBIC))
    if keep is not None:
        from PIL import ImageChops
        img = img.copy()
        img.putalpha(ImageChops.multiply(img.getchannel("A"), keep.resize(img.size, Image.BICUBIC)))
    out.alpha_composite(img)
    return out


def load_sprite_image(name: str):
    """Straight-alpha RGBA PIL image from ui/assets/icons (dark body filled in), or None."""
    try:
        Image = _Image()
        p = ICON_DIR / f"{name}.png"
        if p.exists():
            with Image.open(p) as im:
                return solid(im.convert("RGBA"), name)
    except Exception:
        pass
    return None


_FONTS: dict = {}


def _font(px: int):
    """Segoe UI (cached); Pillow's built-in font when Windows' own is missing."""
    if px not in _FONTS:
        from PIL import ImageFont
        try:
            _FONTS[px] = ImageFont.truetype("segoeui.ttf", px)
        except OSError:
            _FONTS[px] = ImageFont.load_default()
    return _FONTS[px]


def fallback_image(agent: str, px: int = 320):
    """Drawn stand-in (glowing disc + initial) when an asset is missing - effects never fail on art."""
    Image = _Image()
    from PIL import ImageDraw
    c1, c2 = _colors(agent)[:2]
    im = Image.new("RGBA", (px, px), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    d.ellipse((px * .08, px * .08, px * .92, px * .92), fill=_rgb(c1) + (235,), outline=_rgb(c2) + (255,),
              width=max(2, px // 18))
    try:
        d.text((px * .5, px * .5), (agent[:1] or "?").upper(), fill=(255, 255, 255, 255), anchor="mm",
               font_size=int(px * .45))
    except Exception:
        pass
    return im


def _colors(agent):
    return EFFECT_CONFIG["agents"].get(agent, {}).get("colors", ("#8B5CF6", "#F59E0B"))


# ===================================================================================================== displays
class Pane:
    """One click-through window. Draw into .img (premultiplied BGRA), then place()/fade(); Stage.flush() uploads
    pixels only if .touch()/clear() marked them dirty; position/opacity changes are upload-free."""

    def __init__(self, display, w, h):
        self.d, self.w, self.h = display, max(1, int(w)), max(1, int(h))
        self.handle, self.img = display.create(self.w, self.h)
        self.x = self.y = 0
        self.opacity = 0.0
        self.dirty, self.moved = True, True
        self._hidden = False

    def place(self, x, y):
        x, y = int(round(x)), int(round(y))
        if (x, y) != (self.x, self.y):
            self.x, self.y, self.moved = x, y, True

    def center(self, cx, cy):
        self.place(cx - self.w / 2, cy - self.h / 2)

    def fade(self, o):
        o = round(clamp(o), 3)
        if o != self.opacity:
            self.opacity, self.moved = o, True

    def clear(self):
        self.img.paste((0, 0, 0, 0), (0, 0, self.w, self.h))
        self.dirty = True

    def touch(self):
        self.dirty = True

    def show(self, src):
        """The pane holds just this one picture, centred: replaces the pixels, no blending needed."""
        self.clear()
        src, box = _clip(self.img, src, (self.w - src.size[0]) / 2, (self.h - src.size[1]) / 2)
        if src is not None:
            self.img.paste(src, box)

    def draw(self):
        from PIL import ImageDraw
        self.dirty = True
        return ImageDraw.Draw(self.img)

    def flush(self):
        if self.opacity == 0 and self._hidden and not self.dirty:
            self.moved = False                  # invisible and staying so: nothing to tell Windows
            return
        if self.dirty or self.moved:
            self.d.present(self.handle, self.x, self.y, self.opacity, self.dirty)
            self._hidden = self.opacity == 0
            self.dirty = self.moved = False

    def destroy(self):
        self.img = None                         # drop the view on the DIB *before* the DIB is freed
        self.d.destroy(self.handle)


class MemoryDisplay:
    """Headless display for tests, previews and `effect-demo --shot`: same API as Win32Display."""

    def __init__(self, width=1920, height=1080, scale=1.25):
        self.W, self.H, self.s = width, height, scale
        self.panes: dict = {}
        self.calls = {"create": 0, "present": 0, "upload": 0, "destroy": 0}
        self._n = 0

    def screen(self):
        return self.W, self.H, self.s

    def create(self, w, h):
        self._n += 1
        self.calls["create"] += 1
        img = _Image().new("RGBA", (w, h), (0, 0, 0, 0))
        self.panes[self._n] = {"img": img, "x": 0, "y": 0, "o": 0.0, "shown": False}
        return self._n, img

    def present(self, h, x, y, opacity, content):
        p = self.panes[h]
        p.update(x=x, y=y, o=opacity, shown=True)
        self.calls["present"] += 1
        self.calls["upload"] += bool(content)

    def destroy(self, h):
        self.panes.pop(h, None)
        self.calls["destroy"] += 1

    def pump(self):
        pass

    def to_front(self, h):
        pass

    def close(self):
        self.panes.clear()

    @property
    def live(self):
        return len(self.panes)

    def snapshot(self, background=(18, 20, 26)):
        """Composite visible panes onto a desktop-coloured RGB image (what the user would see)."""
        Image = _Image()
        bg = Image.new("RGBA", (self.W, self.H), (background[2], background[1], background[0], 255))
        for p in self.panes.values():
            if p["shown"] and p["o"] > 0:
                im = fade(p["img"], p["o"])
                over(bg, im, p["x"] + im.size[0] / 2, p["y"] + im.size[1] / 2)
        b, g, r, _ = bg.split()
        return Image.merge("RGB", (r, g, b))


class Win32Display:
    """Real layered, click-through, no-activate topmost windows. Use ONLY from the player thread."""
    _wndproc = None
    _atom = None
    CLASS = "AvengersFxPane"

    def __init__(self):
        import ctypes
        from ctypes import wintypes as wt
        self.ct, self.wt = ctypes, wt
        u, g = ctypes.WinDLL("user32", use_last_error=True), ctypes.WinDLL("gdi32", use_last_error=True)
        self.u, self.g = u, g
        H, P = wt.HANDLE, ctypes.c_void_p
        LRESULT = ctypes.c_ssize_t
        self.WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)
        u.DefWindowProcW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
        u.DefWindowProcW.restype = LRESULT
        u.CreateWindowExW.argtypes = [wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD, ctypes.c_int, ctypes.c_int,
                                      ctypes.c_int, ctypes.c_int, wt.HWND, wt.HMENU, wt.HINSTANCE, P]
        u.CreateWindowExW.restype = wt.HWND
        u.UpdateLayeredWindow.argtypes = [wt.HWND, wt.HDC, P, P, wt.HDC, P, wt.COLORREF, P, wt.DWORD]
        u.UpdateLayeredWindow.restype = wt.BOOL
        u.ShowWindow.argtypes = [wt.HWND, ctypes.c_int]
        u.DestroyWindow.argtypes = [wt.HWND]
        u.GetDC.argtypes = [wt.HWND]
        u.GetDC.restype = wt.HDC
        u.ReleaseDC.argtypes = [wt.HWND, wt.HDC]
        u.PeekMessageW.argtypes = [P, wt.HWND, wt.UINT, wt.UINT, wt.UINT]
        u.TranslateMessage.argtypes = [P]
        u.DispatchMessageW.argtypes = [P]
        u.GetSystemMetrics.argtypes = [ctypes.c_int]
        g.CreateCompatibleDC.argtypes = [wt.HDC]
        g.CreateCompatibleDC.restype = wt.HDC
        g.CreateDIBSection.argtypes = [wt.HDC, P, wt.UINT, ctypes.POINTER(ctypes.c_void_p), H, wt.DWORD]
        g.CreateDIBSection.restype = wt.HBITMAP
        g.SelectObject.argtypes = [wt.HDC, H]
        g.SelectObject.restype = H
        g.DeleteObject.argtypes = [H]
        g.DeleteDC.argtypes = [wt.HDC]
        k32 = ctypes.WinDLL("kernel32")
        k32.GetModuleHandleW.restype = wt.HMODULE
        self.hinst = k32.GetModuleHandleW(None)
        _ensure_dpi()
        self._register()
        self.hdc_screen = u.GetDC(None)

        class BLEND(ctypes.Structure):
            _fields_ = [("op", ctypes.c_ubyte), ("flags", ctypes.c_ubyte), ("alpha", ctypes.c_ubyte),
                        ("fmt", ctypes.c_ubyte)]

        class BMIH(ctypes.Structure):
            _fields_ = [("biSize", wt.DWORD), ("biWidth", wt.LONG), ("biHeight", wt.LONG), ("biPlanes", wt.WORD),
                        ("biBitCount", wt.WORD), ("biCompression", wt.DWORD), ("biSizeImage", wt.DWORD),
                        ("biXPelsPerMeter", wt.LONG), ("biYPelsPerMeter", wt.LONG), ("biClrUsed", wt.DWORD),
                        ("biClrImportant", wt.DWORD)]
        self.BLEND, self.BMIH = BLEND, BMIH

    def _register(self):
        ct, wt, u = self.ct, self.wt, self.u
        if Win32Display._atom:
            return

        class WNDCLASSEXW(ct.Structure):
            _fields_ = [("cbSize", wt.UINT), ("style", wt.UINT), ("lpfnWndProc", self.WNDPROC),
                        ("cbClsExtra", ct.c_int), ("cbWndExtra", ct.c_int), ("hInstance", wt.HINSTANCE),
                        ("hIcon", wt.HICON), ("hCursor", wt.HANDLE), ("hbrBackground", wt.HBRUSH),
                        ("lpszMenuName", wt.LPCWSTR), ("lpszClassName", wt.LPCWSTR), ("hIconSm", wt.HICON)]
        Win32Display._wndproc = self.WNDPROC(lambda h, m, w, l: u.DefWindowProcW(h, m, w, l))
        wc = WNDCLASSEXW()
        wc.cbSize = ct.sizeof(WNDCLASSEXW)
        wc.lpfnWndProc = Win32Display._wndproc
        wc.hInstance = self.hinst
        wc.lpszClassName = self.CLASS
        u.RegisterClassExW.argtypes = [ct.c_void_p]
        atom = u.RegisterClassExW(ct.byref(wc))
        Win32Display._atom = atom or 1          # 0 + ERROR_CLASS_ALREADY_EXISTS is fine too

    def screen(self):
        W, H = self.u.GetSystemMetrics(0), self.u.GetSystemMetrics(1)
        try:
            s = self.u.GetDpiForSystem() / 96.0
        except Exception:
            s = 1.0
        return W, H, max(1.0, s)

    def create(self, w, h):
        ct, u, g = self.ct, self.u, self.g
        ex = 0x00080000 | 0x00000020 | 0x00000008 | 0x00000080 | 0x08000000   # LAYERED|TRANSPARENT|TOPMOST|TOOL|NOACTIVATE
        hwnd = u.CreateWindowExW(ex, self.CLASS, "AvengersFX", 0x80000000, -32000, -32000, w, h,
                                 None, None, self.hinst, None)
        if not hwnd:
            raise OSError(f"CreateWindowExW failed ({ct.get_last_error()})")
        bmi = (ct.c_byte * 44)()
        hdr = self.BMIH.from_buffer(bmi)
        hdr.biSize, hdr.biWidth, hdr.biHeight, hdr.biPlanes, hdr.biBitCount = 40, w, -h, 1, 32
        memdc = g.CreateCompatibleDC(self.hdc_screen)
        bits = ct.c_void_p()
        hbm = g.CreateDIBSection(memdc, bmi, 0, ct.byref(bits), None, 0)
        if not hbm or not bits.value:
            g.DeleteDC(memdc); u.DestroyWindow(hwnd)
            raise OSError("CreateDIBSection failed")
        old = g.SelectObject(memdc, hbm)
        buf = (ct.c_ubyte * (w * h * 4)).from_address(bits.value)
        img = _Image().frombuffer("RGBA", (w, h), buf, "raw", "RGBA", 0, 1)
        img.readonly = 0                                     # draw straight into the DIB (zero-copy)
        return {"hwnd": hwnd, "dc": memdc, "bm": hbm, "old": old, "buf": buf, "w": w, "h": h, "shown": False}, img

    def present(self, h, x, y, opacity, content):
        ct, wt, u = self.ct, self.wt, self.u
        blend = self.BLEND(0, 0, int(clamp(opacity) * 255), 1)            # AC_SRC_OVER, AC_SRC_ALPHA
        pt = wt.POINT(int(x), int(y))
        if content or not h["shown"]:
            size, src = wt.SIZE(h["w"], h["h"]), wt.POINT(0, 0)
            u.UpdateLayeredWindow(h["hwnd"], self.hdc_screen, ct.byref(pt), ct.byref(size), h["dc"],
                                  ct.byref(src), 0, ct.byref(blend), 2)       # ULW_ALPHA
        else:
            u.UpdateLayeredWindow(h["hwnd"], None, ct.byref(pt), None, None, None, 0, ct.byref(blend), 2)
        if not h["shown"]:
            u.ShowWindow(h["hwnd"], 4)                                         # SW_SHOWNOACTIVATE
            h["shown"] = True

    def to_front(self, h):
        self.u.SetWindowPos(self.wt.HWND(h["hwnd"]), self.wt.HWND(-1), 0, 0, 0, 0, 0x0013)   # topmost, no move/size/activate

    def destroy(self, h):
        u, g = self.u, self.g
        u.ShowWindow(h["hwnd"], 0)
        u.DestroyWindow(h["hwnd"])
        g.SelectObject(h["dc"], h["old"])
        g.DeleteObject(h["bm"])
        g.DeleteDC(h["dc"])
        h["buf"] = None

    def pump(self):
        msg = (self.ct.c_byte * 64)()
        while self.u.PeekMessageW(msg, None, 0, 0, 1):                       # PM_REMOVE
            self.u.TranslateMessage(msg)
            self.u.DispatchMessageW(msg)

    def close(self):
        if self.hdc_screen:
            self.u.ReleaseDC(None, self.hdc_screen)
            self.hdc_screen = None


def _ensure_dpi():
    """Per-system DPI awareness (idempotent): physical pixels -> crisp sprites at 125 %."""
    try:
        import ctypes
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass


# ===================================================================================================== stage
class Stage:
    """What an effect sees: screen size, logical->physical scale, pane factory, sprite loader."""

    def __init__(self, display, rng=None):
        self.d = display
        self.W, self.H, self.s = display.screen()
        self.panes: list[Pane] = []
        self.sprites: list[Sprite] = []
        self.rng = rng or random.Random()

    def k(self, v) -> int:
        return int(round(v * self.s))

    def pane(self, w, h) -> Pane:
        p = Pane(self.d, w, h)
        self.panes.append(p)
        return p

    def sprite(self, name, logical_size, fallback=None, agent="avengers", rot_step=3.0) -> Sprite:
        img = load_sprite_image(name) or (load_sprite_image(fallback) if fallback else None)
        sp = Sprite(img if img is not None else fallback_image(agent), max(8, self.k(logical_size)), rot_step)
        sp.missing = img is None
        self.sprites.append(sp)
        return sp

    def flush(self):
        for p in self.panes:
            p.flush()
        self.d.pump()

    def dispose(self):
        for p in self.panes:
            try:
                p.destroy()
            except Exception:
                pass
        for s in self.sprites:
            s.free()
        self.panes.clear()
        self.sprites.clear()


# ===================================================================================================== effects
class Effect:
    persistent = False

    def __init__(self, stage: Stage, cfg: dict, **kw):
        self.st, self.c, self.kw = stage, cfg, kw
        self.duration = float(cfg.get("duration", 1.4))
        self.dock_at = float(cfg.get("dock_at", self.duration - 0.35))
        self.hide_from = None             # set when the docking logo takes over the sprite
        self.rng = stage.rng

    k = property(lambda self: self.st.k)

    def sa(self, t) -> float:
        """Opacity of the effect's own sprite: it hands over to the flying dock logo (crossfade)."""
        return 1.0 if self.hide_from is None else 1.0 - seg(t, self.hide_from, self.hide_from + 0.08)

    def sprite_at(self, t):
        """(cx, cy, px, angle) of the agent sprite on SCREEN at time t - where the dock flight starts."""
        return self.st.W / 2, self.st.H / 2, getattr(self, "S", self.k(200)), 0.0

    def setup(self):
        pass

    def frame(self, t):
        pass

    def done(self, t) -> bool:
        return t >= self.duration


class Swarm:
    """Soft particles for the whole screen. Each one is a tiny pane drawn ONCE; afterwards it only moves and fades,
    so a full-screen burst uploads no pixels. A few big blurred ones in front give the depth."""

    def __init__(self, stage, n, colors, sizes=(14, 20, 28), big=0):
        art, self.st, self.parts = {}, stage, []
        r = stage.rng
        for i in range(int(n)):
            front = i < big
            px = stage.k(r.choice((70, 105)) if front else r.choice(sizes))
            col = colors[i % len(colors)]
            p = stage.pane(px, px)
            if (px, col) not in art:
                im = _Image().new("RGBA", (px, px), (0, 0, 0, 0))
                add(im, fade(radial(px, col, 1.5), 0.4 if front else 1.0), px / 2, px / 2)
                if not front:
                    add(im, radial(px * 0.55, "#FFFFFF", 1.0), px / 2, px / 2)
                art[px, col] = im
            p.img.paste(art[px, col], (0, 0))
            p.touch()
            self.parts.append((p, r.random(), r.random(), r.random()))

    def hide(self):
        for p, *_ in self.parts:
            p.fade(0)

    def burst(self, t, t0, x, y, reach, life=0.7, angle=(0, 360), gravity=0.0):
        """Fly out of (x, y); angles in degrees, 0 = right, 90 = down."""
        for p, a, b, c in self.parts:
            v = seg(t, t0, t0 + life * (0.6 + 0.4 * c))
            if not 0 < v < 1:
                p.fade(0)
                continue
            g = math.radians(lerp(angle[0], angle[1], a))
            d = reach * (0.25 + 0.75 * b) * ease_out(v)
            p.center(x + math.cos(g) * d, y + math.sin(g) * d + gravity * v * v)
            p.fade((1 - v) ** 1.3)

    def ring(self, t, t0, t1, x, y, r0, r1, turn=0.0):
        """One evenly spaced ring growing (or closing in) from r0 to r1."""
        v = seg(t, t0, t1)
        for i, (p, a, _b, _c) in enumerate(self.parts):
            if not 0 < v < 1:
                p.fade(0)
                continue
            g = 2 * math.pi * i / len(self.parts) + turn * v
            r = lerp(r0, r1, ease_out(v) if r1 > r0 else ease_in(v)) * (0.94 + 0.12 * a)
            p.center(x + math.cos(g) * r, y + math.sin(g) * r)
            p.fade(math.sin(math.pi * v) ** 0.6)


def glow_pane(stage, px, hexc, cx, cy):
    """A soft round light as its own pane: pulsing it only changes the opacity."""
    p = stage.pane(px, px)
    add(p.img, radial(px, hexc, 1.7), p.w / 2, p.h / 2)
    p.touch()
    p.center(cx, cy)
    return p


def glow_bar(w, h, hexc, core="#FFFFFF"):
    """A horizontal light streak that fades out towards both ends."""
    im = stretch(radial(256, hexc, 1.4), w, h)
    add(im, stretch(radial(256, core, 1.2), w * 0.9, h * 0.3), w / 2, h / 2)
    return im


class AvengersFx(Effect):
    """Centre pop 0.6x -> 1.0x -> 1.08x breathing, radial glow ring, 3D shimmer sweep, hold, fade in place."""

    def setup(self):
        st, c, k = self.st, self.c, self.st.k
        self.err = bool(self.kw.get("error"))
        self.c1, self.c2 = (c["error_color"], c["error_color"]) if self.err else c["colors"]
        self.sp = st.sprite(c["sprite"], c["size"], agent="avengers")
        self.S = self.sp.px
        self.p = st.pane(self.S * 2.3, self.S * 2.3)
        self.p.center(st.W * c["center"][0], st.H * c["center"][1])
        self.glow = radial(self.S * 1.7, self.c1, 1.8)
        self.shadow = radial(self.S * 1.1, "#000000", 1.4).resize((int(self.S * 1.1), int(self.S * 0.28)))
        Image = _Image()
        from PIL import ImageDraw, ImageFilter
        S2 = int(self.S * 1.1)
        band = Image.new("L", (S2 * 3, S2), 0)
        ImageDraw.Draw(band).polygon([(S2 * 1.35, 0), (S2 * 1.6, 0), (S2 * 1.4, S2), (S2 * 1.15, S2)], fill=170)
        self.band = band.filter(ImageFilter.GaussianBlur(S2 * 0.05))
        self.hold = c.get("hold", (0.8, 1.2))
        self.inward = Swarm(st, 12, (self.c1, self.c2))
        self.wave = Swarm(st, 26, (self.c1, self.c2, "#FFFFFF"), (12, 18, 26), big=4)

    def scale(self, t):
        if t < 0.28:
            return lerp(0.6, 1.0, ease_out(seg(t, 0, 0.28)))
        if t < 0.48:
            return lerp(1.0, 1.08, ease_out(seg(t, 0.28, 0.48)))
        if t < 0.75:
            return lerp(1.08, 1.0, ease_in_out(seg(t, 0.48, 0.75)))
        return 1.0 + 0.02 * math.sin((t - 0.75) * 9)                       # breathing while the reply speaks

    def frame(self, t):
        Image = _Image()
        p, S = self.p, self.S
        cx = cy = p.w / 2
        mx, my = p.x + cx, p.y + cy
        self.inward.ring(t, 0, 0.3, mx, my, self.st.W * 0.32, S * 0.3, 1.0)
        self.wave.ring(t, 0.28, 1.15, mx, my, S * 0.4, self.st.W * 0.62, 0.5)
        sc = self.scale(t)
        p.clear()
        d = p.draw()
        add(p.img, fade(self.glow, 0.55 * seg(t, 0, 0.2) + 0.15 * math.sin(t * 7) ** 2), cx, cy)
        for i, col in enumerate((self.c1, self.c2)):
            f = seg(t, 0.12 + i * 0.12, 0.95 + i * 0.12)
            if 0 < f < 1:
                r = lerp(S * 0.45, p.w * 0.47, ease_out(f))
                glow_ring(d, cx, cy, r, r, col, self.k(3), 1 - f, core="#FFFFFF" if i == 0 else None)
        sa = self.sa(t)
        over(p.img, fade(self.shadow, 0.45 * sa), cx, cy + S * 0.55 * sc)
        spr = self.sp.get(sc, 0, sa)
        over(p.img, spr, cx, cy)
        f = seg(t, 0.35, 0.85)                                               # metallic shimmer sweep
        if 0 < f < 1:
            w, h = spr.size
            off = int(lerp(self.band.width - w, 0, f)) if self.band.width >= w else 0
            stripe = self.band.crop((off, 0, off + w, h))
            from PIL import ImageChops
            m = ImageChops.multiply(stripe, spr.getchannel("A"))
            add(p.img, Image.merge("RGBA", (m, m, m, m)), cx, cy)
        hold_end = self.hold[1]
        p.fade(seg(t, 0, 0.12) * (1 - ease_in(seg(t, hold_end, self.duration))))

    def sprite_at(self, t):
        p = self.p
        return p.x + p.w / 2, p.y + p.h / 2, self.S * self.scale(t), 0.0


class IronManFx(Effect):
    """Dives in from the top-left corner, charges at the palm and fires one ball of energy at the middle of the screen,
    where it blows up: flash, growing fireball, two shockwaves, sparks everywhere. No full-screen layer."""

    FIRE, HIT = 0.60, 0.80
    _art: dict = {}

    def setup(self):
        st, c, k = self.st, self.c, self.st.k
        self.sp = st.sprite(c["sprite"], c["size"], fallback=c.get("fallback_sprite"), agent="iron_man")
        img_name = c["sprite"] if (ICON_DIR / f"{c['sprite']}.png").exists() else c.get("fallback_sprite")
        ax, ay = c["hand_anchor"] if img_name == c["sprite"] else c.get("fallback_anchor", (0.5, 0.5))
        self.cyan, self.white, self.gold = c["colors"]
        S = self.S = self.sp.px
        self.home = (k(14), k(14))
        self.hx, self.hy = self.home[0] + ax * S, self.home[1] + ay * S
        self.tx, self.ty = st.W * c["target"][0], st.H * c["target"][1]
        B = self.B = k(c.get("blast", 520))
        self.flash = glow_pane(st, B * 1.9, self.cyan, self.tx, self.ty)
        self.waves = st.pane(B * 1.5, B * 1.5)
        self.waves.center(self.tx, self.ty)
        self.fire = st.pane(B, B)
        self.fire.center(self.tx, self.ty)
        key = B, self.hx, self.hy, self.tx, self.ty, tuple(c["colors"])
        if key not in self._art:                                             # drawn on first use, then kept (< 1.5 MB)
            self._art.clear()
            self._art[key] = self._fireball(B // 2), self._comet()           # soft light: half size is plenty
        self.ball, comet = self._art[key]
        self.spr_p = st.pane(S, S)
        over(self.spr_p.img, self.sp.get(), S / 2, S / 2)
        self.spr_p.touch()
        q = self.charge = st.pane(k(190), k(190))
        add(q.img, radial(q.w, self.cyan, 1.3), q.w / 2, q.h / 2)
        add(q.img, radial(q.w * 0.5, self.white, 1.1), q.w / 2, q.h / 2)
        q.touch()
        o = self.orb = st.pane(comet.size[0], comet.size[1])
        o.img.paste(comet, (0, 0))
        o.touch()
        self.intake = Swarm(st, 10, (self.cyan, self.white))
        self.sparks = Swarm(st, 34, (self.cyan, self.gold, self.white), big=6)
        self._size = None

    def _comet(self):
        """The ball of energy with its short tail, pointing from the palm to the target."""
        k, px, g = self.k, self.k(380), math.atan2(self.ty - self.hy, self.tx - self.hx)
        im = _Image().new("RGBA", (px, px), (0, 0, 0, 0))
        for i in range(14, -1, -1):
            f, far = 1 - i / 15, i * k(12)
            x, y = px / 2 - math.cos(g) * far, px / 2 - math.sin(g) * far
            over(im, fade(radial(k(24 + 100 * f), self.cyan, 1.5), 0.16 + 0.6 * f ** 3), x, y)
            over(im, fade(radial(k(8 + 58 * f), self.white, 1.3), 0.16 + 0.7 * f ** 3), x, y)
        return im

    def _fireball(self, B):
        """Drawn once: tongues of plasma torn out of a white-hot core, thin rays between them; frame() only scales it."""
        from PIL import ImageDraw, ImageFilter
        im, r, mid = _Image().new("RGBA", (B, B), (0, 0, 0, 0)), self.rng, B / 2
        d = ImageDraw.Draw(im)
        for i in range(26):
            g, reach = 2 * math.pi * (i + r.uniform(-0.4, 0.4)) / 26, B * r.uniform(0.30, 0.49)
            half, col = r.uniform(0.02, 0.05), self.gold if i % 3 == 0 else self.cyan
            for j in range(7):                                               # a ray fades out towards its tip
                f = 1 - j * 0.12
                d.polygon([(mid, mid)] + [(mid + math.cos(g + a) * reach * f * b, mid + math.sin(g + a) * reach * f * b)
                                          for a, b in ((-half, 0.45), (0, 1), (half, 0.45))], fill=ink(col, 0.06 + 0.08 * j))
        im = im.filter(ImageFilter.GaussianBlur(max(1, B / 400)))
        art = {col: radial(96, col, 1.6) for col in (self.cyan, self.gold, self.white)}

        def blob(col, size, o, x, y):
            over(im, fade(stretch(art[col], size), o), x, y)
        for i in range(13):
            g = 2 * math.pi * (i + r.uniform(-0.35, 0.35)) / 13
            col, reach, turn = self.gold if i % 3 == 1 else self.cyan, r.uniform(0.22, 0.40), r.uniform(-0.35, 0.35)
            for j in range(7):
                v = j / 6
                x, y = mid + math.cos(g + turn * v * v) * B * reach * v, mid + math.sin(g + turn * v * v) * B * reach * v
                size = B * lerp(0.26, 0.045, v) * r.uniform(0.8, 1.2)
                blob(col, size, 0.55 * (1 - 0.6 * v), x, y)
                if v < 0.75:
                    blob(self.white, size * 0.5, 0.5 * (1 - v), x, y)
        over(im, radial(B * 0.42, self.cyan, 1.5), mid, mid)
        over(im, radial(B * 0.36, self.white, 1.2), mid, mid)
        return im.filter(ImageFilter.GaussianBlur(1))

    def _pos(self, t):
        f = ease_out(seg(t, 0, 0.32))
        kick = math.sin(math.pi * seg(t, self.FIRE, self.FIRE + 0.28)) * self.k(26)        # recoil when it fires
        return lerp(-self.S * 0.9, self.home[0], f) - kick, lerp(-self.S * 0.9, self.home[1], f) - kick

    def sprite_at(self, t):
        x, y = self._pos(t)
        return x + self.S / 2, y + self.S / 2, self.S, 0.0

    def frame(self, t):
        x, y = self._pos(t)
        self.spr_p.place(x, y)
        self.spr_p.fade(seg(t, 0, 0.18) * self.sa(t))
        hx, hy = self.hx + x - self.home[0], self.hy + y - self.home[1]
        ch = seg(t, 0.28, self.FIRE)
        self.charge.center(hx, hy)
        self.charge.fade(ch ** 2 * (0.8 + 0.2 * math.sin(t * 60)) * (1 - seg(t, self.FIRE + 0.05, self.FIRE + 0.3)))
        self.intake.ring(t, 0.28, self.FIRE, hx, hy, self.k(150), self.k(8), 1.5)
        u = seg(t, self.FIRE, self.HIT)
        e = u ** 1.6                                                         # speeds up on its way
        self.orb.center(lerp(self.hx, self.tx, e), lerp(self.hy, self.ty, e))
        self.orb.fade(min(1.0, u * 5) if 0 < u < 1 else 0)
        after = t - self.HIT
        self.flash.fade(seg(after, 0, 0.03) * (1 - seg(after, 0.05, 0.38)) if after > 0 else 0)
        self._explode(after)
        self.sparks.burst(t, self.HIT, self.tx, self.ty, self.st.W * 0.42, 0.9, gravity=self.k(130))

    def _explode(self, after):
        f, w = self.fire, self.waves
        if not 0 < after < 0.62:
            f.fade(0); w.fade(0)
            return
        size = int(self.B * lerp(0.25, 1.0, ease_out(seg(after, 0, 0.26))))
        if self._size is None or abs(size - self._size) >= 4:
            self._size = size
            f.show(stretch(self.ball, size))
        f.fade(1 - seg(after, 0.12, 0.5))
        w.clear()
        d = w.draw()
        for lag, col, core in ((0.0, self.cyan, self.white), (0.12, self.gold, None)):
            u = seg(after, lag, lag + 0.5)
            if 0 < u < 1:
                r = lerp(self.B * 0.1, w.w * 0.48, ease_out(u))
                glow_ring(d, w.w / 2, w.h / 2, r, r, col, self.k(7) * (1 - 0.6 * u), (1 - u) ** 1.2, core=core)
        w.fade(1)


def _pane_center(p, px, angle=0.0):
    return p.x + p.w / 2, p.y + p.h / 2, px, angle


class ThorFx(Effect):
    """The hammer tumbles out of the sky and stops dead; lightning strikes its grip, the rune flares, a shockwave runs
    out. At the end your own Thor logo takes over and flies home."""
    HIT = 0.42
    TIP = (-0.105, -0.44)                                                    # end of the grip, from the picture's middle
    RIM = ((-.21, .15), (.08, .0), (.27, .06), (.30, .26), (.03, .44), (-.17, .36))   # corners of the head: small arcs jump here

    def setup(self):
        st, c, k = self.st, self.c, self.st.k
        self.blue, self.ice = c["colors"]
        self.S = k(c["size"])                                                # the logo it hands over to
        self.sp = st.sprite("thor_hammer", c.get("hammer", 340), fallback=c["sprite"], agent="thor", rot_step=10.0)
        H = self.H = self.sp.px
        self.cx, self.cy = st.W * c["center"][0], st.H * c["center"][1]
        self.tx, self.ty = self.cx + H * self.TIP[0], self.cy + H * self.TIP[1]
        v = self.veil = st.pane(st.W, st.H)                                  # the screen darkens for a moment
        v.img.paste((0, 0, 0, 255), (0, 0, v.w, v.h))
        v.touch()
        self.halo = glow_pane(st, int(H * 1.7), self.blue, self.cx, self.cy)
        self.spr_p = st.pane(H * 1.44, H * 1.44)
        self._pose = None
        g = st.sprite("thor_hammer_glow", c.get("hammer", 340), agent="thor")
        self.rune = st.pane(H, H)
        if not g.missing:
            over(self.rune.img, g.get(), H / 2, H / 2)
        self.rune.touch()
        self.arcs = st.pane(H * 0.9, H * 0.9)                                # small arcs crawling over the head
        self.arcs.center(self.cx, self.cy + H * 0.2)
        bw = k(c["bolt_width"])
        self.bw = bw
        self.bolt = st.pane(st.W, max(4, self.ty + k(4)))
        self.sky = stretch(radial(256, self.ice, 1.7), st.W * 0.8, self.bolt.h * 0.7)
        self.sparks = Swarm(st, 18, (self.blue, self.ice), big=3)
        self.flash = glow_pane(st, k(500), self.ice, self.cx, self.cy + H * 0.2)
        self.wave = st.pane(k(520), k(520))
        self.wave.center(self.cx, self.cy + H * 0.2)
        self._ring = -1
        T = k(22)
        self.edges = []
        for side, (w, h, x, y) in {"top": (st.W, T, 0, 0), "bottom": (st.W, T, 0, st.H - T),
                                   "left": (T, st.H, 0, 0), "right": (T, st.H, st.W - T, 0)}.items():
            e = st.pane(w, h)
            e.img.paste(edge_strip(w, h, side, self.blue), (0, 0))
            e.place(x, y)
            e.touch()
            self.edges.append(e)
        n = int(clamp(c.get("flickers", 3), 2, 3))
        self.flicks = [(0.42, 0.49), (0.60, 0.66), (0.82, 0.87)][:n]
        self._seed = -1

    def _bolt_path(self, seed):
        rng = random.Random(seed)
        b = self.bolt
        bw = self.bw
        x, y = self.tx + rng.uniform(-bw * 0.35, bw * 0.35), 0.0
        pts, branches = [(x, y)], []
        n = 11
        for i in range(1, n + 1):
            y = b.h * i / n
            x = lerp(x, self.tx, i / n) + rng.uniform(-1, 1) * bw * 0.09 * (1 - i / n)
            pts.append((x, y))
            if i in (3, 6) and rng.random() < 0.9:
                bx, by, br = x, y, [(x, y)]
                for _ in range(3):
                    bx += rng.choice((-1, 1)) * rng.uniform(0.04, 0.1) * bw
                    by += rng.uniform(0.04, 0.08) * b.h
                    br.append((bx, by))
                branches.append(br)
        for side in (-1, 1):                                                 # long arms towards both edges
            bx, by = pts[3]
            br, end = [(bx, by)], 0 if side < 0 else b.w
            for i in range(1, 13):
                br.append((lerp(bx, end, i / 12), clamp(by + rng.uniform(-1, 1) * b.h * 0.17, 0, b.h)))
            branches.append(br)
        return pts, branches

    def _crackle(self, seed):
        rng, p, H = random.Random(seed), self.arcs, self.H
        p.clear()
        items = []
        for _ in range(3):
            i = rng.randrange(len(self.RIM))
            (x0, y0), (x1, y1) = self.RIM[i], self.RIM[(i + rng.choice((1, 2))) % len(self.RIM)]
            pts = []
            for j in range(7):
                u = j / 6
                w = math.sin(math.pi * u) * 0.055
                pts.append((p.w / 2 + H * (lerp(x0, x1, u) + rng.uniform(-w, w)), p.h / 2 + H * (lerp(y0, y1, u) - 0.2 + rng.uniform(-w, w))))
            items.append((pts, self.k(2.2), 0.95))
        glow_lines(p.draw(), items, self.blue, core=self.ice)

    def frame(self, t):
        st, k, HIT = self.st, self.k, self.HIT
        # ---- the hammer: tumbles in, overshoots a little, then hangs in the air
        u = seg(t, 0, HIT)
        pose = 0 if u >= 1 else round(self.c.get("spin", 210) * (1 - ease_out(u) * 0.35 - 0.65 * u) / 10) * 10
        q = self.spr_p
        if pose != self._pose:                                               # redrawn only while it turns
            self._pose = pose
            q.clear()
            over(q.img, self.sp.get(1.0, pose), q.w / 2, q.h / 2)
            q.touch()
        after = max(0.0, t - HIT)
        shake = math.exp(-after * 9) * math.cos(after * 38) * k(26) if u >= 1 else 0
        y = lerp(-self.H * 0.45, self.cy, u ** 1.4) + shake + math.sin(after * 4) * k(4) * seg(after, 0.35, 0.6)
        x = lerp(self.cx + st.W * 0.10, self.cx, u)
        show = (1 - seg(t, self.duration - 0.4, self.duration)) * self.sa(t)
        q.center(x, y)
        q.fade(show)
        lit = 0 if u < 1 else max(1 - seg(after, 0.0, 0.5), 0.72 + 0.28 * math.sin(t * 13))
        self.rune.center(x, y)
        self.rune.fade(show * lit)
        self.halo.center(x, y + self.H * 0.15)
        self.halo.fade(show * (0.35 * u if u < 1 else 0.45 + 0.4 * math.exp(-after * 4)))
        # ---- lightning: from the top edge into the grip
        b = self.bolt
        grow = seg(t, HIT - 0.06, HIT + 0.04)
        if grow > 0 and t < 1.27:
            seed = int(t / 0.07) if grow >= 1 else -2 - int(grow * 4)
            if seed != self._seed:                                           # a new flash only every other frame
                self._seed = seed
                pts, branches = self._bolt_path(max(seed, 0))
                n = max(2, int(len(pts) * grow + 0.999))
                b.clear()
                w = k(8)
                glow_lines(b.draw(), [(br, w * 0.5, 0.85) for br in branches if grow >= 1] + [(pts[:n], w, 1)], self.blue,
                           core=self.ice)
                add(b.img, fade(self.sky, 0.45), self.cx, 0)
                self._crackle(seed)
            b.fade((1 - seg(t, 0.97, 1.24)) * (0.7 + 0.3 * random.Random(self._seed).random()))
            self.arcs.fade(show * (u >= 1) * (1 - seg(t, 1.12, 1.27)))
        else:
            b.fade(0)
            self.arcs.fade(0)
        self.veil.fade(0.36 * seg(t, 0, 0.12) * (1 - seg(t, 1.1, 1.5)))
        self.sparks.burst(t, HIT, self.cx, self.cy + self.H * 0.2, st.W * 0.45, 0.85, gravity=k(120))
        v = seg(t, HIT, HIT + 0.56)
        self.flash.fade(0.45 * (1 - v) ** 2 if 0 < v < 1 else 0)
        p = self.wave
        if 0 < v < 1:
            step = int(v * 10)                                               # a fast ring: every other frame is enough
            if step != self._ring:
                self._ring = step
                p.clear()
                r = lerp(self.H * 0.25, p.w * 0.46, ease_out(v))
                glow_ring(p.draw(), p.w / 2, p.h / 2, r, r, self.blue, k(3), core=self.ice)
            p.fade(1 - v)
        else:
            p.fade(0)
        on = any(a <= t < z for a, z in self.flicks)
        for e in self.edges:
            e.fade(0.95 if on else 0)

    def sprite_at(self, t):
        return _pane_center(self.spr_p, self.S)


class SpiderManFx(Effect):
    """Left-bottom to right-top in two swings. Each line leaves the HAND, sticks to an anchor near the top edge with
    a splat, pulls tight, and snaps back when he lets go for the next one."""

    def setup(self):
        st, c, k = self.st, self.c, self.st.k
        self.red, self.blue, self.web = c["colors"]
        self.sp = st.sprite(c["sprite"], c["size"], agent="spider_man", rot_step=3.0)
        S = self.S = self.sp.px
        pt = lambda v: (st.W * v[0], st.H * v[1])
        self.path = [[pt(v) for v in leg] for leg in c["legs"]]
        self.anchors = [pt(v) for v in c["anchors"]]
        self.ax, self.ay = c["hand_anchor"]
        self.webp = st.pane(st.W, int(st.H * 0.95))
        self.webp.place(0, 0)
        g = self.glow = st.pane(S * 1.9, S * 1.9)
        add(g.img, fade(radial(S * 1.4, self.red, 1.5), 0.7), g.w * 0.4, g.h / 2)
        add(g.img, fade(radial(S * 1.4, self.blue, 1.5), 0.7), g.w * 0.6, g.h / 2)
        g.touch()
        self.spr_p = st.pane(S * 1.6, S * 1.6)
        self.wind = Swarm(st, 14, (self.web, self.red, self.blue), big=2)
        self.t1, self.t2, self.shot = float(c["swap"]), float(c["dock_at"]), float(c["web_shot"])

    def _pose(self, t):
        leg = 0 if t < self.t1 else 1
        u = seg(t, 0.06, self.t1) if leg == 0 else seg(t, self.t1, self.t2)
        u = u + 0.09 * math.sin(2 * math.pi * u) * -1                        # fastest at the bottom of the swing
        cx, cy = bezier(*self.path[leg], u)
        near = 1 + 0.2 * math.sin(math.pi * u)                               # closer to you at the bottom
        mix = ease_in_out(seg(t, self.t1 - 0.08, self.t1 + 0.12))
        a = [math.degrees(math.atan2(px - cx, max(1.0, cy - py))) for px, py in self.anchors]
        tilt = -lerp(a[0], a[1], mix) * 0.5
        r = math.radians(tilt)
        ox, oy = (self.ax - 0.5) * self.S * near, (self.ay - 0.5) * self.S * near
        return cx, cy, tilt, cx + ox * math.cos(r) + oy * math.sin(r), cy - ox * math.sin(r) + oy * math.cos(r), near

    def sprite_at(self, t):
        cx, cy, tilt, _hx, _hy, near = self._pose(t)
        return cx, cy, self.S * near, tilt

    def _line(self, d, hand, anchor, t, t0, gone):
        """hand -> anchor: shoots out, wobbles, pulls tight; 'gone' 0..1 = snapped, whipping back to the anchor."""
        k = self.k
        f = ease_out(seg(t, t0, t0 + self.shot))
        if f <= 0 or gone >= 1:
            return
        (hx, hy), (ax, ay) = hand, anchor
        x0, y0 = lerp(hx, ax, ease_in(gone)), lerp(hy, ay, ease_in(gone))
        x1, y1 = lerp(hx, ax, f), lerp(hy, ay, f)
        n = max(1.0, math.hypot(x1 - x0, y1 - y0))
        nx, ny = -(y1 - y0) / n, (x1 - x0) / n
        slack = k(26) * (1 - seg(t, t0 + self.shot, t0 + self.shot + 0.16)) + k(60) * gone
        al = 1 - gone
        strands = []
        for ph in (0.0, 2.1):                                                # two strands twisted round each other
            pts = []
            for i in range(25):
                v = i / 24
                off = math.sin(v * 9 + t * 40) * slack * math.sin(math.pi * v) + math.sin(v * 46 + ph) * k(2.5)
                pts.append((lerp(x0, x1, v) + nx * off, lerp(y0, y1, v) + ny * off))
            strands.append(pts)
            d.line(pts, fill=ink(self.web, 0.22 * al), width=max(1, k(7)))
        for pts in strands:
            d.line(pts, fill=ink(self.web, al), width=max(1, k(2)))
        s = seg(t, t0 + self.shot * 0.8, t0 + self.shot + 0.08)
        if s > 0:                                                            # splat where it sticks
            for i in range(9):
                g = math.radians(i * 40 + 11)
                r = k(20 + 13 * (i % 3)) * s
                d.line((ax, ay, ax + math.cos(g) * r, ay + math.sin(g) * r), fill=ink(self.web, 0.9 * al),
                       width=max(1, k(2)))
        m = 1 - seg(t, t0, t0 + 0.16)
        if m > 0:                                                            # puff at the hand as it fires
            base = math.atan2(ay - hy, ax - hx)
            for i in range(-3, 4):
                g, r = base + i * 0.22, k(44) * (1.2 - m) * (1 - abs(i) * 0.12)
                d.line((hx, hy, hx + math.cos(g) * r, hy + math.sin(g) * r), fill=ink(self.web, m),
                       width=max(1, k(2.5)))

    def frame(self, t):
        cx, cy, tilt, hx, hy, near = self._pose(t)
        q = self.spr_p
        q.show(self.sp.get(round(near * 20) / 20, tilt))
        q.center(cx, cy)
        q.fade(seg(t, 0, 0.1) * self.sa(t))
        self.glow.center(cx, cy)
        self.glow.fade(seg(near, 1.05, 1.2) * 0.9 * self.sa(t))
        w = self.webp
        w.clear()
        d = w.draw()
        free = self.hide_from if self.hide_from is not None else self.t2 + 0.05
        self._line(d, (hx, hy), self.anchors[0], t, 0.0, seg(t, self.t1, self.t1 + 0.22))
        self._line(d, (hx, hy), self.anchors[1], t, self.t1 - 0.06, seg(t, free, free + 0.22))
        w.fade(1)
        self.wind.burst(t, self.t1 - 0.3, *self.path[0][2], self.st.W * 0.3, 0.8, (100, 200))


class VisionFx(Effect):
    """Phases in at the centre (two ghosts merge into one solid picture), then the light on the forehead opens into
    a line that scans the whole screen; leaves as particles. Red on a RAM / battery alert."""

    def setup(self):
        st, c, k = self.st, self.c, self.st.k
        self.alert = bool(self.kw.get("alert"))
        if self.alert:
            self.duration = float(c.get("alert_duration", 2.2))
        self.gold, self.teal = c["colors"]
        self.ring_c = (c["alert_color"],) * 2 if self.alert else (self.teal, self.gold)
        self.light = c["alert_color"] if self.alert else self.gold
        self.level = HEALTH.get(self.kw.get("level") or ("red" if self.alert else "green"), HEALTH["green"])
        self.sp = st.sprite(c["sprite"], c["size"], agent="vision")
        S = self.S = self.sp.px
        self.cx, self.cy = st.W * c["center"][0], st.H * c["center"][1]
        self.fx, self.fy = self.cx + (c["light_anchor"][0] - 0.5) * S, self.cy + (c["light_anchor"][1] - 0.5) * S
        self.glow = glow_pane(st, S * 1.9, self.light, self.cx, self.cy)
        self.p = st.pane(S * 1.7, S * 1.7)
        self.p.center(self.cx, self.cy)
        self.scan = []
        bar = glow_bar(st.W * 1.15, k(34), self.light)
        for _ in range(2):
            b = st.pane(st.W, k(34))
            over(b.img, bar, b.w / 2, b.h / 2)
            b.touch()
            self.scan.append(b)
        f = self.flare = st.pane(S * 2.4, S * 0.7)
        add(f.img, glow_bar(f.w, k(26), self.light), f.w / 2, f.h / 2)
        add(f.img, radial(S * 0.6, self.light, 1.5), f.w / 2, f.h / 2)
        f.touch()
        f.center(self.fx, self.fy)
        self.motes = Swarm(st, 20, (self.light, "#FDE68A"), big=3)

    @staticmethod
    def scale(t):
        return lerp(0.86, 1.0, ease_out(seg(t, 0, 0.45)))

    def sprite_at(self, t):
        return _pane_center(self.p, self.S * self.scale(t))

    def frame(self, t):
        k, p, S = self.k, self.p, self.S
        cx = cy = p.w / 2
        solid = ease_in_out(seg(t, 0, 0.45))
        sa = self.sa(t)
        p.clear()
        d = p.draw()
        self.glow.fade((0.3 + 0.25 * math.sin(t * 6) ** 2) * sa * seg(t, 0, 0.2))
        for i in range(2):
            ph = (t * 0.8 + i / 2) % 1.0
            r = lerp(S * 0.5, p.w * 0.48, ph)
            glow_ring(d, cx, cy, r, r, self.ring_c[i], k(1.2), (1 - ph) * 0.8 * solid * sa)
        sc = round(self.scale(t), 2)
        if solid < 1:                                                        # still see-through: ghosts converge
            for side in (-1, 1):
                over(p.img, self.sp.get(sc, 0, 0.45 * sa * seg(t, 0, 0.15)), cx + side * k(70) * (1 - solid), cy)
        over(p.img, self.sp.get(sc, 0, solid * sa), cx, cy)
        r, dx, dy = k(6), cx + S * 0.44, cy + S * 0.44                       # live health dot
        glow_ring(d, dx, dy, r * 1.6, r * 1.6, self.level, k(1), 0.6 * sa)
        d.ellipse((dx - r, dy - r, dx + r, dy + r), fill=ink(self.level, sa))
        p.fade(seg(t, 0, 0.12) * (1 - seg(t, self.duration - 0.2, self.duration)))
        self.flare.fade(seg(t, 0.35, 0.55) * (0.8 + 0.2 * math.sin(t * 20)) * (1 - seg(t, 1.15, 1.35)))
        v = ease_in_out(seg(t, 0.55, 1.2))
        for b, end in zip(self.scan, (-k(20), self.st.H + k(20))):
            b.center(self.st.W / 2, lerp(self.fy, end, v))
            b.fade(seg(t, 0.5, 0.58) * (1 - seg(v, 0.85, 1)))
        if self.hide_from is not None:
            self.motes.burst(t, self.hide_from, self.cx, self.cy, self.st.W * 0.32, 0.55)
        else:
            self.motes.ring(t, 0.0, 0.45, self.cx, self.cy, S * 1.6, S * 0.4, 1.2)


class StrangeFx(Effect):
    """The pattern opens from a spark at the centre while two tilted orbits of small light shapes circle it at
    different depths (front = brighter); everything folds back into the centre."""

    def setup(self):
        st, c, k = self.st, self.c, self.st.k
        self.orange, self.emerald = c["colors"]
        self.sp = st.sprite(c["sprite"], c["size"], agent="strange", rot_step=2.0)
        self.sp.round = True
        S = self.S = self.sp.px
        self.cx, self.cy = st.W * c["center"][0], st.H * c["center"][1]
        self.em = glow_pane(st, S * 1.7, self.emerald, self.cx, self.cy)
        self.p = st.pane(S * 1.5, S * 1.5)
        self.p.center(self.cx, self.cy)
        self.spark = glow_pane(st, S * 0.9, "#FFF7ED", self.cx, self.cy)
        self.orbit = []
        for ring, (col, n, sides) in enumerate(((self.orange, 14, 4), (self.emerald, 10, 3))):
            s = k(30 + 6 * ring)
            for i in range(n):
                p = st.pane(s, s)
                add(p.img, fade(radial(s, col, 1.3), 0.7), s / 2, s / 2)
                pts = [(s / 2 + math.cos(2 * math.pi * j / sides + i) * s * 0.26,
                        s / 2 + math.sin(2 * math.pi * j / sides + i) * s * 0.26) for j in range(sides + 1)]
                p.draw().line(pts, fill=ink("#FFFFFF", 0.95), width=max(1, k(1.6)))
                self.orbit.append((p, ring, i / n))
        self.embers = Swarm(st, 14, (self.orange, self.emerald), big=2)
        self.close_at = self.dock_at

    def state(self, t):
        spin = self.c["spin_dps"]
        if t < self.close_at:
            return lerp(0.04, 1.0, ease_back(seg(t, 0, 0.42), 1.2)), -spin * t
        u = seg(t, self.close_at, self.duration - 0.06)
        return lerp(1.0, 0.04, ease_in(u)), -spin * self.close_at + spin * 3.0 * (t - self.close_at)

    def sprite_at(self, t):
        sc, ang = self.state(t)
        return self.cx, self.cy, self.S * max(0.04, sc), ang

    def frame(self, t):
        p, S = self.p, self.S
        sc, ang = self.state(t)
        self.em.fade(0.55 * min(1, sc))
        p.show(self.sp.get(round(max(0.04, sc), 2), ang))
        self.spark.fade(seg(t, 0, 0.1) * (1 - seg(t, 0.14, 0.34)))
        p.fade(seg(t, 0, 0.06) * (1 - seg(t, self.duration - 0.1, self.duration)) * self.sa(t))
        grow = ease_out(seg(t, 0.12, 0.6)) * (1 - ease_in(seg(t, self.close_at, self.duration - 0.05)))
        for q, ring, ph in self.orbit:
            g = 2 * math.pi * (ph + t * (0.34, -0.26)[ring])
            rx, ry = self.st.W * (0.27, 0.41)[ring] * grow, self.st.H * (0.12, 0.2)[ring] * grow
            x, y = math.cos(g) * rx, math.sin(g) * ry
            tilt = math.radians((-16, 13)[ring])
            q.center(self.cx + x * math.cos(tilt) - y * math.sin(tilt), self.cy + x * math.sin(tilt) + y * math.cos(tilt))
            q.fade(min(1, grow * 1.5) * (0.6 + 0.4 * math.sin(g)))
        self.embers.burst(t, 0.12, self.cx, self.cy, self.st.W * 0.42, 0.9)


class HulkFx(Effect):
    """Drops from the top centre, faster and bigger as he comes; at the bottom: squash, a split-second freeze,
    cracks racing outwards, shockwave, dust and a short shake; then springs back to shape."""

    def setup(self):
        st, c, k = self.st, self.c, self.st.k
        self.green, self.dark = c["colors"]
        self.sp = st.sprite(c["sprite"], c["size"], agent="hulk")
        S = self.S = self.sp.px
        self.cx, self.ground = st.W / 2, st.H - k(c.get("bottom_margin", 46))
        self.hit = float(c["fall"])
        self.shake_s = c.get("shake_ms", 200) / 1000.0
        e = self.edge = st.pane(st.W, k(90))
        e.img.paste(edge_strip(e.w, e.h, "bottom", self.green, 0.9), (0, 0))
        e.touch()
        e.place(0, st.H - e.h)
        g = self.floor = st.pane(st.W * 0.86, k(150))
        self.floor_home = (self.cx - g.w / 2, self.ground - g.h * 0.55)
        r = st.rng
        self.cracks = []
        for side in (-1, 1):
            for n in range(4):
                x, y, pts = g.w / 2 + side * S * 0.15, g.h * 0.55, []
                pts.append((x, y))
                slope = (n - 1.5) * k(7)
                for _ in range(9):
                    x += side * r.uniform(0.4, 1.2) * g.w * (0.052 - 0.006 * abs(n - 1.5))
                    y += slope * r.uniform(0.2, 0.9) + r.uniform(-1, 1) * k(7)
                    pts.append((x, clamp(y, k(6), g.h - k(6))))
                self.cracks.append(pts)
        self.p = st.pane(S * 1.75, S * 1.5)
        self.shadow = st.pane(S * 1.4, S * 0.24)
        self.shadow.img.paste(stretch(radial(256, "#000000", 1.3), self.shadow.w, self.shadow.h), (0, 0))
        self.shadow.touch()
        self.shadow.center(self.cx, self.ground)
        self.dust = Swarm(st, 24, ("#A3B8A0", self.green, "#D6D3C4"), (16, 24, 34), big=5)
        self._shape = None

    def _pose(self, t):
        """(bottom y, width factor, height factor)"""
        u = seg(t, 0, self.hit)
        if t < self.hit:
            s = lerp(0.72, 1.0, u)
            return lerp(-self.S * 0.1, self.ground, u * u), s * 0.95, s * 1.07    # stretched by speed
        v = max(0.0, t - self.hit - 0.06)                                    # 0.06 s freeze at full squash
        q = math.exp(-v * 7) * math.cos(v * 21)
        return self.ground, 1 + 0.24 * q, 1 - 0.27 * q

    def _shake(self, t):
        if not self.hit <= t < self.hit + self.shake_s:
            return 0.0, 0.0
        amp = self.st.s * self.c.get("shake_px", 7) * (1 - seg(t, self.hit, self.hit + self.shake_s))
        rng = random.Random(int(t * 120))
        return rng.uniform(-amp, amp), rng.uniform(-amp, amp)

    def sprite_at(self, t):
        y, _w, h = self._pose(t)
        return self.cx, y - self.S * h / 2, self.S * h, 0.0

    def frame(self, t):
        k, p, S = self.k, self.p, self.S
        y, fw, fh = self._pose(t)
        sx, sy = self._shake(t)
        shape = (round(fw, 2), round(fh, 2))
        if shape != self._shape:
            self._shape = shape
            spr = self.sp.get()
            spr = stretch(spr, S * shape[0], S * shape[1])
            p.clear()
            over(p.img, spr, p.w / 2, p.h - spr.size[1] / 2)
        p.place(self.cx - p.w / 2 + sx, y - p.h + sy)
        p.fade(seg(t, 0, 0.06) * self.sa(t))
        self.shadow.fade(0.75 * seg(t, 0, self.hit) ** 2 * self.sa(t))       # grows darker as he gets close
        after = t - self.hit
        g = self.floor
        if 0 <= after < 0.95:
            g.clear()
            d = g.draw()
            grow = ease_out(seg(after, 0, 0.2))
            n = max(2, int(len(self.cracks[0]) * grow + 0.99))
            glow_lines(d, [(pts[:n], k(5), 0.95) for pts in self.cracks], self.dark, core=self.green, soft=1.8)
            u = seg(after, 0, 0.6)
            for lag in (1.0, 0.72):
                rx = lerp(S * 0.3, g.w * 0.49, ease_out(u)) * lag
                glow_ring(d, g.w / 2, g.h * 0.55, rx, min(rx * 0.16, g.h * 0.4), self.green, k(3.5), (1 - u) * lag,
                          core="#DCFCE7")
            g.place(self.floor_home[0] + sx, self.floor_home[1] + sy)
            g.fade(1 - seg(after, 0.5, 0.95))
        else:
            g.fade(0)
        self.edge.fade(seg(after, 0, 0.03) * (1 - seg(after, 0.05, 0.5)) if after > 0 else 0)
        self.dust.burst(t, self.hit, self.cx, self.ground, self.st.W * 0.4, 0.9, (188, 352), k(150))


class JarvisFx(Effect):
    """Thin light lines run in from all four edges and meet around the turning ring; then a fine grid sweeps once
    across the whole screen."""

    def setup(self):
        st, c, k = self.st, self.c, self.st.k
        self.cyan, self.orange = c["colors"]
        self.sp = st.sprite(c["sprite"], c["size"], agent="jarvis", rot_step=2.0)
        self.sp.round = True
        S = self.S = self.sp.px
        self.cx, self.cy = st.W * c["center"][0], st.H * c["center"][1]
        g = self.grid = st.pane(st.W * 0.2, st.H)
        d = g.draw()
        step = k(44)
        for i, x in enumerate(range(g.w - 1, 0, -step)):                     # brightest at the leading edge
            d.line((x, 0, x, g.h), fill=ink(self.cyan, 0.4 * (1 - i * step / g.w) ** 1.5), width=1)
        for y in range(step // 2, g.h, step):
            for i in range(8):
                x1 = g.w * (1 - i / 8)
                d.line((x1 - g.w / 8, y, x1, y), fill=ink(self.cyan, 0.32 * (1 - i / 8) ** 1.5), width=1)
        d.line((g.w - k(2), 0, g.w - k(2), g.h), fill=ink("#FFFFFF", 0.9), width=max(1, k(2)))
        d.line((g.w - k(6), 0, g.w - k(6), g.h), fill=ink(self.cyan, 0.5), width=max(1, k(5)))
        self.lines = []
        off = S * 0.62
        for i in range(8):                                                   # a pair of lines from every edge
            s, across = (-1, 1)[i % 2], i < 4
            n = int(st.W * 0.3) if across else int(st.H * 0.3)
            p = st.pane(n if across else k(8), k(8) if across else n)
            over(p.img, glow_bar(p.w, p.h, self.cyan) if across else
                 glow_bar(p.h, p.w, self.cyan).rotate(90, expand=True), p.w / 2, p.h / 2)
            p.touch()
            far = (-1, 1)[(i // 2) % 2]
            if across:
                a = (self.cx + far * st.W * 0.8, self.cy + s * off)
                b = (self.cx + far * (off * 0.4 + n / 2), self.cy + s * off)
            else:
                a = (self.cx + s * off, self.cy + far * st.H * 0.9)
                b = (self.cx + s * off, self.cy + far * (off * 0.4 + n / 2))
            self.lines.append((p, a, b))
        self.glow = glow_pane(st, S * 1.5, self.cyan, self.cx, self.cy)
        self.p = st.pane(S * 1.45, S * 1.45)
        self.p.center(self.cx, self.cy)
        self.bits = Swarm(st, 14, (self.cyan, self.orange), (11, 15, 20))

    def sprite_at(self, t):
        return self.cx, self.cy, self.S * lerp(0.7, 1.0, ease_out(seg(t, 0.15, 0.45))), self.c["spin_dps"] * t

    def frame(self, t):
        p = self.p
        f, out = ease_out(seg(t, 0, 0.42)), 1 - seg(t, 1.1, 1.35)
        for q, a, b in self.lines:
            q.center(lerp(a[0], b[0], f), lerp(a[1], b[1], f))
            q.fade(seg(t, 0, 0.1) * out * 0.95)
        _x, _y, px, ang = self.sprite_at(t)
        p.show(self.sp.get(round(px / self.S, 2), ang))
        p.fade(seg(t, 0.12, 0.3) * self.sa(t))
        self.glow.fade(seg(t, 0.12, 0.3) * 0.5 * self.sa(t))
        u = seg(t, 0.45, 1.2)
        g = self.grid
        g.place(lerp(-g.w, self.st.W, ease_in_out(u)), 0)
        g.fade(0.95 if 0 < u < 1 else 0)
        self.bits.ring(t, 0.3, 1.1, self.cx, self.cy, self.S * 0.6, self.st.W * 0.4, 0.8)


class CaptainFx(Effect):
    """Spins in from the right and ricochets edge to edge (ring + sparks on every hit), settling near the centre."""

    def setup(self):
        st, c = self.st, self.c
        self.red, self.silver, self.blue = c["colors"]
        self.sp = st.sprite(c["sprite"], c["size"], agent="captain", rot_step=10.0)
        self.sp.round = True
        S = self.S = self.sp.px
        self.way = [(float(t), clamp(x * st.W, S * 0.5, st.W - S * 0.5) if 0 <= x <= 1 else x * st.W, y * st.H)
                    for t, x, y in c["path"]]
        self.ghosts = [st.pane(S * 1.75, S * 1.75) for _ in range(2)]
        self.p = st.pane(S * 1.75, S * 1.75)
        self.hits = []
        for t, x, y in self.way[1:-1]:
            r = st.pane(S * 1.9, S * 1.9)
            x += S * 0.5 if x > st.W / 2 else -S * 0.5
            r.center(x, y)
            self.hits.append((t, x, y, r, Swarm(st, 11, (self.silver, self.blue, self.red), big=1)))

    def pos(self, t):
        w = self.way
        i = max(j for j in range(len(w) - 1) if j == 0 or t >= w[j][0])
        (t0, x0, y0), (t1, x1, y1) = w[i], w[i + 1]
        v = seg(t, t0, t1)
        e = ease_out(v) if i == len(w) - 2 else v
        ang = 0.0
        for j in range(i + 1):                                               # every hit reverses the spin
            ang += (-1) ** j * -820 * (min(t, w[j + 1][0]) - w[j][0])
        return lerp(x0, x1, e), lerp(y0, y1, e), ang, 1 + 0.16 * math.sin(math.pi * v)

    def sprite_at(self, t):
        x, y, ang, s = self.pos(t)
        return x, y, self.S * s, ang

    def frame(self, t):
        k, S = self.k, self.S
        moving = 1 - seg(t, self.way[-1][0] - 0.12, self.way[-1][0])
        for i, g in enumerate(self.ghosts):                                  # motion trail
            tt = t - 0.03 * (i + 1)
            if tt > 0 and moving > 0:
                x, y, ang, s = self.pos(tt)
                g.show(self.sp.get(round(s * 10) / 10, ang))
                g.center(x, y)
                g.fade((0.38, 0.2)[i] * moving)
            else:
                g.fade(0)
        x, y, ang, s = self.pos(t)
        p = self.p
        p.show(self.sp.get(round(s * 10) / 10, ang))
        p.center(x, y)
        p.fade(seg(t, 0, 0.06) * self.sa(t))
        for t0, hx, hy, r, sparks in self.hits:
            u = seg(t, t0, t0 + 0.34)
            if 0 < u < 1:
                r.clear()
                rr = lerp(S * 0.3, r.w * 0.47, ease_out(u))
                glow_ring(r.draw(), r.w / 2, r.h / 2, rr, rr, self.blue, k(3.5), 1 - u, core="#FFFFFF")
                r.fade(1)
            else:
                r.fade(0)
            left = hx < self.st.W / 2
            sparks.burst(t, t0, hx, hy, self.st.W * 0.22, 0.6, (-70, 70) if left else (110, 250), k(90))


class DoomFx(Effect):
    """Doom floats in the centre above an open magic box that shows his work live; emerald/crimson light pulses on
    the screen edges. held = the Confirm Delete / Cancel question is open (crimson light; the text moves to ui/molecule.py).

    Cheap on purpose: every picture is drawn once in setup(). Embers and runes are tiny panes that only move and
    fade; the box is redrawn only when its text changes."""
    persistent = True

    def setup(self):
        st, c, k = self.st, self.c, self.st.k
        self.em, self.red = c["colors"]
        self.held = bool(self.kw.get("_held"))
        self.accent = self.red if self.held else self.em
        self.fade_in = float(c.get("fade_in", 0.8))
        self.duration = self.fade_in
        if self.kw.get("work"):
            self.dock_at = float(c.get("work_max", 2.6))
        self.cx, self.cy = st.W * c["center"][0], st.H * (c.get("held_y", 0.3) if self.held else c["center"][1])
        T = k(c.get("border", 64))
        self.sets = {}
        for col in (self.em, self.red):
            panes = []
            for side, (w, h, x, y) in {"top": (st.W, T, 0, 0), "bottom": (st.W, T, 0, st.H - T),
                                       "left": (T, st.H, 0, 0), "right": (T, st.H, st.W - T, 0)}.items():
                e = st.pane(w, h)
                e.img.paste(edge_strip(w, h, side, col, 0.85), (0, 0))
                e.place(x, y)
                e.touch()
                panes.append(e)
            self.sets[col] = panes
        self.sp = st.sprite(c["sprite"], c["size"], agent="doom")
        S = self.S = self.sp.px
        self.smoke = []
        puff = fade(radial(k(300), self.accent, 1.5), 0.42)
        self.many = 0.5 if self.held else 1.0                                # a question is open: calmer and cheaper
        smoke = max(1, round(c.get("smoke", 7) * self.many))
        for i in range(smoke):
            p = st.pane(puff.width, puff.height)
            p.img.paste(puff, (0, 0))
            p.touch()
            self.smoke.append((p, i / smoke, st.rng.uniform(-1, 1)))
        self._setup_box(S)
        q = self.spr_p = st.pane(S * 1.5, S * 1.5)
        add(q.img, fade(radial(S * 1.45, self.accent, 1.7), 0.8), q.w / 2, q.h / 2)
        over(q.img, self.sp.get(), q.w / 2, q.h / 2)
        q.touch()
        self._setup_magic()

    # ---- the box
    def _setup_box(self, S):
        from PIL import ImageDraw, ImageFilter
        st, k = self.st, self.k
        bw, bh = (k(v) for v in self.c.get("box", (430, 128)))
        m = self.m = k(26)                                                  # room for the soft shadow
        self.bw, self.bh, self.mouth = bw, bh, self.cy + S * 0.62
        lid = k(20)
        b = self.box_p = st.pane(bw + 2 * m, bh + lid + 2 * m)
        b.place(self.cx - b.w / 2, self.mouth - m - lid / 2)
        art = _Image().new("RGBA", (b.w, b.h), (0, 0, 0, 0))
        d = ImageDraw.Draw(art)
        d.rounded_rectangle((m, m + lid + k(6), m + bw, m + lid + bh + k(6)), k(14), fill=(0, 0, 0, 190))
        art = art.filter(ImageFilter.GaussianBlur(k(9)))                    # soft shadow, blurred once
        d = ImageDraw.Draw(art)
        x0, y0, x1, y1 = m, m + lid, m + bw, m + lid + bh
        d.rounded_rectangle((x0, y0, x1, y1), k(12), fill=(16, 20, 12, 232), outline=ink(self.accent, 0.9),
                            width=max(1, k(1.5)))
        for i in range(3):                                                  # glowing open mouth
            r = k(9 - 3 * i)
            d.ellipse((x0 + k(18) + i * k(10), y0 - r, x1 - k(18) - i * k(10), y0 + r),
                      fill=ink(self.accent if i < 2 else "#ECFDF5", (0.35, 0.6, 0.85)[i]))
        n = k(16)                                                           # corner fittings
        for x, sx in ((x0 + k(8), 1), (x1 - k(8), -1)):
            d.line(((x, y1 - k(8) - n), (x, y1 - k(8)), (x + sx * n, y1 - k(8))), fill=ink(self.accent, 0.8),
                   width=max(1, k(2)))
        self.box_art, self.lines, self.font = art, None, _font(k(13))
        self._draw_box()

    def _draw_box(self):
        note = self.kw.get("_note")
        lines = tuple(note()[0]) if note else ()
        if lines == self.lines:
            return
        self.lines = lines
        b, k = self.box_p, self.k
        b.img.paste(self.box_art, (0, 0))
        d = b.draw()
        rows = [(s, "#A7F3D0") for s in lines[-4:]]
        y, wide = b.h - self.m - self.bh + k(20), self.bw - k(48)
        for i, (s, col) in enumerate(rows):
            while s and d.textlength(s, font=self.font) > wide:
                s = s[:-5].rstrip(" .") + "..." if len(s) > 8 else ""
            d.text((self.m + k(24), y + i * k(23)), s, font=self.font, fill=ink(col, 1 if i == len(rows) - 1 else .7))

    # ---- embers + runes
    def _setup_magic(self):
        k, rng = self.k, self.rng
        self.embers, self.runes = [], []
        for i in range(round(self.c.get("embers", 14) * self.many)):
            px = k(rng.choice((14, 20, 28)))
            p = self.st.pane(px, px)
            add(p.img, radial(px, self.accent, 1.1), px / 2, px / 2)
            add(p.img, radial(px * 0.5, "#ECFDF5", 1.0), px / 2, px / 2)
            p.touch()
            self.embers.append((p, rng.random(), rng.uniform(0.35, 0.7), rng.uniform(-0.4, 0.4), rng.uniform(0, 6.3)))
        self.far = Swarm(self.st, round(self.c.get("far_embers", 16) * self.many), (self.accent,), (12, 18, 26), big=4)
        for i in range(int(self.c.get("runes", 6))):
            s = k(20)
            p = self.st.pane(s, s)
            pts = [(s * x, s * y) for x, y in ((.5, .12), (.5, .88))]
            d = p.draw()
            glow_line(d, pts, self.accent, k(2))
            for y in rng.sample((.2, .4, .6, .8), 2):                       # made-up strokes, not a real alphabet
                glow_line(d, [(s * .5, s * y), (s * rng.choice((.15, .85)), s * (y - .12))], self.accent, k(2))
            self.runes.append((p, i / max(1, int(self.c.get("runes", 6)))))

    def frame(self, t):
        note = self.kw.get("_note")
        if self.kw.get("work") and note and note()[1] and self.hide_from is None:
            self.dock_at = min(self.dock_at, max(t, self.fade_in) + 1.2)    # result is in: show it, then leave
            self.kw["work"] = False
        a = ease_out(seg(t, 0, self.fade_in))
        if not self.held:
            a *= 1 - seg(t, self.dock_at + 0.1, self.dock_at + 0.5)
        k, bob = self.k, math.sin(t * 1.8) * self.k(4)
        self.spr_p.center(self.cx, self.cy + bob + (1 - a) * k(40))         # rises out of the box
        self.spr_p.fade(a * self.sa(t))
        self._draw_box()
        self.box_p.fade(0 if self.held else a)                               # held: ui/molecule.py shows the text
        for p, ph, speed, side, w in self.embers:
            u = (ph + t * speed) % 1.0
            p.center(self.cx + self.bw * side * (1 - 0.35 * u) + math.sin(t * 2 + w) * k(9),
                     self.mouth - u * self.S * 1.35)
            p.fade(a * math.sin(math.pi * u) ** 0.6)
        for p, ph, side in self.smoke:                                       # slow smoke rolling out of the box
            u = (ph + t * 0.22) % 1.0
            p.center(self.cx + side * self.bw * (0.35 + 0.75 * u), self.mouth - u * self.S * 1.1)
            p.fade(a * math.sin(math.pi * u) * 0.85)
        for p, x, ph, v in self.far.parts:                                   # embers rising over the whole screen
            u = (ph + t * (0.12 + 0.2 * v)) % 1.0
            p.center(self.st.W * x + math.sin(t * 1.5 + v * 9) * k(24), self.st.H * (1.05 - 1.1 * u))
            p.fade(a * math.sin(math.pi * u) * 0.9)
        for p, ph in self.runes:
            g = 2 * math.pi * (ph + t * 0.09)
            p.center(self.cx + math.cos(g) * self.bw * 0.52, self.mouth + math.sin(g) * k(20) - k(16))
            p.fade(a * (0.62 + 0.38 * math.sin(g)))                         # dimmer at the back of the orbit
        p = 0.5 + 0.5 * math.sin(t * 2 * math.pi * self.c.get("pulse_hz", 1.1))
        if self.held:
            p = round(p * 8) / 8                                             # few steps: big panes are costly to touch
        for e in self.sets[self.em]:
            e.fade(a * (0.3 + 0.7 * (1 - p)))
        for e in self.sets[self.red]:
            e.fade(a * (0.3 + 0.7 * p))

    def done(self, t):
        # play('doom') = short intro; hold('doom') ignores done() and lasts until release()/cancel()/max_hold
        return t >= self.dock_at + 0.5

    def sprite_at(self, t):
        return _pane_center(self.spr_p, self.S)


class AssembleFx(Effect):
    """'Avengers assemble': the 9 agent logos fly in from the screen corners/edges (accelerating), gather round
    the centre and merge BEHIND the Avengers emblem (shrink + fade) while purple-gold glow rings expand; the
    emblem holds, glowing, then flies into the HUD logo spot (Docker).

    Light on purpose: every logo is its own small pane, so flying is a window MOVE (no pixel upload); a logo's
    pixels are redrawn only when its size changes. The emblem pane is created LAST, so it is the front-most window
    (strict z-order: emblem in front, the 9 behind it)."""

    MEMBERS = ("iron_man", "thor", "spider_man", "vision", "jarvis", "captain", "hulk", "strange", "doom")
    dock_agent = "avengers"

    def setup(self):
        st, c, k = self.st, self.c, self.st.k
        self.cx, self.cy = st.W * c["center"][0], st.H * c["center"][1]
        self.c1, self.c2 = c["colors"][:2]
        art = EFFECT_CONFIG.get("logo_art", {})
        self.S = k(c["size"])
        ring_r = self.S * float(c.get("ring_radius", 1.15))
        self.members = []
        for i, name in enumerate(self.MEMBERS):
            sp = st.sprite(art.get(name, name), c["logo_size"], agent=name)
            pane = st.pane(sp.px * 1.9, sp.px * 1.9)
            sx, sy = c.get("spawn", {}).get(name, (0.5, -0.15))
            x0, y0 = st.W * sx, st.H * sy
            dx, dy = x0 - self.cx, y0 - self.cy
            dist = math.hypot(dx, dy) or 1.0
            self.members.append({
                "name": name, "sp": sp, "pane": pane, "x0": x0, "y0": y0,
                "rx": self.cx + dx / dist * ring_r, "ry": self.cy + dy / dist * ring_r,
                "nx": -dy / dist, "ny": dx / dist, "swirl": k(46) * (1 if i % 2 else -1),
                "halo": radial(sp.px * 1.45, _colors(name)[0], 2.0), "drawn": None})
        # ---- glow + rings pane (brightness = window opacity -> pulsing costs no redraw)
        self.gp = st.pane(self.S * 2.45, self.S * 2.45)
        self.gp.center(self.cx, self.cy)
        self.glow = radial(self.S * 2.0, self.c1, 1.6)
        self.core = radial(self.S * 1.25, self.c2, 2.2)
        self._glow_base = None
        # ---- the emblem: created LAST = highest z-order (strictly in front of the 9 logos)
        self.sp = st.sprite(c["sprite"], c["size"], agent="avengers")
        self.p = st.pane(self.S * 1.5, self.S * 1.5)
        self.p.center(self.cx, self.cy)
        self.backing = radial(self.S * 1.35, c.get("backing", "#120A26"), 0.45)   # the 9 vanish behind this
        self._drawn = None

    # ------------------------------------------------------------------ timeline helpers
    def member_state(self, m, t):
        """-> (x, y, scale, opacity) of one logo at time t."""
        a0, a1 = self.c["converge"]
        m0, m1 = self.c["merge"]
        u = seg(t, a0, a1)
        if t < m0:                                      # fly in: accelerate, slight swirl, 2.5D zoom 1.3 -> 1.0
            e = ease_in(u)
            sw = math.sin(math.pi * u) * m["swirl"]
            x = lerp(m["x0"], m["rx"], e) + m["nx"] * sw
            y = lerp(m["y0"], m["ry"], e) + m["ny"] * sw
            return x, y, lerp(1.3, 1.0, ease_out(u)), seg(t, a0, a0 + 0.1)
        v = seg(t, m0, m1)                              # merge behind the emblem: inwards, shrink, fade
        e = ease_out(v)
        return (lerp(m["rx"], self.cx, e), lerp(m["ry"], self.cy, e),
                lerp(1.0, float(self.c.get("merge_scale", 0.35)), ease_in_out(v)), 1.0 - ease_in(v))

    def scale(self, t):
        e0, e1 = self.c["emblem_in"]
        m1 = self.c["merge"][1]
        if t < e1:
            return lerp(0.55, 1.0, ease_back(seg(t, e0, e1)))
        if t < m1 + 0.3:                                # energy absorbed: a small bump when the merge completes
            return 1.0 + 0.07 * math.sin(math.pi * seg(t, m1, m1 + 0.3))
        return 1.0 + 0.015 * math.sin((t - m1 - 0.3) * 8)

    # ------------------------------------------------------------------ frame
    def frame(self, t):
        for m in self.members:
            x, y, sc, op = self.member_state(m, t)
            p = m["pane"]
            if op <= 0.004:
                p.fade(0)
                continue
            px = int(m["sp"].px * sc)
            if m["drawn"] is None or abs(px - m["drawn"]) >= 2:     # redraw only when the size really changes
                p.clear()
                add(p.img, fade(m["halo"], 0.55), p.w / 2, p.h / 2)
                over(p.img, m["sp"].get(px / m["sp"].px), p.w / 2, p.h / 2)
                m["drawn"] = px
            p.center(x, y)
            p.fade(op)
        self._emblem(t)

    def _emblem(self, t):
        c, p, gp, S = self.c, self.p, self.gp, self.S
        e0 = c["emblem_in"][0]
        m0, m1 = c["merge"]
        if t < e0:
            p.fade(0)
            gp.fade(0)
            return
        out = 1 - ease_in(seg(t, self.duration - 0.5, self.duration))
        if self.hide_from is not None:                               # emblem left for the HUD: glow dies away
            out *= 1 - seg(t, self.hide_from, self.hide_from + 0.35)
        appear = seg(t, e0, e0 + 0.12)
        # ---- glow + rings: static glow drawn once, rings only while they expand
        n = int(c.get("rings", 3))
        rings = [(i, seg(t, m0 + i * 0.22, m0 + i * 0.22 + 0.9)) for i in range(n)]
        active = [(i, f) for i, f in rings if 0 < f < 1]
        if self._glow_base is None or active or self._glow_base == "rings":
            gp.clear()
            gcx = gcy = gp.w / 2
            add(gp.img, self.glow, gcx, gcy)
            add(gp.img, fade(self.core, 0.6), gcx, gcy)
            d = gp.draw()
            for i, f in active:                                      # expanding purple / gold rings
                r = lerp(S * 0.45, gp.w * 0.48, ease_out(f))
                glow_ring(d, gcx, gcy, r, r, self.c1 if i % 2 == 0 else self.c2, self.k(3), (1 - f) * 0.9,
                          core="#FFFFFF" if i == 0 else None)
            self._glow_base = "rings" if active else "static"
        energy = 0.35 + 0.65 * seg(t, m0, m1)                         # glow grows as the team merges in
        g = float(c.get("glow", 0.75)) * energy * (0.9 + 0.1 * math.sin(t * 9))
        gp.fade(min(1.0, g) * appear * out)
        # ---- emblem (front-most): redrawn only when its size or the backing disc changes
        sc = self.scale(t)
        shield = round(0.88 * seg(t, m0 - 0.15, m0 + 0.15) * (1 - seg(t, m1 + 0.15, m1 + 0.6)), 2)
        sa = round(self.sa(t), 2)
        key = (int(S * sc) // 2, shield, sa)
        if key != self._drawn:
            p.clear()
            cx = cy = p.w / 2
            if shield > 0.01:                                         # opaque-ish disc: merging logos vanish
                over(p.img, fade(self.backing, shield * sa), cx, cy)
            over(p.img, self.sp.get(sc, 0, sa), cx, cy)
            self._drawn = key
        p.fade(appear * (1 - ease_in(seg(t, self.duration - 0.5, self.duration))))

    def sprite_at(self, t):
        return self.cx, self.cy, self.S * self.scale(t), 0.0


class Docker:
    """The 'pop and fly home' finish shared by every agent: the logo pops at the sprite's position, flies on a
    soft arc into the HUD logo spot (wherever the user dragged it), shrinking/un-spinning on the way, flashes a
    ring on arrival, holds a moment while the HUD's own logo appears underneath (on_arrive), then vanishes."""

    def __init__(self, stage: Stage, eff: Effect, agent: str, t0: float, target, cfg: dict, art: str,
                 exit_to=None):
        self.st, self.t0, self.cfg = stage, t0, cfg
        k = stage.k
        self.x0, self.y0, self.px0, self.a0 = eff.sprite_at(t0)
        self.exit_to = exit_to
        if exit_to is None:
            self.x1, self.y1, self.px1 = target
            self.flight = float(cfg.get("flight", 0.55))
            self.arc = k(cfg.get("arc", 70))
        else:
            self.x1, self.y1, self.px1 = self.exit_point(stage, self.x0, self.y0, self.px0, exit_to, cfg)
            self.flight = float(cfg.get("exit_flight", 0.6))
            self.arc = 0 if exit_to == "vanish" else k(cfg.get("exit_arc", 40))
        self.settle = float(cfg.get("settle", 0.22))
        big = int(max(self.px0, self.px1) * 1.25)
        self.logo = stage.sprite(art, max(self.px0, self.px1) / stage.s, agent=agent)
        self.from_art = eff.sp if getattr(eff, "sp", None) is not None and eff.c.get("sprite") != art else None
        self.p = stage.pane(big * 1.5, big * 1.5)
        self.ring = None
        if exit_to is None:
            self.ring = stage.pane(self.px1 * 2.6, self.px1 * 2.6)
            self.ring.center(self.x1, self.y1)
        c1 = (eff.c1 if getattr(eff, "err", False) else None) or eff.c.get("colors", ("#8B5CF6",))[0]
        self.color = c1
        self.glow = radial(big * 1.4, c1, 1.7)
        self.spark = radial(k(12), c1, 1.0)
        self.trail = [(stage.rng.uniform(-1, 1), stage.rng.random()) for _ in range(10)]
        self.arrived = False

    def _sparks(self, u):
        """A few embers trailing behind the flying logo (drawn into its own pane, so no extra window)."""
        dx, dy = self.x1 - self.x0, self.y1 - self.y0
        n = math.hypot(dx, dy)
        if n < 1 or not 0 < u < 1:
            return
        p, px = self.p, max(8, self.px0)
        for i, (side, ph) in enumerate(self.trail):
            v = (ph + u * 3) % 1.0
            back, off = px * (0.3 + 0.5 * v), px * side * (0.3 + 0.3 * v)
            add(p.img, fade(self.spark, (1 - v) * math.sin(math.pi * u)),
                p.w / 2 - dx / n * back - dy / n * off, p.h / 2 - dy / n * back + dx / n * off)

    @staticmethod
    def exit_point(stage, x0, y0, px0, exit_to, cfg):
        """(x, y, px) the logo heads for: fully off-screen in the agent's direction, or 'vanish' in place."""
        if exit_to == "vanish":
            return x0, y0, max(8, int(px0 * 0.15))
        fx, fy = exit_to
        x, y, px = fx * stage.W, fy * stage.H, max(8, int(px0 * float(cfg.get("exit_scale", 0.7))))
        m = px * 0.9                                               # far enough that no glow is left on screen
        x = min(x, -m) if fx < 0 else max(x, stage.W + m) if fx > 1 else x
        y = min(y, -m) if fy < 0 else max(y, stage.H + m) if fy > 1 else y
        return x, y, px

    def frame(self, t) -> bool:
        """Returns True when completely finished."""
        if self.exit_to is not None:
            return self._exit_frame(t)
        u = seg(t, self.t0, self.t0 + self.flight)
        e = ease_in_out(u)
        pop = 1 + float(self.cfg.get("pop", 0.12)) * math.sin(math.pi * min(1.0, u * 2.5))  # little pop first
        x = lerp(self.x0, self.x1, e)
        y = lerp(self.y0, self.y1, e) - math.sin(math.pi * u) * self.arc
        px = lerp(self.px0, self.px1, e) * (pop if u < 0.4 else 1.0)
        ang = self.a0 * (1 - e)
        p = self.p
        p.clear()
        add(p.img, fade(self.glow, 0.55 * (1 - u) + 0.1), p.w / 2, p.h / 2)
        self._sparks(u)
        mix = seg(u, 0.15, 0.75) if self.from_art is not None else 1.0
        if mix < 1:                                                  # effect art morphs into the HUD logo art
            over(p.img, self.from_art.get(px / self.from_art.px, ang, 1 - mix), p.w / 2, p.h / 2)
        over(p.img, self.logo.get(px / self.logo.px, ang, mix), p.w / 2, p.h / 2)
        p.center(x, y)
        end = self.t0 + self.flight
        p.fade(seg(t, self.t0, self.t0 + 0.06) * (1 - seg(t, end + self.settle, end + self.settle + 0.12)))
        r = self.ring
        v = seg(t, end, end + 0.32)
        if 0 < v < 1:
            r.clear()
            rr = lerp(self.px1 * 0.5, r.w * 0.47, ease_out(v))
            glow_ring(r.draw(), r.w / 2, r.h / 2, rr, rr, self.color, self.st.k(2.5), 1 - v, core="#FFFFFF")
            r.fade(1)
        else:
            r.fade(0)
        if u >= 1:
            self.arrived = True
        return t >= end + self.settle + 0.12 and v >= 1

    def _exit_frame(self, t) -> bool:
        """Pop, then accelerate away off-screen (or shrink + fade in place); 'arrived' = gone."""
        u = seg(t, self.t0, self.t0 + self.flight)
        e = ease_in(u)                                              # speeds up as it leaves
        pop = 1 + float(self.cfg.get("pop", 0.12)) * math.sin(math.pi * min(1.0, u * 2.5))
        x = lerp(self.x0, self.x1, e)
        y = lerp(self.y0, self.y1, e) - math.sin(math.pi * u) * self.arc
        px = lerp(self.px0, self.px1, e) * (pop if u < 0.4 else 1.0)
        ang = self.a0 * (1 - e)
        p = self.p
        p.clear()
        add(p.img, fade(self.glow, 0.55 * (1 - u) + 0.1), p.w / 2, p.h / 2)
        self._sparks(u)
        mix = seg(u, 0.15, 0.75) if self.from_art is not None else 1.0
        if mix < 1:
            over(p.img, self.from_art.get(px / self.from_art.px, ang, 1 - mix), p.w / 2, p.h / 2)
        over(p.img, self.logo.get(px / self.logo.px, ang, mix), p.w / 2, p.h / 2)
        p.center(x, y)
        gone = 0.55 if self.exit_to == "vanish" else 0.85
        p.fade(seg(t, self.t0, self.t0 + 0.06) * (1 - seg(u, gone, 1.0)))
        if u >= 1:
            self.arrived = True
            p.fade(0)
        return u >= 1


EFFECTS = {"avengers": AvengersFx, "iron_man": IronManFx, "thor": ThorFx, "spider_man": SpiderManFx,
           "vision": VisionFx, "strange": StrangeFx, "hulk": HulkFx, "jarvis": JarvisFx, "captain": CaptainFx,
           "doom": DoomFx, "assemble": AssembleFx}


def make_effect(agent, stage, config=None, **kw) -> Effect:
    cfg = (config or EFFECT_CONFIG)["agents"][agent]
    return EFFECTS[agent](stage, cfg, **kw)


def render_frames(agent, display, times, config=None, dock_target=None, **kw):
    """Synchronous render (tests / previews): yields after each time t; panes are freed at the end.
    dock_target=(cx, cy, px) also renders the pop-and-fly-home finish (eff.docker)."""
    cfg = config or EFFECT_CONFIG
    stage = Stage(display, random.Random(7))
    eff = make_effect(agent, stage, cfg, **kw)
    eff.docker = None
    try:
        eff.setup()
        for t in times:
            if dock_target and eff.docker is None and t >= eff.dock_at:
                dcfg = cfg.get("dock", {})
                eff.docker = Docker(stage, eff, getattr(eff, "dock_agent", agent), t, dock_target,
                                    dcfg, cfg.get("logo_art", {}).get(agent, agent),
                                    exit_to=dcfg.get("exits", {}).get(agent))
                eff.hide_from = t
            if not eff.done(t):
                eff.frame(t)
            if eff.docker is not None:
                eff.docker.frame(t)
            stage.flush()
            yield t, eff
    finally:
        stage.dispose()


# ===================================================================================================== player
def fullscreen_app() -> bool:
    """True while a full-screen app, game or presentation is in front (Windows' own 'do not disturb' answer)."""
    try:
        import ctypes
        state = ctypes.c_int()
        return ctypes.windll.shell32.SHQueryUserNotificationState(ctypes.byref(state)) == 0 and state.value in (2, 3, 4)
    except Exception:
        return False


class EffectPlayer:
    """Non-blocking dispatcher. play()/hold()/release()/cancel() return immediately from any thread.

    * newest play() wins (the running effect is cut), except while a Doom hold is up - the delete confirmation
      border is never covered by another effect;
    * play(..., alert=True) or error=True is news, not a new command: it waits until the running effect has finished;
    * hold('doom') stays until release() / cancel() / max_hold_sec;
    * the worker thread (and its display) start lazily on first use and sleep with 0 % CPU between effects.
    """

    def __init__(self, display_factory=None, config: dict | None = None, enabled: bool | None = None,
                 clock=time.perf_counter, dock_target=None, on_docked=None, theme=None):
        self.cfg = config or EFFECT_CONFIG
        # theme: voice.tts_profiles.ThemeCue (or a fake in tests); None = built from config on first use
        self.theme = theme
        self.enabled = self.cfg.get("enabled", True) if enabled is None else enabled
        self._factory = display_factory or Win32Display
        self._clock = clock
        # dock_target: None = no docking; "default" = top-right per config; callable -> (cx, cy, px) on screen
        # (the HUD's live logo spot, so the flight follows wherever the user dragged it)
        self.dock_target = dock_target
        self._quiet = fullscreen_app if display_factory is None else (lambda: False)
        self._last: dict = {}                  # agent -> time of its last effect
        self._lines, self._final = (), False   # text in Doom's magic box
        self.sound = True                      # False = agents muted: no entrance theme
        self.on_docked = on_docked             # called (from the effects thread) when the logo lands
        self._cv = threading.Condition()
        self._req = self._next = None          # _next: news waiting for the running effect to end
        self._cancel = self._release = self._closed = False
        self._holding = False
        self.current: str | None = None
        self.history: list[tuple] = []
        self.errors: list[str] = []
        self._idle = threading.Event()
        self._idle.set()
        self._thread: threading.Thread | None = None

    # ---------------------------------------------------------------- public, thread-safe
    def play(self, agent, **kw) -> bool:
        return self._request("play", agent, kw)

    def hold(self, agent="doom", **kw) -> bool:
        return self._request("hold", agent, kw)

    def release(self) -> None:
        with self._cv:
            if self._req and self._req[0] == "hold":
                self._req = None
            self._release = True
            self._cv.notify_all()

    def cancel(self) -> None:
        with self._cv:
            self._req = self._next = None
            self._cancel = True
            self._cv.notify_all()
        self._stop_theme()

    def note(self, text: str | None, final: bool = False) -> None:
        """Add a line to Doom's magic box (None = empty it). final = the work is finished."""
        text = " ".join(str(text or "").split())
        self._lines, self._final = ((*self._lines, text)[-4:] if text else ()), final

    def set_sound(self, on: bool) -> None:
        self.sound = on
        if not on:
            self._stop_theme()

    @property
    def busy(self) -> bool:
        return not self._idle.is_set()

    def wait_idle(self, timeout=None) -> bool:
        return self._idle.wait(timeout)

    def close(self, timeout=2.0) -> None:
        with self._cv:
            self._closed = True
            self._cancel = True
            self._cv.notify_all()
        self._stop_theme()
        if self._thread:
            self._thread.join(timeout)

    # ---------------------------------------------------------------- internals
    def _request(self, kind, agent, kw) -> bool:
        name = resolve_agent(agent)
        if not self.enabled or name is None or self._closed:
            return False
        if kind == "play" and self._quiet():     # video / game / slideshow: only the small HUD logo
            return False
        with self._cv:
            if self._holding and kind == "play":
                return False                               # never cover the Doom delete warning
            if kind == "play" and (kw.get("alert") or kw.get("error")) and not self._idle.is_set():
                self._next = (kind, name, dict(kw))
                return True
            self._req, self._next = (kind, name, dict(kw)), None
            self._cancel = True                            # cut whatever is running now
            self._idle.clear()
            if self._thread is None:
                self._thread = threading.Thread(target=self._run, name="effects", daemon=True)
                self._thread.start()
            self._cv.notify_all()
        return True

    def _run(self):
        display = None
        try:
            while True:
                with self._cv:
                    if self._req is None:
                        self._req, self._next = self._next, None
                    while self._req is None and not self._closed:
                        self._idle.set()
                        self._cv.wait()
                    if self._closed:
                        return
                    req, self._req = self._req, None
                    self._cancel = self._release = False
                    self._holding = req[0] == "hold"
                if display is None:
                    try:
                        display = self._factory()
                    except Exception as e:                 # no desktop (service / test box) -> effects off
                        self.errors.append(f"display: {e}")
                        self.enabled = False
                        with self._cv:
                            self._req, self._next, self._holding = None, None, False
                        continue
                self._play_one(display, req)
        finally:
            with self._cv:
                self._holding = False
                self.current = None
            self._idle.set()
            if display is not None:
                try:
                    display.close()
                except Exception:
                    pass

    def _play_one(self, display, req):
        kind, name, kw = req
        self.current = name
        self.history.append((kind, name, kw))
        del self.history[:-50]
        stage = Stage(display)
        fps = max(5, int(self.cfg.get("fps", 30)))
        speed = float(self.cfg.get("time_scale", 1.0)) or 1.0
        max_hold = float(self.cfg.get("max_hold_sec", 180))
        now = self._clock()
        if kind == "play" and not kw and name not in ("doom", "assemble"):
            if now - self._last.get(name, -1e9) < float(self.cfg.get("repeat_sec", 60)):
                speed *= float(self.cfg.get("repeat_speed", 1.0))
            self._last[name] = now
        dcfg = self.cfg.get("dock", {})
        can_dock = kind == "play" and self.dock_target is not None and dcfg.get("enabled", True)
        docker, landed = None, False
        try:
            if name == "doom":
                kw = {**kw, "_note": lambda: (self._lines, self._final)}
            eff = make_effect(name, stage, self.cfg, **({**kw, "_held": True} if kind == "hold" else kw))
            eff.setup()
            t0 = self._clock()
            if kind == "play" and name == "avengers" and not kw.get("error"):
                self._start_theme()                                        # in sync with the centre glow
            elif kind == "play" and name == "assemble" and eff.c.get("theme", True):
                self._start_theme(force=True)                              # explicit call: cooldown bypassed
            n = 0
            while True:
                t = (self._clock() - t0) * speed
                with self._cv:
                    if self._cancel or self._closed:
                        break
                    if kind == "hold" and (self._release or t > max_hold):
                        break
                main_done = kind != "hold" and eff.done(t)
                if can_dock and docker is None and t >= eff.dock_at:
                    exit_to = dcfg.get("exits", {}).get(name)
                    target = None if exit_to is not None else self._target(stage, dcfg)
                    if target or exit_to is not None:
                        art = self.cfg.get("logo_art", {}).get(name, name)
                        docker = Docker(stage, eff, getattr(eff, "dock_agent", name), t, target, dcfg, art,
                                        exit_to=exit_to)
                        eff.hide_from = t
                    else:
                        can_dock = False
                if main_done and docker is None:
                    break
                if not main_done:
                    eff.frame(t)
                if docker is not None:
                    finished = docker.frame(t)
                    if docker.arrived and not landed:
                        landed = True
                        self._landed(getattr(eff, "dock_agent", name))
                    if finished and main_done:
                        break
                stage.flush()
                n += 1
                held_still = kind == "hold" and t > getattr(eff, "fade_in", 0)
                step = 1.0 / (fps / 2 if held_still else fps)              # 15 FPS while just pulsing
                wait = t0 + n * step / speed - self._clock()
                if wait < -0.25:                                           # fell behind: resync, drop frames
                    n = int((self._clock() - t0) * speed / step)
                    wait = 0
                with self._cv:
                    if not (self._cancel or self._closed or (kind == "hold" and self._release)):
                        self._cv.wait(max(0.0, wait))
        except Exception as e:                                             # an effect must never take anything down
            self.errors.append(f"{name}: {type(e).__name__}: {e}")
            del self.errors[:-20]
        finally:
            stage.dispose()                                                # hide + free windows, DIBs, sprites
            with self._cv:
                self._holding = False
            self.current = None

    # ---------------------------------------------------------------- theme audio
    def _start_theme(self, force: bool = False) -> bool:
        if not self.sound:
            return False
        try:
            if self.theme is None:
                from voice.tts_profiles import ThemeCue, theme_file
                c = self.cfg
                self.theme = ThemeCue(theme_file(name=c.get("theme")), c.get("theme_volume", 0.7),
                                      c.get("theme_cooldown_sec", 30), c.get("theme_max_sec", 4.0))
            return bool(self.theme.trigger(force=True) if force else self.theme.trigger())
        except Exception as e:                                             # sound must never break an effect
            self.errors.append(f"theme: {type(e).__name__}: {e}")
            return False

    def _stop_theme(self) -> None:
        if self.theme is not None:
            try:
                self.theme.stop()
            except Exception:
                pass

    def _target(self, stage, dcfg):
        try:
            if callable(self.dock_target):
                tgt = self.dock_target()
            else:                                                          # "default": top-right corner
                x, y, size = dcfg.get("default_target", (-68, 68, 64))
                tgt = (stage.W + stage.k(x), stage.k(y), stage.k(size))
            if not tgt:
                return None
            cx, cy, px = tgt
            return (clamp(cx, 0, stage.W), clamp(cy, 0, stage.H), max(8, int(px)))
        except Exception as e:
            self.errors.append(f"dock target: {e}")
            return None

    def _landed(self, name):
        if self.on_docked:
            try:
                self.on_docked(name)
            except Exception as e:
                self.errors.append(f"on_docked: {e}")


# ===================================================================================================== demo
def demo(which="all", shot_dir: str | None = None, gap: float = 0.25, doom_hold: float = 2.5) -> int:
    """`python main.py effect-demo <agent|all> [--shot DIR]` - plays on the real desktop; optional stills."""
    names = list(AGENTS) + ["assemble"] if which in ("all", "", None) else [resolve_agent(which)]
    if None in names:
        print(f"Unknown agent '{which}'. Choose one of: {', '.join(AGENTS)}, assemble or 'all'.")
        return 2
    if shot_dir:
        out = Path(shot_dir)
        out.mkdir(parents=True, exist_ok=True)
        for n in names:
            disp = MemoryDisplay()
            Effect_ = EFFECTS[n]
            dur = EFFECT_CONFIG["agents"][n].get("duration", 1.2)
            ts = [0.35, 0.7, 1.0] if Effect_.persistent else [dur * 0.25, dur * 0.5, dur * 0.75]
            frames = []
            for t, _ in render_frames(n, disp, ts):
                frames.append(disp.snapshot().resize((disp.W // 3, disp.H // 3), _Image().LANCZOS))
            sheet = _Image().new("RGB", (disp.W // 3 * len(frames), disp.H // 3))
            for i, f in enumerate(frames):
                sheet.paste(f, (i * disp.W // 3, 0))
            sheet.save(out / f"fx_{n}.png")
        print(f"Saved stills to {out}")
    player = EffectPlayer(dock_target="default")       # no HUD here: the emblem flies to the top-right corner
    t_all = time.perf_counter()
    cpu0 = time.process_time()
    for n in names:
        print(f"  > {n}")
        if n == "doom":
            player.hold("doom")
            time.sleep(doom_hold)
            player.release()
        else:
            player.play(n)
            time.sleep(0.05)
        player.wait_idle(10)
        time.sleep(gap)
    wall = time.perf_counter() - t_all
    cpu = time.process_time() - cpu0
    player.close()
    for e in player.errors:
        print(f"  ! {e}")
    print(f"Effects demo done: {len(names)} effect(s), {wall:.1f}s wall, avg CPU {cpu / max(wall, 1e-6) * 100:.0f}% "
          f"of one core while animating.")
    return 1 if player.errors else 0
