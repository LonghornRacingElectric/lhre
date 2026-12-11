import io
import json
import math
import re

import numpy as np
import pytest

from beamng import paths
from beamng.course import areas, cli, follow, ghost, line, place, score
from beamng.course.geometry import car_geometry, cone_radii
from beamng.course.layout import Cone, Course, Pose, load_course

WORLDS = paths.REPO / "autonomy" / "ros2" / "src" / "lhr_gazebo" / "worlds"
FSG = WORLDS / "amz_fsg.sdf"
COTA = paths.BEAMNG / "course" / "data" / "cota_lot_e_2026_12_08.yaml"


def radius_over(xy, span):
    """Radius in m of the circle through each point and the points span steps before and after it."""
    a, b, c = np.roll(xy, span, axis=0), xy, np.roll(xy, -span, axis=0)
    cross = (b[:, 0] - a[:, 0]) * (c[:, 1] - a[:, 1]) - (b[:, 1] - a[:, 1]) * (c[:, 0] - a[:, 0])
    sides = np.hypot(*(b - a).T) * np.hypot(*(c - b).T) * np.hypot(*(c - a).T)
    return sides / np.maximum(2 * np.abs(cross), 1e-12)


class KinematicCar:
    """A kinematic bicycle at the rear axle with the game's input conventions, a steering rate limit, and the
    measured throttle and brake gains. The inputs act one control step late, as they do in the game."""

    def __init__(self, x=0.0, y=0.0, yaw=0.0, geometry=None, understeer=0.0):
        self.g = geometry or car_geometry()
        self.rx, self.ry, self.yaw, self.v, self.delta = x, y, yaw, 0.0, 0.0
        self.inputs = {"throttle": 0.0, "brake": 0.0, "steering": 0.0}
        # Road-wheel angle in rad that the car needs for each m/s^2 of lateral acceleration, on top of the
        # kinematic angle.
        self.understeer = understeer

    def place_ref(self, x, y, yaw):
        self.yaw = yaw
        self.rx, self.ry = x - self.g.ref_ahead * math.cos(yaw), y - self.g.ref_ahead * math.sin(yaw)
        self.v = self.delta = 0.0

    def pose(self):
        return (self.rx + self.g.ref_ahead * math.cos(self.yaw), self.ry + self.g.ref_ahead * math.sin(self.yaw),
                self.yaw, self.v)

    def step(self, dt):
        want = -self.inputs["steering"] * self.g.steer_max_rad
        self.delta += max(-10 * dt, min(10 * dt, want - self.delta))
        a = (self.inputs["throttle"] * follow.ACCEL_PER_THROTTLE - self.inputs["brake"] * follow.DECEL_PER_BRAKE
             - 0.002 * self.v ** 2)
        self.v = max(0.0, self.v + a * dt)
        self.rx += self.v * math.cos(self.yaw) * dt
        self.ry += self.v * math.sin(self.yaw) * dt
        # The steady-state curvature of a car with an understeer gradient: angle = wheelbase * k + understeer * ay.
        curvature = math.tan(self.delta) / (self.g.wheelbase + self.understeer * self.v ** 2)
        self.yaw += self.v * curvature * dt


def drive(path, seconds, dt=0.01, understeer=0.0):
    """Drives the follower on the kinematic car from the start of the path. Returns the samples."""
    p0, p1 = path.point_at(0.0), path.point_at(1.0)
    car = KinematicCar(understeer=understeer)
    car.place_ref(*p0, math.atan2(p1[1] - p0[1], p1[0] - p0[0]))
    f = follow.Follower(path)
    samples, t = [], 0.0
    while t < seconds:
        x, y, yaw, v = car.pose()
        samples.append((t, x, y, yaw, v))
        out = f.step(x, y, yaw, v, dt)
        car.step(dt)
        car.inputs = {k: out[k] for k in ("throttle", "brake", "steering")}
        t += dt
    return samples


# Car and cone sizes


def test_the_car_sizes_come_from_the_generator_inputs():
    g = car_geometry()
    assert g.wheelbase == pytest.approx(1.5494)
    assert g.nose == pytest.approx(place.orion_offsets()["nose"]) and g.ref_ahead == pytest.approx(0.6294)
    # The widest part is the tire: half the 1.2122 m track and half the 0.1905 m tire.
    assert g.half_width == pytest.approx(1.2122 / 2 + 0.1905 / 2, abs=1e-3)
    assert g.steer_max_rad == pytest.approx(0.55)
    assert g.steering_ratio == pytest.approx(g.steering_wheel_lock_deg / math.degrees(0.55))
    assert 3.0 < g.steering_ratio < 5.0


def test_cone_radii_are_half_the_base_width():
    r = cone_radii()
    assert r["blue"] == r["yellow"] == r["orange_small"] == pytest.approx(0.114)
    assert r["orange_large"] == pytest.approx(0.1425)


