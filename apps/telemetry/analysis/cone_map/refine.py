"""Correct the car pose of each moment so that its sightings land on the joint cones.

The car GPS moves by about 0.25 m from lap to lap, and the heading can be
wrong by a few degrees in long corners. So the passes of one cone do not
land on one point, and one cone can split into two. Each frame sees several
cones, so the frame's error shows: its sightings sit off the joint cones by
one shift and one turn about the car.

refine() finds, for each short time window, a turn about the GPS antenna and
a shift that move the window's sightings onto their nearest joint cones. It
smooths the solution over time, pulls it toward zero (the mean over all laps
stays where the GPS put it), and repeats with a smaller match radius.

The GPS can also be 1 m to 2 m off for a lap or a session. Those passes then
make their own copy of each cone. So the first rounds find coarse cones (a
wide density kernel that joins copies up to 2 m apart), keep only those that
several passes see, and match with a large radius. The later rounds find
fine cones and match with a small radius.
"""

import numpy as np

from cone_map import cluster

WINDOW_S = 0.25
SMOOTH_S = 0.75
# Each round: match radius (m), passes that a target cone needs, density kernel sigma (m), least cone spacing (m).
SCHEDULE = ((3.0, 3, 0.6, 2.0), (2.0, 3, 0.45, 1.5), (1.5, 2, 0.3, 1.0), (1.0, 2, 0.2, 0.8), (0.7, 1, 0.2, 0.8),
            (0.5, 1, 0.2, 0.8))
SUPPORT_M = 0.6           # sightings this close to a cone count for its passes
GAP_S = 2.0               # a new pass starts after this long with no sighting
SIGMA_SIGHT_M = 0.2       # the error of one sighting, for the weights against the prior
PRIOR_SHIFT_M = 0.5
PRIOR_TURN_DEG = 3.0


def _solve(rows_g, rows_b, w, win, n_win):
    """Per window: the normal equations of x = (turn, shift e, shift n), as (n_win, 3, 3) and (n_win, 3)."""
    ge, gn = rows_g
    be, bn = rows_b
    a_e = np.stack([ge, np.ones_like(ge), np.zeros_like(ge)], -1)
    a_n = np.stack([gn, np.zeros_like(gn), np.ones_like(gn)], -1)
    s = w / SIGMA_SIGHT_M ** 2
    hh = s[:, None, None] * (a_e[:, :, None] * a_e[:, None, :] + a_n[:, :, None] * a_n[:, None, :])
    rr = s[:, None] * (a_e * be[:, None] + a_n * bn[:, None])
    h = np.zeros((n_win, 3, 3))
    r = np.zeros((n_win, 3))
    np.add.at(h, win, hh)
    np.add.at(r, win, rr)
    return h, r


def _smooth(h, r, centres, sigma_s):
    """Add each window's equations to its neighbours' with a Gaussian weight in time."""
    hs, rs = h.copy(), r.copy()
    reach = 3 * sigma_s
    lo = np.searchsorted(centres, centres - reach)
    hi = np.searchsorted(centres, centres + reach, side="right")
    for j in range(len(centres)):
        k = np.arange(lo[j], hi[j])
        k = k[k != j]
        if len(k):
            g = np.exp(-0.5 * ((centres[k] - centres[j]) / sigma_s) ** 2)
            hs[j] += np.einsum("k,kij->ij", g, h[k])
            rs[j] += g @ r[k]
    return hs, rs


def pass_count(k, t, n, gap_s=GAP_S):
    """The number of passes that see each of n cones. k: the cone of each sighting (-1 for none), t: its time."""
    k, t = np.asarray(k), np.asarray(t, float)
    m = k >= 0
    k, t = k[m], t[m]
    if not len(k):
        return np.zeros(n, int)
    o = np.lexsort((t, k))
    k, t = k[o], t[o]
    new = np.r_[True, (np.diff(k) != 0) | (np.diff(t) > gap_s)]
    return np.bincount(k[new], minlength=n)


def correct(e0, n0, ae, an, x):
    """Apply per-sighting corrections x = (turn rad, shift e, shift n) to ground points about the antenna."""
    ge, gn = -(n0 - an), e0 - ae
    return e0 + x[:, 0] * ge + x[:, 1], n0 + x[:, 0] * gn + x[:, 2]


def refine(e, n, ae, an, t, w, min_weight=3.0, schedule=SCHEDULE, window_s=WINDOW_S, smooth_s=SMOOTH_S,
           prior_shift_m=PRIOR_SHIFT_M, prior_turn_deg=PRIOR_TURN_DEG):
    """Corrected ground points and the correction of each sighting.

    e, n: ground points (m). ae, an: the GPS antenna at each sighting's time.
    t: time (s). Keep sessions apart in t by much more than smooth_s.
    w: weights (0 leaves a sighting out of the fit; it is still corrected).
    min_weight: the weight of sightings that a cone needs (cluster.peaks).
    Returns (e, n, x) with x the (turn rad, shift e m, shift n m) of each sighting.
    """
    e0, n0 = np.asarray(e, float), np.asarray(n, float)
    ae, an, t, w = (np.asarray(a, float) for a in (ae, an, t, w))
    win_id = np.floor(t / window_s).astype(np.int64)
    wins, win = np.unique(win_id, return_inverse=True)
    centres = (wins + 0.5) * window_s
    prior = np.diag([1.0 / np.radians(prior_turn_deg) ** 2, 1.0 / prior_shift_m ** 2, 1.0 / prior_shift_m ** 2])
    x = np.zeros((len(e0), 3))
    ge, gn = -(n0 - an), e0 - ae
    for radius, min_passes, sigma, min_sep in schedule:
        ec, nc = correct(e0, n0, ae, an, x)
        use = (w > 0) & np.isfinite(ec) & np.isfinite(nc)
        if not use.any():
            break                       # no sighting can move the fit: no correction
        ce, cn, _ = cluster.peaks(ec[use], nc[use], w[use], cell=max(0.05, sigma / 3), sigma=sigma,
                                  min_weight=min_weight, min_sep=min_sep)
        if min_passes > 1 and len(ce):
            support = cluster.assign(ec[use], nc[use], ce, cn, max(SUPPORT_M, min_sep / 2))
            strong = pass_count(support, t[use], len(ce)) >= min_passes
            ce, cn = ce[strong], cn[strong]
        if not len(ce):
            continue
        k = cluster.assign(ec, nc, ce, cn, radius)
        m = use & (k >= 0)
        km = k[m]
        h, r = _solve((ge[m], gn[m]), (ce[km] - e0[m], cn[km] - n0[m]), w[m], win[m], len(wins))
        h, r = _smooth(h, r, centres, smooth_s)
        xw = np.linalg.solve(h + prior[None], r[..., None])[..., 0]
        x = xw[win]
    ec, nc = correct(e0, n0, ae, an, x)
    return ec, nc, x


def window_shift(t_sight, x, t_query, max_gap_s=2.0):
    """The shift (e, n) at times t_query, from the per-sighting corrections. 0 far from any sighting."""
    order = np.argsort(t_sight)
    ts, xs = np.asarray(t_sight, float)[order], np.asarray(x)[order]
    tq = np.asarray(t_query, float)
    de = np.interp(tq, ts, xs[:, 1])
    dn = np.interp(tq, ts, xs[:, 2])
    i = np.clip(np.searchsorted(ts, tq), 1, len(ts) - 1)
    gap = np.minimum(np.abs(tq - ts[i - 1]), np.abs(ts[i] - tq))
    far = gap > max_gap_s
    de[far] = 0.0
    dn[far] = 0.0
    return de, dn
