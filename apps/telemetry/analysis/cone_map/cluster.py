"""Cone positions from many sightings: density peaks on a grid, then robust statistics for each cone.

One cone is seen in many frames and on several passes. Each sighting gives a
ground point with an error that grows with the range. The density of the
weighted sightings peaks at each cone. Two cones 0.3 m apart still give two
peaks when the sightings scatter by about 0.15 m.
"""

import numpy as np


def _gauss_kernel(sigma_cells):
    r = max(1, int(np.ceil(3 * sigma_cells)))
    k = np.exp(-0.5 * (np.arange(-r, r + 1) / sigma_cells) ** 2)
    return k / k.sum()


def density(e, n, weights=None, cell=0.05, sigma=0.12, pad=0.5):
    """A smoothed density grid of the points: (grid, e of column 0, n of row 0, cell)."""
    e, n = np.asarray(e, float), np.asarray(n, float)
    w = np.ones_like(e) if weights is None else np.asarray(weights, float)
    e0, n0 = e.min() - pad, n.min() - pad
    nx = int(np.ceil((e.max() + pad - e0) / cell)) + 1
    ny = int(np.ceil((n.max() + pad - n0) / cell)) + 1
    grid = np.zeros((ny, nx))
    np.add.at(grid, (((n - n0) / cell).astype(int), ((e - e0) / cell).astype(int)), w)
    return blur(grid, sigma / cell), e0, n0, cell


def blur(grid, sigma_cells):
    """A separable Gaussian blur, as sums of shifted copies (fast for small kernels)."""
    k = _gauss_kernel(sigma_cells)
    r = len(k) // 2
    for axis in (0, 1):
        pad = [(0, 0), (0, 0)]
        pad[axis] = (r, r)
        g = np.pad(grid, pad)
        size = grid.shape[axis]
        grid = sum(w * np.take(g, np.arange(i, i + size), axis=axis) for i, w in enumerate(k))
    return grid


def peaks(e, n, weights=None, cell=0.05, sigma=0.12, min_weight=3.0, min_sep=0.25):
    """Density peaks as arrays (e, n, weight). min_weight is in sightings (weights) under one peak."""
    if len(e) == 0:
        return np.array([]), np.array([]), np.array([])
    grid, e0, n0, cell = density(e, n, weights, cell, sigma)
    # A peak of one point has height 1 / (2 pi sigma^2) per m^2. Scale so that the threshold counts sightings.
    per_point = cell * cell / (2 * np.pi * sigma * sigma)
    g = grid / per_point
    pad = np.pad(g, 1, constant_values=-np.inf)
    is_max = np.ones_like(g, bool)
    for dy in (-1, 0, 1):
        for dx in (-1, 0, 1):
            if dy or dx:
                is_max &= g >= pad[1 + dy:1 + dy + g.shape[0], 1 + dx:1 + dx + g.shape[1]]
    rows, cols = np.nonzero(is_max & (g >= min_weight))
    order = np.argsort(-g[rows, cols])
    pe, pn, pw = [], [], []
    for i in order:
        x, y = e0 + (cols[i] + 0.5) * cell, n0 + (rows[i] + 0.5) * cell
        if all(np.hypot(x - a, y - b) >= min_sep for a, b in zip(pe, pn, strict=True)):
            pe.append(x)
            pn.append(y)
            pw.append(g[rows[i], cols[i]])
    return np.array(pe), np.array(pn), np.array(pw)


def assign(e, n, pe, pn, radius=0.5, chunk=20000):
    """The index of the nearest peak within radius for each point, or -1. Works in chunks to bound the memory."""
    e, n = np.asarray(e, float), np.asarray(n, float)
    pe, pn = np.asarray(pe, float), np.asarray(pn, float)
    out = np.full(len(e), -1)
    if not len(pe):
        return out
    for a in range(0, len(e), chunk):
        d = np.hypot(e[a:a + chunk, None] - pe[None], n[a:a + chunk, None] - pn[None])
        k = np.argmin(d, axis=1)
        out[a:a + chunk] = np.where(d[np.arange(len(k)), k] <= radius, k, -1)
    return out


def passes(t, gap_s=2.0):
    """A pass number for each sighting time: a new pass starts after gap_s with no sighting."""
    t = np.asarray(t, float)
    order = np.argsort(t)
    ids = np.empty(len(t), int)
    ids[order] = np.r_[0, np.cumsum(np.diff(t[order]) > gap_s)]
    return ids


def summarize(e, n, t, labels, count, weights=None, min_pass_sightings=3):
    """Robust statistics of each cone: a list of dicts in label order.

    Each dict has the weighted median position, the number of sightings and
    passes, the median position of each pass, and the spread: the RMS distance
    of the pass medians from the cone position (m).
    """
    e, n, t = (np.asarray(a, float) for a in (e, n, t))
    w = np.ones_like(e) if weights is None else np.asarray(weights, float)
    out = []
    for k in range(count):
        sel = labels == k
        if not sel.any():
            out.append(None)
            continue
        ce, cn = _wmedian(e[sel], w[sel]), _wmedian(n[sel], w[sel])
        pid = passes(t[sel])
        pm = []
        for p in np.unique(pid):
            s = pid == p
            if s.sum() >= min_pass_sightings:
                pm.append((_wmedian(e[sel][s], w[sel][s]), _wmedian(n[sel][s], w[sel][s]), float(t[sel][s].mean())))
        pm = np.array(pm).reshape(-1, 3)
        spread = float(np.sqrt(np.mean((pm[:, 0] - ce) ** 2 + (pm[:, 1] - cn) ** 2))) if len(pm) > 1 else float("nan")
        out.append({"e": ce, "n": cn, "sightings": int(sel.sum()), "passes": len(pm), "pass_medians": pm,
                    "spread_m": spread})
    return out


def _wmedian(x, w):
    order = np.argsort(x)
    x, w = x[order], w[order]
    c = np.cumsum(w)
    return float(x[np.searchsorted(c, 0.5 * c[-1])])