# Fallback line with cone clearance


def test_clearance_bounds_keep_the_space_from_a_cone_in_the_gate():
    pairs = np.array([[0.0, 6.0, 0.0, 0.0]])  # one gate from y = 0 (right end) to y = 6 (left end)
    cones = np.array([[0.0, 2.0, 0.1]])
    lo, hi = line.clearance_bounds(pairs, cones, half_width=0.7, gap=0.2)
    assert lo[0] == pytest.approx(3.0) and hi[0] == pytest.approx(6.0)  # 2 + 0.7 + 0.1 + 0.2; the longer side
    lo, hi = line.clearance_bounds(pairs, cones, half_width=0.7, gap=0.2, extra=np.array([0.5]))
    assert lo[0] == pytest.approx(3.5)


@pytest.mark.parametrize("course_file", [FSG, WORLDS / "amz_fsi.sdf", COTA])
def test_the_fallback_line_keeps_the_gap_from_every_cone(course_file):
    course = load_course(course_file)
    rows, space = line.fallback_line(course)
    assert space >= line.CONE_GAP_M - 1e-3
    dense = line._resample(rows[:, 1:3], 0.05)
    got, _ = line.cone_clearance(dense, line.course_cones(course), car_geometry().half_width)
    assert got.min() >= line.CONE_GAP_M - 0.01


def test_the_fallback_line_eases_the_tight_hairpin():
    course = load_course(WORLDS / "amz_fsi.sdf")
    xy, _ = line.clear_fallback_xy(course)
    old = line._resample(line.fallback_xy(line.gates(course), ease_radius_m=0), 1.0)
    assert radius_over(xy, 2).min() > 4.5 > radius_over(old, 2).min()


# Path follower


def test_steering_input_is_positive_to_the_right_and_stops_at_full_lock():
    assert follow.steer_input(0.1, 0.55) == pytest.approx(-0.1 / 0.55)
    assert follow.steer_input(-1.0, 0.55) == 1.0 and follow.steer_input(1.0, 0.55) == -1.0


def test_pure_pursuit_on_a_circle_gives_the_kinematic_angle():
    r, wheelbase, ahead = 8.0, 1.5494, 3.0
    theta = 2 * math.asin(ahead / (2 * r))  # the target on the circle, ahead from the rear axle at (r, 0)
    target = (r * math.cos(theta), r * math.sin(theta))
    angle = follow.pure_pursuit(r, 0.0, math.pi / 2, target, wheelbase)
    assert angle == pytest.approx(math.atan(wheelbase / r), rel=1e-6)


def test_the_path_gives_the_distance_along_and_the_side():
    path = follow.Path([(0, 0, 5), (10, 0, 10), (10, 10, 15), (0, 10, 10)])
    s, offset = path.locate(4.0, 0.5)
    assert s == pytest.approx(4.0) and offset == pytest.approx(0.5)  # left of the line is positive
    s, offset = path.locate(4.0, -0.5, hint=3.0)
    assert offset == pytest.approx(-0.5)
    assert path.speed_at(5.0) == pytest.approx(7.5) and path.length == pytest.approx(40.0)
    # The acceleration at a point comes from the speeds of its neighbours, here 10 m away on each side.
    assert path.accel_at(10.5) == pytest.approx((15 ** 2 - 5 ** 2) / 40)
    assert np.allclose(path.point_at(45.0), (5.0, 0.0))


def test_the_speed_loop_does_not_lock_the_wheels_or_reverse_at_a_standstill():
    loop = follow.SpeedLoop()
    assert loop.step(5.0, 0.0, 30.0, 0.01) == (0.0, follow.BRAKE_MAX)
    assert follow.SpeedLoop().step(0.0, -20.0, 0.5, 0.01) == (0.0, 0.0)
    assert follow.SpeedLoop().step(10.0, -1.0, 10.2, 0.01) == (0.0, 0.0)  # a small slow-down coasts
    throttle, brake = follow.SpeedLoop().step(20.0, 0.0, 10.0, 0.01)
    assert throttle == 1.0 and brake == 0.0


@pytest.mark.parametrize("understeer, max_error", [(0.0, 0.45), (0.02, 0.6)])
def test_the_follower_tracks_the_fsg_line_on_a_kinematic_car(understeer, max_error):
    # 0.02 rad for each m/s^2 is twice the understeer that the follower's feedforward expects. The curvature loop
    # makes up the rest.
    course = load_course(FSG)
    rows, _ = line.fallback_line(course)
    path = follow.Path(rows[:, [1, 2, 4]])
    samples = drive(path, 45.0, understeer=understeer)
    gate = ghost.world_gate(place.world_gate(course, areas.Placement(0.0, 0.0, 0.0, 3.0, True, 0)))
    result = ghost.evaluate(samples, gate, line.course_cones(course), path)
    assert len(result["laps"]) == 2 and all(lap["hits"] <= 5 for lap in result["laps"])
    assert result["max_error_m"] < max_error and result["rms_error_m"] < 0.25
    lap = line.lap_time(rows[:, [1, 2, 4]])
    assert all(abs(lap_["t"] - lap) < 0.05 * lap for lap_ in result["laps"])


