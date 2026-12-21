"""The course tool on a cone map file (apps/telemetry/analysis/cone_map): the lhr_cones reader, the session filter,
orange cones in their own size, pointer cones that lie on their side, and corridors through slalom and single cones.
The courses here are made in the test, so no drive day data is needed."""
import io
import json
import math
import re

import numpy as np
import pytest
import yaml

from beamng import paths
from beamng.course import areas, cli, ghost, line, place, score
from beamng.course.geometry import cone_circles, cone_heights, cone_radii, lying_cone
from beamng.course.layout import (FRONT_WING, REAR_AXLE, Cone, Course, CourseError, Pose, all_orange, cone_side,
                                  is_gate, load_course)

WORLDS = paths.REPO / "autonomy" / "ros2" / "src" / "lhr_gazebo" / "worlds"
LUA = paths.BEAMNG / "lua" / "ge" / "extensions" / "lhr_orion" / "course.lua"
ALL = ["d1", "d2", "d3"]


def record(ident, x, y, side, role="boundary", **extra):
    r = {"id": ident, "x": x, "y": y, "type": "standing", "tipped": False, "size": "small", "side": side,
         "role": role, "passes": 10, "sessions": ALL, "confidence": "high", "review": "unreviewed"}
    r.update(extra)
    return r


def write_map(path, records):
    data = {"note": "made in a test", "starting_pose_front_wing": [0.0, 0.0, 0.0],
            "cones_left": [[r["x"], r["y"]] for r in records if r["side"] == "left"],
            "cones_right": [[r["x"], r["y"]] for r in records if r["side"] == "right"],
            "lhr_cones": records}
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    return path


def small_map(tmp_path):
    return write_map(tmp_path / "day.yaml", [
        record(0, 5.0, 2.0, "left", size="large"),
        record(1, 5.0, -2.0, "right"),
        record(2, 5.3, 2.2, "left", confidence="low", sessions=["d3"]),                       # a likely copy
        record(3, 5.2, -2.3, "right", confidence="low", review="confirmed", sessions=["d1"]),  # checked: a real cone
        record(4, 9.0, 0.0, "left", "slalom", type="pointer", yaw_deg=90.0, sessions=["d1"]),
        record(5, 13.0, 0.0, "right", "slalom", type="pointer", sessions=["d2", "d3"]),         # no direction
        record(6, 15.0, 3.0, "left", type="tipped", tipped=True),                                # a knocked cone
        record(7, 17.0, 2.0, "left", sessions=["d2"], confidence="medium"),
    ])


# Reader


def test_lhr_cones_give_side_role_and_size_and_leave_out_likely_copies(tmp_path):
    course = load_course(small_map(tmp_path))
    standing = [c for c in course.cones if not c.lying]
    assert [c.ident for c in standing] == [0, 1, 3, 4, 5, 7]                # the file's order, which is the lap's
    assert [c.kind for c in standing] == ["blue", "yellow", "yellow", "blue", "yellow", "blue"]
    assert standing[0].size == "orange_large" and standing[1].size == "orange_small"
    assert [c.role for c in standing][3:5] == ["slalom", "slalom"] and cone_side(standing[4]) == "right"
    assert course.info["low"] == [2] and course.info["tipped"] == [6] and course.info["no_yaw"] == [5]
    assert course.start == Pose(0.0, 0.0, 0.0, FRONT_WING) and course.name == "day"


def test_a_pointer_adds_a_lying_cone_with_its_tip_at_the_standing_cone_base(tmp_path):
    course = load_course(small_map(tmp_path))
    lying = [c for c in course.cones if c.lying]
    assert len(lying) == 1 and course.info["lying"] == 1
    cone = lying[0]
    # yaw_deg 90: the tip points along +y at the standing cone at (9, 0), so it touches the base edge 0.114 m short.
    assert (cone.x, cone.y) == pytest.approx((9.0, -cone_radii()["orange_small"]))
    assert cone.yaw == pytest.approx(math.pi / 2) and cone.ident == 4 and cone.side == "left"
    base = lying_cone(cone).base
    assert base[0] == pytest.approx(9.0) and base[1] < cone.y - 0.25


