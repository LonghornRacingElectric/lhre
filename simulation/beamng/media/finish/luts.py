import hashlib
import json
import os
import sys
from pathlib import Path

import numpy as np

from beamng import paths

OUT = paths.SIMULATION / "out" / "beamng" / "media" / "luts"
SIZE = 65

# OKLab (Ottosson 2020), linear sRGB in.
M1 = np.array([[0.4122214708, 0.5363325363, 0.0514459929],
               [0.2119034982, 0.6806995451, 0.1073969566],
               [0.0883024619, 0.2817188376, 0.6299787005]])
M2 = np.array([[0.2104542553, 0.7936177850, -0.0040720468],
               [1.9779984951, -2.4285922050, 0.4505937099],
               [0.0259040371, 0.7827717662, -0.8086757660]])
M1I = np.linalg.inv(M1)
M2I = np.linalg.inv(M2)
LUM = np.array([0.2126, 0.7152, 0.0722])

# (OKLab hue in deg, window sigma in deg): #FF9404 is h 62, #005F86 is h 235, the livery purple is h 300 to 325.
BRAND_WINDOWS = [(60.0, 16.0), (235.0, 14.0), (308.0, 22.0)]
GAMUT_KNEE = 0.92

LUTS = {
    "lhr_golden": dict(
        curve=[(0.0, 0.008), (0.06, 0.046), (0.18, 0.152), (0.40, 0.400),
               (0.60, 0.626), (0.80, 0.820), (0.92, 0.920), (1.0, 0.985)],
        tint=[(0.0, 0.0, 0.0), (0.05, -0.002, -0.011), (0.20, -0.002, -0.010),
              (0.30, -0.001, -0.004), (0.38, 0.0, 0.002), (0.50, 0.002, 0.008),
              (0.70, 0.003, 0.011), (0.90, 0.003, 0.010), (1.0, 0.0, 0.003)],
        tint_cmax=0.06,
        sat=1.07, sat_c=(0.02, 0.07),
        hi_desat=(0.86, 1.0, 0.20),
        lo_desat=(0.02, 0.10, 0.05),
        shadow_sat=(0.05, 0.30, 0.15),
        protect=BRAND_WINDOWS, protect_c=(0.04, 0.08),
    ),
    "lhr_golden_v1": dict(
        curve=[(0.0, 0.008), (0.06, 0.046), (0.18, 0.152), (0.40, 0.400),
               (0.60, 0.626), (0.80, 0.820), (0.92, 0.920), (1.0, 0.985)],
        tint=[(0.0, 0.0, 0.0), (0.05, -0.002, -0.013), (0.25, -0.002, -0.012),
              (0.50, -0.001, -0.005), (0.75, 0.003, 0.008), (0.92, 0.003, 0.010),
              (1.0, 0.0, 0.003)],
        tint_cmax=0.10,
        sat=1.07, sat_c=(0.02, 0.07),
        hi_desat=(0.82, 1.0, 0.35),
        lo_desat=(0.02, 0.10, 0.10),
        protect=BRAND_WINDOWS, protect_c=(0.04, 0.08),
    ),
    "lhr_night": dict(
        curve=[(0.0, 0.0), (0.02, 0.011), (0.06, 0.040), (0.15, 0.123),
               (0.35, 0.332), (0.60, 0.620), (0.85, 0.862), (1.0, 0.985)],
        tint=[(0.0, 0.0, 0.0), (0.03, -0.003, -0.012), (0.20, -0.003, -0.011),
              (0.45, -0.001, -0.003), (0.70, 0.002, 0.006), (0.90, 0.004, 0.012),
              (1.0, 0.001, 0.004)],
        tint_cmax=0.08,
        sat=1.04, sat_c=(0.03, 0.08),
        hi_desat=(0.90, 1.0, 0.18),
        lo_desat=(0.0, 0.06, 0.05),
        protect=BRAND_WINDOWS + [(150.0, 18.0)], protect_c=(0.04, 0.08),
    ),
}

SWATCHES = {"orange FF9404": "FF9404", "blue 005F86": "005F86", "purple 5B2C8F": "5B2C8F",
            "white": "F4F4F4", "black": "141414"}
EXPOSURES = (1.0, 0.5, 0.25)


def srgb_dec(v):
    v = np.asarray(v, np.float64)
    return np.where(v <= 0.04045, v / 12.92, ((np.maximum(v, 0) + 0.055) / 1.055) ** 2.4)


