"""Bubbles that pop out of the HUD logo: round options in an arc round it, and one speech bubble beside it.

Pictures only (smooth edges, per-pixel transparency); clicks, typing and decisions belong to ui/hud.py. Nothing is
redrawn once a bubble has popped out."""
from __future__ import annotations

import math

from .effects import _font, _Image, add, ease_back, ease_in, fade, ink, lerp, over, radial, seg, stretch
from .molecule import wrap

SIZE, REACH = 74, 124              # logical px: one option bubble, its distance from the logo
FILL = "#0E1116"
POP, OUT = 0.26, 0.16              # seconds
SS = 3                             # drawn this much bigger, then shrunk: smooth edges


def fan(cx, cy, n, W, H, reach, size):
    """Centres of n bubbles on an arc round the logo, opening towards the middle of the screen, all on-screen.
    First option = the highest (or the leftmost)."""
    near, half = reach + size, size * 0.55
    dx = (cx < near) - (W - cx < near)
    dy = (cy < near) - (H - cy < near)
    if not dx and not dy:
        dy = 1 if cy < H / 2 else -1
    mid = math.atan2(dy, dx)
    for grow in range(40):                                   # squeezed into a corner: a wider arc has more room
        far = reach * (1 + 0.06 * grow)
        out = []
        for i in range(n):
            g = mid + (i - (n - 1) / 2) * size * 1.1 / far
            out.append((min(max(cx + math.cos(g) * far, half), W - half), min(max(cy + math.sin(g) * far, half), H - half)))
        if all(math.dist(a, b) >= size * 1.02 for a, b in zip(out, out[1:])):
            break
    first, last = out[0], out[-1]
    return out[::-1] if (round(first[1]), first[0]) > (round(last[1]), last[0]) else out


def _glyph(d, kind, x, y, r, col):
    """Small line icon centred at (x, y); r = half its size."""
    w = max(2, int(r * 0.22))
    if kind == "mic":
        d.rounded_rectangle((x - r * .34, y - r, x + r * .34, y + r * .25), r * .34, fill=col)
        d.arc((x - r * .68, y - r * .55, x + r * .68, y + r * .62), 0, 180, fill=col, width=w)
        d.line((x, y + r * .6, x, y + r), fill=col, width=w)
    elif kind == "type":
        d.rounded_rectangle((x - r, y - r * .62, x + r, y + r * .62), r * .2, outline=col, width=w)
        for i in (-1, 0, 1):
            d.ellipse((x + i * r * .5 - w * .6, y - r * .28, x + i * r * .5 + w * .6, y - r * .28 + w * 1.2), fill=col)
        d.line((x - r * .45, y + r * .28, x + r * .45, y + r * .28), fill=col, width=w)
    elif kind == "stop":
        d.rounded_rectangle((x - r * .7, y - r * .7, x + r * .7, y + r * .7), r * .18, fill=col)
    elif kind == "info":
        d.ellipse((x - w * .8, y - r, x + w * .8, y - r + w * 1.6), fill=col)
        d.line((x, y - r * .3, x, y + r), fill=col, width=int(w * 1.5))
    elif kind == "send":
        d.polygon((x - r, y - r * .8, x + r, y, x - r, y + r * .8, x - r * .55, y), fill=col)
    elif kind == "exit":
        d.arc((x - r * .85, y - r * .7, x + r * .85, y + r), -55, 235, fill=col, width=w)
        d.line((x, y - r, x, y + r * .05), fill=col, width=w)
    else:                                                    # close / discard
        for s in (-1, 1):
            d.line((x - r * .65, y - s * r * .65, x + r * .65, y + s * r * .65), fill=col, width=w)