def test_a_session_filter_keeps_the_cones_that_those_sessions_saw(tmp_path):
    path = small_map(tmp_path)
    one = load_course(path, ["d1"])
    assert sorted({c.ident for c in one.cones}) == [0, 1, 3, 4] and one.info["other_sessions"] == [5, 7]
    assert one.name == "day_d1"                                             # its outputs get their own folder
    two = load_course(path, ["d3", "d2"])
    assert sorted({c.ident for c in two.cones}) == [0, 1, 5, 7] and two.name == "day_d2_d3"


@pytest.mark.parametrize("bad, message", [({"id": 0, "y": 1.0}, "item 0 needs x and y"),
                                          ({"id": 0, "x": "nan", "y": 1.0}, "not finite")])
def test_a_bad_lhr_cones_record_is_named(tmp_path, bad, message):
    path = tmp_path / "bad.yaml"
    path.write_text(yaml.safe_dump({"starting_pose_front_wing": [0.0, 0.0, 0.0], "lhr_cones": [bad]}),
                    encoding="utf-8")
    with pytest.raises(CourseError, match=message):
        load_course(path)


@pytest.mark.parametrize("lhr_cones, message", [
    (1, "lhr_cones is not a list"),
    ({"x": 0.0, "y": 1.0}, "lhr_cones is not a list"),
    ([{"x": 0.0, "y": 1.0, "size": []}], "item 0: size is not a text value"),
    ([{"x": 0.0, "y": 1.0, "side": {"left": 1}}], "item 0: side is not a text value"),
    ([{"x": 0.0, "y": 1.0, "sessions": 5}], "item 0: sessions is not a list of session names"),
    ([{"x": 0.0, "y": 1.0, "sessions": [["d1"]]}], "item 0: sessions is not a list of session names"),
])
@pytest.mark.parametrize("sessions", [None, ["d1"]])
def test_a_cone_map_value_of_the_wrong_shape_is_named(tmp_path, lhr_cones, message, sessions):
    path = tmp_path / "bad.yaml"
    path.write_text(yaml.safe_dump({"starting_pose_front_wing": [0.0, 0.0, 0.0], "lhr_cones": lhr_cones}),
                    encoding="utf-8")
    with pytest.raises(CourseError, match=message):
        load_course(path, sessions)


@pytest.mark.parametrize("path", [WORLDS / "amz_fsg.sdf", WORLDS / "competition" / "amz_fsg.yaml"])
def test_a_session_filter_needs_a_cone_map_file(path):
    with pytest.raises(CourseError, match="lhr_cones"):
        load_course(path, ["d1"])


def test_orange_gives_each_cone_its_own_size_and_keeps_its_side(tmp_path):
    course = all_orange(load_course(small_map(tmp_path)))
    assert {c.ident: c.kind for c in course.cones if not c.lying} == {
        0: "orange_large", 1: "orange_small", 3: "orange_small", 4: "orange_small", 5: "orange_small", 7: "orange_small"}
    assert [cone_side(c) for c in course.cones if not c.lying] == ["left", "right", "right", "left", "right", "left"]
    assert not any(is_gate(c) for c in course.cones)


def test_orange_keeps_the_start_gate_and_the_sides_of_an_fssim_course():
    before = load_course(WORLDS / "competition" / "amz_fsg.yaml")
    after = all_orange(before)
    assert set(after.counts()) == {"orange_small", "orange_large"}
    assert place.course_gate(after) == pytest.approx(place.course_gate(before))
    assert np.allclose(line.gates(after), line.gates(before))


# Lying cones


@pytest.mark.parametrize("kind", ["orange_small", "orange_large"])
def test_a_lying_cone_rests_on_a_side_face_with_its_tip_on_the_ground(kind):
    cone = lying_cone(Cone(kind, 2.0, 1.0, lying=True, yaw=0.5))
    r, h = cone_radii()[kind], cone_heights()[kind]
    assert math.tan(cone.tilt) == pytest.approx(r / h)
    # The tip node is h along the axis from the base centre, which is base_height over the ground.
    assert cone.base_height - h * math.sin(cone.tilt) == pytest.approx(0.0, abs=1e-12)
    assert math.hypot(cone.tip[0] - cone.base[0], cone.tip[1] - cone.base[1]) == pytest.approx(h * math.cos(cone.tilt))
    z_axis, y_axis = (np.array(v) for v in cone.axes())
    assert np.linalg.norm(z_axis) == pytest.approx(1.0) and np.dot(z_axis, y_axis) == pytest.approx(0.0, abs=1e-12)
    assert z_axis[2] < 0 and math.atan2(z_axis[1], z_axis[0]) == pytest.approx(0.5)   # down toward the tip


