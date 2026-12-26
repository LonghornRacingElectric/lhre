import hashlib
import io
import json
import math
import re
import subprocess
from pathlib import Path

import numpy as np
import pytest
import yaml

from beamng import paths
from beamng.course import areas, bobsim_lap, cli, ghost, line, place, score
from beamng.course.layout import (FRONT_WING, REAR_AXLE, Cone, Course, CourseError, Pose, load_course, read_fssim,
                                  read_gazebo_world)

WORLDS = paths.REPO / "autonomy" / "ros2" / "src" / "lhr_gazebo" / "worlds"
COTA = paths.BEAMNG / "course" / "data" / "cota_lot_e_2026_12_08.yaml"


def decode_long_string(literal):
    match = re.match(r"\[(=*)\[", literal)
    close = "]" + match.group(1) + "]"
    content = literal[match.end():literal.index(close, match.end())]
    return content[1:] if content.startswith("\n") else content


# Readers


def test_gazebo_world_gives_the_cones_and_the_rear_axle_start():
    course = read_gazebo_world(WORLDS / "amz_fsg.sdf")
    assert course.counts() == {"blue": 94, "yellow": 88, "orange_large": 4}
    assert course.start.point == REAR_AXLE
    pose = re.search(r"<uri>model://fsae_vehicle</uri>\s*<name>[^<]*</name>\s*<pose>([^<]*)</pose>",
                     (WORLDS / "amz_fsg.sdf").read_text(encoding="utf-8")).group(1).split()
    assert (course.start.x, course.start.y, course.start.yaw) == pytest.approx((float(pose[0]), float(pose[1]),
                                                                               float(pose[5])))


@pytest.mark.parametrize("name", ["autocross_seed1.sdf", "skidpad_seed1.sdf", "acceleration_seed1.sdf",
                                  "extreme_hairpin_seed1.sdf", "amz_fsi.sdf"])
def test_every_world_that_the_generator_writes_reads(name):
    course = load_course(WORLDS / name)
    assert len(course.cones) > 50 and set(course.counts()) <= {"blue", "yellow", "orange_small", "orange_large"}


def test_fssim_maps_sides_to_colours_drops_closing_repeats_and_gives_the_front_wing():
    path = WORLDS / "competition" / "amz_fsg.yaml"
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    course = read_fssim(path)
    # Both closed sides of FSG repeat their first cone at the end. The Gazebo importer drops the repeat as well.
    assert course.counts() == {"blue": len(raw["cones_left"]) - 1, "yellow": len(raw["cones_right"]) - 1,
                               "orange_large": len(raw["cones_orange_big"])}
    assert course.start == Pose(0.0, 0.0, 0.0, FRONT_WING)
    # The world SDF holds the same cones.
    assert sorted((c.kind, round(c.x, 6), round(c.y, 6)) for c in course.cones) == \
        sorted((c.kind, round(c.x, 6), round(c.y, 6)) for c in read_gazebo_world(WORLDS / "amz_fsg.sdf").cones)


def test_the_cota_course_has_what_the_gazebo_importer_reads():
    data = yaml.safe_load(COTA.read_text(encoding="utf-8"))
    for key in ("cones_left", "cones_right", "cones_orange", "cones_orange_big"):
        assert all(len(p) == 2 for p in data[key])
    assert len(data["starting_pose_front_wing"]) == 3
    assert data["cones_left"][0] != data["cones_left"][-1]
    course = load_course(COTA)
    assert course.counts()["orange_large"] == 4 and "not surveyed" in course.note
    assert "INFERRED" in COTA.read_text(encoding="utf-8").splitlines()[0]


@pytest.mark.parametrize("name, text, message", [
    ("w.sdf", "<sdf><world></world></sdf>", "no cone_"),
    ("w.sdf", "<sdf><world><include><uri>model://cone_blue</uri><pose>1 2 0 0 0 0</pose></include></world></sdf>",
     "no start pose"),
    ("w.sdf", "<sdf><world><include><uri>model://cone_blue</uri><pose>1 2 0</pose></include></world></sdf>",
     "6"),
    ("w.sdf", "<sdf><world><include><uri>model://cone_blue</uri><pose>nan 2 0 0 0 0</pose></include>"
              "<include><uri>model://fsae_vehicle</uri></include></world></sdf>", "not finite"),
    ("w.sdf", "not xml", "not an SDF"),
    ("t.yaml", "cones_left: [[0, 1]]\n", "starting_pose_front_wing"),
    ("t.yaml", "cones_left: []\nstarting_pose_front_wing: [0, 0, 0]\n", "no cones"),
    ("t.yaml", "cones_left: [[0, 1]]\nstarting_pose_front_wing: [0, 0]\n", "x, y and yaw"),
    ("t.yaml", "cones_left: [[0, 1]]\nstarting_pose_front_wing: 5\n", "x, y and yaw"),
    ("t.yaml", "cones_left: [[0, 1]]\nstarting_pose_front_wing: abc\n", "x, y and yaw"),
    ("t.yaml", "cones_left: [[0, 1]]\nstarting_pose_front_wing: [a, 0, 0]\n", "not a number"),
    ("t.yaml", "cones_left: 5\nstarting_pose_front_wing: [0, 0, 0]\n", "not a list of points"),
    ("t.yaml", "cones_left: [7]\nstarting_pose_front_wing: [0, 0, 0]\n", "fewer than 2 numbers"),
    ("t.yaml", "cones_left: [[0, 1]\n", "cannot read the track"),
    ("t.txt", "", "no reader"),
])
def test_bad_course_files_name_the_problem(tmp_path, name, text, message):
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    with pytest.raises(CourseError, match=message):
        load_course(path)


def test_a_missing_file_is_named(tmp_path):
    with pytest.raises(CourseError, match="does not exist"):
        load_course(tmp_path / "gone.sdf")


def test_two_cones_in_one_place_become_one(tmp_path):
    path = tmp_path / "t.yaml"
    path.write_text("cones_left: [[0, 1], [5, 1], [0, 1]]\ncones_right: [[0, 1]]\n"
                    "starting_pose_front_wing: [0, 0, 0]\n", encoding="utf-8")
    assert [(c.kind, c.x, c.y) for c in read_fssim(path).cones] == [("blue", 0.0, 1.0), ("blue", 5.0, 1.0)]


# Areas and the fit


SQUARE = areas.Area("lvl", "square", np.array([[0.0, 0.0], [40.0, 0.0], [40.0, 40.0], [0.0, 40.0]]), (), 0.0)


def ring(n=12, r=10.0):
    return np.array([[r * math.cos(2 * math.pi * i / n), r * math.sin(2 * math.pi * i / n)] for i in range(n)])


def test_a_course_that_fits_stays_clear_of_the_edge():
    pts = ring()
    p = areas.fit(pts, SQUARE, clearance=3.0)
    assert p.fits and p.cones_outside == 0
    world = np.array([p.apply(x, y) for x, y in pts])
    assert world.min() >= 3.0 - 0.5 and world.max() <= 37.0 + 0.5


def test_a_course_too_big_for_the_area_does_not_fit_and_counts_the_points_outside():
    p = areas.fit(ring(r=19.0), SQUARE, clearance=3.0)
    assert not p.fits and 0 < p.cones_outside < 12


