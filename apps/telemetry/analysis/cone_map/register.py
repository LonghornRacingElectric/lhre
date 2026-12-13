"""Register each car-fixed frame to the car's nose.

With HyperSmooth undone by IORI, the nose still moves about 1.2 deg RMS in
the frame on 12/08/2026 (up to 3 deg). A 1 deg pitch error moves a cone 6 m
away by about 0.5 m. The nose is part of the car, so its shift from a parked
frame is the error of that frame. The detector subtracts it from every pixel.
A shift of a few degrees near the image centre is close to a pure camera
pitch and yaw, so a translation is enough.
"""

import numpy as np

# The nose cone and number plate in the car-fixed view at 1352 x 760: x, y, width, height.
NOSE_BOX = (560, 372, 280, 110)
MAX_SHIFT_PX = 64


def gray(rgb):
    a = np.asarray(rgb, np.float32)
    return 0.299 * a[..., 0] + 0.587 * a[..., 1] + 0.114 * a[..., 2]


def warp_gray(rgb, m, x0, y0, w, h):
    """A gray patch of the car-fixed view: pixel (x0 + i, y0 + j) sampled from the frame at m @ (x, y, 1), bilinear."""
    g = gray(rgb)
    xs, ys = np.meshgrid(np.arange(x0, x0 + w, dtype=float), np.arange(y0, y0 + h, dtype=float))
    p = np.asarray(m, float) @ np.stack([xs.ravel(), ys.ravel(), np.ones(xs.size)])
    u, v = p[0] / p[2], p[1] / p[2]
    u = np.clip(u, 0, g.shape[1] - 1.001)
    v = np.clip(v, 0, g.shape[0] - 1.001)
    iu, iv = u.astype(int), v.astype(int)
    fu, fv = u - iu, v - iv
    out = (g[iv, iu] * (1 - fu) * (1 - fv) + g[iv, iu + 1] * fu * (1 - fv)
           + g[iv + 1, iu] * (1 - fu) * fv + g[iv + 1, iu + 1] * fu * fv)
    return out.reshape(h, w)


def _box_sums(a, th, tw):
    c = np.pad(np.cumsum(np.cumsum(a, 0), 1), ((1, 0), (1, 0)))
    return c[th:, tw:] - c[:-th, tw:] - c[th:, :-tw] + c[:-th, :-tw]


def ncc_shift(patch, template):
    """The shift (du, dv) in px of the template inside a larger patch, centred at 0, and the peak correlation.

    The patch is the template's box grown by the same margin on each side.
    Normalized cross-correlation over every whole-pixel shift, then a
    parabola through the peak for the sub-pixel part.
    """
    p = np.asarray(patch, float)
    t = np.asarray(template, float)
    th, tw = t.shape
    my, mx = (p.shape[0] - th) // 2, (p.shape[1] - tw) // 2
    t = t - t.mean()
    tn = np.sqrt((t * t).sum())
    if tn < 1e-9:
        return 0.0, 0.0, 0.0
    fp = np.fft.rfft2(p)
    ft = np.fft.rfft2(t, s=p.shape)
    corr = np.fft.irfft2(fp * np.conj(ft), s=p.shape)[:p.shape[0] - th + 1, :p.shape[1] - tw + 1]
    n = th * tw
    s1, s2 = _box_sums(p, th, tw), _box_sums(p * p, th, tw)
    var = np.maximum(s2 - s1 * s1 / n, 1e-9)
    score = corr / (tn * np.sqrt(var))
    i, j = np.unravel_index(np.argmax(score), score.shape)

    def sub(a, b, c):
        d = a - 2 * b + c
        return 0.0 if abs(d) < 1e-12 else 0.5 * (a - c) / d

    di = sub(score[i - 1, j], score[i, j], score[i + 1, j]) if 0 < i < score.shape[0] - 1 else 0.0
    dj = sub(score[i, j - 1], score[i, j], score[i, j + 1]) if 0 < j < score.shape[1] - 1 else 0.0
    return float(j + dj - mx), float(i + di - my), float(score[i, j])
