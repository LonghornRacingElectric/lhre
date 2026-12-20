"""Racing lines through a cone course for BeamNG's AI. gates() turns the cones into the boundary gates that BobSim's lap
sim reads, read_line() reads BobSim's line and speed profile back, and ai_code() makes the game's AI drive it. When
BobSim is not at hand, fallback_line() makes a minimum-curvature line and a point-mass speed profile here.

A line file has BobSim's qss_lap.csv columns: station_m, x_m, y_m, curvature_per_m, speed_mps, ax_mps2, ay_mps2 and
dt_s, with x and y in the course frame. read_line() needs only x_m, y_m and speed_mps."""
import csv
import json
import math
from pathlib import Path

import numpy as np

from beamng.course.geometry import car_geometry, cone_circles
from beamng.course.layout import CourseError, cone_side
from beamng.course.place import rear_axle_pose
from beamng.drive.mcp import lua_string

STEP_M = 0.25
GATE_SPACING_M = 2.0
# A gate end farther than this from the centre line is not on this part of the course.
MAX_HALF_WIDTH_M = 8.0
# Without cone clearance, fallback_xy() keeps the car's centre this far inside each gate end: half of Orion's 1.42 m
# width and 0.3 m.
EDGE_M = 1.01
# The fallback line keeps the car's centre this far plus half the car's width plus the cone's base radius from every
# cone centre, so the side of the car passes a cone with this much space.
CONE_GAP_M = 0.25
# The fallback line spreads a corner tighter than this radius over more of the course where the cones leave room.
EASE_RADIUS_M = 5.0
# Rounds of the clearance check: each round pushes the gates next to a cone that the smooth line passes too close.
CLEARANCE_ROUNDS = 12
# A slalom or single cone has no cone across the lane. Its corridor then reaches this far past it, on the side where
# the car passes it, in m: about the lane width of an autocross course.
LANE_WIDTH_M = 3.5
# A cone of the other side within this distance of that far point already closes the corridor there, in m.
PARTNER_M = 2.0
# The direction of the course at a slalom or single cone comes from this many cones before and after it, in the
# file's lap order.
TANGENT_CONES = 4
LINE_COLUMNS = ("station_m", "x_m", "y_m", "curvature_per_m", "speed_mps", "ax_mps2", "ay_mps2", "dt_s")


def _resample(loop, step):
    """Points every step along a closed polyline."""
    closed = np.vstack([loop, loop[:1]])
    seg = np.hypot(*np.diff(closed, axis=0).T)
    s = np.concatenate([[0.0], np.cumsum(seg)])
    t = np.arange(0.0, s[-1], step)
    return np.column_stack([np.interp(t, s, closed[:, 0]), np.interp(t, s, closed[:, 1])])


def _from_start(side, x, y, fx, fy):
    """The side in driving order, starting at the cone nearest to the start."""
    i = int(np.argmin(np.hypot(side[:, 0] - x, side[:, 1] - y)))
    side = np.roll(side, -i, axis=0)
    step = side[1] - side[0]
    if step[0] * fx + step[1] * fy < 0:
        side = np.roll(side[::-1], 1, axis=0)
    return side


def _ray_hit(loop, origin, direction):
    """Distance along the ray to the nearest crossing of the closed polyline, or None."""
    a = loop
    b = np.roll(loop, -1, axis=0)
    e = b - a
    w = a - origin
    den = direction[0] * e[:, 1] - direction[1] * e[:, 0]
    with np.errstate(divide="ignore", invalid="ignore"):
        t = (w[:, 0] * e[:, 1] - w[:, 1] * e[:, 0]) / den
        u = (w[:, 0] * direction[1] - w[:, 1] * direction[0]) / den
    ok = (np.abs(den) > 1e-12) & (t > 0) & (t <= MAX_HALF_WIDTH_M) & (u >= 0) & (u <= 1)
    return float(t[ok].min()) if ok.any() else None


