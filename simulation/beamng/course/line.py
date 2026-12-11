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

from beamng.course.layout import CourseError
from beamng.course.place import rear_axle_pose
from beamng.drive.mcp import lua_string

STEP_M = 0.25
GATE_SPACING_M = 2.0
# A gate end farther than this from the centre line is not on this part of the course.
MAX_HALF_WIDTH_M = 8.0
# The fallback line keeps the car's centre this far inside each gate end: half of Orion's 1.42 m width and 0.3 m.
EDGE_M = 1.01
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


def gates(course, spacing_m=GATE_SPACING_M):
    """Left (blue) and right (yellow) boundary points in pairs across the course, in driving order from the start.
    Each pair lies on the normal of a smoothed centre line. The course must be a closed loop."""
    left = np.array([(c.x, c.y) for c in course.cones if c.kind == "blue"])
    right = np.array([(c.x, c.y) for c in course.cones if c.kind == "yellow"])
    if len(left) < 8 or len(right) < 8:
        raise CourseError(f"{course.name}: a racing line needs a closed course with blue and yellow cones")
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


def fallback_xy(pairs, edge_m=EDGE_M, iterations=3000):
    """A minimum-curvature line through the gates: each point slides along its gate to the middle of its neighbours,
    and stays edge_m inside both ends. This minimises the sum of squared second differences, which is the curvature
    for evenly spaced gates."""
    right = pairs[:, 2:]
    across = pairs[:, :2] - right
    width = np.hypot(*across.T)
    unit = across / width[:, None]
    lo = np.minimum(edge_m, width / 2)
    hi = np.maximum(width - edge_m, width / 2)
    s = width / 2
    for _ in range(iterations):
        p = right + unit * s[:, None]
        target = (np.roll(p, 1, axis=0) + np.roll(p, -1, axis=0)) / 2
        s = np.clip(((target - right) * unit).sum(axis=1), lo, hi)
    return right + unit * s[:, None]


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
    return np.array(out)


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
    v = np.full(len(xy), v_max)
    for _ in range(30):
        v = np.minimum(v_max, np.sqrt(lateral_limit(v) / np.maximum(k, 1e-9)))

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
    """The minimum-curvature line and its point-mass speed profile, in line file rows."""
    xy = _resample(fallback_xy(gates(course)), 1.0)
    return line_rows(xy, speed_profile(xy, **limits))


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
    with Path(path).open(newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    if not rows:
        raise CourseError(f"{path} has no line")
    return np.array([[float(r["x_m"]), float(r["y_m"]), float(r["speed_mps"])] for r in rows])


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
