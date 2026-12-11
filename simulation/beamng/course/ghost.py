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
    """For a pose of the ref node, the space in m between the footprint and the base of each cone. cones holds rows
    of x, y and base radius. Zero or less is a hit."""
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


def evaluate(samples, gate, cones, path=None, geometry=None):
    """Lap times with the virtual hits of each lap, and the tracking error. A cone counts once in each lap. The
    tracking error covers the complete laps, or the whole drive when it has none."""
    dense = densify(samples)
    marks = lap_marks(dense, gate)
    laps = []
    for (i0, t0), (i1, t1) in zip(marks, marks[1:], strict=False):
        hit = set()
        for _, x, y, heading, _ in dense[i0:i1]:
            hit.update(np.flatnonzero(footprint_space(x, y, heading, cones, geometry) <= 0.0).tolist())
        laps.append({"t": round(float(t1 - t0), 3), "hits": len(hit)})
    out = {"laps": laps, "samples": len(samples)}
    if path is not None and samples:
        lo, hi = (marks[0][0], marks[-1][0]) if len(marks) >= 2 else (0, len(dense))
        err, hint = [], None
        for _, x, y, _, _ in dense[lo:hi]:
            hint, offset = path.locate(x, y, hint)
            err.append(abs(offset))
        err = np.array(err)
        out.update(max_error_m=round(float(err.max()), 3), rms_error_m=round(float(np.sqrt((err ** 2).mean())), 3))
    return out


def world_cones(course, placement):
    """Rows of x, y and base radius for the cones in level coordinates."""
    from beamng.course.geometry import cone_radii

    radii = cone_radii()
    return np.array([(*placement.apply(c.x, c.y), radii[c.kind]) for c in course.cones])


def world_gate(gate):
    """A score.Gate from place.world_gate()'s tuple."""
    return score.Gate(*gate)