def test_a_keep_out_pushes_the_course_aside():
    area = areas.Area("lvl", "pole", SQUARE.outline, ((20.0, 20.0, 1.0),), 0.0)
    pts = np.array([[0.0, 0.0], [2.0, 0.0]])
    p = areas.fit(pts, area, clearance=3.0)
    world = np.array([p.apply(x, y) for x, y in pts])
    assert p.fits and np.hypot(world[:, 0] - 20, world[:, 1] - 20).min() >= 4.0 - 0.5


def test_a_long_course_turns_to_fit_a_long_area():
    area = areas.Area("lvl", "strip", np.array([[0.0, 0.0], [100.0, 0.0], [100.0, 12.0], [0.0, 12.0]]), (), 0.0)
    pts = np.array([[0.0, y] for y in np.arange(0.0, 80.0, 4.0)])
    assert not areas.fit(pts, area, clearance=3.0, yaw_deg=0.0).fits
    p = areas.fit(pts, area, clearance=3.0)
    assert p.fits and math.degrees(p.yaw) % 180 == pytest.approx(90.0)


def test_an_area_with_no_room_is_an_error():
    tiny = areas.Area("lvl", "tiny", np.array([[0.0, 0.0], [4.0, 0.0], [4.0, 4.0], [0.0, 4.0]]), (), 0.0)
    with pytest.raises(areas.AreaError, match="no ground"):
        areas.fit(ring(), tiny, clearance=3.0)


def test_areas_file_loads_and_names_unknown_areas():
    loaded = areas.load_areas()
    assert ("hirochi_raceway", "paddock") in loaded and ("smallgrid", "origin") in loaded
    with pytest.raises(areas.AreaError, match="paddock"):
        areas.get_area("hirochi_raceway", "nowhere")


@pytest.mark.parametrize("world, area, fits", [("amz_fsg.sdf", "paddock", True), ("amz_fsi.sdf", "drag_block", True),
                                               ("amz_fsg.sdf", "drag_block", False)])
def test_competition_courses_on_hirochi(world, area, fits):
    course = load_course(WORLDS / world)
    pts = areas.course_points(course, place.start_points(course.start))
    assert areas.fit(pts, areas.get_area("hirochi_raceway", area)).fits is fits


def real_clearance(area, placement, pts):
    """The least space in m from the placed points to the outline or a keep-out circle."""
    world = np.array([placement.apply(x, y) for x, y in pts])
    edge = areas._edge_distance(area.outline, world[:, 0], world[:, 1])
    keep = [np.hypot(world[:, 0] - kx, world[:, 1] - ky) - kr for kx, ky, kr in area.keep_out]
    return float(np.min([edge, *keep]))


@pytest.mark.parametrize("half, fits", [(2.7, False), (2.5, True)])
def test_a_fit_holds_the_clearance_at_the_points_and_not_only_at_their_cells(half, fits):
    # The search puts (2.7, 2.7) in the cell at (2.5, 2.5). At the best pose a corner point is then 2.9 m from the
    # edge of the diamond, so the course does not fit at 3 m.
    diamond = areas.Area("lvl", "diamond", np.array([[10.0, 0.0], [0.0, 10.0], [-10.0, 0.0], [0.0, -10.0]]), (), 0.0)
    pts = np.array([[sx * half, sy * half] for sx in (-1, 1) for sy in (-1, 1)])
    p = areas.fit(pts, diamond, clearance=3.0, yaw_deg=0.0)
    assert p.fits is fits and p.cones_outside == (0 if fits else 1)
    assert (real_clearance(diamond, p, pts) >= 3.0) is fits


def test_a_fit_moves_to_the_next_cell_where_the_points_are_clear():
    # By cells, the middle-most pose puts the left point 2.96 m from the keep-out.
    area = areas.Area("lvl", "pole", np.array([[0.0, 0.0], [20.0, 0.0], [20.0, 20.0], [0.0, 20.0]]),
                      ((10.1, 10.0, 0.5),), 0.0)
    pts = np.array([[-1.35, 0.0], [1.35, 0.0]])
    p = areas.fit(pts, area, clearance=3.0, yaw_deg=0.0)
    assert p.fits and real_clearance(area, p, pts) >= 3.0


# Placement


def test_orion_offsets_come_from_the_car():
    off = place.orion_offsets()
    assert 0.5 < off["ref"] < 0.8 and 2.3 < off["nose"] < 2.7


def test_a_front_wing_start_moves_back_to_the_rear_axle_along_the_heading():
    nose = place.orion_offsets()["nose"]
    x, y, yaw = place.rear_axle_pose(Pose(10.0, 5.0, math.pi / 2, FRONT_WING))
    assert (x, y, yaw) == pytest.approx((10.0, 5.0 - nose, math.pi / 2))
    assert place.rear_axle_pose(Pose(1.0, 2.0, 0.3, REAR_AXLE)) == (1.0, 2.0, 0.3)


def test_world_start_puts_the_ref_node_ahead_of_the_rear_axle_and_adds_the_course_turn():
    course = Course("c", "", [Cone("blue", 0.0, 0.0)], Pose(0.0, 0.0, 0.0, REAR_AXLE))
    placement = areas.Placement(100.0, 50.0, math.pi / 2, 3.0, True, 0)
    x, y, yaw = place.world_start(course, placement)
    assert (x, y, yaw) == pytest.approx((100.0, 50.0 + place.orion_offsets()["ref"], math.pi / 2))


class FakeBackend:
    """Answers the course's game engine Lua as a game would."""

    def __init__(self, heights=None, steps_per_second=None):
        self.codes, self.next_id = [], 100
        self.heights = heights or {}
        self.prepared = None
        self.advanced = []
        if steps_per_second:
            self.steps_per_second = steps_per_second
            self.advance = self.advanced.append

    def prepare(self, level, model, config):
        self.prepared = (level, model, config)

    def _ge(self, code):
        self.codes.append(code)
        if "spawnNewVehicle" in code:
            batch = json.loads(decode_long_string(re.search(r"jsonDecode\((.*?\]=*\])\)", code).group(1)))
            out = []
            for x, y, _ in batch:
                h = self.heights.get((round(x), round(y)), 0.0)
                if h is None:
                    out.append("-1|")
                else:
                    out.append(f"{self.next_id}|{h:.3f}")
                    self.next_id += 1
            return ",".join(out)
        if "safeTeleport" in code:
            return "ok|0.000"
        if ".stats(" in code:
            return json.dumps({"cones": 3, "frames": 600, "real_s": 10.0, "sim_s": 9.0, "max_frame_s": 0.04,
                               "max_drift_m": 0.001, "lost": 0})
        if ".clear(" in code:
            return "0"
        if ".setGate(" in code:
            self.gate = [float(v) for v in re.search(r"setGate\((.*?)\)", code).group(1).split(",")]
            return "ok"
        if ".reset(" in code:
            return "3"
        return "0"


