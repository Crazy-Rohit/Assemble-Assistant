"""The delete question: glowing text and two slowly turning molecules - YES (crimson) and NO (emerald).

Each molecule is a real 3D shape (12 atoms, 30 bonds, perspective, front atoms brighter) computed per frame and drawn
into one small pane. The atoms of NO go dark one after the other: all dark = time is up = NO. Pictures and motion
only; clicks and decisions belong to ui/hud.py.
"""
from __future__ import annotations

import math

from .effects import (Swarm, _font, _Image, add, clamp, ease_in, ease_out, fade, glow_line, ink, lerp, over, radial, seg)


def _draw(im):
    from PIL import ImageDraw
    return ImageDraw.Draw(im)


RADIUS = 66                        # logical px
OUT_SEC = 0.45
_G = (1 + 5 ** 0.5) / 2
ATOMS = [tuple(c / math.hypot(1, _G) for c in p) for a in (-1, 1) for b in (-_G, _G)
         for p in ((0, a, b), (a, b, 0), (b, 0, a))]
BONDS = [(i, j) for i in range(12) for j in range(i) if math.dist(ATOMS[i], ATOMS[j]) < 1.1]


def wrap(text, font, width, rows):
    out, line = [], ""
    for word in text.split():
        while font.getlength(word) > width and len(word) > 4:                # a long path is shortened, never cut off
            word = word[:-4].rstrip(".") + "..."
        if line and font.getlength(f"{line} {word}") > width:
            out.append(line)
            line = word
        else:
            line = f"{line} {word}".strip()
    out.append(line)
    if len(out) > rows:
        out = out[:rows]
        out[-1] = out[-1].rstrip(".") + "..."
    return out


class Molecule:
    def __init__(self, stage, label, color, x, y, phase):
        self.st, self.label, self.color, self.x, self.y = stage, label, color, x, y
        k, self.R, self.hot, self.angle, self.t = stage.k, stage.k(RADIUS), 0.0, phase, 0.0
        self.want, self.lit = False, 12
        self.p = stage.pane(self.R * 3.3, self.R * 3.3)
        self.balls = []                                                      # atoms: far -> near
        for i in range(6):
            px = k(11 + 3.4 * i)
            pair = []
            for col, core in ((color, "#FFFFFF"), ("#334155", "#64748B")):
                im = _Image().new("RGBA", (px, px), (0, 0, 0, 0))
                add(im, fade(radial(px, col, 0.8), 0.55 + 0.09 * i), px / 2, px / 2)
                add(im, fade(radial(px * 0.55, core, 0.9), 0.5 + 0.1 * i), px / 2, px / 2)
                pair.append(im)
            self.balls.append(pair)
        aura = radial(self.R * 2.9, color, 1.6)
        self.auras = [fade(aura, 0.36 + 0.06 * i) for i in range(5)]         # brighter while hovered
        dark = fade(radial(self.R * 1.75, "#05080A", 0.55), 0.8)             # dark heart: the label stays readable
        for im in self.auras:
            over(im, dark, im.width / 2, im.height / 2)
        self.names = [self._name(k(25 + i)) for i in range(4)]
        self.inks = [(ink(color, 0.03 * i), ink(color, 0.1 * i)) for i in range(11)]

    def _name(self, size):
        im = _Image().new("RGBA", (self.st.k(90), self.st.k(44)), (0, 0, 0, 0))
        _draw(im).text((im.width / 2, im.height / 2), self.label, font=_font(size), fill=ink("#FFFFFF"), anchor="mm",
                       stroke_width=self.st.k(3), stroke_fill=ink("#05080A", 0.9))
        return im

    def frame(self, t, spread, alpha):
        """spread 1 = whole; more = atoms apart (assembling or breaking up)."""
        dt, self.t = clamp(t - self.t, 0, 0.1), t
        self.hot += (float(self.want) - self.hot) * min(1, dt * 12)
        self.angle += dt * (0.7 + 2.0 * self.hot)
        self.p.center(self.x, self.y + math.sin(t * 1.5 + self.x) * self.st.k(4))
        self.p.fade(alpha)
        if alpha <= 0:
            return
        p, c = self.p, self.p.w / 2
        r = self.R * (1 + 0.12 * self.hot) * spread
        ca, sa, cb, sb = math.cos(self.angle), math.sin(self.angle), math.cos(0.45), math.sin(0.45)
        pts = []
        for x, y, z in ATOMS:
            x, z = x * ca + z * sa, z * ca - x * sa
            y, z = y * cb - z * sb, y * sb + z * cb
            f = 3.4 / (3.4 - z)                                              # perspective
            pts.append((c + x * r * f, c + y * r * f, z))
        p.show(self.auras[int(self.hot * 4 + 0.5)])
        d = p.draw()
        bond = clamp(1.6 - (spread - 1) * 4, 0, 1)
        near = []
        for i, j in BONDS:
            z = (pts[i][2] + pts[j][2]) / 2
            if z > 0.25:
                near.append((i, j, z))
            else:
                self._bond(d, pts[i], pts[j], z, bond)
        order = sorted(range(12), key=lambda i: pts[i][2])
        for i in order:
            if pts[i][2] <= 0:
                self._atom(p, pts[i], i)
        for i, j, z in near:
            self._bond(d, pts[i], pts[j], z, bond * 0.55)
        for i in order:
            if pts[i][2] > 0:
                self._atom(p, pts[i], i)
        over(p.img, self.names[int(self.hot * 3 + 0.5)], c, c)

    def _bond(self, d, a, b, z, alpha):
        soft, line = self.inks[int(clamp(alpha * (0.55 + 0.4 * z)) * 10 + 0.5)]
        xy = (a[0], a[1], b[0], b[1])
        d.line(xy, fill=soft, width=self.st.k(6))
        d.line(xy, fill=line, width=self.st.k(2))

    def _atom(self, p, q, i):
        add(p.img, self.balls[int(clamp((q[2] + 1) / 2) * 5.99)][0 if i < self.lit else 1], q[0], q[1])


