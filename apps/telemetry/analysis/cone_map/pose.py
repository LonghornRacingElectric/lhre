"""The car's pose on the ground for each video frame: GPS position and a heading from the gyro and the GPS course.

The position is the GPS antenna's track. The heading is the GoPro yaw angle
(the gyro rate about the up axis, integrated) plus a slowly varying offset.
The offset comes from the GPS course on calm samples, where the car is fast
and turns little, so its sideslip is small. A heading from the GPS course
alone would turn with the sideslip in a slide.
"""

import numpy as np


def _smooth_weighted(t, values, weights, t_out, sigma_s):
    """A Gaussian-weighted mean of values at each output time. NaN where the weights are all 0."""
    t, values, weights = (np.asarray(a, float) for a in (t, values, weights))
    out = np.full(len(t_out), np.nan)
    for i, tc in enumerate(np.asarray(t_out, float)):
        sel = np.abs(t - tc) < 4 * sigma_s
        w = weights[sel] * np.exp(-0.5 * ((t[sel] - tc) / sigma_s) ** 2)
        if w.sum() > 1e-9:
            out[i] = np.sum(w * values[sel]) / w.sum()
    return out


def gyro_heading(t, yaw_rate):
    """The integrated yaw rate in rad, 0 at the first sample."""
    t, r = np.asarray(t, float), np.asarray(yaw_rate, float)
    return np.r_[0.0, np.cumsum(0.5 * (r[1:] + r[:-1]) * np.diff(t))]


def track_course(t, e, n, half_s=0.15):
    """GPS course in rad (unwrapped) and speed in m/s, from the position change over +/- half_s."""
    t, e, n = (np.asarray(a, float) for a in (t, e, n))
    ea, eb = np.interp(t - half_s, t, e), np.interp(t + half_s, t, e)
    na, nb = np.interp(t - half_s, t, n), np.interp(t + half_s, t, n)
    span = np.interp(t + half_s, t, t) - np.interp(t - half_s, t, t)
    speed = np.hypot(eb - ea, nb - na) / np.maximum(span, 1e-6)
    return np.unwrap(np.arctan2(nb - na, eb - ea)), speed


def fused_heading(t_gyro, yaw_rate, t_gps, e, n, min_speed=4.0, max_rate=0.4, sigma_s=4.0, grid_s=0.5):
    """Heading in rad at the gyro times: the gyro yaw angle plus an offset fitted to the calm GPS course.

    Calm samples are faster than min_speed (m/s) and turn slower than
    max_rate (rad/s). The offset is their Gaussian-weighted mean over sigma_s.
    Returns the heading and the offset's weight sum at each gyro time (0 means no GPS reference nearby).
    """
    t_gyro, t_gps = np.asarray(t_gyro, float), np.asarray(t_gps, float)
    psi_g = gyro_heading(t_gyro, yaw_rate)
    course, speed = track_course(t_gps, e, n)
    psi_at_gps = np.interp(t_gps, t_gyro, psi_g)
    rate_at_gps = np.interp(t_gps, t_gyro, np.asarray(yaw_rate, float))
    calm = (speed > min_speed) & (np.abs(rate_at_gps) < max_rate)
    diff = course - psi_at_gps
    # Use the unit vector of the offset, so the mean does not jump at +/- pi.
    grid = np.arange(t_gyro[0], t_gyro[-1] + grid_s, grid_s)
    c = _smooth_weighted(t_gps, np.cos(diff), calm, grid, sigma_s)
    s = _smooth_weighted(t_gps, np.sin(diff), calm, grid, sigma_s)
    wsum = _smooth_weighted(t_gps, calm.astype(float), np.ones(len(t_gps)), grid, sigma_s)
    ok = np.isfinite(c) & np.isfinite(s)
    if not ok.any():
        raise ValueError("no calm GPS samples to fix the heading")
    off = np.unwrap(np.arctan2(s[ok], c[ok]))
    offset = np.interp(t_gyro, grid[ok], off)
    return psi_g + offset, np.interp(t_gyro, grid, np.nan_to_num(wsum))
