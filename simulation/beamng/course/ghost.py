"""Scores a drive from the car's recorded poses, with no cones in the game: lap times at the start gate, virtual cone
hits from the car's footprint, and the tracking error from the line. The `--ghost-cones` option of python -m
beamng.course uses it, so a tracking test does not depend on how the game's cones and car collide.

A sample is (t, x, y, heading, speed) of the car's ref node in level coordinates, with t in s and the heading in
rad. The footprint is a rectangle from the tail to the nose and as wide as the outside of the tires."""
import math

import numpy as np

from beamng.course import score
from beamng.course.geometry import car_geometry

# Poses between two samples come from straight interpolation, at least every this many m, so a fast car does not
# jump over a cone.
DENSE_M = 0.1
# How far along the line the search for the car's place goes, around the last place, in m.
SEARCH_BACK_M = 5.0
SEARCH_AHEAD_M = 25.0


class Line:
    """A closed line in level coordinates, from rows that start with x and y. s is the distance along it from
    point 0."""

    def __init__(self, points):
        self.xy = np.asarray(points, dtype=float)[:, :2]
        seg = np.hypot(*(np.roll(self.xy, -1, axis=0) - self.xy).T)
        self.s = np.concatenate([[0.0], np.cumsum(seg)[:-1]])
        self.length = float(seg.sum())
        self.seg = seg

    def locate(self, x, y, hint=None):
        """The distance along the line of the point nearest to (x, y), and the signed distance to it in m (left of
        the line is positive). With hint, the search covers only the line near that distance."""
        n = len(self.xy)
        if hint is None:
            idx = np.arange(n)
        else:
            i0 = int(np.searchsorted(self.s, (hint - SEARCH_BACK_M) % self.length, side="right") - 1)
            count = int((SEARCH_BACK_M + SEARCH_AHEAD_M) / max(float(np.median(self.seg)), 1e-3)) + 2
            idx = (i0 + np.arange(min(count, n))) % n
        a = self.xy[idx]
        d = self.xy[(idx + 1) % n] - a
        length2 = np.maximum((d ** 2).sum(axis=1), 1e-12)
        f = np.clip(((np.array([x, y]) - a) * d).sum(axis=1) / length2, 0.0, 1.0)
        foot = a + f[:, None] * d
        dist = np.hypot(foot[:, 0] - x, foot[:, 1] - y)
        k = int(np.argmin(dist))
        i = int(idx[k])
        side = d[k, 0] * (y - a[k, 1]) - d[k, 1] * (x - a[k, 0])
        return float((self.s[i] + f[k] * self.seg[i]) % self.length), float(math.copysign(dist[k], side))


def pose_code():
    """Game engine Lua that returns the player vehicle's pose as 'x|y|vx|vy|dx|dy'."""
    return ("local v = be:getPlayerVehicle(0) if not v then return 'no vehicle' end "
            "local p = v:getPosition() local u = v:getVelocity() local d = v:getDirectionVector() "
            "return string.format('%.4f|%.4f|%.4f|%.4f|%.5f|%.5f', p.x, p.y, u.x, u.y, d.x, d.y)")


def parse_pose(text):
    """x, y, heading in rad and speed in m/s from pose_code's answer."""
    x, y, vx, vy, dx, dy = (float(t) for t in text.split("|"))
    return x, y, math.atan2(dy, dx), math.hypot(vx, vy)


def densify(samples, step_m=DENSE_M):
    """The samples with interpolated poses between them, so that no two poses are more than step_m apart."""
    out = []
    for a, b in zip(samples, samples[1:], strict=False):
        n = max(1, int(math.ceil(math.hypot(b[1] - a[1], b[2] - a[2]) / step_m)))
        turn = math.remainder(b[3] - a[3], 2 * math.pi)
        for k in range(n):
            f = k / n
            out.append((a[0] + f * (b[0] - a[0]), a[1] + f * (b[1] - a[1]), a[2] + f * (b[2] - a[2]),
                        a[3] + f * turn, a[4] + f * (b[4] - a[4])))
    if samples:
        out.append(tuple(samples[-1]))
    return out


def footprint_space(x, y, heading, cones, geometry=None):
    """For a pose of the ref node, the space in m between the footprint and each cone circle. cones holds rows of x,
    y and radius, and maybe the cone's index. Zero or less is a hit."""
    g = geometry or car_geometry()
    front = g.nose - g.ref_ahead
    back = -(g.tail + g.ref_ahead)
    c, s = math.cos(heading), math.sin(heading)
    rx, ry = cones[:, 0] - x, cones[:, 1] - y
    along = rx * c + ry * s
    across = -rx * s + ry * c
    dx = np.maximum(np.maximum(back - along, along - front), 0.0)
    dy = np.maximum(np.abs(across) - g.half_width, 0.0)
    return np.hypot(dx, dy) - cones[:, 2]


def lap_marks(samples, gate):
    """Indices and times of the forward crossings of the gate, by the rules of score.Score. The time is interpolated
    between the two samples."""
    marks, last = [], None
    for i, (t, x, y, _, _) in enumerate(samples):
        side = gate.side(x, y)
        if last is not None and last < 0 <= side and gate.within(x, y):
            t0 = samples[i - 1][0]
            marks.append((i, t0 + (t - t0) * (-last) / max(side - last, 1e-12)))
        last = side
    return marks


def evaluate(samples, gate, cones, line=None, geometry=None):
    """Lap times with the virtual hits of each lap, and the tracking error from a Line. cones holds rows of x, y,
    radius and the cone's index, as world_cones() gives them. A cone counts once in each lap, also when it has more
    than one circle. The tracking error covers the complete laps, or the whole drive when it has none."""
    dense = densify(samples)
    marks = lap_marks(dense, gate)
    owner = cones[:, 3].astype(int) if cones.shape[1] > 3 else np.arange(len(cones))
    laps = []
    for (i0, t0), (i1, t1) in zip(marks, marks[1:], strict=False):
        hit = set()
        for _, x, y, heading, _ in dense[i0:i1]:
            hit.update(owner[footprint_space(x, y, heading, cones, geometry) <= 0.0].tolist())
        laps.append({"t": round(float(t1 - t0), 3), "hits": len(hit)})
    out = {"laps": laps, "samples": len(samples)}
    if line is not None and samples:
        lo, hi = (marks[0][0], marks[-1][0]) if len(marks) >= 2 else (0, len(dense))
        err, hint = [], None
        for _, x, y, _, _ in dense[lo:hi]:
            hint, offset = line.locate(x, y, hint)
            err.append(abs(offset))
        err = np.array(err)
        out.update(max_error_m=round(float(err.max()), 3), rms_error_m=round(float(np.sqrt((err ** 2).mean())), 3))
    return out


def world_cones(course, placement):
    """Rows of x, y, radius and the cone's index in level coordinates: one row for a standing cone's base, and the
    circles of geometry.cone_circles() for a lying cone."""
    from beamng.course.geometry import cone_circles

    return np.array([(*placement.apply(x, y), r, i) for i, c in enumerate(course.cones)
                     for x, y, r in cone_circles(c)])


def world_gate(gate):
    """A score.Gate from place.world_gate()'s tuple."""
    return score.Gate(*gate)
