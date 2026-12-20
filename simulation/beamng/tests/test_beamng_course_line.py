import io
import json
import math
import re

import numpy as np
import pytest

from beamng import paths
from beamng.course import cli, ghost, line, place, score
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


# Car and cone sizes


def test_the_car_sizes_come_from_the_generator_inputs():
    g = car_geometry()
    assert g.nose == pytest.approx(place.orion_offsets()["nose"]) and g.ref_ahead == pytest.approx(0.6294)
    # The widest part is the tire: half the 1.2122 m track and half the 0.1905 m tire.
    assert g.half_width == pytest.approx(1.2122 / 2 + 0.1905 / 2, abs=1e-3)
    assert g.tail > 0.0 and g.nose > g.ref_ahead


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


# Corner speeds from a GGV


def test_the_corner_speed_holds_a_lateral_limit_that_falls_with_speed():
    # A 16 m radius. The limit is 16 m/s^2 to 10 m/s and falls to 4 m/s^2 at 14 m/s. v^2 / 16 meets it at
    # 12.22 m/s. A fixed-point search for the speed swings between 8 m/s and 16 m/s.
    ggv = np.array([[10.0, 16.0, 8.0, -12.0], [14.0, 4.0, 8.0, -12.0]])
    a = np.linspace(0.0, 2 * math.pi, 400, endpoint=False)
    circle = 16.0 * np.column_stack([np.cos(a), np.sin(a)])
    v = line.grip_profile(circle, ggv)
    assert np.all(v ** 2 * np.abs(line.curvature(circle)) <= np.interp(v, ggv[:, 0], ggv[:, 1]))
    assert v == pytest.approx(np.full(len(v), (-48.0 + math.sqrt(48.0 ** 2 + 4 * 736.0)) / 2), abs=1e-6)


def test_the_corner_speed_stops_at_the_first_speed_where_the_corner_fails():
    # The limit dips from 9 m/s^2 at 5 m/s to 1 m/s^2 at 8 m/s, then rises to 30 m/s^2 at 12 m/s. A 10 m radius
    # holds to 6.69 m/s and again from 8.97 m/s to 17.3 m/s. The car must pass the lower speeds to reach the higher
    # ones, so the corner speed is 6.69 m/s.
    knots = np.array([5.0, 8.0, 12.0])

    def limit(v):
        return np.interp(v, knots, [9.0, 1.0, 30.0])

    v = line.corner_speeds(np.array([0.1, 0.0, 0.001]), limit, knots, 30.0)
    assert v[0] == pytest.approx((-8.0 / 3 + math.sqrt((8.0 / 3) ** 2 + 0.4 * 67.0 / 3)) / 0.2, abs=1e-9)
    assert v[1] == v[2] == 30.0                    # a straight, and a curve that holds at every speed to v_max
    assert np.all(v ** 2 * np.array([0.1, 0.0, 0.001]) <= limit(v))


# Ghost cones


def test_the_line_gives_the_distance_along_and_the_side():
    track = ghost.Line([(0, 0, 5), (10, 0, 10), (10, 10, 15), (0, 10, 10)])
    s, offset = track.locate(4.0, 0.5)
    assert s == pytest.approx(4.0) and offset == pytest.approx(0.5)  # left of the line is positive
    s, offset = track.locate(4.0, -0.5, hint=3.0)
    assert offset == pytest.approx(-0.5) and track.length == pytest.approx(40.0)
    s, offset = track.locate(-0.5, 2.0, hint=39.0)  # the search wraps past point 0
    assert s == pytest.approx(38.0) and offset == pytest.approx(-0.5)


def test_parse_pose_reads_the_pose_code():
    assert "getDirectionVector" in ghost.pose_code()
    x, y, yaw, v = ghost.parse_pose("1.0|2.0|3.0|4.0|0.0|1.0")
    assert (x, y, v) == (1.0, 2.0, 5.0) and yaw == pytest.approx(math.pi / 2)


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
    track = ghost.Line([(10 * math.cos(a), 10 * math.sin(a)) for a in np.linspace(0, 2 * math.pi, 200,
                                                                                  endpoint=False)])
    samples = []
    for k in range(int(3.2 * 2 * math.pi * 10 / 0.5)):
        a = -0.05 + k * 0.05
        samples.append((k * 0.1, 10.2 * math.cos(a), 10.2 * math.sin(a), a + math.pi / 2, 5.0))
    result = ghost.evaluate(samples, gate, cones, track)
    assert len(result["laps"]) == 3
    assert all(lap["t"] == pytest.approx(2 * math.pi / 0.05 * 0.1, rel=1e-3) for lap in result["laps"])
    assert ghost.footprint_space(10.0, 0.0, math.pi / 2, cones[:1])[0] > 0
    assert result["max_error_m"] == pytest.approx(0.2, abs=0.01) and result["rms_error_m"] == pytest.approx(0.2,
                                                                                                             abs=0.01)