class MoleculeAsk:
    def __init__(self, stage, name, question, details=(), danger=True, accent="#10B981", logo=None, center_y=0.42,
                 timeout=30.0):
        st, k = stage, stage.k
        self.st, self.timeout = st, timeout
        self.cx, self.cy = st.W / 2, st.H * center_y
        yes, no = ("#EF2B45" if danger else "#F59E0B"), "#10B981"
        self._text(name, question, details, yes)
        y, gap = self.cy + self.text.h / 2 + k(RADIUS * 1.05), k(125)
        self.atoms = Swarm(st, 16, (yes, no), (12, 17, 23), big=2)
        w = self.link = st.pane(2 * gap - k(RADIUS) * 1.6, k(16))            # the bond between the two molecules
        glow_line(w.draw(), [(0, w.h / 2), (w.w / 2, w.h / 2)], yes, k(1.6), 0.7, core=yes)
        glow_line(w.draw(), [(w.w / 2, w.h / 2), (w.w, w.h / 2)], no, k(1.6), 0.7, core=no)
        w.center(self.cx, y)
        q = self.spark = st.pane(k(26), k(26))
        add(q.img, radial(q.w, "#FFFFFF", 1.3), q.w / 2, q.h / 2)
        q.touch()
        self.spots = {"yes": Molecule(st, "YES", yes, self.cx - gap, y, 0.0),
                      "no": Molecule(st, "NO", no, self.cx + gap, y, 1.3)}
        self.D = k(RADIUS) * 2.3
        self.y, self.t_out, self.picked = y, None, None

    def _text(self, name, question, details, accent):
        st, k = self.st, self.st.k
        big, small, tiny = _font(k(23)), _font(k(14)), _font(k(12))
        rows = wrap(question, big, k(560), 2)
        extra = [wrap(s, small, k(540), 1)[0] for s in details if s]
        h = k(26) + len(rows) * k(32) + len(extra) * k(21)
        p = self.text = st.pane(k(760), h + k(70))
        smoke = radial(256, "#04070A", 0.62).resize((p.w, p.h))              # soft dark haze, no box and no edge
        over(p.img, fade(smoke, 0.93), p.w / 2, p.h / 2)
        d, y = p.draw(), (p.h - h) / 2
        d.text((p.w / 2, y), name, font=tiny, fill=ink("#34D399"), anchor="ma")
        y += k(24)
        for s in rows:
            d.text((p.w / 2, y), s, font=big, fill=ink("#FFFFFF"), anchor="ma", stroke_width=k(2),
                   stroke_fill=ink(accent, 0.55))
            y += k(32)
        for s in extra:
            d.text((p.w / 2, y), s, font=small, fill=ink("#D1FAE5"), anchor="ma")
            y += k(21)

    def hover(self, key, on):
        self.spots[key].want = bool(on)

    def leave(self, t, key=None):
        """key = the chosen molecule (it breaks up into its atoms); None = just fade."""
        if self.t_out is None:
            self.picked, self.t_out = key, t

    def frame(self, t) -> bool:
        """-> True when it has completely gone."""
        k = self.st.k
        out = 0.0 if self.t_out is None else seg(t, self.t_out, self.t_out + OUT_SEC)
        self.text.center(self.cx, self.cy + math.sin(t * 1.2) * k(3) + (1 - ease_out(seg(t, 0, 0.4))) * k(18))
        self.text.fade(seg(t, 0.05, 0.35) * (1 - out))
        if self.t_out is None:
            self.spots["no"].lit = math.ceil(12 * clamp(1 - t / self.timeout))
            self.atoms.ring(t, 0.1, 0.6, self.cx, self.y, k(330), k(90), 1.6)
        for key, m in self.spots.items():
            a = ease_out(seg(t, 0.2, 0.65))
            burst = 0.5 * ease_out(out) if key == self.picked else 0
            m.frame(t, lerp(1.5, 1.0, a) + burst, a * (1 - ease_in(out)))
        u = (t * 0.6) % 2.0
        self.spark.center(self.cx + (self.link.w / 2) * (1 - 2 * abs(1 - u)), self.y)
        for p in (self.link, self.spark):
            p.fade(seg(t, 0.55, 0.8) * (1 - out))
        if self.picked:
            m = self.spots[self.picked]
            self.atoms.burst(t, self.t_out, m.x, m.y, k(210), OUT_SEC, gravity=k(30))
        return out >= 1