def test_place_spawns_every_cone_in_batches_and_reports_misses_and_odd_heights():
    cones = [Cone("blue", float(i), 0.0) for i in range(30)]
    course = Course("c", "", cones, Pose(-5.0, 0.0, 0.0, REAR_AXLE))
    game = FakeBackend(heights={(3, 0): None, (4, 0): 0.6})
    result = place.place(game, course, areas.Placement(0.0, 0.0, 0.0, 3.0, True, 0), 0.0)
    spawns = [c for c in game.codes if "spawnNewVehicle" in c]
    assert len(spawns) == 2 and result["cones"] == 29
    assert result["missed"] == [(3.0, 0.0)] and result["off_height"] == [(4.0, 0.0, 0.6)]
    assert "lhr_fsae_cone" in spawns[0] and "be:getSurfaceHeightBelow" in spawns[0]
    # The game puts the ref node (a base corner) at the spawn position. The cone moves so that its base centre is
    # there, and the extension keeps that pose, so reset() can put it back.
    assert "local p = vec3(c[1], c[2], z) + q * o:getInitialNodePosition(o:getRefNodeId())" in spawns[0]
    assert "o:setPosRot(p.x, p.y, p.z, q.x, q.y, q.z, q.w) e.add(o:getID(), p.x, p.y, p.z, q)" in spawns[0]
    assert "rot = quat(0, 0, 1, 0) * q, cling = false, safeSpawn = false" in spawns[0]
    assert ".clear()" in game.codes[0] and "safeTeleport" in game.codes[-2] and ".setGate(" in game.codes[-1]


def test_a_short_answer_from_the_game_is_an_error():
    class Short(FakeBackend):
        def _ge(self, code):
            return "101|0.000" if "spawnNewVehicle" in code else super()._ge(code)

    course = Course("c", "", [Cone("blue", 0.0, 0.0), Cone("blue", 5.0, 0.0)], Pose(-5.0, 0.0, 0.0, REAR_AXLE))
    with pytest.raises(place.DriveError, match="answered 1 cones for a batch of 2"):
        place.place(Short(), course, areas.Placement(0.0, 0.0, 0.0, 3.0, True, 0), 0.0)


def test_stock_cones_use_their_own_configs():
    game = FakeBackend()
    course = Course("c", "", [Cone(k, float(i), 0.0) for i, k in enumerate(("blue", "yellow", "orange_large"))],
                    Pose(-5.0, 0.0, 0.0, REAR_AXLE))
    place.place(game, course, areas.Placement(0.0, 0.0, 0.0, 3.0, True, 0), 0.0, model="cones")
    batch = json.loads(decode_long_string(re.search(r"jsonDecode\((.*?\]=*\])\)",
                                                    [c for c in game.codes if "spawnNewVehicle" in c][0]).group(1)))
    assert [b[2] for b in batch] == ["small_blue_white_single", "small_yellow_black_single", "large_orange_double"]


def test_no_cones_only_moves_the_car():
    game = FakeBackend()
    course = Course("c", "", [Cone("blue", 0.0, 0.0)], Pose(-5.0, 0.0, 0.0, REAR_AXLE))
    result = place.place(game, course, areas.Placement(0.0, 0.0, 0.0, 3.0, True, 0), 0.0, cones=False)
    assert result["cones"] == 0 and not any("spawnNewVehicle" in c for c in game.codes)


def test_the_course_extension_ships_where_the_code_loads_it():
    lua = paths.BEAMNG / "lua" / "ge" / "extensions" / (place.EXTENSION_PATH + ".lua")
    assert lua.is_file()
    assert place.EXTENSION_NAME == place.EXTENSION_PATH.replace("_", "__").replace("/", "_")
    text = lua.read_text(encoding="utf-8")
    for name in ("add", "setGate", "clear", "settle", "reset", "stats", "onUpdate"):
        assert f"M.{name} = {name}" in text


# CLI


def run(argv, factory=None):
    out = io.StringIO()
    code = cli.main(argv, backend_factory=factory or (lambda args: pytest.fail("no game in a dry run")), stdout=out,
                    sleep=lambda s: None)
    return code, out.getvalue()


def test_dry_run_prints_the_fit_and_the_level_cones():
    code, text = run([str(WORLDS / "amz_fsg.sdf"), "--level", "hirochi_raceway", "--area", "paddock", "--dry-run"])
    data = json.loads(text)
    assert code == 0 and data["fits"] and len(data["cones_level"]) == 186
    assert data["counts"] == {"blue": 94, "yellow": 88, "orange_large": 4}


def test_a_course_that_does_not_fit_stops_before_the_game(capsys):
    code, _ = run([str(WORLDS / "amz_fsg.sdf"), "--level", "hirochi_raceway", "--area", "drag_block"])
    assert code == 3 and "does not fit" in capsys.readouterr().err


def test_without_an_area_the_origin_goes_where_asked():
    code, text = run([str(WORLDS / "skidpad_seed1.sdf"), "--at", "10", "20", "--yaw-deg", "90", "--dry-run"])
    data = json.loads(text)
    assert code == 0 and data["origin"] == [10.0, 20.0] and data["yaw_deg"] == 90.0


def test_a_bad_file_is_reported(tmp_path, capsys):
    code, _ = run([str(tmp_path / "x.txt"), "--dry-run"])
    assert code == 2 and "no reader" in capsys.readouterr().err


@pytest.mark.parametrize("data", [b"cones_left: [[0, 1]\n", b"cones_left: [[0, 1]]\nnote: \xff\xfe\n"])
def test_an_unreadable_fssim_track_ends_with_a_message_and_exit_code_2(data, tmp_path, capsys):
    path = tmp_path / "t.yaml"
    path.write_bytes(data)
    code, _ = run([str(path), "--dry-run"])
    assert code == 2 and "cannot read the track" in capsys.readouterr().err


def test_place_and_measure_on_a_stepped_game():
    game = FakeBackend(steps_per_second=100)
    code, text = run([str(WORLDS / "amz_fsi.sdf"), "--level", "hirochi_raceway", "--area", "drag_block",
                      "--backend", "beamngpy", "--measure-s", "2"], factory=lambda args: game)
    data = json.loads(text)
    assert code == 0 and game.prepared == ("hirochi_raceway", "lhr_orion", "base")
    assert data["cones"] == 158 and game.advanced == [cli.SETTLE_S, 2.0]
    assert data["measure"]["max_drift_m"] == 0.001 and "steps_per_s" in data["measure"]


def test_measure_on_a_real_time_game_reports_the_frame_rate():
    game = FakeBackend()
    stats = cli.measure(game, 10.0, sleep=lambda s: None)
    assert stats["fps"] == 60.0 and stats["real_time_factor"] == 0.9


def test_clear_deletes_the_last_course_without_a_course_file():
    game = FakeBackend()
    code, text = run(["--clear"], factory=lambda args: game)
    assert code == 0 and "deleted" in text and game.prepared is None


def test_a_course_file_is_needed_unless_clearing():
    with pytest.raises(SystemExit):
        cli.parse_args([])


def test_the_gate_lies_between_the_big_orange_cones_across_the_start_heading():
    course = load_course(WORLDS / "competition" / "amz_fsg.yaml")
    big = [c for c in course.cones if c.kind == "orange_large"]
    cx, cy, half, yaw = place.course_gate(course)
    assert (cx, cy) == pytest.approx((sum(c.x for c in big) / 4, sum(c.y for c in big) / 4))
    assert half == pytest.approx(max(abs(c.y - cy) for c in big) + 0.5) and yaw == 0.0