def test_lap_marks_check_the_gate_where_the_car_crosses_the_line():
    gate = score.Gate(0.0, -3.0, 0.0, 3.0, 1.0, 0.0)
    beside = [(0.0, -1.0, 5.0, 0.0, 5.0), (1.0, 1.0, 3.5, 0.0, 5.0)]      # crosses at y = 4.25, past the gate
    inside = [(0.0, -1.0, 2.0, 0.0, 5.0), (1.0, 1.0, 5.0, 0.0, 5.0)]      # crosses at y = 3.5, ends past the gate
    assert ghost.lap_marks(beside, gate) == []
    assert ghost.lap_marks(inside, gate) == [(1, pytest.approx(0.5))]


# CLI


class StillGame:
    """A stepped game whose car stays where the teleport puts it. It answers the place, teleport and pose Lua of
    the course tools."""

    def __init__(self):
        self.codes, self.prepared, self.pose = [], None, (0.0, 0.0, 0.0)

    def prepare(self, level, model, config):
        self.prepared = (level, model, config)

    def advance(self, seconds):
        pass

    def _ge(self, code):
        self.codes.append(code)
        if "spawnNewVehicle" in code:
            raise AssertionError("ghost cones spawn nothing")
        if "safeTeleport" in code:
            x, y = (float(v) for v in re.search(r"vec3\(([-0-9.e]+), ([-0-9.e]+), h \+", code).groups())
            c, s = (float(v) for v in re.search(r"quatFromDir\(vec3\(([-0-9.e]+), ([-0-9.e]+), 0\)", code).groups())
            self.pose = (x, y, math.atan2(s, c))
            return "ok|0.000"
        if "getDirectionVector" in code:
            x, y, yaw = self.pose
            return f"{x:.4f}|{y:.4f}|0.0000|0.0000|{math.cos(yaw):.5f}|{math.sin(yaw):.5f}"
        if ".stats(" in code:
            return json.dumps({"hits": 0, "laps": []})
        return "0"

    def close(self, quit=False):
        pass


def run(argv, game):
    out = io.StringIO()
    code = cli.main(argv, backend_factory=lambda args: game, stdout=out, sleep=lambda s: None)
    return code, out.getvalue()


def test_ghost_cones_need_a_line_and_the_stepped_game():
    with pytest.raises(SystemExit):
        cli.parse_args([str(FSG), "--ghost-cones", "--backend", "beamngpy"])
    with pytest.raises(SystemExit):
        cli.parse_args([str(FSG), "--ai-line", "fallback", "--ghost-cones"])
    with pytest.raises(SystemExit):
        cli.parse_args([str(FSG), "--ai-line", "fallback", "--driver", "pp"])  # our own driver is gone
    args = cli.parse_args([str(FSG), "--ai-line", "fallback", "--ghost-cones", "--backend", "beamngpy"])
    assert args.config == "quick" and args.sample_hz == 20.0


def test_the_game_ai_with_ghost_cones_is_scored_from_its_poses(tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "OUT", tmp_path)
    game = StillGame()
    code, text = run([str(FSG), "--level", "hirochi_raceway", "--area", "paddock", "--backend", "beamngpy",
                      "--ai-line", "fallback", "--ghost-cones", "--laps", "1"], game)
    ai = json.loads(text)["ai_line"]
    # The car stays at the start, so it finishes no lap in the time limit and touches no cone.
    assert code == 0 and ai["ghost_cones"] and ai["laps"] == [] and ai["virtual_hits"] == 0 and not ai["lost"]
    assert ai["samples"] == round(ai["sim_s"] * 20) and ai["max_error_m"] < 1.0
    assert any("driveUsingPath" in c for c in game.codes) and "ai.setMode('disabled')" in game.codes[-1]
    header = (tmp_path / "amz_fsg" / "drive_fallback.csv").read_text(encoding="utf-8").splitlines()[0]
    assert header == ",".join(cli.TRACE_COLUMNS)


def test_a_course_without_cones_near_the_line_has_no_virtual_hits():
    course = Course("c", "x", [Cone("blue", 50.0, 50.0)], Pose(0.0, 0.0, 0.0, "rear_axle"))
    samples = [(0.1 * k, float(k), 0.0, 0.0, 10.0) for k in range(20)]
    gate = score.Gate(5.0, -3.0, 5.0, 3.0, 1.0, 0.0)
    result = ghost.evaluate(samples, gate, line.course_cones(course))
    assert result["laps"] == [] and "max_error_m" not in result