def side_points(course):
    """The left and right boundary points, each in the order of the course's cones. A cone's side is where the car
    passes it (layout.cone_side), so blue is left and yellow is right in the fssim files. A slalom or single cone
    also gives a point LANE_WIDTH_M past it on the other side, at right angles to the course, unless a cone of that
    side is near that point. So a slalom gives a corridor that the car weaves through, with each cone on its own
    side. Lying cones give no boundary point: the standing cone of a pointer does.

    The far points need the cones in lap order, as the cone map writes lhr_cones."""
    standing = [c for c in course.cones if not c.lying]
    xy = np.array([(c.x, c.y) for c in standing])
    sides = [cone_side(c) for c in standing]
    out = {"left": [], "right": []}
    for i, (c, side) in enumerate(zip(standing, sides, strict=True)):
        if side not in out:
            continue
        out[side].append(xy[i])
        if c.role not in ("slalom", "single"):
            continue
        n = len(xy)
        ahead = xy[[(i + j) % n for j in range(1, TANGENT_CONES + 1)]].mean(axis=0)
        behind = xy[[(i - j) % n for j in range(1, TANGENT_CONES + 1)]].mean(axis=0)
        t = (ahead - behind) / max(float(np.hypot(*(ahead - behind))), 1e-9)
        other = "right" if side == "left" else "left"
        # A left cone: the car passes on its right, so the corridor reaches to the right.
        far = xy[i] + (1.0 if side == "right" else -1.0) * LANE_WIDTH_M * np.array([-t[1], t[0]])
        partners = [xy[j] for j in range(n) if sides[j] == other]
        if not partners or np.hypot(*(np.array(partners) - far).T).min() > PARTNER_M:
            out[other].append(far)
    return np.array(out["left"]).reshape(-1, 2), np.array(out["right"]).reshape(-1, 2)