def test_without_big_orange_cones_the_gate_is_at_the_nose():
    course = Course("c", "", [Cone("blue", 0.0, 2.0)], Pose(0.0, 0.0, math.pi / 2, REAR_AXLE))
    cx, cy, half, _ = place.course_gate(course)
    assert (cx, cy, half) == pytest.approx((0.0, place.orion_offsets()["nose"], place.GATE_HALF_WIDTH_M))


def test_the_world_gate_turns_with_the_course():
    course = Course("c", "", [Cone("blue", 0.0, 2.0)], Pose(0.0, 0.0, 0.0, REAR_AXLE))
    nose = place.orion_offsets()["nose"]
    ax, ay, bx, by, fx, fy = place.world_gate(course, areas.Placement(10.0, 20.0, math.pi / 2, 3.0, True, 0))
    # The nose is at (0, nose) after the quarter turn, and the gate runs along x, across the new heading +y.
    assert (ax + bx) / 2 == pytest.approx(10.0) and (ay + by) / 2 == pytest.approx(20.0 + nose)
    assert abs(ax - bx) == pytest.approx(2 * place.GATE_HALF_WIDTH_M) and ay == pytest.approx(by)
    assert (fx, fy) == pytest.approx((0.0, 1.0))


def test_place_sets_the_gate_in_the_game():
    game = FakeBackend()
    course = load_course(WORLDS / "amz_fsg.sdf")
    result = place.place(game, course, areas.Placement(0.0, 0.0, 0.0, 3.0, True, 0), 0.0, cones=False)
    assert game.gate == pytest.approx(list(place.world_gate(course, areas.Placement(0.0, 0.0, 0.0, 3.0, True, 0))),
                                      abs=1e-3)
    assert result["gate"] == pytest.approx(game.gate[:4], abs=1e-3)


def test_reset_puts_the_cones_back_without_a_course_file():
    game = FakeBackend()
    code, text = run(["--reset"], factory=lambda args: game)
    assert code == 0 and text == "put back 3 cones\n" and ".reset()" in game.codes[-1]


def test_a_dry_run_needs_a_course_file():
    with pytest.raises(SystemExit):
        cli.parse_args(["--reset", "--dry-run"])


# Racing lines


@pytest.mark.parametrize("path", [WORLDS / "amz_fsg.sdf", WORLDS / "competition" / "amz_fsi.yaml", COTA])
def test_gates_cross_the_course_with_blue_on_the_left_from_the_start(path):
    course = load_course(path)
    g = line.gates(course)
    width = np.hypot(g[:, 0] - g[:, 2], g[:, 1] - g[:, 3])
    assert len(g) > 50 and width.min() > 2.5 and width.max() < 2 * line.MAX_HALF_WIDTH_M
    mid = (g[:, :2] + g[:, 2:]) / 2
    ahead = np.roll(mid, -1, axis=0) - mid
    # Left of the driving direction: the cross product of the travel and the step to the left end is positive.
    assert np.mean(ahead[:, 0] * (g[:, 1] - mid[:, 1]) - ahead[:, 1] * (g[:, 0] - mid[:, 0]) > 0) > 0.95
    x, y, yaw = place.rear_axle_pose(course.start)
    assert math.hypot(mid[0, 0] - x, mid[0, 1] - y) < 6.0


def test_gates_need_a_closed_course():
    course = Course("c", "", [Cone("blue", float(i), 2.0) for i in range(4)], Pose(0.0, 0.0, 0.0, REAR_AXLE))
    with pytest.raises(CourseError, match="closed course"):
        line.gates(course)


def test_the_boundary_csv_is_what_bobsim_reads(tmp_path):
    path = line.write_boundary_csv(np.array([[0.0, 1.0, 0.0, -1.0], [1.0, 1.0, 1.0, -1.0]]), tmp_path / "b.csv")
    assert path.read_text(encoding="utf-8").splitlines() == [
        "left_x_m,left_y_m,right_x_m,right_y_m", "0.0000,1.0000,0.0000,-1.0000", "1.0000,1.0000,1.0000,-1.0000"]


def test_the_line_moves_to_the_level_thinned_with_its_speeds(tmp_path):
    csv_path = tmp_path / "qss_lap.csv"
    csv_path.write_text("station_m,x_m,y_m,curvature_per_m,speed_mps,ax_mps2,ay_mps2,dt_s\n"
                        + "".join(f"{i * 0.5},{i * 0.5},0,0,{10 + i},0,0,0.05\n" for i in range(5)), encoding="utf-8")
    pts = line.world_line(line.read_line(csv_path), areas.Placement(100.0, 0.0, math.pi / 2, 3.0, True, 0))
    assert np.allclose(pts, [(100.0, 0.0, 10.0), (100.0, 1.0, 12.0), (100.0, 2.0, 14.0)])


def test_ai_code_closes_the_loop_and_sets_the_laps():
    code = line.ai_code([(1.0, 2.0, 10.0), (3.0, 4.0, 12.0)], 25.0, laps=3)
    nodes = json.loads(decode_long_string(re.search(r"jsonDecode\((.*?\]=*\])\)", code).group(1)))
    assert nodes == [[1.0, 2.0, 10.0], [3.0, 4.0, 12.0], [1.0, 2.0, 10.0]]
    assert "ai.driveUsingPath({script = s, noOfLaps = 3, aggression = 1.0})" in code and "z = 25.0" in code


def fake_lap_study(status, calls):
    """Stands in for BobSim: writes one lap run where the command says."""
    def run(command, check):
        calls.append(command)
        if status == 0:
            folder = Path(command[command.index("--out") + 1]) / "lap-new"
            folder.mkdir(parents=True)
            (folder / "lap.csv").write_text("x_m,y_m,speed_mps\n")
            (folder / "ggv.csv").write_text("speed_mps,ay_mps2,ax_accel_mps2,ax_brake_mps2\n")
            (folder / "summary.json").write_text('{"model": "LiteDirect", "lap_time_s": 61.5}')
        return subprocess.CompletedProcess(command, status)
    return run