class Options:
    """items = [(key, icon, label, colour)] round the logo at (cx, cy); tips = {key: one line shown while the mouse is
    on that bubble}."""

    def __init__(self, stage, cx, cy, items, tips=None):
        k = stage.k
        self.stage, self.tips, self.tip = stage, tips or {}, None
        self.cx, self.cy, self.D, self.t_out = cx, cy, k(SIZE), None
        self.at = fan(cx, cy, len(items), stage.W, stage.H, k(REACH), k(SIZE))
        self.spots, self.parts = {}, []
        for (key, icon, label, col), (x, y) in zip(items, self.at):
            p = stage.pane(self.D * 1.5, self.D * 1.5)
            art = [self._draw(p.w, icon, label, col, hot) for hot in (False, True)]
            p.show(art[0])
            self.spots[key] = (x, y)
            self.parts.append((key, p, art, x, y))

    def _draw(self, px, icon, label, col, hot):
        from PIL import ImageDraw
        n, c, r = px * SS, px * SS / 2, self.D * SS / 2
        im = _Image().new("RGBA", (n, n), (0, 0, 0, 0))
        d = ImageDraw.Draw(im)
        d.ellipse((c - r, c - r, c + r, c + r), fill=ink(col))
        w = r * (0.12 if hot else 0.07)
        d.ellipse((c - r + w, c - r + w, c + r - w, c + r - w), fill=ink(FILL))
        rows = label.split("\n")
        _glyph(d, icon, c, c - r * .38, r * .27, ink(col if hot else "#FFFFFF"))
        for i, row in enumerate(rows):
            d.text((c, c + r * (.22 + .31 * i if len(rows) > 1 else .34)), row, font=_font(int(r * .3)),
                   fill=ink("#FFFFFF" if hot else "#CFD8DC"), anchor="mm")
        out = _Image().new("RGBA", (px, px), (0, 0, 0, 0))
        add(out, fade(radial(px, col, 1.3), 0.9 if hot else 0.45), px / 2, px / 2)
        over(out, stretch(im, px), px / 2, px / 2)
        shine = fade(radial(self.D * .62, "#FFFFFF", 1.6), 0.16)                    # light from above: a bubble, not a disc
        add(out, shine, px / 2, px / 2 - self.D * .24)
        return out

    def hover(self, key, on):
        for name, p, art, _x, _y in self.parts:
            if name == key:
                p.show(art[bool(on)])
        self._say(self.tips.get(key, "") if on else "")

    def _say(self, text):
        """The meaning of the bubble under the mouse, always in one place: below all bubbles (above, if no room)."""
        if self.tip is not None:
            self.tip.fade(0)
        if not text:
            return
        from PIL import ImageDraw
        k, st = self.stage.k, self.stage
        font = _font(k(13))
        w, h = int(font.getlength(text)) + k(28), k(32)
        if self.tip is None:
            widest = max(int(font.getlength(t)) for t in self.tips.values()) + k(30)
            self.tip = st.pane(widest, h)
        im = _Image().new("RGBA", (self.tip.w, self.tip.h), (0, 0, 0, 0))
        x0 = (self.tip.w - w) / 2
        ImageDraw.Draw(im).rounded_rectangle((x0, 0, x0 + w - 1, h - 1), h / 2, fill=ink(FILL), outline=ink("#8B5CF6"),
                                             width=max(1, k(1.5)))
        ImageDraw.Draw(im).text((self.tip.w / 2, h / 2), text, font=font, fill=ink("#ECEFF1"), anchor="mm")
        low = max([y for _, y in self.at] + [self.cy]) + self.D * .5 + k(28)
        high = min([y for _, y in self.at] + [self.cy]) - self.D * .5 - k(28)
        y = low if low + h / 2 < st.H else high
        mid = sum(x for x, _ in self.at) / len(self.at)
        self.tip.show(im)
        self.tip.center(min(max(mid, w / 2 + k(6)), st.W - w / 2 - k(6)), y)
        self.tip.fade(1)

    def leave(self, t):
        self.t_out = self.t_out if self.t_out is not None else t
        self._say("")

    def frame(self, t) -> bool:
        """-> True once everything has gone back into the logo."""
        out = 0.0 if self.t_out is None else ease_in(seg(t, self.t_out, self.t_out + OUT))
        for i, (_key, p, _art, x, y) in enumerate(self.parts):
            u = seg(t, i * 0.03, i * 0.03 + POP)
            f = ease_back(u, 1.3) * (1 - out) if u else 0
            p.center(lerp(self.cx, x, f), lerp(self.cy, y, f))
            p.fade(min(1.0, u * 2) * (1 - out))
        return out >= 1

    def still(self, t) -> bool:
        return self.t_out is None and t > POP + 0.03 * len(self.parts)


class Speech:
    """Rounded speech bubble beside the logo. typing=True leaves room for the entry field: .field = (x, y, w, h)."""

    def __init__(self, stage, cx, cy, logo_r, text, accent, typing=False, note=""):
        from PIL import ImageDraw
        k = stage.k
        self.t_out, self.side = None, -1 if cx > stage.W / 2 else 1
        font, small = _font(k(13)), _font(k(11))
        rows = [r for part in text.split("\n") if part.strip() for r in wrap(part, font, k(280), 5)][:7]
        width = max([font.getlength(r) for r in rows] + [small.getlength(note), k(260) if typing else k(40)])
        lh, pad, tail = k(19), k(16), k(12)
        h = int(len(rows) * lh + (k(32) if typing else 0) + (k(17) if note else 0) + 2 * k(11))
        w = int(width + 2 * pad)
        m = k(14)                                                                     # room for the glow
        p = self.p = stage.pane(w + tail + 2 * m, h + 2 * m)
        x0 = m if self.side < 0 else m + tail
        self.x = cx - logo_r - k(4) - p.w + m if self.side < 0 else cx + logo_r + k(4) - m
        self.y = min(max(cy - p.h / 2, -m + k(4)), stage.H - p.h + m - k(4))
        big = _Image().new("RGBA", (p.w * SS, p.h * SS), (0, 0, 0, 0))
        d, r = ImageDraw.Draw(big), min(h / 2, k(22))
        ty = min(max(cy - self.y, m + r), m + h - r)
        for grow, col in ((0, accent), (-k(1.6), FILL)):
            tip = x0 + w + tail if self.side < 0 else x0 - tail
            base = x0 + w - k(3) if self.side < 0 else x0 + k(3)
            g = -grow
            d.polygon([(v * SS) for v in (tip + self.side * g * 2.2, ty, base, ty - k(8) + g, base, ty + k(8) - g)], fill=ink(col))
            d.rounded_rectangle([v * SS for v in (x0 + g, m + g, x0 + w - g, m + h - g)], (r - g) * SS, fill=ink(col))
        over(p.img, stretch(big, p.w, p.h), p.w / 2, p.h / 2)
        d, y = p.draw(), m + k(11)
        for row in rows:
            d.text((x0 + pad, y), row, font=font, fill=ink("#ECEFF1"))
            y += lh
        self.field = None
        if typing:
            self.field = (int(self.x + x0 + pad), int(self.y + y + k(3)), int(w - 2 * pad), k(25))
            y += k(32)
        if note:
            d.text((x0 + pad, y + k(2)), note, font=small, fill=ink("#90A4AE"))
        self.box = (int(self.x + x0), int(self.y + m), w, h)

    def leave(self, t):
        self.t_out = self.t_out if self.t_out is not None else t

    def frame(self, t) -> bool:
        u = seg(t, 0, 0.16)
        out = 0.0 if self.t_out is None else seg(t, self.t_out, self.t_out + OUT)
        self.p.place(self.x - self.side * (1 - u) * 14, self.y)
        self.p.fade(u * (1 - out))
        return out >= 1

    def still(self, t) -> bool:
        return self.t_out is None and t > 0.2