@pytest.mark.parametrize("kind", ["orange_small", "orange_large"])
def test_the_circles_of_a_lying_cone_cover_its_plan_view_and_not_much_more(kind):
    cone = lying_cone(Cone(kind, 0.0, 0.0, lying=True, yaw=1.0))
    circles = np.array(cone_circles(Cone(kind, 0.0, 0.0, lying=True, yaw=1.0)))
    ux, uy = math.cos(1.0), math.sin(1.0)
    for d in np.linspace(0.0, cone.reach, 60):
        half = cone.radius * (1.0 - d / cone.reach)
        for t in np.linspace(-1.0, 1.0, 9):
            px, py = cone.base[0] + d * ux - t * half * uy, cone.base[1] + d * uy + t * half * ux
            assert (np.hypot(circles[:, 0] - px, circles[:, 1] - py) - circles[:, 2]).min() <= 1e-9
    # Nothing reaches past the tip or wider than the base and its tilted corners.
    along = (circles[:, 0] - cone.base[0]) * ux + (circles[:, 1] - cone.base[1]) * uy
    assert (along + circles[:, 2]).max() <= cone.reach + 0.021
    assert circles[:, 2].max() <= cone.radius * math.hypot(1.0, math.sin(cone.tilt)) + 1e-12


def test_a_standing_cone_is_one_circle():
    assert cone_circles(Cone("yellow", 1.0, 2.0)) == [(1.0, 2.0, cone_radii()["yellow"])]


def decode_long_string(literal):
    match = re.match(r"\[(=*)\[", literal)
    close = "]" + match.group(1) + "]"
    content = literal[match.end():literal.index(close, match.end())]
    return content[1:] if content.startswith("\n") else content


class SpawnGame:
    """Answers the course's spawn, teleport and gate Lua with every cone placed."""

    def __init__(self):
        self.codes, self.batches, self.next_id = [], [], 100

    def _ge(self, code):
        self.codes.append(code)
        if "spawnNewVehicle" in code:
            batch = json.loads(decode_long_string(re.search(r"jsonDecode\((.*?\]=*\])\)", code).group(1)))
            self.batches.append(batch)
            out = []
            for _ in batch:
                out.append(f"{self.next_id}|0.000")
                self.next_id += 1
            return ",".join(out)
        return "ok|0.000" if "safeTeleport" in code else "0"


def test_place_spawns_a_lying_cone_at_its_rest_pose_turned_with_the_course():
    cone = Cone("orange_small", 1.0, 0.0, lying=True, yaw=0.0)
    course = Course("c", "", [Cone("orange_small", 1.2, 0.0), cone], Pose(-5.0, 0.0, 0.0, REAR_AXLE))
    placement = areas.Placement(10.0, 20.0, math.pi / 2, 3.0, True, 0)
    game = SpawnGame()
    result = place.place(game, course, placement, 0.0)
    assert result["cones"] == 2
    standing, lying = game.batches[0]
    assert standing == [10.0, 21.2, "orange_small"]
    rest = lying_cone(cone)
    assert lying[:2] == pytest.approx(list(placement.apply(*rest.base)), abs=1e-4) and lying[2] == "orange_small"
    assert lying[3] == pytest.approx(rest.base_height, abs=1e-4)
    # A quarter turn takes the course's +x to the level's +y.
    c, s = math.cos(rest.tilt), math.sin(rest.tilt)
    assert lying[4:7] == pytest.approx([0.0, c, -s], abs=1e-6) and lying[7:10] == pytest.approx([0.0, s, c], abs=1e-6)
    spawn = next(code for code in game.codes if "spawnNewVehicle" in code)
    assert "if c[4] then z = z + c[4] q = quatFromDir(vec3(c[8], c[9], c[10]), vec3(c[5], c[6], c[7])) end" in spawn


class StaticGame(SpawnGame):
    """Answers the visual-only cones' Lua with every shape placed."""

    def _ge(self, code):
        if "createObject('TSStatic')" in code:
            self.codes.append(code)
            batch = json.loads(decode_long_string(re.search(r"jsonDecode\((.*?\]=*\])\)", code).group(1)))
            self.batches.append(batch)
            out = [f"{self.next_id + i}|0.000" for i in range(len(batch))]
            self.next_id += len(batch)
            return ",".join(out)
        return super()._ge(code)


