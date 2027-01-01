"""The info card: a pane of frosted glass beside the HUD logo with an answer to read (Jarvis: storage, files, apps).

Pictures and click spots only; the window for the mouse, timers and decisions belong to ui/hud.py. The glass is one
picture of the screen behind the card, blurred and darkened just enough to read white text on it. It is taken when the
card opens, stays in memory and is gone with the card. Nothing is redrawn while the card just stands there.

card = {"title", "headline", "sub", "meter": 0..1, "meter_text", "rows": [{"name", "note", "value", "bar": 0..1}],
        "kind": "rows" | "text" | "agenda", "foot", "report": bool, "busy": bool, "ask": bool,
        "buttons": [(key, label, icon[, command])], "stay": seconds, "remind": bool, "data"}        (all but title optional)
agenda rows: {"time", "name", "value", "state": next | open | done | missed | cancelled}"""
from __future__ import annotations

from .effects import _Image, ease_in, ease_out, over, seg

W, PAD, RADIUS, SHADOW = 460, 22, 18, 26        # logical px
SHOWN = {"bar": 8, "file": 8, "plain": 8, "text": 13, "agenda": 9}
ROW = {"bar": 30, "file": 42, "plain": 30, "text": 20, "agenda": 34}
OPEN, OUT, GROW, SHEEN = 0.24, 0.16, 0.55, 0.8  # seconds
TEXT, SOFT, INK = (245, 247, 250), (196, 204, 214), (14, 17, 24)
ICONS = {"close": "\uE8BB", "pin": "\uE718", "pinned": "\uE841", "stop": "\uE71A", "copy": "\uE8C8", "report": "\uE8A5", "done": "\uE73E",
         "later": "\uE823", "cancelled": "\uE711"}
_FONTS: dict = {}


def font(px, weight="", text=""):
    """weight: '' | semi | icon | mono. Hindi letters come from Nirmala UI, which Segoe UI does not have."""
    from PIL import ImageFont
    hindi = weight != "icon" and any("\u0900" <= ch <= "\u097F" for ch in text)
    files = ("Nirmala.ttc", "Nirmala.ttf") if hindi else {
        "semi": ("seguisb.ttf",), "icon": ("SegoeIcons.ttf", "segmdl2.ttf"), "mono": ("consola.ttf",)}.get(weight, ("segoeui.ttf",))
    key = (files, int(px))
    if key not in _FONTS:
        for f in (*files, "segoeui.ttf"):
            try:
                _FONTS[key] = ImageFont.truetype(f, int(px))
                break
            except OSError:
                continue
        else:
            _FONTS[key] = ImageFont.load_default(int(px))
    return _FONTS[key]