def test_the_bobsim_lap_runs_our_car_on_the_course_and_copies_the_line_and_its_limits(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(bobsim_lap, "OUT", tmp_path / "course")
    monkeypatch.setattr(bobsim_lap.subprocess, "run", fake_lap_study(0, calls))
    car = tmp_path / "vehicle.yml"
    car.write_text("vehicle: {}\n")
    assert bobsim_lap.main([str(COTA), "--vehicle", str(car), "--mode", "centerline", "--out", str(tmp_path / "out")]) == 0
    (command,) = calls
    option = dict(zip(command, command[1:], strict=False))
    assert option["--vehicle"] == str(car) and option["--track"] == str(tmp_path / "out" / "boundary.csv")
    assert option["--line"] == "centerline" and option["--step"] == "0.5"
    files = {p.name for p in (tmp_path / "out").iterdir()}
    assert files == {"boundary.csv", "qss_lap.csv", "ggv.csv", "summary.json", "identity.json"}
    identity = json.loads((tmp_path / "out" / "identity.json").read_text())
    assert identity["model"] == "LiteDirect" and identity["vehicle_sha256"] == hashlib.sha256(car.read_bytes()).hexdigest()


def test_a_failed_bobsim_lap_keeps_its_status_and_writes_no_line(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(bobsim_lap, "OUT", tmp_path / "course")
    monkeypatch.setattr(bobsim_lap.subprocess, "run", fake_lap_study(2, []))
    assert bobsim_lap.main([str(COTA), "--out", str(tmp_path / "out")]) == 2
    assert "status 2" in capsys.readouterr().err and not (tmp_path / "out" / "qss_lap.csv").exists()


# Scoring: the reference model of course.lua


LUA = paths.BEAMNG / "lua" / "ge" / "extensions" / "lhr_orion" / "course.lua"


def test_the_extension_defaults_match_the_model_and_place_sends_the_model_rules():
    text = LUA.read_text(encoding="utf-8")
    assert f"local HIT_MOVE_M = {score.HIT_MOVE_M}" in text
    assert f"local HIT_TILT_COS = math.cos(math.rad({score.HIT_TILT_DEG:g}))" in text
    assert f"local SETTLE_S = {score.SETTLE_S}" in text
    assert "setRules(0.1, 30.0, 2.0)" in place.rules_code()
    game = FakeBackend()
    place.place(game, Course("c", "", [Cone("blue", 0.0, 0.0)], Pose(-5.0, 0.0, 0.0, REAR_AXLE)),
                areas.Placement(0.0, 0.0, 0.0, 3.0, True, 0), 0.0)
    assert ".setRules(" in game.codes[1]


def test_settle_takes_the_rest_poses_and_keeps_the_hits():
    # The hit count stays when the cones settle again, so a hit flag must stay too, or the cone counts twice.
    text = LUA.read_text(encoding="utf-8")
    body = text[text.index("local function settle()"):text.index("-- Puts every cone back")]
    assert "c.rest = " in body and "hit" not in body


def test_the_extension_formats_the_screen_text_as_the_model_does():
    text = LUA.read_text(encoding="utf-8")
    for fmt in ('"Cones hit: %d"', '"Lap: %.2f s"', '"Last: %.2f s, %d cones"', '"Best: %.2f s"', '"  |  "'):
        assert fmt in text


def tilted(deg, about_x=True):
    """A unit up vector tipped deg from vertical."""
    s, c = math.sin(math.radians(deg)), math.cos(math.radians(deg))
    return (0.0, s, c) if about_x else (s, 0.0, c)


@pytest.mark.parametrize("now, up, hit", [
    ((0.0, 0.0, 0.16), tilted(0), False),         # at rest
    ((0.09, 0.0, 0.16), tilted(0), False),        # a nudge under 0.1 m
    ((0.11, 0.0, 0.16), tilted(0), True),         # moved out of its spot
    ((0.0, 0.0, 0.16), tilted(29), False),
    ((0.0, 0.0, 0.16), tilted(31), True),         # tipped
    (None, tilted(0), True),                      # gone
])
def test_a_cone_is_hit_when_it_moves_tips_or_goes(now, up, hit):
    assert score.is_hit((0.0, 0.0, 0.16), now, up) is hit


@pytest.mark.parametrize("up, hit", [
    (tilted(71), False),                          # as it settled, on its side
    (tilted(71 - 29), False),                     # turned 29 deg back toward upright
    (tilted(71 + 31), True),                      # rolled 31 deg past where it settled
    (tilted(71 - 31), True),
    (tilted(0), True),                            # stood up
])
def test_a_cone_that_settled_on_its_side_is_hit_only_when_it_turns_from_that_pose(up, hit):
    # A pointer's lying cone settles with its axis 71 deg from vertical. Measured from upright, it would be hit
    # before the car came near it.
    rest = (0.0, 0.0, 0.11)
    assert score.is_hit(rest, rest, up, rest_up=tilted(71)) is hit
    assert score.is_hit(rest, rest, tilted(71)) is True


def gate_score():
    return score.Score(score.Gate(10.0, -3.0, 10.0, 3.0, 1.0, 0.0))


def test_a_lap_runs_between_forward_crossings_and_keeps_its_hits():
    s = gate_score()
    for x in (8.0, 9.0, 11.0):                    # first crossing starts the clock
        s.step(1.0, x, 0.0)
    assert s.lap_start == 3.0 and s.laps == []
    s.step(10.0, 40.0, 0.0, new_hits=2)           # away round the course
    s.step(10.0, 9.0, 0.0)                         # back before the line
    s.step(1.0, 10.5, 0.0)                         # second crossing ends the lap
    assert s.laps == [{"t": 21.0, "hits": 2}]
    assert s.text() == "Cones hit: 2  |  Lap: 0.00 s  |  Last: 21.00 s, 2 cones  |  Best: 21.00 s"


def test_crossing_backward_or_beside_the_gate_is_not_a_lap():
    s = gate_score()
    for x in (12.0, 11.0, 9.0, 8.0):              # backward
        s.step(1.0, x, 0.0)
    assert s.lap_start is None
    for x in (9.0, 11.0):                          # forward, but 6 m to the side of the 6 m gate
        s.step(1.0, x, 7.0)
    assert s.lap_start is None and s.text() == "Cones hit: 0"


@pytest.mark.parametrize("start, end, lap", [
    ((-1.0, 5.0), (1.0, 3.5), False),             # crosses the line at y = 4.25, past the 1 m allowance
    ((-1.0, 2.0), (1.0, 5.0), True),              # crosses at y = 3.5, inside the allowance, and ends past it
])
def test_a_diagonal_move_counts_where_it_crosses_the_line(start, end, lap):
    gate = score.Gate(0.0, -3.0, 0.0, 3.0, 1.0, 0.0)
    s = score.Score(gate)
    s.step(1.0, *start)
    s.step(1.0, *end)
    assert (s.lap_start is not None) is lap
    assert (gate.crossing(*start, *end) == pytest.approx(0.5)) is lap


def test_the_extension_checks_the_gate_where_the_car_crosses_the_line():
    text = LUA.read_text(encoding="utf-8")
    body = text[text.index("local function checkGate()"):text.index("local function text()")]
    for rule in ("local f = -lastSide / (side - lastSide)",
                 "local cx, cy = lastX + f * (p.x - lastX), lastY + f * (p.y - lastY)",
                 "local along = (cx - gate.ax) * gate.ux + (cy - gate.ay) * gate.uy",
                 "lastSide, lastX, lastY = side, p.x, p.y"):
        assert rule in body


# Fallback line


def test_the_fallback_line_stays_inside_every_gate():
    pairs = line.gates(load_course(WORLDS / "amz_fsg.sdf"))
    xy = line.fallback_xy(pairs)
    right, across = pairs[:, 2:], pairs[:, :2] - pairs[:, 2:]
    width = np.hypot(*across.T)
    along = ((xy - right) * across).sum(axis=1) / width
    assert np.all(along >= np.minimum(line.EDGE_M, width / 2) - 1e-6)
    assert np.all(along <= np.maximum(width - line.EDGE_M, width / 2) + 1e-6)
    centre = (pairs[:, :2] + right) / 2
    assert np.abs(line.curvature(xy)).sum() < np.abs(line.curvature(centre)).sum()


def test_curvature_of_a_circle_is_one_over_its_radius():
    t = np.linspace(0, 2 * math.pi, 200, endpoint=False)
    k = line.curvature(np.column_stack([5 * np.cos(t), 5 * np.sin(t)]))
    assert np.allclose(k, 0.2, rtol=1e-3)


def test_the_speed_profile_holds_the_grip_and_the_acceleration_limits():
    t = np.linspace(0, 2 * math.pi, 400, endpoint=False)
    stadium = np.column_stack([np.where(np.cos(t) > 0, 60, -60) + 10 * np.cos(t), 10 * np.sin(t)])
    xy = line._resample(stadium, 1.0)
    v = line.speed_profile(xy, ay_max=10.0, ax_max=5.0, brake_max=8.0, v_max=40.0)
    k = np.abs(line.curvature(xy))
    assert np.all(v <= np.sqrt(10.0 / np.maximum(k, 1e-9)) + 1e-6) and v.max() <= 40.0
    ds = np.hypot(*(np.roll(xy, -1, axis=0) - xy).T)
    dv2 = np.roll(v, -1) ** 2 - v ** 2
    assert np.all(dv2 <= 2 * 5.0 * ds + 1e-6) and np.all(-dv2 <= 2 * 8.0 * ds + 1e-6)


def test_a_line_file_round_trips_and_gives_its_lap_time(tmp_path):
    xy = np.array([[0.0, 0.0], [10.0, 0.0], [10.0, 10.0], [0.0, 10.0]])
    rows = line.line_rows(xy, np.full(4, 5.0))
    path = line.write_line_csv(rows, tmp_path / "l.csv")
    assert path.read_text(encoding="utf-8").splitlines()[0] == ",".join(line.LINE_COLUMNS)
    back = line.read_line(path)
    assert np.allclose(back[:, :2], xy) and line.lap_time(back) == pytest.approx(8.0)


# AI line in the CLI


def test_the_ai_line_needs_the_quick_config():
    assert cli.parse_args([str(COTA), "--ai-line", "fallback"]).config == "quick"
    assert cli.parse_args([str(COTA)]).config == "base"
    with pytest.raises(SystemExit):
        cli.parse_args([str(COTA), "--ai-line", "fallback", "--config", "base"])


def test_a_missing_bobsim_line_names_the_command_that_makes_it(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(cli, "OUT", tmp_path)
    code, _ = run([str(COTA), "--ai-line", "bobsim", "--dry-run"])
    assert code == 2 and "beamng.course.bobsim_lap" in capsys.readouterr().err


class LapGame(FakeBackend):
    """Answers the AI run: two laps after three polls."""

    def __init__(self):
        super().__init__(steps_per_second=100)
        self.polls = 0

    def _ge(self, code):
        if ".stats(false)" in code:
            self.polls += 1
            laps = [{"t": 30.5, "hits": 1}, {"t": 29.9, "hits": 0}] if self.polls >= 3 else []
            return json.dumps({"laps": laps, "hits": 1, "text": "Cones hit: 1"})
        return super()._ge(code)


def test_the_ai_drives_the_fallback_line_until_the_laps_are_done(tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "OUT", tmp_path)
    game = LapGame()
    code, text = run([str(COTA), "--level", "hirochi_raceway", "--area", "drag_block", "--clearance", "1",
                      "--backend", "beamngpy", "--ai-line", "fallback", "--laps", "2", "--speed-scale", "0.8"],
                     factory=lambda args: game)
    data = json.loads(text)
    assert code == 0 and game.prepared[2] == "quick" and (tmp_path / COTA.stem / "fallback_line.csv").is_file()
    ai = data["ai_line"]
    assert ai["laps"] == [{"t": 30.5, "hits": 1}, {"t": 29.9, "hits": 0}] and ai["waited_s"] == 3.0
    assert ai["speed_scale"] == 0.8 and ai["line_lap_time_s"] > 0
    drive = [c for c in game.codes if "driveUsingPath" in c]
    assert len(drive) == 1 and "noOfLaps = 2" in drive[0] and "queueLuaCommand" in drive[0]
    i = game.codes.index(drive[0])
    # The cones go back and settle before the AI starts, so the game scores a cone hit at the start.
    assert ".reset()" in game.codes[i - 2] and ".settle()" in game.codes[i - 1]
    assert game.advanced[:2] == [cli.SETTLE_S, 1.0]
    assert "ai.setMode('disabled')" in game.codes[-1]


@pytest.mark.parametrize("flag", ["--clear", "--reset"])
def test_an_ai_line_needs_a_course_and_does_not_go_with_clear_or_reset(flag, capsys):
    with pytest.raises(SystemExit):
        cli.parse_args([flag, "--ai-line", "fallback"])
    assert "--ai-line needs a course file" in capsys.readouterr().err


class GoneCarGame(FakeBackend):
    """Answers the ghost-cone drive as a game that lost the player vehicle."""

    def __init__(self):
        super().__init__(steps_per_second=100)

    def _ge(self, code):
        if code == ghost.pose_code():
            self.codes.append(code)
            return "no vehicle"
        return super()._ge(code)


def test_a_ghost_cone_drive_stops_with_a_drive_error_when_the_car_is_gone(tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "OUT", tmp_path)
    args = cli.parse_args([str(COTA), "--backend", "beamngpy", "--ai-line", "fallback", "--ghost-cones"])
    course = load_course(COTA)
    track, _, _ = cli.ai_line(args, course)
    with pytest.raises(cli.DriveError, match="player vehicle is gone"):
        cli.record_drive(GoneCarGame(), args, track, areas.Placement(0.0, 0.0, 0.0, 3.0, True, 0), 0.0, course)


# Grip-matched speeds


GGV_ROWS = "speed_mps,ay_mps2,ax_accel_mps2,ax_brake_mps2,accel_feasible,brake_feasible\n" + "".join(
    f"{v},{ay},{acc},{brk},1,1\n" for v, ay, acc, brk in
    [(5, 0.0, 12.0, -20.0), (5, 18.0, 4.0, -8.0), (5, -18.0, 4.0, -8.0),
     (30, 0.0, 6.0, -22.0), (30, 20.0, 2.0, -9.0), (30, -20.0, 2.0, -9.0)])


def ggv_file(tmp_path):
    path = tmp_path / "ggv.csv"
    path.write_text(GGV_ROWS, encoding="utf-8")
    return path


def test_read_ggv_takes_the_lateral_limit_and_the_straight_line_limits(tmp_path):
    assert line.read_ggv(ggv_file(tmp_path)).tolist() == [[5.0, 18.0, 12.0, -20.0], [30.0, 20.0, 6.0, -22.0]]


def test_corner_speed_follows_the_square_root_of_the_grip(tmp_path):
    ggv = np.array([[5.0, 20.0, 12.0, -20.0], [30.0, 20.0, 6.0, -22.0]])
    t = np.linspace(0, 2 * math.pi, 300, endpoint=False)
    circle = np.column_stack([20 * np.cos(t), 20 * np.sin(t)])
    full = line.grip_profile(circle, ggv)
    low = line.grip_profile(circle, ggv, lateral=0.64)
    assert full == pytest.approx(np.full(300, math.sqrt(20.0 * 20)), rel=1e-3)
    assert low == pytest.approx(0.8 * full, rel=1e-3)


def test_less_grip_lowers_the_traction_limit_but_not_the_power_limit():
    ggv = np.array([[5.0, 20.0, 12.0, -20.0], [30.0, 20.0, 6.0, -22.0]])
    straight = np.column_stack([np.linspace(0, 2000, 2001), np.zeros(2001)])
    straight = np.vstack([straight, straight[::-1][1:-1] + [0, 0.001]])   # a long thin loop
    v = line.grip_profile(straight, ggv, traction=0.5, v_max=60.0)
    ds = 1.0
    gain = (v[1:400] ** 2 - v[:399] ** 2) / (2 * ds)
    # From the slow hairpin the car accelerates at no more than half the 12 m/s^2 traction limit, and at 30 m/s at
    # no more than the 6 m/s^2 power limit, not half of it.
    assert gain.max() <= 6.0 + 1e-6 and v.max() > 30.0


def test_grip_needs_the_ggv(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(cli, "OUT", tmp_path)
    code, _ = run([str(COTA), "--ai-line", "fallback", "--grip", "1.0", "--dry-run"])
    assert code == 2 and "ggv.csv" in capsys.readouterr().err
    code, _ = run([str(COTA), "--ai-line", "fallback", "--ggv", str(tmp_path / "car.csv"), "--dry-run"])
    assert code == 2


@pytest.mark.parametrize("text", ["x_m,y_m\n0,0\n", "x_m,y_m,speed_mps\n0,0,fast\n", "x_m,y_m,speed_mps\n0,0\n",
                                  b"x_m,y_m,speed_mps\n\xff,0,1\n"])
def test_a_bad_line_or_ggv_file_ends_with_a_message_and_exit_code_2(text, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(cli, "OUT", tmp_path)
    bad = tmp_path / "bad.csv"
    bad.write_bytes(text if isinstance(text, bytes) else text.encode())
    code, _ = run([str(COTA), "--ai-line", str(bad), "--dry-run"])
    assert code == 2 and f"{bad} is not a line CSV" in capsys.readouterr().err
    ggv = tmp_path / "ggv.csv"
    ggv.write_text(GGV_ROWS.replace("speed_mps", "v"), encoding="utf-8")
    code, _ = run([str(COTA), "--ai-line", "fallback", "--grip", "1.0", "--ggv", str(ggv), "--dry-run"])
    assert code == 2 and f"{ggv} is not a GGV CSV" in capsys.readouterr().err


def test_grip_replaces_the_line_speeds(tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "OUT", tmp_path)
    args = cli.parse_args([str(COTA), "--ai-line", "fallback", "--grip", "0.5"])
    course = load_course(COTA)
    (tmp_path / course.name).mkdir()
    (tmp_path / course.name / "ggv.csv").write_text(GGV_ROWS, encoding="utf-8")
    slow, _, slow_s = cli.ai_line(args, course)
    args.grip = 1.0
    fast, _, fast_s = cli.ai_line(args, course)
    assert np.allclose(slow[:, :2], fast[:, :2]) and slow_s > fast_s
    assert slow[:, 2].max() < fast[:, 2].max()


def test_less_braking_grip_brakes_earlier_and_slows_only_the_corner_entries():
    ggv = np.array([[5.0, 20.0, 12.0, -20.0], [30.0, 20.0, 6.0, -20.0]])
    t = np.linspace(0, 2 * math.pi, 600, endpoint=False)
    stadium = line._resample(np.column_stack([np.where(np.cos(t) > 0, 80, -80) + 10 * np.cos(t), 10 * np.sin(t)]),
                             1.0)
    full = line.grip_profile(stadium, ggv)
    weak = line.grip_profile(stadium, ggv, braking=0.5)
    k = np.abs(line.curvature(stadium))
    ds = np.hypot(*(np.roll(stadium, -1, axis=0) - stadium).T)
    drop = weak ** 2 - np.roll(weak, -1) ** 2
    assert np.all(drop <= 2 * 0.5 * 20.0 * ds + 1e-6)              # no deceleration above half the GGV braking
    corners = k > 0.09
    assert np.allclose(weak[corners], full[corners], rtol=1e-6)     # the corner speed is a lateral limit
    assert weak.max() < full.max() and np.all(weak <= full + 1e-9)


@pytest.mark.parametrize("argv, factors", [
    ([], None),
    (["--grip", "0.8"], {"lateral": 0.8, "braking": 0.8, "traction": 0.8}),
    (["--grip-braking", "0.55"], {"lateral": 1.0, "braking": 0.55, "traction": 1.0}),
    (["--grip", "0.9", "--grip-braking", "0.55", "--grip-traction", "0.7"],
     {"lateral": 0.9, "braking": 0.55, "traction": 0.7}),
    (["--ggv", "car.csv"], {"lateral": 1.0, "braking": 1.0, "traction": 1.0}),
])
def test_grip_factors_default_to_one_and_the_axes_override_grip(argv, factors):
    assert cli.grip_factors(cli.parse_args([str(COTA), "--ai-line", "fallback", *argv])) == factors


@pytest.mark.parametrize("flag", ["--speed-scale", "--grip", "--grip-lateral", "--grip-braking", "--grip-traction"])
@pytest.mark.parametrize("value", ["0", "-0.5", "nan", "inf"])
def test_a_speed_or_grip_factor_must_be_finite_and_above_0(flag, value, capsys):
    with pytest.raises(SystemExit):
        cli.parse_args([str(COTA), "--ai-line", "fallback", f"{flag}={value}"])
    assert f"{flag} needs a finite factor above 0" in capsys.readouterr().err
    cli.parse_args([str(COTA), "--ai-line", "fallback", f"{flag}=0.8"])


@pytest.mark.parametrize("laps", ["0", "-1"])
def test_laps_below_1_are_rejected(laps, capsys):
    with pytest.raises(SystemExit) as err:
        cli.parse_args([str(COTA), "--ai-line", "fallback", f"--laps={laps}"])
    assert err.value.code == 2
    assert "--laps needs 1 or more" in capsys.readouterr().err
    assert cli.parse_args([str(COTA), "--ai-line", "fallback", "--laps", "1"]).laps == 1


def test_a_measured_car_ggv_sets_the_speeds_as_it_is(tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "OUT", tmp_path)
    car = ggv_file(tmp_path)
    args = cli.parse_args([str(COTA), "--ai-line", "fallback", "--ggv", str(car)])
    measured, _, _ = cli.ai_line(args, load_course(COTA))
    assert np.allclose(measured[:, 2], line.grip_profile(measured[:, :2], line.read_ggv(car)))


def test_cli_starts_the_tech_backend_without_gpu_only_when_asked(monkeypatch):
    seen = []
    monkeypatch.setattr(cli.BeamngpyBackend, "open", staticmethod(lambda **kwargs: seen.append(kwargs)))
    cli.make_backend(cli.parse_args([str(COTA), "--backend", "beamngpy", "--no-gpu"]))
    cli.make_backend(cli.parse_args([str(COTA), "--backend", "beamngpy"]))
    assert [s["nogpu"] for s in seen] == [True, False]


# Ghost-cone drive: sample rate, AI stop, trace and teleport


AI_OFF = "ai.setMode('disabled')"
AT_ORIGIN = areas.Placement(0.0, 0.0, 0.0, 3.0, True, 0)
CIRCLE_COURSE = Course("c", "", [Cone("blue", 0.0, 0.0)], Pose(50.0, -3.0, math.pi / 2, REAR_AXLE))


def circle_line(r=50.0, n=628, speed=10.0):
    a = np.linspace(0, 2 * math.pi, n, endpoint=False)
    return np.column_stack([r * np.cos(a), r * np.sin(a), np.full(n, speed)])


def ghost_args(*extra):
    return cli.parse_args([str(COTA), "--backend", "beamngpy", "--ai-line", "fallback", "--ghost-cones", "--laps", "1",
                           *extra])


class ScriptedGame(FakeBackend):
    def __init__(self, poses=(), fail=None):
        super().__init__()
        self.steps_per_second, self.steps = 100, 0
        self.poses, self.fail = list(poses), fail or {}

    def advance(self, seconds):
        # Whole graphics steps, as BeamngpyBackend.advance does.
        self.steps += max(1, round(seconds * self.steps_per_second))

    def _ge(self, code):
        for key, err in self.fail.items():
            if key in code:
                self.codes.append(code)
                raise err
        if code == ghost.pose_code():
            self.codes.append(code)
            x, y = self.poses.pop(0)
            return f"{x:.4f}|{y:.4f}|10.0|0.0|1.0|0.0"
        return super()._ge(code)


@pytest.mark.parametrize("rate", ["0", "-20", "nan", "inf"])
def test_a_ghost_cone_drive_needs_a_finite_sample_rate_above_0_hz(rate, capsys):
    with pytest.raises(SystemExit):
        ghost_args(f"--sample-hz={rate}")
    assert "--sample-hz needs a finite rate above 0 Hz" in capsys.readouterr().err


@pytest.mark.parametrize("extra, whole", [
    ([], True),                                                # 20 Hz is 5 steps of the default 100 steps/s
    (["--sample-hz", "60"], False),                            # the game would step 0.02 s, not 1/60 s
    (["--sample-hz", "200"], False),                           # half a step
    (["--steps-per-second", "50", "--sample-hz", "20"], False),
    (["--steps-per-second", "200", "--sample-hz", "40"], True),
])
def test_a_ghost_cone_sample_rate_splits_the_steps_per_second_into_whole_steps(extra, whole, capsys):
    if whole:
        ghost_args(*extra)
        return
    with pytest.raises(SystemExit):
        ghost_args(*extra)
    assert "into whole steps" in capsys.readouterr().err


def test_a_recorded_drive_at_20_hz_counts_the_time_that_the_game_stepped(tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "OUT", tmp_path)
    game = ScriptedGame([(50 * math.cos(a), 50 * math.sin(a)) for a in (0.0, 0.01, 0.02, 0.03)] + [(0.0, 0.0)])
    out = cli.record_drive(game, ghost_args(), circle_line(), AT_ORIGIN, 0.0, CIRCLE_COURSE)
    rows = np.loadtxt(out["trace"], delimiter=",", skiprows=1)
    assert out["lost"] and game.steps == 20 and out["sim_s"] == game.steps / game.steps_per_second
    assert rows[:, 0] == pytest.approx(np.arange(5) * 0.05)


def test_a_trace_row_after_the_full_search_has_the_station_and_offset_that_it_accepted(tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "OUT", tmp_path)
    # The second pose is 60 m on along the line, past the 25 m that the search around the last place covers.
    far = 60.0 / 50.0
    game = ScriptedGame([(50.0, 0.0), (50 * math.cos(far), 50 * math.sin(far)), (0.0, 0.0)])
    out = cli.record_drive(game, ghost_args(), circle_line(), AT_ORIGIN, 0.0, CIRCLE_COURSE)
    rows = np.loadtxt(out["trace"], delimiter=",", skiprows=1)
    assert out["lost"] and len(rows) == 3
    assert rows[1, 5] == pytest.approx(60.0, abs=0.5) and abs(rows[1, 6]) < 0.01
    assert abs(rows[2, 6]) == pytest.approx(50.0, abs=0.1)


def test_a_recorded_drive_counts_a_lap_where_the_car_crosses_the_gate_line(tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "OUT", tmp_path)
    # A gate on the circle at (50, 0). The first move crosses its line at x = 57.6 m, beside the gate, and ends
    # in front of it. The second move crosses the gate itself. With --laps 1, the drive stops after 2 laps.
    monkeypatch.setattr(cli.ghost, "world_gate", lambda gate: score.Gate(47.0, 0.0, 53.0, 0.0, 0.0, 1.0))
    poses = [(58.0, -0.2), (52.0, 3.0), (50.0, -1.0), (50.0, 1.0), (0.0, 0.0)]
    game = ScriptedGame(poses)
    out = cli.record_drive(game, ghost_args(), circle_line(), AT_ORIGIN, 0.0, CIRCLE_COURSE)
    assert out["lost"] and not game.poses
    assert len(np.loadtxt(out["trace"], delimiter=",", skiprows=1)) == 5


@pytest.mark.parametrize("ghost_cones", [False, True])
def test_the_ai_stops_when_the_drive_fails(ghost_cones, tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "OUT", tmp_path)
    poll = ghost.pose_code() if ghost_cones else ".stats(false)"
    game = ScriptedGame(fail={poll: cli.DriveError("the poll failed")})
    with pytest.raises(cli.DriveError, match="the poll failed"):
        if ghost_cones:
            cli.record_drive(game, ghost_args(), circle_line(), AT_ORIGIN, 0.0, CIRCLE_COURSE)
        else:
            cli.drive_line(game, cli.parse_args([str(COTA), "--ai-line", "fallback"]), circle_line(), AT_ORIGIN, 0.0)
    assert poll in game.codes[-2] and AI_OFF in game.codes[-1]


def test_an_ai_that_does_not_stop_keeps_the_drive_error_and_says_so(monkeypatch, capsys):
    monkeypatch.setattr(cli, "ai_line", lambda args, course: (circle_line(), "circle", 31.4))
    game = ScriptedGame(fail={".stats(false)": cli.DriveError("the poll failed"),
                              AI_OFF: cli.DriveError("the stop failed")})
    code, _ = run([str(COTA), "--backend", "beamngpy", "--ai-line", "fallback", "--cones", "none"],
                  factory=lambda args: game)
    err = capsys.readouterr().err
    assert code == 1 and "the poll failed" in err and "The AI did not stop" in err and "the stop failed" in err
    assert AI_OFF in game.codes[-1]


@pytest.mark.parametrize("reply", ["no ground", "no vehicle"])
def test_a_teleport_that_the_game_refuses_stops_the_placement(reply, capsys):
    class NoStart(FakeBackend):
        def _ge(self, code):
            if "safeTeleport" in code:
                self.codes.append(code)
                return reply
            return super()._ge(code)

    course = Course("c", "", [Cone("blue", 0.0, 0.0)], Pose(-5.0, 0.0, 0.0, REAR_AXLE))
    game = NoStart()
    with pytest.raises(place.DriveError, match=reply):
        place.place(game, course, AT_ORIGIN, 0.0, cones=False)
    assert not any(".setGate(" in c for c in game.codes)
    # Without the teleport the car stays where it is, so the game's answer does not matter.
    game = NoStart()
    result = place.place(game, course, AT_ORIGIN, 0.0, cones=False, teleport=False)
    assert result["teleport"] is None and not any("safeTeleport" in c for c in game.codes)
    code, _ = run([str(COTA), "--cones", "none"], factory=lambda args: NoStart())
    assert code == 1 and reply in capsys.readouterr().err