def test_without_the_curvature_loop_an_understeering_car_leaves_the_line(monkeypatch):
    monkeypatch.setattr(follow, "CURVATURE_KP", 0.0)
    monkeypatch.setattr(follow, "CURVATURE_KI", 0.0)
    course = load_course(FSG)
    rows, _ = line.fallback_line(course)
    path = follow.Path(rows[:, [1, 2, 4]])
    samples = drive(path, 25.0, understeer=0.02)
    # With the loop the same car stays within 0.6 m (the test above). Without it, it runs wide by more.
    assert path.errors(np.array([s[1:3] for s in samples])).max() > 1.0


def test_the_follower_slows_down_when_the_line_needs_more_than_the_lateral_limit():
    # A circle of 10 m radius at 20 m/s needs 40 m/s^2. The follower brakes toward sqrt(18 * 10) = 13.4 m/s.
    circle = [(10 * math.cos(a), 10 * math.sin(a), 20.0) for a in np.linspace(0, 2 * math.pi, 120, endpoint=False)]
    f = follow.Follower(follow.Path(circle))
    out = f.step(10.0 + car_geometry().ref_ahead * 0.0, 0.0, math.pi / 2, 20.0, 0.01)
    assert out["brake"] > 0.0 and out["throttle"] == 0.0


def test_control_code_sends_the_inputs_and_reads_the_pose():
    code = follow.control_code(0.25, 0.0, -0.5)
    assert "input.event('throttle', 0.2500, FILTER_DIRECT)" in code and "'steering', -0.5000" in code
    assert "queueLuaCommand" in code and "getDirectionVector" in code
    x, y, yaw, v = follow.parse_pose("1.0|2.0|3.0|4.0|0.0|1.0")
    assert (x, y, v) == (1.0, 2.0, 5.0) and yaw == pytest.approx(math.pi / 2)


# Ghost cones


def test_a_cone_under_the_footprint_is_hit_and_one_beside_it_is_not():
    g = car_geometry()
    cones = np.array([[1.0, 0.0, 0.114], [1.0, g.half_width + 0.2, 0.114], [1.0, g.half_width + 0.1, 0.114],
                      [g.nose - g.ref_ahead + 0.05, 0.0, 0.114]])
    space = ghost.footprint_space(0.0, 0.0, 0.0, cones)
    assert space[0] < 0 and space[1] == pytest.approx(0.2 - 0.114) and space[2] < 0 and space[3] < 0
    turned = ghost.footprint_space(0.0, 0.0, math.pi / 2, np.array([[0.0, 1.0, 0.114], [1.0, 0.0, 0.114]]))
    assert turned[0] < 0 and turned[1] > 0


def test_densify_keeps_a_fast_car_from_jumping_a_cone():
    samples = [(0.0, 0.0, 0.0, 0.0, 30.0), (0.05, 1.5, 0.0, 0.0, 30.0)]
    dense = ghost.densify(samples)
    assert len(dense) >= 16 and max(np.diff([p[1] for p in dense])) <= ghost.DENSE_M + 1e-9


def test_laps_hits_and_errors_come_from_the_samples():
    # A circle of 10 m radius driven three times counter-clockwise, starting just before the gate at (10, 0).
    gate = score.Gate(9.0, 0.0, 11.0, 0.0, 0.0, 1.0)
    cones = np.array([[10.0, 5.0, 0.114], [-30.0, 0.0, 0.114]])  # the first sits off the circle but under the car
    path = follow.Path([(10 * math.cos(a), 10 * math.sin(a), 5.0) for a in np.linspace(0, 2 * math.pi, 200,
                                                                                         endpoint=False)])
    samples = []
    for k in range(int(3.2 * 2 * math.pi * 10 / 0.5)):
        a = -0.05 + k * 0.05
        samples.append((k * 0.1, 10.2 * math.cos(a), 10.2 * math.sin(a), a + math.pi / 2, 5.0))
    result = ghost.evaluate(samples, gate, cones, path)
    assert len(result["laps"]) == 3
    assert all(lap["t"] == pytest.approx(2 * math.pi / 0.05 * 0.1, rel=1e-3) for lap in result["laps"])
    assert ghost.footprint_space(10.0, 0.0, math.pi / 2, cones[:1])[0] > 0
    assert result["max_error_m"] == pytest.approx(0.2, abs=0.01) and result["rms_error_m"] == pytest.approx(0.2,
                                                                                                             abs=0.01)


