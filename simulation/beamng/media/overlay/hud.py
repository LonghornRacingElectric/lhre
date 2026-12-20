import numpy as np

from beamng.media.overlay.telemetry import fmt_clock

W, H = 1920, 1080
# Panels are drawn at SS times their size and downsampled, so shapes get antialiased edges.
SS = 2
STYLE = {
    "panel": (0x34, 0x34, 0x34), "panel_alpha": 0.86, "radius": 10,
    "ink": (255, 255, 255), "ink2": (0xB8, 0xB8, 0xB8), "hair": (0x5E, 0x5E, 0x5E),
    "blue": (0x24, 0x96, 0xCF), "orange": (0xE2, 0x7F, 0x00), "brand_blue": (0x00, 0x5F, 0x86),
    "near_black": (0x14, 0x14, 0x14),
}
SLIDE_ON_DEG = (6.0, 12.0)
GG_TRAIL_S, MAP_TRAIL_S = 1.5, 8.0


class Fonts:
    def __init__(self, head=None, body=None, ss=SS):
        self.paths = {"head": head, "body": body}
        self.ss = ss
        self.cache = {}

    def __call__(self, role, size):
        k = (role, size)
        if k not in self.cache:
            from PIL import ImageFont
            px = max(1, int(round(size * self.ss)))
            path = self.paths[role]
            self.cache[k] = ImageFont.truetype(str(path), px) if path else ImageFont.load_default(px)
        return self.cache[k]


def mix(c, base, a):
    return tuple(int(round(c[i] * a + base[i] * (1 - a))) for i in range(3))


def lerp_c(c0, c1, s):
    return tuple(int(round(c0[i] + (c1[i] - c0[i]) * s)) for i in range(3))


def ease(x):
    x = min(max(x, 0.0), 1.0)
    return 1 - (1 - x) ** 3


def smoothstep(x):
    x = min(max(x, 0.0), 1.0)
    return x * x * (3 - 2 * x)


def _whole(v):
    return int(v) if float(v).is_integer() else v


class Panel:
    def __init__(self, w, h, style, fonts, ss=SS, scale=1):
        from PIL import Image, ImageDraw
        self.w, self.h, self.st, self.f, self.ss, self.scale = w, h, style, fonts, ss, scale
        self.pa = int(round(255 * style["panel_alpha"]))
        self.im = Image.new("RGBA", (int(round(w * ss)), int(round(h * ss))), (0, 0, 0, 0))
        self.d = ImageDraw.Draw(self.im)
        self.d.rounded_rectangle([0, 0, self.im.width - 1, self.im.height - 1], radius=style["radius"] * ss,
                                 fill=(*style["panel"], self.pa))

    def px(self, width):
        return max(1, int(round(width * self.ss)))

    def ink(self, c, a=1.0):
        # Translucent marks are mixed with the panel colour and keep the panel's alpha, so they never punch holes.
        if a >= 1.0:
            return (*c, 255)
        return (*mix(c, self.st["panel"], a), self.pa)

    def text(self, xy, txt, role, size, color, anchor="ls"):
        self.d.text((xy[0] * self.ss, xy[1] * self.ss), txt, font=self.f(role, size), fill=(*color, 255),
                    anchor=anchor)

    def tlen(self, txt, role, size):
        return self.d.textlength(txt, font=self.f(role, size)) / self.ss

    def line(self, pts, color, width, a=1.0):
        self.d.line([(p[0] * self.ss, p[1] * self.ss) for p in pts], fill=self.ink(color, a), width=self.px(width),
                    joint="curve")

    def rrect(self, box, r, color, a=1.0, corners=None, outline=None, width=0):
        x0, y0, x1, y1 = (v * self.ss for v in box)
        if x1 - x0 < 1 or y1 - y0 < 1:
            return
        kw = {"corners": corners} if corners else {}
        self.d.rounded_rectangle([x0, y0, x1, y1], radius=min(r * self.ss, (x1 - x0) / 2, (y1 - y0) / 2),
                                 fill=None if color is None else self.ink(color, a),
                                 outline=outline, width=self.px(width) if width else 0, **kw)

    def dot(self, xy, r, color, ring=2.0):
        x, y = xy[0] * self.ss, xy[1] * self.ss
        R = (r + ring) * self.ss
        self.d.ellipse([x - R, y - R, x + R, y + R], fill=(*self.st["panel"], 255))
        R = r * self.ss
        self.d.ellipse([x - R, y - R, x + R, y + R], fill=(*color, 255))

    def paste(self, sprite, center):
        x = int(round(center[0] * self.ss - sprite.width / 2))
        y = int(round(center[1] * self.ss - sprite.height / 2))
        self.im.alpha_composite(sprite, (x, y))

    def done(self):
        from PIL import Image
        return self.im.resize((int(round(self.w * self.scale)), int(round(self.h * self.scale))),
                              Image.Resampling.LANCZOS)