def test_visual_only_cones_are_static_shapes_with_no_collision_and_their_footprint():
    lying = Cone("orange_small", 1.0, 0.0, lying=True, yaw=0.0)
    course = Course("c", "", [Cone("orange_large", 1.2, 0.0), lying], Pose(-5.0, 0.0, 0.0, REAR_AXLE))
    placement = areas.Placement(10.0, 20.0, math.pi / 2, 3.0, True, 0)
    game = StaticGame()
    result = place.place(game, course, placement, 0.0, visual=True)
    assert result["cones"] == 2 and not any("spawnNewVehicle" in c for c in game.codes)
    code = next(c for c in game.codes if "TSStatic" in c)
    assert "o:setField('collisionType', 0, 'None')" in code and "o:setField('decalType', 0, 'None')" in code
    assert "loadJsonMaterialsFile([[/art/shapes/lhr_course/main.materials.json]])" in code
    assert "e.addStatic(o:getID(), c[11])" in code and "t:setPosition(vec3(c[1], c[2], h + c[4]))" in code
    standing, flat = game.batches[0]
    assert standing[:4] == [10.0, 21.2, "/art/shapes/lhr_course/lhr_cone_orange_large.dae", 0.0]
    # Upright, with its base square turned with the course.
    assert standing[4:10] == pytest.approx([0, 0, 1, -1, 0, 0], abs=1e-6) and standing[10] == [[10.0, 21.2, 0.1425]]
    rest = lying_cone(lying)
    assert flat[:2] == pytest.approx(list(placement.apply(*rest.base)), abs=1e-4)
    assert flat[3] == pytest.approx(rest.base_height, abs=1e-4)
    c, s = math.cos(rest.tilt), math.sin(rest.tilt)
    assert flat[4:10] == pytest.approx([0.0, c, -s, 0.0, s, c], abs=1e-6)
    # Its circles, turned with the course: the tip (course x = 1) is at level y = 21.
    assert len(flat[10]) == len(cone_circles(lying)) and flat[10][-1] == pytest.approx([10.0, 21.0, 0.02], abs=1e-4)
    g = ghost.car_geometry()
    footprint = next(c for c in game.codes if ".setFootprint(" in c)
    want = ", ".join(repr(round(v, 4)) for v in (g.nose - g.ref_ahead, g.tail + g.ref_ahead, g.half_width))
    assert f".setFootprint({want})" in footprint


def test_the_extension_counts_a_visual_only_cone_with_the_ghost_footprint():
    text = LUA.read_text(encoding="utf-8")
    assert "local function addStatic(id, circles)" in text and "M.addStatic = addStatic" in text
    assert "local function setFootprint(front, back, halfWidth)" in text
    # The same rectangle and space as ghost.footprint_space().
    for rule in ("local along = rx * fx + ry * fy", "local across = -rx * fy + ry * fx",
                 "local dx = math.max(-footBack - along, along - footFront, 0)",
                 "local dy = math.max(math.abs(across) - footHalf, 0)", "return math.sqrt(dx * dx + dy * dy) - r",
                 "and footprintSpace(p, fx, fy, k[1], k[2], k[3]) <= 0 then"):
        assert rule in text
    assert "checkStaticHits()\n  checkGate()" in text                      # every frame, settled or not
    assert "local o = c.static and scenetree.findObjectById(c.id) or be:getObjectByID(c.id)" in text


def test_the_ghost_model_and_the_extension_agree_on_a_car_beside_a_cone():
    # The extension's rule in Python, as written in course.lua, against ghost.footprint_space().
    g = ghost.car_geometry()
    front, back, half = g.nose - g.ref_ahead, g.tail + g.ref_ahead, g.half_width

    def lua_space(px, py, fx, fy, x, y, r):
        rx, ry = x - px, y - py
        along, across = rx * fx + ry * fy, -rx * fy + ry * fx
        dx, dy = max(-back - along, along - front, 0.0), max(abs(across) - half, 0.0)
        return math.hypot(dx, dy) - r

    rng = np.random.default_rng(7)
    for _ in range(200):
        x, y, heading = rng.uniform(-3, 3), rng.uniform(-3, 3), rng.uniform(-math.pi, math.pi)
        cone = np.array([[0.4, -0.2, 0.114]])
        want = ghost.footprint_space(x, y, heading, cone)[0]
        assert lua_space(x, y, math.cos(heading), math.sin(heading), 0.4, -0.2, 0.114) == pytest.approx(want)