def gates(course, spacing_m=GATE_SPACING_M):
    """Left and right boundary points (side_points()) in pairs across the course, in driving order from the start.
    Each pair lies on the normal of a smoothed centre line. The course must be a closed loop."""
    left, right = side_points(course)
    if len(left) < 8 or len(right) < 8:
        raise CourseError(f"{course.name}: a racing line needs a closed course with cones on the left and the right")
    x, y, yaw = rear_axle_pose(course.start)
    fx, fy = math.cos(yaw), math.sin(yaw)
    lpts = _resample(_from_start(left, x, y, fx, fy), STEP_M)
    rpts = _resample(_from_start(right, x, y, fx, fy), STEP_M)
    n = max(len(lpts), len(rpts))
    li = lpts[(np.arange(n) * len(lpts)) // n]
    ri = rpts[(np.arange(n) * len(rpts)) // n]
    centre = (li + ri) / 2
    k = 4 * int(1.0 / STEP_M) + 1
    kernel = np.ones(k) / k
    centre = np.column_stack([np.convolve(np.concatenate([centre[-k:, j], centre[:, j], centre[:k, j]]), kernel,
                                          mode="same")[k:-k] for j in range(2)])
    centre = _resample(centre, spacing_m)
    tangent = np.roll(centre, -1, axis=0) - np.roll(centre, 1, axis=0)
    tangent /= np.hypot(*tangent.T)[:, None]
    normal = np.column_stack([-tangent[:, 1], tangent[:, 0]])
    pairs = []
    for c, nrm in zip(centre, normal, strict=True):
        tl = _ray_hit(lpts, c, nrm)
        tr = _ray_hit(rpts, c, -nrm)
        if tl is not None and tr is not None:
            pairs.append((*(c + tl * nrm), *(c - tr * nrm)))
    if len(pairs) < 0.8 * len(centre):
        raise CourseError(f"{course.name}: only {len(pairs)} of {len(centre)} gates found both cone lines")
    return np.array(pairs)


def edge_bounds(pairs, edge_m=EDGE_M):
    """The stretch of each gate, as distances from its right end, that stays edge_m inside both ends."""
    width = np.hypot(*(pairs[:, :2] - pairs[:, 2:]).T)
    return np.minimum(edge_m, width / 2), np.maximum(width - edge_m, width / 2)


def clearance_bounds(pairs, cones, half_width, gap=CONE_GAP_M, extra=None):
    """The stretch of each gate, as distances from its right end, where the car's centre keeps half_width, the cone's
    radius and gap from every cone centre. cones holds rows of x, y and base radius. extra adds to the space at single
    gates. Where cones leave more than one stretch, the longest one counts. Where they leave none, the gate's middle
    counts, and the clearance check reports the cone."""
    right = pairs[:, 2:]
    across = pairs[:, :2] - right
    width = np.hypot(*across.T)
    unit = across / width[:, None]
    extra = np.zeros(len(pairs)) if extra is None else extra
    lo, hi = np.empty(len(pairs)), np.empty(len(pairs))
    for g in range(len(pairs)):
        need = half_width + cones[:, 2] + gap + extra[g]
        rel = cones[:, :2] - right[g]
        along = rel @ unit[g]
        off = np.abs(rel[:, 0] * unit[g, 1] - rel[:, 1] * unit[g, 0])
        near = off < need
        half = np.sqrt(need[near] ** 2 - off[near] ** 2)
        pieces, start = [], 0.0
        for a, b in sorted(zip(along[near] - half, along[near] + half, strict=True)):
            if a > start:
                pieces.append((start, min(a, width[g])))
            start = max(start, b)
        if start < width[g]:
            pieces.append((start, width[g]))
        pieces = [p for p in pieces if p[1] > p[0]]
        lo[g], hi[g] = max(pieces, key=lambda p: p[1] - p[0]) if pieces else (width[g] / 2, width[g] / 2)
    return lo, hi


def fallback_xy(pairs, bounds=None, ease_radius_m=EASE_RADIUS_M, iterations=6000, start=None):
    """A minimum-curvature line through the gates. Each point slides along its gate, inside bounds (from edge_bounds()
    or clearance_bounds()), to make the sum of squared second differences small. That sum is the curvature for evenly
    spaced gates. Every 100 steps, a point that turns tighter than ease_radius_m gets more weight, so the turn spreads
    over its neighbours where the bounds leave room. start gives the first positions along the gates."""
    right = pairs[:, 2:]
    across = pairs[:, :2] - right
    width = np.hypot(*across.T)
    unit = across / width[:, None]
    lo, hi = edge_bounds(pairs) if bounds is None else bounds
    s = np.clip(width / 2 if start is None else start, lo, hi)
    w = np.ones(len(pairs))
    for i in range(iterations):
        p = right + unit * s[:, None]
        if ease_radius_m and i % 100 == 99:
            tight = np.abs(curvature(p)) * ease_radius_m - 1.0
            w = np.minimum(w * (1.0 + np.clip(tight, 0.0, 1.0)), 1e4)
        d = np.roll(p, 1, axis=0) - 2 * p + np.roll(p, -1, axis=0)
        wd = w[:, None] * d
        grad = np.roll(wd, 1, axis=0) - 2 * wd + np.roll(wd, -1, axis=0)
        diag = np.roll(w, 1) + 4 * w + np.roll(w, -1)
        s = np.clip(s - 0.5 * (grad * unit).sum(axis=1) / diag, lo, hi)
    return right + unit * s[:, None]


def _catmull_rom(points, step):
    """A smooth closed curve through the points (centripetal Catmull-Rom), as a polyline with about step between
    points."""
    n = len(points)
    out = []
    for i in range(n):
        p0, p1, p2, p3 = (points[(i + k) % n] for k in (-1, 0, 1, 2))
        t0 = 0.0
        t1 = t0 + max(np.hypot(*(p1 - p0)), 1e-9) ** 0.5
        t2 = t1 + max(np.hypot(*(p2 - p1)), 1e-9) ** 0.5
        t3 = t2 + max(np.hypot(*(p3 - p2)), 1e-9) ** 0.5
        count = max(2, int(math.ceil(np.hypot(*(p2 - p1)) / step)))
        t = np.linspace(t1, t2, count, endpoint=False)[:, None]
        a1 = (t1 - t) / (t1 - t0) * p0 + (t - t0) / (t1 - t0) * p1
        a2 = (t2 - t) / (t2 - t1) * p1 + (t - t1) / (t2 - t1) * p2
        a3 = (t3 - t) / (t3 - t2) * p2 + (t - t2) / (t3 - t2) * p3
        b1 = (t2 - t) / (t2 - t0) * a1 + (t - t0) / (t2 - t0) * a2
        b2 = (t3 - t) / (t3 - t1) * a2 + (t - t1) / (t3 - t1) * a3
        out.append((t2 - t) / (t2 - t1) * b1 + (t - t1) / (t2 - t1) * b2)
    return np.vstack(out)


def course_cones(course):
    """Rows of x, y, radius in m and the cone's index for the footprint of every cone of the course, in the course
    frame: the base of a standing cone, or the circles that cover a lying one (geometry.cone_circles)."""
    return np.array([(x, y, r, i) for i, c in enumerate(course.cones) for x, y, r in cone_circles(c)])


def cone_clearance(xy, cones, half_width):
    """For each point of a line, the space in m between the car's side and the nearest cone's base, and that cone's
    index. Negative space is an overlap."""
    d = np.hypot(xy[:, None, 0] - cones[None, :, 0], xy[:, None, 1] - cones[None, :, 1]) - cones[None, :, 2]
    nearest = np.argmin(d, axis=1)
    return d[np.arange(len(xy)), nearest] - half_width, nearest


def clear_fallback_xy(course, gap=CONE_GAP_M, ease_radius_m=EASE_RADIUS_M, step_m=1.0):
    """The fallback line as a smooth curve every step_m, with the car's side at least gap from every cone and from
    the boundary line between cones, where the gates leave room. Each round finds the points of the smooth curve that pass a cone with less space and widens the
    space at the gates next to them. Returns the points and the least space in m."""
    pairs = gates(course)
    cones = course_cones(course)
    half_width = car_geometry().half_width
    extra = np.zeros(len(pairs))
    s = None
    across = pairs[:, :2] - pairs[:, 2:]
    width = np.hypot(*across.T)
    # The car also stays inside the boundary line between two cones, with the same gap.
    edge_lo, edge_hi = edge_bounds(pairs, half_width + gap)
    for _ in range(CLEARANCE_ROUNDS):
        lo, hi = clearance_bounds(pairs, cones, half_width, gap, extra)
        bounds = (np.maximum(lo, np.minimum(edge_lo, hi)), np.minimum(hi, np.maximum(edge_hi, lo)))
        xy = fallback_xy(pairs, bounds, ease_radius_m, start=s)
        s = ((xy - pairs[:, 2:]) * across).sum(axis=1) / width
        # Check the line as it is used: straight steps of step_m along the smooth curve.
        smooth = _resample(_catmull_rom(xy, STEP_M / 2), step_m)
        dense = _resample(smooth, STEP_M / 2)
        space, _ = cone_clearance(dense, cones, half_width)
        short = space < gap - 1e-3
        if not short.any():
            break
        more = np.zeros(len(pairs))
        for p, need in zip(dense[short], gap - space[short], strict=True):
            near = np.argsort(np.hypot(xy[:, 0] - p[0], xy[:, 1] - p[1]))[:2]
            more[near] = np.maximum(more[near], need + 0.02)
        extra += more
    return smooth, float(space.min())


def curvature(xy):
    """Signed curvature in 1/m at each point of a closed line, from the circle through it and its neighbours."""
    a, b, c = np.roll(xy, 1, axis=0), xy, np.roll(xy, -1, axis=0)
    cross = (b[:, 0] - a[:, 0]) * (c[:, 1] - a[:, 1]) - (b[:, 1] - a[:, 1]) * (c[:, 0] - a[:, 0])
    sides = np.hypot(*(b - a).T) * np.hypot(*(c - b).T) * np.hypot(*(c - a).T)
    return 2 * cross / np.maximum(sides, 1e-12)


def speed_profile(xy, ay_max=12.0, ax_max=8.0, brake_max=12.0, v_max=30.0):
    """Point-mass speeds in m/s around a closed line: the grip limit in each corner, then the acceleration and braking
    limits forward and backward. Two passes around the loop carry the limits across the start."""
    ds = np.hypot(*(np.roll(xy, -1, axis=0) - xy).T)
    v = np.minimum(v_max, np.sqrt(ay_max / np.maximum(np.abs(curvature(xy)), 1e-9)))
    n = len(v)
    for _ in range(2):
        for i in range(1, 2 * n):
            v[i % n] = min(v[i % n], math.sqrt(v[(i - 1) % n] ** 2 + 2 * ax_max * ds[(i - 1) % n]))
        for i in range(2 * n - 2, -1, -1):
            v[i % n] = min(v[i % n], math.sqrt(v[(i + 1) % n] ** 2 + 2 * brake_max * ds[i % n]))
    return v


def read_ggv(path):
    """The limits of a BobSim GGV CSV against speed: the most lateral acceleration, and the drive and brake
    acceleration with no lateral acceleration, all in m/s^2."""
    try:
        with Path(path).open(newline="", encoding="utf-8") as f:
            rows = list(csv.DictReader(f))
        if not rows:
            raise CourseError(f"{path} has no GGV rows")
        speeds = sorted({float(r["speed_mps"]) for r in rows})
        out = []
        for v in speeds:
            slice_ = [r for r in rows if float(r["speed_mps"]) == v]
            straight = min(slice_, key=lambda r: abs(float(r["ay_mps2"])))
            out.append((v, max(abs(float(r["ay_mps2"])) for r in slice_), float(straight["ax_accel_mps2"]),
                        float(straight["ax_brake_mps2"])))
    except CourseError:
        raise
    except (KeyError, TypeError, ValueError) as err:
        raise CourseError(f"{path} is not a GGV CSV with numbers in speed_mps, ay_mps2, ax_accel_mps2 and "
                          f"ax_brake_mps2: {err!r}") from err
    return np.array(out)


def corner_speeds(k, lateral_limit, knots, v_max):
    """The highest speed in m/s at each point with v^2 k within lateral_limit(v) at that speed and at every lower
    speed. lateral_limit is linear between the knots, so the demand less the limit is convex there: the first knot
    where the corner fails ends the piece that holds the speed, and a bisection in that piece finds it."""
    edges = np.unique(np.concatenate([[0.0], knots[(knots > 0.0) & (knots < v_max)], [float(v_max)]]))
    over = k[:, None] * edges ** 2 > lateral_limit(edges)
    v = np.full(len(k), float(v_max))
    rows = np.flatnonzero(over.any(axis=1))
    first = over[rows].argmax(axis=1)
    lo, hi, kr = edges[np.maximum(first - 1, 0)], edges[first], k[rows]
    for _ in range(60):
        mid = (lo + hi) / 2
        bad = kr * mid ** 2 > lateral_limit(mid)
        lo, hi = np.where(bad, lo, mid), np.where(bad, mid, hi)
    v[rows] = lo
    return v


def grip_profile(xy, ggv, lateral=1.0, braking=1.0, traction=1.0, v_max=40.0):
    """Point-mass speeds in m/s around a closed line from GGV limits. Each factor scales one limit of the GGV:
    lateral the most lateral acceleration, braking the straight-line braking, and traction the most drive
    acceleration that the tires give. Drive acceleration keeps the GGV's power limit. A corner uses the friction
    ellipse of the lateral and the longitudinal limit. The factors are relative to the GGV in use, not to a car."""
    speeds, ay, accel, brake = ggv.T
    traction_limit = traction * accel.max()

    def lateral_limit(v):
        return lateral * np.interp(v, speeds, ay)

    def drive_limit(v):
        return min(float(np.interp(v, speeds, accel)), traction_limit)

    def brake_limit(v):
        return -braking * float(np.interp(v, speeds, brake))

    k = np.abs(curvature(xy))
    ds = np.hypot(*(np.roll(xy, -1, axis=0) - xy).T)
    v = corner_speeds(k, lateral_limit, speeds, v_max)

    def ellipse(i):
        used = v[i] ** 2 * k[i] / max(float(lateral_limit(v[i])), 1e-9)
        return math.sqrt(max(0.0, 1.0 - min(1.0, used) ** 2))

    n = len(v)
    for _ in range(2):
        for i in range(1, 2 * n):
            j, p = i % n, (i - 1) % n
            v[j] = min(v[j], math.sqrt(v[p] ** 2 + 2 * max(drive_limit(v[p]), 0.0) * ellipse(p) * ds[p]))
        for i in range(2 * n - 2, -1, -1):
            j, q = i % n, (i + 1) % n
            v[j] = min(v[j], math.sqrt(v[q] ** 2 + 2 * brake_limit(v[q]) * ellipse(q) * ds[j]))
    return v


def line_rows(xy, speed):
    """Rows in the line file columns. dt_s is the time to the next point at the mean speed of the two."""
    ds = np.hypot(*(np.roll(xy, -1, axis=0) - xy).T)
    station = np.concatenate([[0.0], np.cumsum(ds)[:-1]])
    v_next = np.roll(speed, -1)
    dt = ds / np.maximum((speed + v_next) / 2, 1e-6)
    kappa = curvature(xy)
    ax = (v_next ** 2 - speed ** 2) / np.maximum(2 * ds, 1e-9)
    return np.column_stack([station, xy, kappa, speed, ax, speed ** 2 * kappa, dt])


def fallback_line(course, **limits):
    """The minimum-curvature line with cone clearance and its point-mass speed profile, in line file rows, and the
    least space in m between the car's side and a cone."""
    xy, space = clear_fallback_xy(course)
    return line_rows(xy, speed_profile(xy, **limits)), space


def write_line_csv(rows, path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(LINE_COLUMNS)
        for row in rows:
            w.writerow([f"{v:.6g}" for v in row])
    return path


def write_boundary_csv(pairs, path):
    """The gates in the CSV that BobSim's TrackCorridor.from_csv reads."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(["left_x_m", "left_y_m", "right_x_m", "right_y_m"])
        for row in pairs:
            w.writerow([f"{v:.4f}" for v in row])
    return path


def read_line(path):
    """BobSim's qss_lap.csv: x and y in the course frame and the speed in m/s at each station."""
    try:
        with Path(path).open(newline="", encoding="utf-8") as f:
            rows = list(csv.DictReader(f))
        if not rows:
            raise CourseError(f"{path} has no line")
        return np.array([[float(r["x_m"]), float(r["y_m"]), float(r["speed_mps"])] for r in rows])
    except CourseError:
        raise
    except (KeyError, TypeError, ValueError) as err:
        raise CourseError(f"{path} is not a line CSV with numbers in x_m, y_m and speed_mps: {err!r}") from err


def lap_time(line):
    """The lap time in s that the line's speeds give, from read_line() rows."""
    xy, v = line[:, :2], line[:, 2]
    ds = np.hypot(*(np.roll(xy, -1, axis=0) - xy).T)
    return float(np.sum(ds / np.maximum((v + np.roll(v, -1)) / 2, 1e-6)))


def world_line(line, placement, step_m=1.0):
    """The line in level coordinates, thinned to about one point each step_m, starting at the station nearest to
    BobSim's station 0. Speeds are kept."""
    out = [line[0]]
    for p in line[1:]:
        if math.hypot(p[0] - out[-1][0], p[1] - out[-1][1]) >= step_m:
            out.append(p)
    return [(*placement.apply(x, y), v) for x, y, v in out]


def vehicle_code(code):
    """Game engine Lua that runs this code in the player vehicle's Lua."""
    return f"be:getPlayerVehicle(0):queueLuaCommand({lua_string(code)}) return 'ok'"


def ai_code(points, z, laps=1, aggression=1.0):
    """Vehicle Lua that makes the AI drive the closed line for this many laps at its speeds. The game puts the car on
    the first point, facing the second. BeamNGpy's ai.set_line on BeamNG.tech calls the same ai.driveUsingPath."""
    nodes = [[round(x, 3), round(y, 3), round(v, 3)] for x, y, v in points]
    nodes.append(nodes[0])
    return (f"local n = jsonDecode({lua_string(json.dumps(nodes))}) local s = {{}} "
            f"for i, p in ipairs(n) do s[i] = {{x = p[1], y = p[2], z = {z!r}, v = p[3]}} end "
            f"ai.driveUsingPath({{script = s, noOfLaps = {int(laps)}, aggression = {aggression!r}}}) ai.stateChanged()")
