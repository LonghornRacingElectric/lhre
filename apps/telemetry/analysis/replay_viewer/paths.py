"""Paths on the ground for the replay viewer: the car's GPS path and a model run's path in one frame.

All paths are in metres east (x) and north (y) of one origin. A heading is
the direction of the car's nose in rad, counterclockwise from east. A course
is the direction of travel. Sideslip is heading minus course.
"""

import numpy as np

from overlay_video.sync import EARTH_R_M, enu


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


def resample_known(t_src, x_src, t_new):
    """Like resample, but NaN between two source samples when either is NaN. So an unknown stretch stays unknown.

    resample drops NaN samples and interpolates across them. That fills a gap in the sideslip, which is unknown
    under 6 m/s, with a straight line through the whole stop.
    """
    t_src, x_src = np.asarray(t_src, float), np.asarray(x_src, float)
    known = np.interp(t_new, t_src, np.isfinite(x_src).astype(float), left=0.0, right=0.0)
    return np.where(known > 1.0 - 1e-9, resample(t_src, x_src, t_new), np.nan)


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


def offset_point(x, y, heading, forward, left):
    """A point fixed to the car, forward and left of the path point, in m: the GPS point of a ref node path."""
    x, y, heading = (np.asarray(a, float) for a in (x, y, heading))
    c, s = np.cos(heading), np.sin(heading)
    return x + forward * c - left * s, y + forward * s + left * c


def gyro_heading(t_rate, yaw_rate, t, course_rad, sideslip_deg):
    """The car's heading at times t, in rad.

    Where the sideslip is known, the heading is course + sideslip: the gyro heading that the sideslip came from.
    Where it is unknown (at low speed), the integrated yaw rate fills the gap, with its offset taken linearly from
    the known samples on each side. So a gyro bias does not build up across the gap. With no known sideslip the
    heading is the course.
    """
    t_rate, yaw_rate, t = (np.asarray(a, float) for a in (t_rate, yaw_rate, t))
    ok = np.isfinite(yaw_rate)
    psi = np.interp(t, t_rate[ok], _cumtrapz(yaw_rate[ok], t_rate[ok]))
    want = np.asarray(course_rad, float) + np.radians(np.asarray(sideslip_deg, float))
    known = np.isfinite(want)
    if not known.any():
        return np.asarray(course_rad, float)
    # While the car is stopped, the course comes from GPS noise, and its unwrap can gain whole turns. The offset
    # from the gyro drifts slowly, so wrap it and unwrap it over the known samples. Then no turns are swept
    # across the gap.
    off = np.unwrap(np.angle(np.exp(1j * (want - psi)[known])))
    return psi + np.interp(t, t[known], off)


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


def latlon(east, north, lat0, lon0):
    """The inverse of enu: metres east and north of (lat0, lon0) to latitude and longitude, flat earth."""
    lat = lat0 + np.degrees(np.asarray(north, float) / EARTH_R_M)
    lon = lon0 + np.degrees(np.asarray(east, float) / (EARTH_R_M * np.cos(np.radians(lat0))))
    return lat, lon


def level_to_enu(x, y, heading, level_map, lat0, lon0):
    """A model path in game level coordinates to metres east and north of (lat0, lon0).

    level_map is the map that the game capture (python -m beamng.replay.capture) put the course and the real path
    down with: a course YAML's georeference and the course tool's placement, which puts a course point p at
    (x, y) + R(yaw) p. This is its exact inverse, so the model path here and the game video agree. Returns x, y and
    the heading.
    """
    g, p = level_map["georeference"], level_map["placement"]
    x, y, heading = (np.asarray(a, float) for a in (x, y, heading))
    c, s = np.cos(p["yaw"]), np.sin(p["yaw"])
    dx, dy = x - p["x"], y - p["y"]
    e, n = course_frame_to_enu(c * dx + s * dy, -s * dx + c * dy, g["x_axis_bearing_deg"])
    lat, lon = latlon(e, n, g["origin_lat_deg"], g["origin_lon_deg"])
    east, north = enu(lat, lon, lat0, lon0)
    return east, north, heading - p["yaw"] + np.pi / 2 - np.radians(g["x_axis_bearing_deg"])