@pytest.mark.parametrize("argv, want", [
    (["--cones", "visual"], (True, True)),
    (["--cones", "visual", "--ghost-cones", "--ai-line", "fallback"], (True, True)),   # visible, no physics
    (["--cones", "physics"], (True, False)),
    (["--cones", "physics", "--ghost-cones", "--ai-line", "fallback"], (False, False)),
    (["--cones", "none"], (False, False)),
])
def test_the_cone_mode_from_the_command_line(argv, want):
    assert cli.cone_mode(cli.parse_args([str(WORLDS / "amz_fsg.sdf"), "--backend", "beamngpy", *argv])) == want


def test_visual_cones_reach_place_from_the_command_line(tmp_path, monkeypatch):
    calls = {}
    monkeypatch.setattr(cli.course_place, "place", lambda *a, **kw: calls.update(kw) or {"cones": 0})
    game = SpawnGame()
    game.prepare = lambda *a: None
    code = cli.main([str(small_map(tmp_path)), "--at", "0", "0", "--cones", "visual", "--backend", "beamngpy"],
                    backend_factory=lambda args: game, stdout=io.StringIO(), sleep=lambda s: None)
    assert code == 0 and calls["cones"] and calls["visual"]


def test_place_can_add_cones_mid_run_without_moving_the_car():
    course = Course("c", "", [Cone("orange_small", 1.0, 0.0), Cone("orange_small", 1.0, 0.0, lying=True, yaw=0.3)],
                    Pose(-5.0, 0.0, 0.0, REAR_AXLE))
    placement = areas.Placement(10.0, 20.0, 0.0, 3.0, True, 0)
    game = StaticGame()
    result = place.place(game, course, placement, 0.0, visual=True, teleport=False)
    assert result["cones"] == 2 and result["teleport"] is None and result["start"] is None
    assert not any("safeTeleport" in c for c in game.codes)
    # The rest is as with the teleport: the old cones go, the rules, the footprint and the gate are set.
    assert ".clear()" in game.codes[0] and any(".setFootprint(" in c for c in game.codes)
    assert ".setGate(" in game.codes[-1]
    moved = StaticGame()
    place.place(moved, course, placement, 0.0, visual=True)
    assert any("safeTeleport" in c for c in moved.codes)


def test_the_gate_comes_from_gate_cones_and_not_from_big_cones_of_a_drive_day(tmp_path):
    course = all_orange(load_course(small_map(tmp_path)))
    assert any(c.kind == "orange_large" for c in course.cones)
    cx, cy, half, _ = place.course_gate(course)                # no gate cones: the gate is at the nose
    assert (cx, cy, half) == pytest.approx((0.0, 0.0, place.GATE_HALF_WIDTH_M))
    gated = Course("c", "", [Cone("orange_large", 3.0, y, role="gate") for y in (-2.0, 2.0)]
                   + [Cone("orange_large", 9.0, 5.0, role="boundary")], Pose(0.0, 0.0, 0.0, REAR_AXLE))
    assert place.course_gate(gated)[:3] == pytest.approx((3.0, 0.0, 2.5))


def test_the_game_measures_the_tilt_from_the_settled_pose_and_puts_a_lying_cone_back_on_its_side():
    text = LUA.read_text(encoding="utf-8")
    assert "local function add(id, x, y, z, rot)" in text
    assert "c.restUp = {up.x, up.y, up.z}" in text
    assert "local up, r = o and o:getDirectionVectorUp(), c.restUp or {0, 0, 1}" in text
    assert "up.x * r[1] + up.y * r[2] + up.z * r[3] < HIT_TILT_COS" in text
    assert "local q = c.rot or upright" in text


def test_the_model_does_not_count_a_settled_lying_cone_as_hit():
    rest_up = lying_cone(Cone("orange_small", 0.0, 0.0, lying=True, yaw=0.0)).axes()[0]
    assert not score.is_hit((0.0, 0.0, 0.1), (0.0, 0.0, 0.1), rest_up, rest_up)
    assert score.is_hit((0.0, 0.0, 0.1), (0.0, 0.0, 0.1), rest_up)


# Corridors through slalom and single cones


