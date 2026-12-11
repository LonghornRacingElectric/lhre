import io
import json
import math
import re

import numpy as np
import pytest
import yaml

from beamng import paths
from beamng.course import areas, cli, place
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
    assert ".clear()" in game.codes[0] and "safeTeleport" in game.codes[-1]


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
    for name in ("add", "clear", "settle", "stats", "onUpdate"):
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
