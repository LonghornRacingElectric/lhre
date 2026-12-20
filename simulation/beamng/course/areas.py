"""Named places in a level where a course can go, and the search that fits a course into one. An area is an outline
of flat paved ground in level coordinates, with keep-out circles for objects on it. data/areas.json holds them."""
import json
import math
from dataclasses import dataclass
from pathlib import Path

import numpy as np

AREAS_FILE = Path(__file__).resolve().parent / "data" / "areas.json"
CLEARANCE_M = 3.0
CELL_M = 0.5
STEP_DEG = 5.0


class AreaError(ValueError):
    pass


@dataclass(frozen=True)
class Area:
    level: str
    name: str
    outline: np.ndarray
    keep_out: tuple
    z_m: float
    note: str = ""


@dataclass(frozen=True)
class Placement:
    """Level pose of the course frame: a course point p goes to (x, y) + R(yaw) p."""
    x: float
    y: float
    yaw: float
    clearance_m: float
    fits: bool
    cones_outside: int

    def apply(self, px, py):
        c, s = math.cos(self.yaw), math.sin(self.yaw)
        return self.x + c * px - s * py, self.y + s * px + c * py


def load_areas(path=AREAS_FILE):
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    out = {}
    for level, areas in data.items():
        for name, a in areas.items():
            outline = np.asarray(a["outline"], dtype=float)
            if outline.ndim != 2 or outline.shape[1] != 2 or len(outline) < 3:
                raise AreaError(f"{level}/{name}: the outline needs 3 or more [x, y] points")
            keep = tuple((float(x), float(y), float(r)) for x, y, r in a.get("keep_out", []))
            out[(level, name)] = Area(level, name, outline, keep, float(a["z_m"]), a.get("note", ""))
    return out


def get_area(level, name, path=AREAS_FILE):
    areas = load_areas(path)
    if (level, name) not in areas:
        known = sorted(n for lvl, n in areas if lvl == level)
        raise AreaError(f"no area '{name}' on {level}. Known: {', '.join(known) or 'none'}. See {path.name}.")
    return areas[(level, name)]


def _inside(outline, x, y):
    """Even-odd point in polygon test for arrays of points."""
    inside = np.zeros(x.shape, dtype=bool)
    n = len(outline)
    for i in range(n):
        x1, y1 = outline[i]
        x2, y2 = outline[(i + 1) % n]
        crosses = (y1 > y) != (y2 > y)
        with np.errstate(divide="ignore", invalid="ignore"):
            xc = x1 + (y - y1) * (x2 - x1) / (y2 - y1)
        inside ^= crosses & (x < xc)
    return inside


def _edge_distance(outline, x, y):
    best = np.full(x.shape, np.inf)
    n = len(outline)
    for i in range(n):
        a, b = outline[i], outline[(i + 1) % n]
        d = b - a
        t = np.clip(((x - a[0]) * d[0] + (y - a[1]) * d[1]) / max(float(d @ d), 1e-12), 0.0, 1.0)
        best = np.minimum(best, np.hypot(x - (a[0] + t * d[0]), y - (a[1] + t * d[1])))
    return best


def _clear(area, x, y, clearance):
    ok = _inside(area.outline, x, y) & (_edge_distance(area.outline, x, y) >= clearance)
    for kx, ky, kr in area.keep_out:
        ok &= np.hypot(x - kx, y - ky) >= kr + clearance
    return ok


def allowed_grid(area, clearance=CLEARANCE_M, cell=CELL_M):
    """Cell centres of the area and whether a cone may stand there: inside the outline, at least clearance from its
    edge and from every keep-out circle."""
    lo, hi = area.outline.min(axis=0), area.outline.max(axis=0)
    xs = np.arange(lo[0] + cell / 2, hi[0], cell)
    ys = np.arange(lo[1] + cell / 2, hi[1], cell)
    gx, gy = np.meshgrid(xs, ys)
    return xs, ys, _clear(area, gx, gy, clearance)


def _first_clear(order, xs, ys, px, py, area, clearance):
    """The first cell in order where every point is clear, and the number of clear points there. With no such cell,
    the first cell. The points are px and py about the cell centre."""
    k, size = 0, 1
    while k < len(order):
        part = order[k:k + size]
        good = _clear(area, xs[part[:, 1]][:, None] + px, ys[part[:, 0]][:, None] + py, clearance).all(axis=1)
        if good.any():
            return part[np.argmax(good)], len(px)
        k, size = k + size, min(2 * size, 256)
    i, j = order[0]
    return order[0], int(_clear(area, xs[j] + px, ys[i] + py, clearance).sum())


def course_points(course, start_points):
    """The cones and the car's start footprint points, in the course frame."""
    pts = [(c.x, c.y) for c in course.cones]
    return np.asarray(pts + list(start_points), dtype=float)


def fit(points, area, clearance=CLEARANCE_M, yaw_deg=None, step_deg=STEP_DEG, cell=CELL_M):
    """Finds a level pose for the course points inside the area. It tries each yaw (or only yaw_deg) and keeps the
    one with the most room. The search counts a cone as inside when its cell is allowed. A pose fits only when every
    point itself is clear, not only its cell. Returns the best Placement, which has fits False when no pose holds
    every point."""
    xs, ys, ok = allowed_grid(area, clearance, cell)
    if not ok.any():
        raise AreaError(f"{area.level}/{area.name}: no ground is {clearance:g} m clear of the edge and keep-outs")
    centre = (points.min(axis=0) + points.max(axis=0)) / 2
    rel = points - centre
    yaws = [yaw_deg] if yaw_deg is not None else list(np.arange(0.0, 360.0, step_deg))
    h, w = ok.shape
    best = None
    for deg in yaws:
        th = math.radians(deg)
        c, s = math.cos(th), math.sin(th)
        px = c * rel[:, 0] - s * rel[:, 1]
        py = s * rel[:, 0] + c * rel[:, 1]
        dj = np.rint(px / cell).astype(int)
        di = np.rint(py / cell).astype(int)
        count = np.zeros(ok.shape, dtype=np.int32)
        for a, b in zip(di, dj, strict=True):
            # count[i, j] += ok[i + a, j + b], with cells off the grid counting as not allowed.
            i0, i1 = max(0, -a), min(h, h - a)
            j0, j1 = max(0, -b), min(w, w - b)
            if i0 < i1 and j0 < j1:
                count[i0:i1, j0:j1] += ok[i0 + a:i1 + a, j0 + b:j1 + b]
        top = int(count.max())
        cells = np.argwhere(count == top)
        # Of the best cells, take the one nearest to their middle, so the course has room on every side.
        mid = cells.mean(axis=0)
        order = cells[np.argsort(((cells - mid) ** 2).sum(axis=1), kind="stable")]
        (i, j), inside = order[0], top
        if top == len(points):
            # A point can be up to cell / sqrt(2) from the centre of its cell, so check the points themselves.
            (i, j), inside = _first_clear(order, xs, ys, px, py, area, clearance)
        score = (inside, len(cells))
        if best is None or score > best[0]:
            tx, ty = xs[j], ys[i]
            # The course centre sits at (tx, ty), so the course origin sits at (tx, ty) - R centre.
            ox = tx - (c * centre[0] - s * centre[1])
            oy = ty - (s * centre[0] + c * centre[1])
            best = (score, Placement(float(ox), float(oy), th, clearance, inside == len(points),
                                     len(points) - inside))
    return best[1]