def srgb_enc(x):
    x = np.asarray(x, np.float64)
    return np.where(x <= 0.0031308, x * 12.92, 1.055 * np.maximum(x, 0) ** (1 / 2.4) - 0.055)


def to_oklab(lin):
    return np.cbrt(lin @ M1.T) @ M2.T


def from_oklab(lab):
    return ((lab @ M2I.T) ** 3) @ M1I.T


def smoothstep(e0, e1, x):
    t = np.clip((x - e0) / (e1 - e0), 0.0, 1.0)
    return t * t * (3 - 2 * t)


def softmin(a, b, k):
    m = np.minimum(a, b)
    return m - k * np.log1p(np.exp(-np.abs(a - b) / k))


def hue_weight(h_deg, windows):
    w = np.zeros_like(h_deg)
    for c, s in windows:
        d = (h_deg - c + 180.0) % 360.0 - 180.0
        w = np.maximum(w, np.exp(-0.5 * (d / s) ** 2))
    return w


def hex_rgb(hx):
    return np.array([int(hx[i:i + 2], 16) / 255 for i in (0, 2, 4)])


def apply(rgb, p):
    from scipy.interpolate import PchipInterpolator

    shape = rgb.shape
    lin = srgb_dec(rgb.reshape(-1, 3))
    xs, ys = zip(*p["curve"], strict=True)
    curve = PchipInterpolator(xs, ys)
    y = lin @ LUM
    v = srgb_enc(y)
    v2 = np.clip(curve(np.clip(v, 0, 1)), 0, 1)
    y2 = srgb_dec(v2)
    yb = float(srgb_dec(curve(0.0)))
    ratio = np.where(y > 1e-7, (y2 - yb) / np.maximum(y, 1e-7), 0.0)
    # Cap the ratio where the largest channel would pass 1, so a brighter in-gamut colour never clips.
    mx = lin.max(1)
    cap = np.where(mx > 1e-7, (1 - yb) / np.maximum(mx, 1e-7), 1e9)
    ratio = softmin(ratio, np.maximum(cap, 1.0), 0.02)
    lin = lin * ratio[:, None] + yb
    lab = to_oklab(np.maximum(lin, 0))
    a, b = lab[:, 1], lab[:, 2]
    c = np.hypot(a, b)
    h = np.degrees(np.arctan2(b, a)) % 360
    prot = hue_weight(h, p["protect"]) * smoothstep(*p["protect_c"], c)
    s = 1 + (p["sat"] - 1) * smoothstep(*p["sat_c"], c)
    h0, h1, hd = p["hi_desat"]
    s *= 1 - hd * smoothstep(h0, h1, v2)
    l0, l1, ld = p["lo_desat"]
    s *= 1 - ld * (1 - smoothstep(l0, l1, v2))
    if "shadow_sat" in p:
        s0, s1, sa = p["shadow_sat"]
        s *= 1 + sa * (1 - smoothstep(s0, s1, v2)) * smoothstep(*p["sat_c"], c)
    s = s * (1 - prot) + prot
    a, b = a * s, b * s
    tv, ta, tb = (np.array(t) for t in zip(*p["tint"], strict=True))
    wt = (1 - smoothstep(0.0, p["tint_cmax"], c)) * (1 - prot)
    a = a + np.interp(v2, tv, ta) * wt
    b = b + np.interp(v2, tv, tb) * wt
    lab = np.stack([lab[:, 0], a, b], 1)
    lin = from_oklab(lab)
    gg = np.clip(lab[:, 0], 0, 1)[:, None] ** 3
    with np.errstate(divide="ignore", invalid="ignore"):
        t_c = np.where(lin > gg, (1 - gg) / (lin - gg),
                       np.where(lin < gg, gg / (gg - lin), np.inf))
    t_b = np.nan_to_num(t_c.min(1), nan=np.inf, posinf=1e9)
    d = 1 / np.maximum(t_b, 1e-9)
    k = GAMUT_KNEE
    d2 = np.where(d > k, k + (1 - k) * np.tanh((d - k) / (1 - k)), d)
    scale = np.where(d > 1e-9, d2 / np.maximum(d, 1e-9), 1.0)
    lin = gg + scale[:, None] * (lin - gg)
    lin = np.clip(lin, 0, 1)
    return np.clip(srgb_enc(lin), 0, 1).reshape(shape)