def fit(text, f, width, middle=False):
    """Shortens text to `width` px with '…'; middle=True keeps both ends (file names keep their ending)."""
    text = " ".join(str(text).split()) if not middle else str(text)
    if f.getlength(text) <= width:
        return text
    lo, hi = 0, len(text)
    while lo < hi:
        n = (lo + hi + 1) // 2
        cut = text[:n - n // 3] + "…" + text[len(text) - n // 3:] if middle else text[:n].rstrip() + "…"
        lo, hi = (n, hi) if f.getlength(cut) <= width else (lo, n - 1)
    return text[:lo - lo // 3] + "…" + text[len(text) - lo // 3:] if middle else text[:lo].rstrip() + "…"


def frost(shot, w, h, accent=(249, 115, 22)):
    """Screen picture -> frosted glass (RGB). Bright or busy screens get a darker tint, so text always stays readable."""
    from PIL import ImageEnhance, ImageFilter
    Image = _Image()
    if shot is None:
        g = Image.new("RGB", (w, h), (30, 34, 44))
    else:
        small = shot.convert("RGB").resize((max(2, w // 8), max(2, h // 8)), Image.BOX).filter(ImageFilter.GaussianBlur(3))
        g = ImageEnhance.Color(small).enhance(1.35).resize((w, h), Image.BICUBIC)
    bright = sorted(g.convert("L").resize((16, 16), Image.BOX).tobytes())[243]
    a = min(0.84, max(0.58, (bright - 62) / max(1, bright - 20)))
    g = Image.blend(g, Image.new("RGB", (w, h), INK), a)
    light = Image.linear_gradient("L").resize((w, h)).point([int(20 * max(0, 1 - v / 120)) for v in range(256)])
    g.paste((255, 255, 255), (0, 0), light)                                         # light from above
    spot = Image.radial_gradient("L").resize((w, w)).point([int(44 * max(0.0, 1 - v / 178) ** 1.5) for v in range(256)])
    g.paste(accent, (int(w * .45), int(-w * .6)), spot)                             # the agent's colour, very soft
    g.paste((56, 189, 248), (int(-w * .55), int(h - w * .45)), spot.point([v * 2 // 3 for v in range(256)]))
    return g


class Card:
    """spots = {key: (x0, y0, x1, y1)} on screen; keys: close pin report copy stop, ('row', index)."""

    def __init__(self, stage, card, cx, cy, grab=None, accent="#FB923C", logo=None, old=None):
        k = self.k = stage.k
        self.stage, self.card, self.logo = stage, card, logo
        self.acc = tuple(int(accent[i:i + 2], 16) for i in (1, 3, 5))
        rows = card.get("rows") or []
        self.kind = card["kind"] if card.get("kind") in ("text", "agenda") else "bar" if any(r.get("bar") is not None for r in rows) else \
            "file" if any(r.get("note") for r in rows) else "plain"
        self.top, self.hot, self.pinned, self.t_out = 0, None, bool(old.pinned if old else card.get("_pinned")), None
        self.w, self.h = k(W), self._layout()
        # below the logo when it sits in the upper half of the screen, else above it; always completely on the screen
        gap, edge = k(62), k(10)
        self.x = int(min(max(cx + k(40) - self.w if cx > stage.W / 2 else cx - k(40), edge), stage.W - self.w - edge))
        down = cy < stage.H / 2
        self.y = int(min(max(cy + gap if down else cy - gap - self.h, edge), max(edge, stage.H - self.h - edge)))
        self.fresh = old is None
        if old is None or old.area[0] != self.x:
            y0, y1 = (self.y, stage.H) if down else (0, self.y + self.h)            # room for a taller card later
            try:
                shot = grab((self.x, y0, self.x + self.w, y1)) if grab else None
            except Exception:
                shot = None                                                        # plain dark glass
            self.area, self.shot = (self.x, y0), shot
        else:
            self.area, self.shot = old.area, old.shot
        part = None
        if self.shot is not None:
            o = self.y - self.area[1]
            part = self.shot.crop((0, o, self.w, o + self.h)) if 0 <= o and o + self.h <= self.shot.size[1] else self.shot
        self.glass = frost(part, self.w, self.h, self.acc)
        m = self.m = k(SHADOW)
        self.p = stage.pane(self.w + 2 * m, self.h + 2 * m)
        self._edges()
        self.lamp = self._light_pane() if card.get("busy") else None
        self.still_img = self.full_img = None
        self.compose()

    # ------------------------------------------------------------------ sizes
    def _layout(self):
        c, k = self.card, self.k
        y = 58                                                                      # below the title line
        self.at = {}
        for part, size in (("headline", 36), ("sub", 22), ("meter", 30)):
            if c.get(part) is not None and c.get(part) != "":
                self.at[part] = k(y)
                y += size
        rows = c.get("rows") or []
        self.n = min(len(rows), SHOWN[self.kind])
        if self.n:
            y += 10
            self.at["rows"] = k(y)
            y += self.n * ROW[self.kind]
        if c.get("busy"):
            self.at["busy"] = k(y + 8)
            y += 22
        self.at["foot"] = k(y + 14)
        y += 14 + (34 if self._buttons() else 18 if c.get("foot") or len(rows) > self.n else 0)
        return k(y + 18)

    def _buttons(self):
        """[(key, label, icon)]"""
        c = self.card
        return [("stop", "Stop", "stop")] if c.get("busy") else [b[:3] for b in c.get("buttons", [])] + \
            ([("report", "Open report", "report")] if c.get("report") else []) + \
            ([("copy", "Copy", "copy")] if c.get("rows") and not c.get("ask") and not c.get("remind") else [])

    def _edges(self):
        """Shape of the card, its soft shadow and the thin light line along the glass edge (all drawn once)."""
        from PIL import ImageDraw, ImageFilter
        Image, k, m, n = _Image(), self.k, self.m, 4
        big = Image.new("L", (self.w * n, self.h * n), 0)
        ImageDraw.Draw(big).rounded_rectangle((0, 0, self.w * n - 1, self.h * n - 1), k(RADIUS) * n, fill=255)
        self.shape = big.resize((self.w, self.h), Image.LANCZOS)
        ring = Image.new("L", big.size, 0)
        t = max(n, int(k(1.2) * n))
        ImageDraw.Draw(ring).rounded_rectangle((0, 0, self.w * n - 1, self.h * n - 1), k(RADIUS) * n, outline=255, width=t)
        grad = Image.linear_gradient("L").resize((self.w, self.h)).point([int(118 - 84 * v / 255) for v in range(256)])
        from PIL import ImageChops
        self.ring = ImageChops.multiply(ring.resize((self.w, self.h), Image.LANCZOS), grad)
        sh = Image.new("L", ((self.w + 2 * m) // 4, (self.h + 2 * m) // 4), 0)
        ImageDraw.Draw(sh).rounded_rectangle((m // 4, m // 4 + k(5) // 4, (m + self.w) // 4, (m + self.h) // 4 + k(5) // 4),
                                             k(RADIUS) // 4, fill=150)
        self.shadow = sh.filter(ImageFilter.GaussianBlur(m / 11)).resize((self.w + 2 * m, self.h + 2 * m), Image.BICUBIC)

    # ------------------------------------------------------------------ drawing
    def _round(self, im, box, r, fill, alpha=255, glow=False):
        """Smooth rounded box on an RGB picture; fill = colour or (left colour, right colour)."""
        from PIL import ImageDraw
        Image, n = _Image(), 4
        x0, y0, x1, y1 = (int(v) for v in box)
        w, h = x1 - x0, y1 - y0
        if w < 1 or h < 1:
            return
        mask = Image.new("L", (w * n, h * n), 0)
        ImageDraw.Draw(mask).rounded_rectangle((0, 0, w * n - 1, h * n - 1), min(r, w / 2, h / 2) * n, fill=alpha)
        mask = mask.resize((w, h), Image.LANCZOS)
        if glow:
            from PIL import ImageFilter
            g = h
            soft = Image.new("L", (w + 2 * g, h + 2 * g), 0)
            soft.paste(mask, (g, g))
            soft = soft.filter(ImageFilter.GaussianBlur(h * .55)).point([v * 2 // 5 for v in range(256)])
            im.paste(fill[1] if isinstance(fill[0], tuple) else fill, (x0 - g, y0 - g), soft)
        if isinstance(fill[0], tuple):
            a, b = fill
            ramp = Image.linear_gradient("L").rotate(90).resize((w, h))             # 0 left -> 255 right
            fill = Image.composite(Image.new("RGB", (w, h), b), Image.new("RGB", (w, h), a), ramp)
            im.paste(fill, (x0, y0), mask)
        else:
            im.paste(fill, (x0, y0), mask)

    def compose(self):
        """Draws the whole card: once without its bars, once with (they grow from one to the other)."""
        from PIL import ImageDraw
        c, k, w, pad = self.card, self.k, self.w, self.k(PAD)
        im, self.spots, self.bars = self.glass.copy(), {}, []
        d = ImageDraw.Draw(im)
        tx = pad
        if self.logo is not None:
            size = k(26)
            lg = self.logo.resize((size, size), _Image().LANCZOS)
            im.paste(lg.convert("RGB"), (pad - k(2), k(17)), lg.getchannel("A"))
            tx += size + k(8)
        f = font(k(14), "semi", c["title"])
        d.text((tx, k(30)), fit(c["title"], f, w - tx - k(90)), font=f, fill=TEXT, anchor="lm")
        for key, x in (("close", w - pad - k(9)), ("pin", w - pad - k(41))):
            s = k(15)
            box = (x - s, k(30) - s, x + s, k(30) + s)
            if self.hot == key or (key == "pin" and self.pinned):
                self._round(im, box, k(7), self.acc if key == "pin" and self.pinned else (255, 255, 255),
                            90 if key == "pin" and self.pinned else 40)
            d.text((x, k(30)), ICONS["pinned" if key == "pin" and self.pinned else key], font=font(k(12), "icon"),
                   fill=TEXT if self.hot == key or self.pinned else SOFT, anchor="mm")
            self._spot(key, box)
        if "headline" in self.at:
            f = font(k(23), "semi", c["headline"])
            if f.getlength(c["headline"]) > w - 2 * pad:
                f = font(k(17), "semi", c["headline"])
            d.text((pad, self.at["headline"] + k(16)), fit(c["headline"], f, w - 2 * pad), font=f, fill=TEXT, anchor="lm")
        if "sub" in self.at:
            f = font(k(13), "", c["sub"])
            d.text((pad, self.at["sub"] + k(10)), fit(c["sub"], f, w - 2 * pad), font=f, fill=SOFT, anchor="lm")
        if "meter" in self.at:
            y, f, say = self.at["meter"] + k(16), font(k(12), "semi"), c.get("meter_text", "")
            right = w - pad - (int(f.getlength(say)) + k(12) if say else 0)
            self._bar_line(im, pad, right, y, k(10), c["meter"], warn=c["meter"] >= .9 and self.kind != "agenda")
            d.text((w - pad, y), say, font=f, fill=TEXT, anchor="rm")
        if self.n:
            getattr(self, "_" + self.kind)(im, d)
        if "busy" in self.at:
            self._round(im, (pad, self.at["busy"], w - pad, self.at["busy"] + k(4)), k(2), (255, 255, 255), 46)
        self._foot(im, d)
        self.still_img = im
        self.full_img = im.copy()
        for x0, x1, y0, y1, fill in self.bars:
            self._round(self.full_img, (x0, y0, x1, y1), y1, fill, glow=True)
        self._put(self.full_img)

    def _spot(self, key, box):
        self.spots[key] = tuple(int(v) + o for v, o in zip(box, (self.x, self.y, self.x, self.y)))

    def _rows(self):
        rows, h = self.card["rows"], self.k(ROW[self.kind])
        for i in range(self.top, min(len(rows), self.top + self.n)):
            yield i, rows[i], self.at["rows"] + (i - self.top) * h, h

    def _bar_rows_value(self):
        f = font(self.k(13), "semi")
        return max(int(f.getlength(r.get("value", ""))) for r in self.card["rows"]) + self.k(14)

    def _bar(self, im, d):
        k, pad, val = self.k, self.k(PAD), self._bar_rows_value()
        f, fv = font(k(13)), font(k(13), "semi")
        x0, x1 = pad + k(158), self.w - pad - val
        for _i, r, y, h in self._rows():
            mid, g = y + h // 2, font(k(13), "", r["name"])
            d.text((pad, mid), fit(r["name"], g, k(148), True), font=g, fill=TEXT, anchor="lm")
            self._bar_line(im, x0, x1, mid + k(1), k(8), r.get("bar") or 0)
            d.text((self.w - pad, mid), r.get("value", ""), font=fv, fill=TEXT, anchor="rm")

    def _bar_line(self, im, x0, x1, y, h, part, warn=False):
        self._round(im, (x0, y - h / 2, x1, y - h / 2 + h), h, (255, 255, 255), 38)
        end = x0 + max(h, (x1 - x0) * min(1.0, max(0.0, part)))
        lighter = tuple(min(255, int(v + (255 - v) * .4)) for v in self.acc)
        fill = ((220, 60, 60), (248, 113, 113)) if warn else (self.acc, lighter)
        if part > 0:
            self.bars.append((int(x0), int(end), int(y - h / 2), int(y - h / 2) + int(h), fill))

    def _file(self, im, d):
        k, pad = self.k, self.k(PAD)
        fv, fs = font(k(13), "semi"), font(k(11.5))
        pick = self.card.get("ask")
        for i, r, y, h in self._rows():
            if pick:
                self._spot(("row", i), (pad - k(8), y, self.w - pad + k(8), y + h))
                if self.hot == ("row", i):
                    self._round(im, (pad - k(8), y + 1, self.w - pad + k(8), y + h - 1), k(8), (255, 255, 255), 34)
            x = pad
            if pick:
                d.text((x + k(8), y + h // 2), str(i + 1), font=fv, fill=self._light(), anchor="mm")
                x += k(26)
            val = r.get("value", "")
            room = self.w - pad - x - (fv.getlength(val) + k(14) if val else 0)
            f = font(k(13), "", r["name"])
            d.text((x, y + k(13)), fit(r["name"], f, room, True), font=f, fill=TEXT, anchor="lm")
            fn = font(k(11.5), "", r.get("note", ""))
            d.text((x, y + k(30)), fit(r.get("note", ""), fn, self.w - pad - x, True), font=fn, fill=SOFT, anchor="lm")
            d.text((self.w - pad, y + k(13)), val, font=fv, fill=TEXT, anchor="rm")

    def _light(self):
        return tuple(min(255, int(v + (255 - v) * .35)) for v in self.acc)

    def _plain(self, im, d):
        k, pad = self.k, self.k(PAD)
        for _i, r, y, h in self._rows():
            mid, val = y + h // 2, r.get("value", "")
            fv, room = font(k(13), "semi", val), self.w - 2 * pad
            if val:
                left = fit(r["name"], font(k(13), "", r["name"]), room * .42, True)
                d.text((pad, mid), left, font=font(k(13), "", left), fill=SOFT, anchor="lm")
                used = font(k(13), "", left).getlength(left) + k(14)
                d.text((self.w - pad, mid), fit(val, fv, room - used), font=fv, fill=TEXT, anchor="rm")
            else:
                f = font(k(13), "", r["name"])
                d.text((pad, mid), fit(r["name"], f, room, True), font=f, fill=TEXT, anchor="lm")

    def _text(self, im, d):
        f = font(self.k(12), "mono")
        for _i, r, y, h in self._rows():
            d.text((self.k(PAD), y + h // 2), fit_raw(r["name"], f, self.w - 2 * self.k(PAD)), font=f, fill=TEXT, anchor="lm")

    def _agenda(self, im, d):
        """Time, task and a mark per line; the next one glows."""
        k, pad = self.k, self.k(PAD)
        ft, fv = font(k(12.5), "semi"), font(k(12))
        for _i, r, y, h in self._rows():
            mid, state, mx = y + h // 2, r.get("state", "open"), pad + k(7)
            quiet = state in ("done", "cancelled")
            ink = (150, 160, 172) if quiet else TEXT
            if state == "next":
                self._round(im, (pad - k(8), y + k(2), self.w - pad + k(8), y + h - k(2)), k(9), self.acc, 46)
                glow = _Image().radial_gradient("L").resize((k(44), k(44))).point([int(190 * max(0.0, 1 - v / 178) ** 2) for v in range(256)])
                im.paste(self._light(), (mx - k(22), mid - k(22)), glow)
                self._round(im, (mx - k(5), mid - k(5), mx + k(5), mid + k(5)), k(5), (255, 255, 255))
            elif quiet:
                d.text((mx, mid), ICONS[state], font=font(k(12), "icon"), fill=self._light() if state == "done" else ink, anchor="mm")
            else:
                self._round(im, (mx - k(5), mid - k(5), mx + k(5), mid + k(5)), k(5), (251, 191, 36) if state == "missed" else SOFT)
                if state == "open":
                    self._round(im, (mx - k(3.4), mid - k(3.4), mx + k(3.4), mid + k(3.4)), k(4), (38, 44, 54))
            d.text((pad + k(24), mid), r["time"], font=ft, fill=ink if quiet else SOFT if state != "next" else TEXT, anchor="lm")
            val = fit(r.get("value", ""), fv, k(120))
            x, room = pad + k(92), self.w - 2 * pad - k(92) - (fv.getlength(val) + k(12) if val else 0)
            f = font(k(13.5), "semi" if state == "next" else "", r["name"])
            name = fit(r["name"], f, room)
            d.text((x, mid), name, font=f, fill=ink, anchor="lm")
            if state == "cancelled":
                d.line((x, mid + k(1), x + f.getlength(name), mid + k(1)), fill=ink, width=max(1, k(1)))
            d.text((self.w - pad, mid), val, font=fv, fill=(251, 191, 36) if state == "missed" else TEXT if state == "next" else SOFT, anchor="rm")

    def _foot(self, im, d):
        c, k, pad, y = self.card, self.k, self.k(PAD), self.at["foot"]
        rows, x = c.get("rows") or [], pad
        for i, (key, label, icon) in enumerate(self._buttons()):
            f, hot = font(k(12.5), "semi"), self.hot == key
            bw, bh = int(f.getlength(label)) + k(46), k(32)
            main = i == 0 and key != "copy"
            self._round(im, (x, y, x + bw, y + bh), k(9), self.acc if main else (255, 255, 255),
                        (190 if hot else 130) if main else (64 if hot else 34))
            d.text((x + k(19), y + bh // 2), ICONS[icon], font=font(k(13), "icon"), fill=TEXT, anchor="mm")
            d.text((x + k(33), y + bh // 2), label, font=f, fill=TEXT, anchor="lm")
            self._spot(key, (x, y, x + bw, y + bh))
            x += bw + k(8)
        if len(rows) > self.n:                             # more than fits: a thin scroll bar and "1-8 of 20"
            say = f"{self.top + 1}–{self.top + self.n} of {len(rows)}"
            y0, hh = self.at["rows"], self.n * k(ROW[self.kind])
            sx = self.w - k(10)
            self._round(im, (sx, y0, sx + k(4), y0 + hh), k(2), (255, 255, 255), 30)
            a = y0 + hh * self.top / len(rows)
            self._round(im, (sx, a, sx + k(4), a + max(k(18), hh * self.n / len(rows))), k(2), (255, 255, 255), 130)
        else:
            say = ""
        say = "  ·  ".join(t for t in (c.get("foot"), say) if t)
        if say:
            f = font(k(11.5), "", say)
            mid = y + (k(16) if self._buttons() else k(8))
            if x > pad:
                d.text((self.w - pad, mid), fit(say, f, self.w - pad - x - k(6)), font=f, fill=SOFT, anchor="rm")
            else:
                d.text((pad, mid), fit(say, f, self.w - 2 * pad), font=f, fill=SOFT, anchor="lm")

    def _put(self, rgb, sheen=None):
        """RGB card + shape + shadow -> the window's own pixels (premultiplied BGRA)."""
        from PIL import ImageChops
        Image, m = _Image(), self.m
        im = rgb.copy()
        im.paste((255, 255, 255), (0, 0), self.ring)
        if sheen is not None:                              # one streak of light across the glass while it opens
            band = Image.linear_gradient("L").rotate(90).resize((self.k(90), self.h)).point([int(46 * (1 - abs(v - 128) / 128)) for v in range(256)])
            im.paste((255, 255, 255), (int(-self.k(90) + sheen * (self.w + self.k(180))), 0), band)
        zero = Image.new("L", self.shadow.size, 0)
        out = Image.merge("RGBA", (zero, zero, zero, self.shadow))
        r, g, b = (ImageChops.multiply(ch, self.shape) for ch in im.split())
        over(out, Image.merge("RGBA", (b, g, r, self.shape)), m + self.w / 2, m + self.h / 2)
        self.p.img.paste(out, (0, 0))
        self.p.touch()

    # ------------------------------------------------------------------ changes
    def hover(self, key) -> bool:
        if key == self.hot:
            return False
        self.hot = key
        self.compose()
        return True

    def pin(self):
        self.pinned = not self.pinned
        self.compose()

    def scroll(self, steps) -> bool:
        top = min(max(0, self.top + steps), max(0, len(self.card.get("rows") or []) - self.n))
        if top == self.top:
            return False
        self.top = top
        self.compose()
        return True

    def update(self, card):
        """New words on the same card (progress while looking); the size stays."""
        self.card = {**self.card, **card}
        self.compose()

    def hit(self, x, y):
        """Screen point -> key of the button / row there, or None."""
        return next((key for key, (x0, y0, x1, y1) in self.spots.items() if x0 <= x < x1 and y0 <= y < y1), None)

    def text(self) -> str:
        """What 'Copy' puts on the clipboard."""
        c = self.card
        return "\n".join([t for t in (c["title"], c.get("headline"), c.get("sub")) if t] +
                         ["\t".join(t for t in (r.get("time"), r["name"], r.get("value"), r.get("path") or r.get("note")) if t) for r in c.get("rows") or []])

    # ------------------------------------------------------------------ movement
    def leave(self, t):
        self.t_out = self.t_out if self.t_out is not None else t

    def frame(self, t) -> bool:
        """-> True once it has faded away."""
        u = ease_out(seg(t, 0, OPEN)) if self.fresh else 1.0
        out = 0.0 if self.t_out is None else ease_in(seg(t, self.t_out, self.t_out + OUT))
        self.p.place(self.x - self.m, self.y - self.m + (1 - u) * self.k(14) + out * self.k(8))
        self.p.fade(u * (1 - out))
        if self.lamp is not None and self.t_out is not None:
            self.lamp.fade(0)
        if self.t_out is None and self.card.get("busy"):
            self._busy(t)
        elif self.t_out is None and not self._settled(t):
            self._grow(t)
        return out >= 1

    def _settled(self, t):
        if t > max(GROW + .25, SHEEN) + .05:
            if not getattr(self, "_done", False):
                self._done = True
                self._put(self.full_img)
            return True
        return False

    def _grow(self, t):
        im = self.still_img.copy()
        for i, (x0, x1, y0, y1, _fill) in enumerate(self.bars):
            u = ease_out(seg(t, .08 + .03 * i, .08 + .03 * i + GROW))
            g, end = y1 - y0, int(x0 + (x1 - x0) * u)
            box = (x0 - g, y0 - g, end + (g if u >= 1 else 0), y1 + g)
            if box[2] > box[0]:
                im.paste(self.full_img.crop(box), box[:2])
        self._put(im, ease_out(seg(t, .1, SHEEN)) if self.fresh else None)

    def _busy(self, t):
        """A light running along the line under the words: its own little pane, so moving it costs next to nothing."""
        k, pad, u = self.k, self.k(PAD), t * .6 % 1
        half = self.lamp.w / 2
        x = pad + half + u * (self.w - 2 * pad - 2 * half)
        self.lamp.center(self.x + x, self.y + self.at["busy"] + k(2))
        self.lamp.fade(min(1.0, 5 * u, 5 * (1 - u)) * ease_out(seg(t, 0, OPEN)))

    def _light_pane(self):
        from PIL import ImageChops
        Image, k = _Image(), self.k
        p = self.stage.pane(k(120), k(20))
        side = Image.linear_gradient("L").rotate(90).resize((p.w, p.h)).point([int(255 * (1 - abs(v - 128) / 128)) for v in range(256)])
        up = Image.linear_gradient("L").resize((p.w, p.h))
        a = ImageChops.multiply(side, up.point([int(255 * max(0.0, 1 - abs(v - 128) / 26) ** .6) if abs(v - 128) < 26 else 0 for v in range(256)]))
        a = ImageChops.add(a, ImageChops.multiply(side, up.point([int(90 * max(0.0, 1 - abs(v - 128) / 128) ** 2) for v in range(256)])))
        r, g, b = self._light()
        p.show(Image.merge("RGBA", [a.point([v * c // 255 for v in range(256)]) for c in (b, g, r)] + [a]))
        return p

    def still(self, t) -> bool:
        return self.t_out is None and not self.card.get("busy") and self._settled(t)


def fit_raw(text, f, width):
    """Console lines: spaces are kept, the end is cut."""
    n = max(1, int(width / max(1, f.getlength("0"))))
    text = text.replace("\t", "    ")
    return text if len(text) <= n else text[:n - 1] + "…"