def oval(ds=4.0, half=2.0, slalom=(12.0, 44.0), spacing=8.0, length=60.0, radius=15.0):
    """Cone records for a closed oval, driven counterclockwise from the origin along +x: boundary cones on both
    sides of a lane 2 half wide, and on the first straight from slalom[0] to slalom[1] only slalom cones on the
    centre line, every spacing, the first on the car's left. The records are in lap order."""
    total = 2 * length + 2 * math.pi * radius
    out, k = [], 0

    def pose(s):
        if s < length:
            return s, 0.0, 0.0
        s -= length
        if s < math.pi * radius:
            a = s / radius
            return length + radius * math.sin(a), radius - radius * math.cos(a), a
        s -= math.pi * radius
        if s < length:
            return length - s, 2 * radius, math.pi
        a = (s - length) / radius
        return -radius * math.sin(a), radius + radius * math.cos(a), math.pi + a

    s, n_slalom = 0.0, 0
    while s < total - 1e-9:
        x, y, yaw = pose(s)
        if slalom[0] <= s <= slalom[1]:
            if abs((s - slalom[0]) % spacing) < 1e-9:
                out.append(record(k, x, y, "left" if n_slalom % 2 == 0 else "right", "slalom"))
                k, n_slalom = k + 1, n_slalom + 1
            s += ds / 2
            continue
        nx, ny = -math.sin(yaw), math.cos(yaw)
        out.append(record(k, x + half * nx, y + half * ny, "left"))
        out.append(record(k + 1, x - half * nx, y - half * ny, "right"))
        k += 2
        s += ds
    return out


def oval_course(tmp_path, **kw):
    records = oval(**kw)
    return load_course(write_map(tmp_path / "oval.yaml", records)), records


def test_a_slalom_cone_gives_a_corridor_point_a_lane_width_past_it(tmp_path):
    course, records = oval_course(tmp_path)
    left, right = line.side_points(course)
    slalom = [r for r in records if r["role"] == "slalom"]
    assert [(r["x"], r["side"]) for r in slalom] == [(12.0, "left"), (20.0, "right"), (28.0, "left"), (36.0, "right"),
                                                     (44.0, "left")]
    # The first slalom cone is on the car's left at (12, 0): the corridor reaches 3.5 m to its right. The direction
    # comes from the cones around it, so it is near +x but not exact.
    assert any(np.allclose(p, (12.0, -line.LANE_WIDTH_M), atol=0.2) for p in right)
    assert any(np.allclose(p, (20.0, line.LANE_WIDTH_M), atol=0.2) for p in left)
    assert len(left) + len(right) == len(records) + len(slalom)


def test_a_cone_across_the_lane_closes_the_corridor_instead_of_a_far_point():
    cones = [Cone("blue", float(x), 2.0) for x in range(-20, 0, 4)]
    cones += [Cone("blue", 0.0, 2.0, role="single"), Cone("yellow", 0.2, -1.4)]
    cones += [Cone("blue", float(x), 2.0) for x in range(4, 24, 4)]
    left, right = line.side_points(Course("c", "", cones, Pose(-25.0, 0.0, 0.0, REAR_AXLE)))
    assert len(right) == 1 and len(left) == 11                  # the yellow cone is 0.4 m from the far point
    alone = [c for c in cones if c.kind == "blue"]
    left, right = line.side_points(Course("c", "", alone, Pose(-25.0, 0.0, 0.0, REAR_AXLE)))
    assert len(right) == 1 and right[0] == pytest.approx((0.0, 2.0 - line.LANE_WIDTH_M), abs=1e-9)


def test_the_fallback_line_weaves_through_the_slalom_with_each_cone_on_its_side(tmp_path):
    course, records = oval_course(tmp_path)
    rows, space = line.fallback_line(course)
    assert space >= line.CONE_GAP_M - 1e-3
    xy = rows[:, 1:3]
    for r in (r for r in records if r["role"] == "slalom"):
        # On the first straight the course runs along +x, so the car's left is +y.
        near = xy[np.abs(xy[:, 0] - r["x"]) < 0.5]
        near = near[np.abs(near[:, 1]) < 5.0]
        assert len(near) and (near[:, 1] < r["y"] if r["side"] == "left" else near[:, 1] > r["y"]).all()


def test_the_slalom_lap_is_slower_than_the_open_oval(tmp_path):
    slalom, _ = oval_course(tmp_path)
    open_oval, _ = oval_course(tmp_path, slalom=(-1.0, -1.0))
    lap = {name: line.lap_time(line.fallback_line(c)[0][:, [1, 2, 4]])
           for name, c in (("slalom", slalom), ("open", open_oval))}
    assert lap["slalom"] > lap["open"] + 0.5


