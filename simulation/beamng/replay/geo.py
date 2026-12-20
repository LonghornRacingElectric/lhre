"""From the drive day's GPS to a BeamNG level: the course YAML's georeference, then the course tool's placement.

The replay viewer gives the car's path in metres east and north of the car's GPS position at the window start. A
course YAML with an `lhr_georeference` block puts its course frame on the ground: the origin's latitude and
longitude, and the bearing of its x axis. The course tool's placement then puts the course frame in the level. A
heading here is in rad, counterclockwise from the x axis of its frame (east for east-north).
"""
import math

import numpy as np

# The radius of the flat-earth projection. The replay viewer and overlay_video use the same one.
EARTH_R_M = 6378137.0


def enu(lat, lon, lat0, lon0):
    """Metres east and north of (lat0, lon0), flat earth."""
    x = np.radians(np.asarray(lon, float) - lon0) * EARTH_R_M * math.cos(math.radians(lat0))
    y = np.radians(np.asarray(lat, float) - lat0) * EARTH_R_M
    return x, y


def latlon(east, north, lat0, lon0):
    """The inverse of enu."""
    lat = lat0 + np.degrees(np.asarray(north, float) / EARTH_R_M)
    lon = lon0 + np.degrees(np.asarray(east, float) / (EARTH_R_M * math.cos(math.radians(lat0))))
    return lat, lon


def x_axis_heading(x_axis_bearing_deg):
    """The course x axis as a heading in east-north: counterclockwise from east."""
    return math.pi / 2 - math.radians(x_axis_bearing_deg)


def enu_to_course(east, north, x_axis_bearing_deg):
    """East and north about the course origin to the course frame (x along the course axis, y to its left)."""
    a = x_axis_heading(x_axis_bearing_deg)
    c, s = math.cos(a), math.sin(a)
    east, north = np.asarray(east, float), np.asarray(north, float)
    return c * east + s * north, -s * east + c * north


class LevelMap:
    """GPS and east-north paths to level coordinates.

    georef: the course YAML's lhr_georeference block. placement: the course tool's Placement, which has apply(x, y)
    and yaw.
    """

    def __init__(self, georef, placement):
        self.lat0 = float(georef["origin_lat_deg"])
        self.lon0 = float(georef["origin_lon_deg"])
        self.bearing = float(georef["x_axis_bearing_deg"])
        self.placement = placement

    def from_latlon(self, lat, lon):
        e, n = enu(lat, lon, self.lat0, self.lon0)
        return self._course_to_level(*enu_to_course(e, n, self.bearing))

    def from_enu(self, east, north, lat0, lon0):
        """A path in metres east and north of (lat0, lon0), as the replay viewer writes it."""
        return self.from_latlon(*latlon(east, north, lat0, lon0))

    def heading(self, heading_enu):
        """A heading in east-north to a level yaw."""
        return np.asarray(heading_enu, float) - x_axis_heading(self.bearing) + self.placement.yaw

    def _course_to_level(self, x, y):
        x, y = np.atleast_1d(np.asarray(x, float)), np.atleast_1d(np.asarray(y, float))
        pts = [self.placement.apply(float(a), float(b)) for a, b in zip(x, y, strict=True)]
        return np.array([p[0] for p in pts]), np.array([p[1] for p in pts])


def rigid_to_pose(x, y, heading, x0, y0, heading0, at=0):
    """Move and turn a path so that its sample `at` sits at (x0, y0) with heading heading0. Returns x, y, heading."""
    x, y, heading = (np.asarray(a, float) for a in (x, y, heading))
    turn = heading0 - heading[at]
    c, s = math.cos(turn), math.sin(turn)
    dx, dy = x - x[at], y - y[at]
    return x0 + c * dx - s * dy, y0 + s * dx + c * dy, heading + turn


def unwrap(heading):
    """np.unwrap of the headings that are known, in rad. A missing heading (nan) stays nan. np.unwrap alone makes
    every heading after a nan nan, and the replay viewer writes null headings where it has no GPS."""
    heading = np.asarray(heading, float)
    out = np.full(heading.shape, math.nan)
    known = np.isfinite(heading)
    out[known] = np.unwrap(heading[known])
    return out


def offset_point(x, y, heading, forward_m, left_m):
    """A point fixed to the car, forward and left of the path point, for a GPS antenna that is not at the ref node."""
    x, y, heading = (np.asarray(a, float) for a in (x, y, heading))
    c, s = np.cos(heading), np.sin(heading)
    return x + forward_m * c - left_m * s, y + forward_m * s + left_m * c