def wheel_sprite(diam, style, ss=SS):
    from PIL import Image, ImageDraw
    n = int(diam * ss) + 8
    im = Image.new("RGBA", (n, n), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    c = n / 2
    R = diam * ss / 2
    box = [c - R, c - R, c + R, c + R]
    light = (*style["ink2"], 255)
    white = (*style["ink"], 255)

    def px(v):
        return max(1, int(round(v * ss)))

    d.arc(box, 0, 360, fill=light, width=px(3))
    for a0, a1 in ((140, 220), (-40, 40)):
        d.arc(box, a0, a1, fill=white, width=px(9))
    w = px(5)
    d.line([(c - R + 4 * ss, c), (c + R - 4 * ss, c)], fill=light, width=w)
    d.line([(c, c), (c, c + R - 3 * ss)], fill=light, width=w)
    hr = 11 * ss
    d.ellipse([c - hr, c - hr, c + hr, c + hr], fill=white)
    d.ellipse([c - hr + 3 * ss, c - hr + 3 * ss, c + hr - 3 * ss, c + hr - 3 * ss], fill=(*style["panel"], 255))
    mw = 3.5 * ss
    d.rectangle([c - mw, c - R - 1 * ss, c + mw, c - R + 10 * ss], fill=white)
    return im


def car_sprite(length, style, ss=SS):
    from PIL import Image, ImageDraw
    k = length / 60.0
    n = int(length * ss * 1.25)
    im = Image.new("RGBA", (n, n), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    c = n / 2

    def R(x0, y0, x1, y1, col, r=2):
        d.rounded_rectangle([c + x0 * k * ss, c + y0 * k * ss, c + x1 * k * ss, c + y1 * k * ss],
                            radius=r * k * ss, fill=col)

    white = (*style["ink"], 255)
    tyre = (*style["ink2"], 255)
    for sx in (-1, 1):
        R(min(sx * 10, sx * 17), -24, max(sx * 10, sx * 17), -12, tyre)
        R(min(sx * 10, sx * 18), 10, max(sx * 10, sx * 18), 23, tyre)
    R(-5, -30, 5, 22, white, 5)
    R(-17, -32, 17, -28, white, 1)
    R(-14, 24, 14, 30, white, 1)
    return im


class Hud:
    LEFT = (48, 1080 - 48 - 170, 520, 170)
    RIGHT = (1920 - 48 - 640, 1080 - 48 - 170, 640, 170)
    CORNER_W = 400
    # The tallest map that keeps the corner panel 48 px above the right panel.
    MAP_MAX_H = RIGHT[1] - 48 - 48 - 84 - 44

    def __init__(self, tel, cones, line, style=STYLE, font_head=None, font_body=None, caption="", scale=1.0):
        self.tel, self.st, self.caption = tel, style, caption
        self.scale = _whole(scale)
        self.ss = _whole(SS * scale)
        self.f = Fonts(font_head, font_body, self.ss)
        self.wheel = wheel_sprite(104, style, self.ss)
        self.car = car_sprite(74, style, self.ss)
        # The map draws u right and v up, a proper rotation of the world, so the lap keeps its direction.
        pts = np.vstack([cones, line]) if len(cones) else line
        lo, hi = pts.min(0), pts.max(0)
        mw = self.CORNER_W - 2 * 22
        sc = mw / max(hi[0] - lo[0], 1e-6)
        x0 = 22.0
        if (hi[1] - lo[1]) * sc > self.MAP_MAX_H:
            sc = self.MAP_MAX_H / (hi[1] - lo[1])
            x0 = 22 + (mw - (hi[0] - lo[0]) * sc) / 2
        mh = (hi[1] - lo[1]) * sc
        self.map_box = (x0, 84, 44 + mw - x0, 84 + mh)
        self._lo, self._hi, self._sc, self._x0 = lo, hi, sc, x0
        self.cones, self.line = cones, line
        self.corner = (1920 - 48 - self.CORNER_W, 48, self.CORNER_W, int(84 + mh + 44))

    def map_tf(self, u, v):
        return self._x0 + (u - self._lo[0]) * self._sc, 84 + (self._hi[1] - v) * self._sc

    def panel(self, w, h):
        return Panel(w, h, self.st, self.f, self.ss, self.scale)

    def left(self, s):
        from PIL import Image
        st = self.st
        p = self.panel(*self.LEFT[2:])
        p.text((150, 122), f"{s['txt_kmh']:.0f}", "head", 92, st["ink"], "rs")
        p.text((156, 122), "km/h", "body", 22, st["ink2"], "ls")
        top, bot, bw = 28, 132, 22
        for x, val, col, lab in ((250, s["thr"], st["blue"], "THR"), (290, s["brk"], st["orange"], "BRK")):
            p.rrect((x, top, x + bw, bot), 4, col, 0.22, corners=(True, True, False, False))
            p.rrect((x, bot - val * (bot - top), x + bw, bot), 4, col, corners=(True, True, False, False))
            p.text((x + bw / 2, 156), lab, "head", 16, st["ink2"], "ms")
        hw = s["hw"]
        p.paste(self.wheel.rotate(hw, resample=Image.Resampling.BICUBIC), (420, 74))
        hwt = s["txt_hw"]
        side = "" if abs(hwt) < 1 else (" L" if hwt > 0 else " R")
        p.text((420, 156), f"{abs(hwt):.0f}°{side}", "head", 22, st["ink"], "ms")
        return p.done()

    def right(self, s, sl):
        from PIL import Image
        st = self.st
        p = self.panel(*self.RIGHT[2:])
        if sl > 0:
            p.rrect((1, 1, p.w - 1, p.h - 1), st["radius"], None, outline=(*st["orange"], int(255 * sl)), width=2)
        lab = "SLIDE ANGLE"
        lw = p.tlen(lab, "head", 16)
        if sl > 0:
            p.rrect((16, 16, 16 + lw + 16, 42), 5, st["orange"], sl)
        p.text((24, 35), lab, "head", 16, lerp_c(st["ink2"], st["near_black"], sl), "ls")
        b = s["beta"]
        p.text((196, 118), f"{s['txt_beta']:.0f}°", "head", 80, st["ink"], "rs")
        # The travel arrow points up. The nose turns by -beta, so a positive beta puts the nose right of the path.
        cx, cy = 262, 82
        p.line([(cx, cy + 34), (cx, cy - 56)], st["ink2"], 2)
        p.line([(cx - 7, cy - 47), (cx, cy - 57), (cx + 7, cy - 47)], st["ink2"], 2)
        p.paste(self.car.rotate(-b, resample=Image.Resampling.BICUBIC), (cx, cy))
        x0, x1, y = 24, 306, 142
        frac = min(abs(b) / 25.0, 1.0)
        fill = lerp_c((0x9A, 0x9A, 0x9A), st["orange"], sl)
        p.rrect((x0, y, x1, y + 8), 4, fill, 0.22)
        p.rrect((x0, y, x0 + max(frac * (x1 - x0), 8), y + 8), 4, fill)
        gx0, gy0, r1 = 548, 86, 60
        for gr in (0.5, 1.0):
            p.d.ellipse([(gx0 - gr * r1) * p.ss, (gy0 - gr * r1) * p.ss, (gx0 + gr * r1) * p.ss,
                         (gy0 + gr * r1) * p.ss], outline=p.ink(st["hair"]), width=p.px(1))
        p.line([(gx0 - 1.2 * r1, gy0), (gx0 + 1.2 * r1, gy0)], st["hair"], 1)
        p.line([(gx0, gy0 - 1.2 * r1), (gx0, gy0 + 1.2 * r1)], st["hair"], 1)
        p.text((gx0 + 0.72 * r1 + 2, gy0 - 0.72 * r1 - 2), "1 g", "body", 15, st["ink2"], "ls")
        _, (gx, gy) = self.tel.span(("gx", "gy"), s["t"] - GG_TRAIL_S, s["t"], 0.02)
        # A left acceleration draws left and a forward acceleration draws up.
        X, Y = gx0 - gy * r1, gy0 - gx * r1
        n = len(X)
        for i in range(1, n):
            p.line([(X[i - 1], Y[i - 1]), (X[i], Y[i])], st["blue"], 2.5, a=(i / n) ** 1.5)
        p.dot((gx0 - s["gy"] * r1, gy0 - s["gx"] * r1), 5, st["ink"])
        gt = s["txt_g"]
        p.text((360, 35), "G-FORCE", "head", 16, st["ink2"], "ls")
        p.text((360, 82), f"{gt:.1f}", "head", 40, st["ink"], "ls")
        p.text((360 + p.tlen(f"{gt:.1f}", "head", 40) + 6, 82), "g", "body", 22, st["ink2"], "ls")
        return p.done()

    def corner_panel(self, s):
        st = self.st
        w, h = self.corner[2:]
        p = self.panel(w, h)
        lab = f"LAP {s['lap']}/{self.tel.n_laps}"
        lw = p.tlen(lab, "head", 18)
        p.rrect((22, 20, 22 + lw + 20, 50), 5, st["brand_blue"])
        p.text((32, 42), lab, "head", 18, st["ink"], "ls")
        p.text((w - 22, 50), fmt_clock(s["lap_t"]), "head", 40, st["ink"], "rs")
        if s["last"] is not None:
            p.text((w - 22, 72), f"LAST {fmt_clock(s['last'])}", "body", 16, st["ink2"], "rs")
        tf = self.map_tf
        ln = [tf(u, v) for u, v in self.line] + [tf(*self.line[0])]
        p.line(ln, st["ink"], 7, a=0.16)
        for u, v in self.cones:
            x, y = tf(u, v)
            p.d.ellipse([(x - 1.1) * p.ss, (y - 1.1) * p.ss, (x + 1.1) * p.ss, (y + 1.1) * p.ss],
                        fill=p.ink(st["ink"], 0.4))
        _, (U, V) = self.tel.span(("u", "v"), s["t"] - MAP_TRAIL_S, s["t"], 0.05)
        pts = [tf(u, v) for u, v in zip(U, V, strict=True)]
        n = len(pts)
        for i in range(1, n):
            p.line([pts[i - 1], pts[i]], st["blue"], 3, a=(i / n) ** 1.2)
        p.dot(tf(s["u"], s["v"]), 5, st["ink"])
        if self.caption:
            p.text((22, h - 17), self.caption, "body", 16, st["ink2"], "ls")
        return p.done()

    def size(self):
        return int(round(W * self.scale)), int(round(H * self.scale))

    def frame(self, t, windows, anim=0.3, stagger=0.06):
        from PIL import Image
        out = Image.new("RGBA", self.size(), (0, 0, 0, 0))
        w = next(((a, b) for a, b in windows if a <= t <= b), None)
        if w is None:
            return out
        s = self.tel.at(t)
        sl = smoothstep((abs(s["beta"]) - SLIDE_ON_DEG[0]) / (SLIDE_ON_DEG[1] - SLIDE_ON_DEG[0]))
        groups = ((0, self.left, self.LEFT[:2], (0, 1)), (1, self.right, self.RIGHT[:2], (0, 1)),
                  (2, self.corner_panel, self.corner[:2], (1, 0)))
        for k, fn, (x, y), (dx, dy) in groups:
            d_in, d_out = k * stagger / 2, (2 - k) * stagger / 2
            # An animation of 0 s or less shows each panel for the whole window.
            v = 1.0 if anim <= 0 else min(ease((t - w[0] - d_in) / anim), ease((w[1] - t - d_out) / anim))
            if v <= 0:
                continue
            im = fn(s, sl) if k == 1 else fn(s)
            if v < 1:
                a = np.asarray(im).copy()
                a[..., 3] = (a[..., 3].astype(np.float32) * v).astype(np.uint8)
                im = Image.fromarray(a, "RGBA")
            off = (1 - v) * 40
            out.alpha_composite(im, (int(round((x + dx * off) * self.scale)), int(round((y + dy * off) * self.scale))))
        return out