# Ghost cones


def test_a_lying_cone_is_hit_where_it_lies_and_counts_once():
    cone = Cone("orange_small", 5.0, 0.0, lying=True, yaw=0.0)            # tip at x = 5, base centre near x = 4.69
    course = Course("c", "", [cone], Pose(0.0, 0.0, 0.0, REAR_AXLE))
    rows = ghost.world_cones(course, areas.Placement(0.0, 0.0, 0.0, 3.0, True, 0))
    assert rows.shape[1] == 4 and len(rows) > 5 and set(rows[:, 3]) == {0.0}
    hw = ghost.car_geometry().half_width
    rest = lying_cone(cone)
    back = rest.base[0] - rest.radius * math.hypot(1.0, math.sin(rest.tilt))   # the back of the tilted base

    def space(x):
        """The car drives along +y with its ref node at (x, 0). Its sides are hw to the left (-x) and right (+x)."""
        return ghost.footprint_space(x, 0.0, math.pi / 2, rows).min()

    assert space(4.97 + hw) <= 0.0                                         # its left side over the tip
    assert space(5.05 + hw) > 0.0                                          # its left side just past the tip
    assert space(rest.base[0] - hw) <= 0.0                                 # its right side over the base
    assert space(back - 0.02 - hw) == pytest.approx(0.02, abs=1e-6)       # its right side short of the base
    gate = score.Gate(0.0, -3.0, 0.0, 3.0, 1.0, 0.0)
    samples = [(0.01 * k, -6.0 + 0.1 * k, 0.0, 0.0, 10.0) for k in range(150)]
    samples += [(1.5 + 0.01 * k, 9.0 - 0.1 * k, 10.0, math.pi, 10.0) for k in range(150)]
    samples += [(3.0 + 0.01 * k, -6.0 + 0.1 * k, 0.0, 0.0, 10.0) for k in range(70)]
    assert ghost.evaluate(samples, gate, rows)["laps"] == [{"t": pytest.approx(3.0, abs=0.02), "hits": 1}]


def test_the_line_measures_its_space_from_the_whole_lying_cone():
    cone = Cone("orange_small", 5.0, 0.0, lying=True, yaw=0.0)
    cones = line.course_cones(Course("c", "", [cone], Pose(0.0, 0.0, 0.0, REAR_AXLE)))
    hw = 0.70136
    space, _ = line.cone_clearance(np.array([[5.3 + hw, 0.0], [lying_cone(cone).base[0], 0.4 + hw]]), cones, hw)
    assert space[0] == pytest.approx(0.28)                                 # ahead of the tip, with its 0.02 m circle
    # Beside the base, the base's half width and its tilted corners count, not only the tip.
    assert space[1] == pytest.approx(0.4 - cone_radii()["orange_small"] * math.hypot(1.0, math.sin(lying_cone(
        cone).tilt)))


# Command line


def run(argv):
    out = io.StringIO()
    code = cli.main(argv, backend_factory=lambda args: pytest.fail("no game in a dry run"), stdout=out,
                    sleep=lambda s: None)
    return code, out.getvalue()


def test_dry_run_with_orange_cones_and_one_session(tmp_path):
    path = small_map(tmp_path)
    code, text = run([str(path), "--at", "0", "0", "--orange", "--sessions", "d1", "--dry-run"])
    data = json.loads(text)
    assert code == 0 and data["course"] == "day_d1"
    assert data["counts"] == {"orange_small": 4, "orange_large": 1} and data["lying"] == 1
    assert data["left_out"] == {"low_confidence": [2], "other_sessions": [5, 7], "tipped": [6],
                                "pointers_without_yaw": []}


def test_a_session_filter_on_a_world_file_is_an_error(capsys):
    code, _ = run([str(WORLDS / "amz_fsg.sdf"), "--sessions", "d1", "--dry-run"])
    assert code == 2 and "lhr_cones" in capsys.readouterr().err


def test_a_cone_map_with_lhr_cones_that_is_not_a_list_ends_with_exit_code_2(tmp_path, capsys):
    path = tmp_path / "bad.yaml"
    path.write_text("starting_pose_front_wing: [0, 0, 0]\nlhr_cones: 1\n", encoding="utf-8")
    code, _ = run([str(path), "--dry-run"])
    assert code == 2 and "lhr_cones is not a list" in capsys.readouterr().err
