"""Paths on the ground for the replay viewer: the car's GPS path and a model run's path in one frame.

All paths are in metres east (x) and north (y) of one origin. A heading is
the direction of the car's nose in rad, counterclockwise from east. A course
is the direction of travel. Sideslip is heading minus course.
"""

import numpy as np

from overlay_video.sync import enu  # noqa: F401  (re-exported for build.py)


def unique_fixes(fix_t, lat, lon):
    """One row per GPS fix: the export repeats a fix on each telemetry row until the next one comes."""
    fix_t, lat, lon = (np.asarray(a, float) for a in (fix_t, lat, lon))
    ok = np.isfinite(fix_t) & np.isfinite(lat) & np.isfinite(lon)
    fix_t, lat, lon = fix_t[ok], lat[ok], lon[ok]
    order = np.argsort(fix_t, kind="stable")
    fix_t, lat, lon = fix_t[order], lat[order], lon[order]
    keep = np.r_[True, np.diff(fix_t) > 0]
    return fix_t[keep], lat[keep], lon[keep]


def resample(t_src, x_src, t_new):
    """Linear interpolation, NaN outside the source times."""
    t_src, x_src = np.asarray(t_src, float), np.asarray(x_src, float)
    ok = np.isfinite(x_src)
    if ok.sum() < 2:
        return np.full(np.shape(t_new), np.nan)
    return np.interp(t_new, t_src[ok], x_src[ok], left=np.nan, right=np.nan)


def course(t, x, y, half_s=0.15):
    """Direction of travel in rad (unwrapped), from the position change over +/- half_s."""
    t, x, y = (np.asarray(a, float) for a in (t, x, y))
    xa, xb = np.interp(t - half_s, t, x), np.interp(t + half_s, t, x)
    ya, yb = np.interp(t - half_s, t, y), np.interp(t + half_s, t, y)
    return np.unwrap(np.arctan2(yb - ya, xb - xa))


def rigid(x, y, heading, x0, y0, heading0):
    """Move and turn a path so that its first sample sits at (x0, y0) with heading heading0.

    Returns x, y and the heading, turned by the same angle.
    """
    x, y, heading = (np.asarray(a, float) for a in (x, y, heading))
    turn = heading0 - heading[0]
    c, s = np.cos(turn), np.sin(turn)
    dx, dy = x - x[0], y - y[0]
    return x0 + c * dx - s * dy, y0 + s * dx + c * dy, heading + turn


def _cumtrapz(v, t):
    return np.r_[0.0, np.cumsum(0.5 * (v[1:] + v[:-1]) * np.diff(t))]


def dead_reckon(t, vx, vy, yaw_rate, x0=0.0, y0=0.0, heading0=0.0):
    """A path from body velocities: vx forward, vy to the left, yaw rate counterclockwise, in m/s and rad/s.

    The heading integrates the yaw rate. The velocity turns into the ground
    frame with that heading and integrates to the position.
    """
    t, vx, vy, r = (np.asarray(a, float) for a in (t, vx, vy, yaw_rate))
    heading = heading0 + _cumtrapz(r, t)
    c, s = np.cos(heading), np.sin(heading)
    x = x0 + _cumtrapz(vx * c - vy * s, t)
    y = y0 + _cumtrapz(vx * s + vy * c, t)
    return x, y, heading


def gap(t_a, x_a, y_a, t_b, x_b, y_b, times):
    """Distance in m between path a and path b at each time. NaN where either path has no sample."""
    times = np.asarray(times, float)
    xa, ya = resample(t_a, x_a, times), resample(t_a, y_a, times)
    xb, yb = resample(t_b, x_b, times), resample(t_b, y_b, times)
    return np.hypot(xa - xb, ya - yb)


def first_above(t, values, limit):
    """The first time that values pass limit, or NaN."""
    k = np.flatnonzero(np.asarray(values, float) > limit)
    return float(np.asarray(t, float)[k[0]]) if len(k) else float("nan")


def model_sideslip_deg(vx, vy):
    """Heading minus course of a model run, in deg. vx is the signed forward speed, so a spin reaches 180 deg."""
    return -np.degrees(np.arctan2(np.asarray(vy, float), np.asarray(vx, float)))


def course_frame_to_enu(xc, yc, x_axis_bearing_deg):
    """Course-frame points (x along the course axis, y to its left) to east and north, about the course origin.

    x_axis_bearing_deg is the direction of the course x axis, clockwise from true north.
    """
    b = np.radians(x_axis_bearing_deg)
    ex, nx = np.sin(b), np.cos(b)              # the x axis in east and north
    ey, ny = -nx, ex                           # the y axis: the x axis turned 90 deg counterclockwise
    xc, yc = np.asarray(xc, float), np.asarray(yc, float)
    return xc * ex + yc * ey, xc * nx + yc * ny