# CLI


class KinematicGame:
    """A stepped game with a kinematic car. It answers the place, teleport, pose and control Lua of the course
    tools."""

    def __init__(self):
        self.codes, self.prepared, self.steps_per_second = [], None, 100
        self.car = KinematicCar()
        self.t = 0.0

    def prepare(self, level, model, config):
        self.prepared = (level, model, config)

    def advance(self, seconds):
        steps = max(1, round(seconds * self.steps_per_second))
        for _ in range(steps):
            self.car.step(1.0 / self.steps_per_second)
        self.t += steps / self.steps_per_second

    def _ge(self, code):
        self.codes.append(code)
        if "spawnNewVehicle" in code:
            raise AssertionError("ghost cones spawn nothing")
        if "safeTeleport" in code:
            x, y = (float(v) for v in re.search(r"vec3\(([-0-9.e]+), ([-0-9.e]+), h \+", code).groups())
            c, s = (float(v) for v in re.search(r"quatFromDir\(vec3\(([-0-9.e]+), ([-0-9.e]+), 0\)", code).groups())
            self.car.place_ref(x, y, math.atan2(s, c))
            return "ok|0.000"
        m = re.findall(r"input\.event\('(throttle|brake|steering)', ([-0-9.]+), FILTER_DIRECT\)", code)
        if m and "getPosition" in code:
            self.car.inputs = {k: float(v) for k, v in m}
        if "getDirectionVector" in code:
            x, y, yaw, v = self.car.pose()
            return f"{x:.4f}|{y:.4f}|{v * math.cos(yaw):.4f}|{v * math.sin(yaw):.4f}|{math.cos(yaw):.5f}|" \
                   f"{math.sin(yaw):.5f}"
        if ".stats(" in code:
            return json.dumps({"hits": 0, "laps": []})
        return "0"

    def close(self, quit=False):
        pass


def run(argv, game):
    out = io.StringIO()
    code = cli.main(argv, backend_factory=lambda args: game, stdout=out, sleep=lambda s: None)
    return code, out.getvalue()


def test_pp_and_ghost_cones_need_a_line_and_the_stepped_game():
    with pytest.raises(SystemExit):
        cli.parse_args([str(FSG), "--driver", "pp"])
    with pytest.raises(SystemExit):
        cli.parse_args([str(FSG), "--ai-line", "fallback", "--ghost-cones"])
    args = cli.parse_args([str(FSG), "--ai-line", "fallback", "--driver", "pp", "--backend", "beamngpy",
                           "--config", "base"])
    assert args.driver == "pp" and args.config == "base"


def test_the_pp_driver_laps_the_course_with_ghost_cones(tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "OUT", tmp_path)
    game = KinematicGame()
    code, text = run([str(FSG), "--level", "hirochi_raceway", "--area", "paddock", "--backend", "beamngpy",
                      "--ai-line", "fallback", "--driver", "pp", "--ghost-cones", "--laps", "1"], game)
    assert code == 0
    ai = json.loads(text)["ai_line"]
    assert ai["driver"] == "pp" and ai["ghost_cones"] and len(ai["laps"]) == 1
    assert ai["virtual_hits"] <= 1 and ai["max_error_m"] < 0.45
    assert ai["laps"][0]["t"] == pytest.approx(ai["line_lap_time_s"], rel=0.05)
    assert any("r.skip()" in c for c in game.codes)                 # the car is ready for direct inputs
    assert "'brake', 0.5000" in game.codes[-2] or "'brake', 0.5000" in game.codes[-1]


def test_the_game_ai_with_ghost_cones_is_scored_from_its_poses(tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "OUT", tmp_path)
    game = KinematicGame()
    code, text = run([str(FSG), "--level", "hirochi_raceway", "--area", "paddock", "--backend", "beamngpy",
                      "--ai-line", "fallback", "--ghost-cones", "--laps", "1"], game)
    ai = json.loads(text)["ai_line"]
    # The kinematic car has no AI, so it stays at the start and finishes no lap in the time limit.
    assert code == 0 and ai["driver"] == "beamng-ai" and ai["laps"] == [] and ai["virtual_hits"] == 0
    assert any("driveUsingPath" in c for c in game.codes) and "ai.setMode('disabled')" in game.codes[-1]


def test_a_course_without_cones_near_the_line_has_no_virtual_hits():
    course = Course("c", "x", [Cone("blue", 50.0, 50.0)], Pose(0.0, 0.0, 0.0, "rear_axle"))
    samples = [(0.1 * k, float(k), 0.0, 0.0, 10.0) for k in range(20)]
    gate = score.Gate(5.0, -3.0, 5.0, 3.0, 1.0, 0.0)
    result = ghost.evaluate(samples, gate, line.course_cones(course))
    assert result["laps"] == [] and "max_error_m" not in result