def recipe_key(p, n):
    text = json.dumps({"recipe": p, "size": n}, sort_keys=True)
    return hashlib.sha1(text.encode(), usedforsecurity=False).hexdigest()[:12]


def write_cube(path, name, n, p):
    r = np.linspace(0, 1, n)
    # .cube order: red changes fastest, then green, then blue.
    bb, gg, rr = np.meshgrid(r, r, r, indexing="ij")
    grid = np.stack([rr, gg, bb], -1).reshape(-1, 3)
    out = apply(grid, p)
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    try:
        with open(tmp, "w", newline="\n", encoding="utf-8") as f:
            f.write(f'TITLE "{name}"\n')
            f.write(f"# LHR showcase grade, recipe {recipe_key(p, n)}. Built by python -m beamng.media.finish luts. "
                    "sRGB in, sRGB out.\n")
            f.write(f"LUT_3D_SIZE {n}\nDOMAIN_MIN 0.0 0.0 0.0\nDOMAIN_MAX 1.0 1.0 1.0\n")
            np.savetxt(f, out, fmt="%.6f")
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    return out.reshape(n, n, n, 3)


def get(name):
    if name not in LUTS:
        raise ValueError(f"unknown LUT {name!r}: use one of {', '.join(LUTS)}")
    return LUTS[name]


def ensure(lut_dir, names, size=SIZE):
    built = []
    for name in names:
        p = get(name)
        path = Path(lut_dir) / f"{name}.cube"
        key = f"recipe {recipe_key(p, size)}."
        if path.is_file():
            with open(path, encoding="utf-8") as f:
                head = [f.readline() for _ in range(2)]
            if key in head[1]:
                continue
        write_cube(path, name, size, p)
        built.append(path)
    return built


def grey_ramp_slope(p, n=256):
    g = np.linspace(0, 1, n)
    return np.diff(apply(np.stack([g] * 3, 1), p).mean(1))


def swatch_shift(hx, p, exposures=EXPOSURES):
    rows = []
    for ex in exposures:
        src = srgb_enc(srgb_dec(hex_rgb(hx)) * ex)
        o = apply(src[None], p)[0]
        li, lo = to_oklab(srgb_dec(src)), to_oklab(srgb_dec(o))
        ci, co = np.hypot(*li[1:]), np.hypot(*lo[1:])
        if ci > 0.02:
            dh = ((np.degrees(np.arctan2(lo[2], lo[1]) - np.arctan2(li[2], li[1])) + 180) % 360) - 180
            rows.append({"exposure": ex, "dhue_deg": float(dh), "sat_ratio": float(co / lo[0] / (ci / li[0]))})
        else:
            rows.append({"exposure": ex, "l_in": float(li[0]), "l_out": float(lo[0])})
    return rows


def report(name, p, cube, out=None):
    out = out or sys.stdout
    out.write(f"== {name}\n")
    grey = np.linspace(0, 1, 11)
    res = apply(np.stack([grey] * 3, 1), p)
    lab = to_oklab(srgb_dec(res))
    out.write("  grey in  -> out (R,G,B) / OKLab a,b\n")
    for gi, o, lb in zip(grey, res, lab, strict=True):
        out.write(f"   {gi:4.2f} -> {o[0]:.3f} {o[1]:.3f} {o[2]:.3f}   a {lb[1]:+.4f} b {lb[2]:+.4f}\n")
    mono = grey_ramp_slope(p)
    out.write(f"  grey ramp monotone: {bool((mono >= -1e-6).all())}, min slope x255 {mono.min() * 255:.2f}\n")
    out.write("  brand swatch at exposure 1.0 / 0.5 / 0.25 (linear): dHue deg, sat ratio (C/L out / C/L in)\n")
    for nm, hx in SWATCHES.items():
        cells = [f"{r['dhue_deg']:+5.1f} {r['sat_ratio']:.2f}" if "dhue_deg" in r
                 else f"L {r['l_in']:.2f}->{r['l_out']:.2f}" for r in swatch_shift(hx, p)]
        out.write(f"   {nm:14s} " + " | ".join(cells) + "\n")
    if cube.shape[0] < 3:
        out.write("  2nd difference along the axes: none, the LUT has fewer than 3 points on each axis\n")
        return
    d2 = np.concatenate([np.abs(np.diff(cube, 2, axis=ax)).max(-1).ravel() for ax in range(3)])
    out.write(f"  2nd difference along the axes: max {d2.max():.4f}, 99.9th pct {np.percentile(d2, 99.9):.4f}\n")
