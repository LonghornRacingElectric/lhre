import io
import json
import math
import re
import struct

import numpy as np
import pytest
from test_beamng_mesh import make_glb

from beamng.generator import __main__ as cli
from beamng.generator import build as b
from beamng.generator import cockpit, driver, driver_pose
from beamng.generator.cockpit import NODE_SPAN
from beamng.mesh import gltf, props, vehicle
from beamng.mesh.__main__ import main as mesh_main
from beamng.mesh.vehicle import prop_basis
from beamng.paths import BEAMNG, VEHICLE

LUA = BEAMNG / "lua" / "vehicle" / "controller" / "lhr_orion_cockpit" / "driver.lua"
VIEW = BEAMNG / "lua" / "ge" / "extensions" / "lhr_orion" / "driver_view.lua"
DRIVER_JBEAM = f"vehicles/{VEHICLE}/{driver.SLOT}.jbeam"
# The prop turn that BeamNG.tech 0.40.6 drew for the rotation (0.3, 0.5, 0.7) rad, in the prop's mesh axes, read with
# getLiveTransformWorld on the steering wheel prop (2026-12-20). See the README, Driver.
GAME_TURN = np.array([[0.6712, -0.3984, 0.6251], [0.6439, 0.7311, -0.2254], [-0.3672, 0.5538, 0.7473]])
LOCK = 120.8


@pytest.fixture(scope="module")
def spec():
    return driver.spec()


@pytest.fixture(scope="module")
def limits():
    return driver.ARM_LIMITS


@pytest.fixture(scope="module")
def solved(spec, limits):
    # The solver's choice at every table angle, and the pose that it gives, for both arms.
    col, body = spec["steering_column"], spec["pose"]["body"]
    thetas = [float(t) for t in np.arange(-61, 62) * driver.TABLE_STEP_DEG]
    left = driver_pose.arm_solution(spec["pose"]["arms"]["l"], col, body, thetas, limits)
    out = {}
    for side, sol in (("l", left), ("r", driver_pose.mirror_solution(left))):
        arm = driver_pose.Arm(spec["pose"]["arms"][side], col)
        out[side] = {t: (sol[t], arm.pose(t, *sol[t], limits)) for t in thetas}
    return out


@pytest.fixture(scope="module")
def tables():
    return driver.arm_tables(LOCK)


@pytest.fixture(scope="module")
def model():
    return b.build(with_meshes=True)


@pytest.fixture(scope="module")
def model_with_driver():
    return b.build(with_meshes=True, driver_model=True)


def test_prop_turn_matches_the_game_and_inverts():
    assert np.allclose(driver_pose.euler_matrix(0.3, 0.5, 0.7), GAME_TURN, atol=2e-3)
    rng = np.random.default_rng(1220)
    for x, y, z in rng.uniform(-1.4, 1.4, (50, 3)):
        m = driver_pose.euler_matrix(x, y, z)
        assert np.allclose(m @ m.T, np.eye(3), atol=1e-12)
        assert np.allclose(driver_pose.prop_euler(m), (x, y, z), atol=1e-9)


def test_prop_translation_is_the_inverse_of_the_game_move(spec):
    # BeamNG moves a prop by x times idX - idRef, y times idY - idRef and z times their unit normal.
    basis = driver.frame_basis(spec)
    move = np.array([0.012, -0.034, 0.056])
    t = driver_pose.prop_translation(basis, move, NODE_SPAN)
    assert np.allclose(t[0] * NODE_SPAN * basis[0] + t[1] * NODE_SPAN * basis[2] + t[2] * basis[1], move)


def test_driver_props_share_the_steering_wheel_frame(spec):
    assert spec["steering_column"]["point_m"] == cockpit.spec()["steering_column"]["point_m"]
    assert spec["steering_column"]["axis"] == cockpit.spec()["steering_column"]["axis"]
    for name, a in spec["animations"].items():
        assert a["frame"] == "steering_column", name


def test_driver_camera_is_at_the_eye_of_the_driver_model(spec):
    assert np.allclose(b.CAMERA_POSITION, spec["pose"]["eye_m"])


def test_the_fist_stays_on_its_grip_bar(spec):
    col = spec["steering_column"]
    c = np.array(col["point_m"])
    for side in ("l", "r"):
        arm = driver_pose.Arm(spec["pose"]["arms"][side], col)
        for theta, turn, roll in ((0.0, 0.0, 0.0), (37.0, 20.0, -60.0), (-120.0, -20.0, 60.0)):
            m, t = arm.hand_motion(theta, turn, roll)
            q = driver_pose.wheel_rotation(col, theta)
            # The middle of the fist's hole is on the middle of the bar, which turns with the wheel.
            assert np.allclose(c + m @ (arm.fist - c) + t, c + q @ (arm.bar - c), atol=1e-12)
            assert np.allclose(m @ m.T, np.eye(3), atol=1e-12)
        # The grip is the outer bar of the wheel's C, not the middle of the C: wide of the column, near 9 and 3.
        lateral = (arm.bar - c) @ np.cross(arm.axis, arm.up)
        assert abs(lateral) == pytest.approx(0.1069, abs=1e-3) and abs((arm.bar - c) @ arm.up) < 0.01
        assert (lateral > 0) == (side == "l")


def test_a_positive_angle_turns_the_wheel_left(spec):
    # The left hand starts at about 9 o'clock. A left turn takes it down, as the wheel turns anticlockwise.
    arm = spec["pose"]["arms"]["l"]
    q = driver_pose.wheel_rotation(spec["steering_column"], 30.0)
    c = np.array(spec["steering_column"]["point_m"])
    assert (c + q @ (np.array(arm["wrist"]) - c))[2] < arm["wrist"][2] - 0.03


@pytest.mark.parametrize("theta", [-120.0, -61.0, 0.0, 33.0, 90.0, 120.0])
@pytest.mark.parametrize("elbow", [-90.0, 0.0, 45.0])
def test_two_bone_ik_keeps_the_bones_and_closes_the_joints(spec, limits, theta, elbow):
    for side in ("l", "r"):
        a = driver_pose.Arm(spec["pose"]["arms"][side], spec["steering_column"])
        p = a.pose(theta, elbow, 10.0, -30.0, limits)
        f = driver_pose.unit(p.wrist - p.elbow)
        assert np.linalg.norm(p.elbow - p.shoulder) == pytest.approx(a.l1, abs=1e-9)
        assert np.linalg.norm(p.wrist - p.elbow) == pytest.approx(a.l2 + p.miss, abs=1e-6) and p.miss >= 0
        # Each piece carries its joint centres to the same points as its neighbours. Out of reach, the miss is the gap.
        assert np.allclose(a.s0 + p.upper_move + p.upper @ (a.e0 - a.s0), p.elbow, atol=1e-9)
        assert np.allclose(a.e0 + p.fore_move, p.elbow, atol=1e-12)
        assert np.allclose(p.elbow + p.fore @ (a.w0 - a.e0) + p.miss * f, p.wrist, atol=1e-6)
        assert np.allclose(a.c + p.hand @ (a.w0 - a.c) + p.hand_move, p.wrist, atol=1e-12)
        assert 0 <= p.protract <= limits["protract_m"] + 1e-12
        # elbow_deg turns the elbow about the shoulder-wrist line, from the pole of the modelled pose.
        d = driver_pose.unit(p.wrist - p.shoulder)
        span = min(np.linalg.norm(p.wrist - p.shoulder), a.l1 + a.l2)
        assert (p.elbow - p.shoulder) @ d == pytest.approx((a.l1 ** 2 - a.l2 ** 2 + span ** 2) / (2 * span), abs=1e-6)


def test_out_of_reach_wrist_reports_the_miss(spec, limits):
    a = driver_pose.Arm(spec["pose"]["arms"]["l"], spec["steering_column"])
    far = {**limits, "protract_m": 0.0}
    # Move the grip 0.5 m farther from the shoulder.
    a.bar = a.bar + 0.5 * driver_pose.unit(a.bar - a.s0)
    p = a.pose(0.0, 0.0, 0.0, 0.0, far)
    span = np.linalg.norm(p.wrist - p.shoulder)
    assert p.miss == pytest.approx(span - (a.l1 + a.l2), abs=1e-6) and p.miss > 0.1
    # The arm points straight at the wrist and keeps its bone lengths. The cost charges the miss.
    assert np.linalg.norm(p.elbow - p.shoulder) == pytest.approx(a.l1, abs=1e-9)
    assert np.linalg.norm(np.cross(p.elbow - p.shoulder, p.wrist - p.shoulder)) < 1e-3


def test_forearm_takes_the_pronation_and_the_wrist_the_rest(spec, limits):
    a = driver_pose.Arm(spec["pose"]["arms"]["r"], spec["steering_column"])
    for roll in (-60.0, 0.0, 60.0):
        p = a.pose(45.0, 0.0, 0.0, roll, limits)
        f = driver_pose.unit(p.wrist - p.elbow)
        # The forearm points at the wrist whatever its twist.
        assert np.allclose(p.fore @ a.f0, f, atol=1e-12)
        # The twist that the forearm keeps is the hand's turn about the forearm, clamped to twist_deg.
        kept = p.twist_deg - p.twist_left_deg
        assert abs(kept) <= limits["twist_deg"] + 1e-9
        assert p.twist_left_deg == 0 or abs(kept) == pytest.approx(limits["twist_deg"])
        # What is left between the forearm and the hand is a swing only: flexion and deviation, no turn about f.
        fh = (p.hand @ a.hand0).T @ f
        assert p.swing_deg == pytest.approx(math.degrees(math.acos(fh[0])))
        assert math.tan(math.radians(p.flex_deg)) * fh[0] == pytest.approx(fh[2], abs=1e-9)
        assert math.tan(math.radians(p.dev_deg)) * fh[0] == pytest.approx(fh[1], abs=1e-9)
    tight = {**limits, "twist_deg": 5.0}
    p = a.pose(45.0, 0.0, 0.0, 60.0, tight)
    assert abs(p.twist_deg) > 5.0 and abs(p.twist_deg - p.twist_left_deg) == pytest.approx(5.0)


def test_wrist_excess_is_zero_inside_the_ellipse(limits):
    def pose(flex, dev):
        return driver_pose.ArmPose(*([None] * 9), flex, dev, 0.0, 0.0, 0.0, 0.0, 0.0)
    assert driver_pose.wrist_excess(pose(0.9 * limits["flex_deg"], 0.0), limits) == 0
    assert driver_pose.wrist_excess(pose(0.0, -limits["dev_deg"]), limits) == pytest.approx(0, abs=1e-12)
    assert driver_pose.wrist_excess(pose(2 * limits["flex_deg"], 0.0), limits) == pytest.approx(1.0)


def test_body_depth_reads_the_capsules_spheres_and_wall(spec):
    body = spec["pose"]["body"]
    cap = body["capsules"][0]
    a, b = np.array(cap["a"]), np.array(cap["b"])
    mid = (a + b) / 2
    assert driver_pose.capsule_depth([mid], 0.01, [cap]) == pytest.approx(cap["r"] + 0.01)
    side = np.cross(b - a, [0.0, 0.0, 1.0])
    far = mid + driver_pose.unit(side) * (cap["r"] + 0.05)
    assert driver_pose.capsule_depth([far], 0.01, [cap]) == 0
    s = np.array(body["spheres"][0])
    assert driver_pose.sphere_depth([s[:3]], 0.01, [s]) == pytest.approx(s[3] + 0.01)
    assert driver_pose.sphere_depth([s[:3] + [0.0, 0.0, s[3] + 0.02]], 0.01, [s]) == 0
    assert driver_pose.sphere_depth([s[:3]], 0.01, []) == 0


def test_wall_depth_follows_the_grid_and_its_allowance():
    wall = {"x0_m": -0.7, "z0_m": 0.3, "dx_m": 0.1, "dz_m": 0.1, "y_mm": [[200, 200], [300, 300]], "allow_mm": [[0, 0], [20, 20]]}
    assert driver_pose.wall_depth([[-0.7, 0.15, 0.3]], 0.05, wall) == 0
    assert driver_pose.wall_depth([[-0.7, 0.18, 0.3]], 0.05, wall) == pytest.approx(0.03)
    assert driver_pose.wall_depth([[-0.7, -0.18, 0.3]], 0.05, wall) == pytest.approx(0.03)
    # Halfway between the rows the wall is 0.25 m out and the arm can go 0.01 m past it.
    assert driver_pose.wall_depth([[-0.65, 0.22, 0.3]], 0.05, wall) == pytest.approx(0.01)
    assert driver_pose.wall_depth([[-0.6, 0.26, 0.35]], 0.05, wall) == 0
    assert driver_pose.wall_depth([[-2.0, 0.18, 0.0]], 0.05, wall) == pytest.approx(0.03)
    assert driver_pose.wall_depth([[-0.7, 0.9, 0.3]], 0.05, None) == 0


def test_the_wall_proxy_is_the_cockpit_side(spec):
    wall = spec["pose"]["body"]["wall"]
    y, allow = np.array(wall["y_mm"]), np.array(wall["allow_mm"])
    assert y.shape == allow.shape and y.shape[0] > 1 and y.shape[1] > 1
    assert 100 <= y.min() and y.max() <= 420
    # The arm may go into the wall only where the car hides it: forward of the seat side and below the rim.
    x = wall["x0_m"] + wall["dx_m"] * np.arange(y.shape[0])
    z = wall["z0_m"] + wall["dz_m"] * np.arange(y.shape[1])
    hidden = (x[:, None] >= -0.6 - 1e-9) & (z[None, :] < 0.44)
    assert (allow[~hidden] == 0).all() and allow.max() <= 25


def test_hands_stay_on_the_wheel_and_the_arm_stays_whole(solved, limits):
    for side in ("l", "r"):
        for theta, (_, p) in solved[side].items():
            assert p.miss < 1e-9, (side, theta)
            assert abs(p.twist_left_deg) < 0.5, (side, theta)
            assert p.protract <= limits["protract_m"] + 1e-12


def test_wrist_and_body_stay_in_limits_over_the_compliant_range(solved, spec, limits):
    # The solver side of the README's table: within 40 deg, the upper hand to lock, the lower hand's limit.
    body = spec["pose"]["body"]
    for side, upper_sign in (("l", -1), ("r", 1)):
        for theta, (x, p) in solved[side].items():
            excess, depth = driver_pose.wrist_excess(p, limits), driver_pose.body_depth(p, body)
            assert abs(x[1]) <= limits["turn_max_deg"] + 1e-9 and abs(x[2]) <= limits["roll_max_deg"] + 1e-9
            if abs(theta) <= 40:
                assert excess < 0.62 and depth < 0.024, (side, theta, excess, depth)
            if upper_sign * theta > 0:
                assert excess < 0.66 and depth < 0.009, (side, theta, excess, depth)
        lower = solved[side][-upper_sign * 90.0][1]
        assert 0.05 < driver_pose.body_depth(lower, body) < 0.06
        assert driver_pose.wrist_excess(lower, limits) < 0.2


def test_the_rest_pose_has_the_elbows_low_beside_the_torso(solved):
    # Low against the cockpit side, as in the onboard video: the rim beside the elbow is 0.46 m up.
    for side, out in (("l", 1), ("r", -1)):
        p = solved[side][0.0][1]
        assert p.elbow[2] < p.shoulder[2] - 0.2 and p.elbow[2] < 0.40
        assert 0.19 < out * p.elbow[1] < 0.23


def test_solver_steps_stay_small(solved, limits):
    for side in ("l", "r"):
        thetas = sorted(solved[side])
        x = np.array([solved[side][t][0] for t in thetas])
        assert np.abs(np.diff(x, axis=0)).max() <= limits["step_window_deg"] + 1e-9


def test_joint_balls_cover_the_cut_rims_between_rows(spec, tables):
    # A ball covers its neighbour's cut rim if its radius, less the rim's reach and the centre gap, is 1.5 mm or more.
    basis = driver.frame_basis(spec)
    for side in ("l", "r"):
        arm, joints = spec["pose"]["arms"][side], spec["pose"]["arms"][side]["joints"]
        s0, e0, w0 = (np.array(arm[k]) for k in ("shoulder", "elbow", "wrist"))
        piv = {k: np.array(spec["animations"][f"{k}_{side}"]["point_m"]) for k in ("upperarm", "forearm", "hand")}
        rows = tables[side]
        worst = {k: 1.0 for k in joints}
        for theta in np.arange(-LOCK, LOCK + 1e-9, 0.5):
            row = driver_pose.interpolate(rows, theta)
            placed = {key: driver_pose.pose_from_row(basis, NODE_SPAN, row, part)
                      for part, key in enumerate(("upperarm", "forearm", "hand"))}

            def at(key, x, placed=placed, piv=piv):
                r, move = placed[key]
                return piv[key] + move + r @ (x - piv[key])

            gaps = {"shoulder": np.linalg.norm(at("upperarm", s0) - s0),
                    "elbow": np.linalg.norm(at("upperarm", e0) - at("forearm", e0)),
                    "wrist": np.linalg.norm(at("forearm", w0) - at("hand", w0))}
            for k, gap in gaps.items():
                worst[k] = min(worst[k], joints[k]["radius_m"] - joints[k]["rim_m"] - gap)
        for k, v in worst.items():
            assert v >= 0.0015, (side, k, v)


def test_the_two_arms_mirror(tables, spec):
    basis = driver.frame_basis(spec)
    left, right = tables["l"], tables["r"]
    mirror = np.diag([1.0, -1.0, 1.0])
    for lr, rr in zip(left, right[::-1], strict=True):
        assert lr[0] == -rr[0]
        for part in (0, 1, 2):
            rl, ml = driver_pose.pose_from_row(basis, NODE_SPAN, lr, part)
            rrr, mr = driver_pose.pose_from_row(basis, NODE_SPAN, rr, part)
            # The GLB is not quite symmetric, so near 66 deg the two solutions differ by up to about 3 deg.
            assert np.allclose(mirror @ rl @ mirror, rrr, atol=0.08) and np.allclose(mirror @ ml, mr, atol=8e-3)


def test_table_rows_hold_at_the_ends(tables):
    rows = tables["l"]
    assert np.allclose(np.diff([r[0] for r in rows]), driver.TABLE_STEP_DEG)
    assert driver_pose.interpolate(rows, 500.0) == rows[-1] and driver_pose.interpolate(rows, -500.0) == rows[0]


def test_head_lean_lags_leans_out_and_looks_in():
    lean = driver_pose.HeadLean(driver.HEAD_LEAN)
    tau = driver.HEAD_LEAN["tau_s"]
    dt = 0.01
    # A left turn at 0.5 rad/s and 10 m/s: 5 m/s^2 to the left.
    for _ in range(round(tau / dt)):
        roll, yaw = lean.step(dt, 0.5, 10.0)
    assert lean.yaw_rate == pytest.approx(0.5 * (1 - math.exp(-1)), rel=1e-6)
    for _ in range(2000):
        roll, yaw = lean.step(dt, 0.5, 10.0)
    p = driver.HEAD_LEAN
    assert roll == pytest.approx(math.radians(p["roll_max_deg"]) * math.tanh(p["roll_deg_per_mps2"] * 5.0 / p["roll_max_deg"]))
    assert yaw == pytest.approx(math.radians(p["yaw_max_deg"]) * math.tanh(p["yaw_deg_per_radps"] * 0.5 / p["yaw_max_deg"]))
    # Positive roll tips the head to the right, out of a left turn. Positive yaw looks left, into it.
    assert roll > 0 and yaw > 0
    assert lean.step(0.0, 5.0, 30.0) == (roll, yaw)
    for _ in range(3000):
        roll, yaw = lean.step(dt, 3.0, 30.0)
    assert math.degrees(roll) < p["roll_max_deg"] and math.degrees(yaw) < p["yaw_max_deg"]
    assert math.degrees(roll) > 0.9 * p["roll_max_deg"]


def test_head_turns_about_its_axes(spec):
    n = driver_pose.unit(spec["pose"]["neck_axis"])
    r = driver_pose.head_rotation(n, 0.0, 0.2)
    assert np.allclose(r @ n, n)
    r = driver_pose.head_rotation(n, 0.2, 0.0)
    assert np.allclose(r @ [1.0, 0.0, 0.0], [1.0, 0.0, 0.0])
    assert (r @ [0.0, 0.0, 1.0])[1] < 0


def test_cockpit_has_the_driver_slot_with_the_mannequin_unless_the_model_is_built(model, model_with_driver):
    for m, default in ((model, driver.MANNEQUIN_PART), (model_with_driver, driver.MODEL_PART)):
        part = json.loads(m.files[f"vehicles/{VEHICLE}/{cockpit.PART}.jbeam"])[cockpit.PART]
        assert part["slots"] == [["type", "default", "description"], [driver.SLOT, default, "Driver"]]


def test_mannequin_moves_from_the_main_part_into_its_own(model):
    main = json.loads(model.files[f"vehicles/{VEHICLE}/{VEHICLE}.jbeam"])[VEHICLE]
    assert driver.MANNEQUIN_MESH not in [r[0] for r in main["flexbodies"]]
    parts = json.loads(model.files[DRIVER_JBEAM])
    assert parts[driver.MANNEQUIN_PART]["flexbodies"][1] == [driver.MANNEQUIN_MESH, [driver.BODY_GROUP]]
    assert {p["slotType"] for p in parts.values()} == {driver.SLOT}


def test_driver_parts_add_no_physics(model, model_with_driver):
    # Props and flexbodies only: the driver adds no node, beam or mass, and the 65 kg driver stays in the payload.
    assert model.nodes.keys() == model_with_driver.nodes.keys()
    assert all(np.array_equal(model.nodes[n].pos, model_with_driver.nodes[n].pos) for n in model.nodes)
    for part in json.loads(model.files[DRIVER_JBEAM]).values():
        assert not {"nodes", "beams", "hydros", "torsionbars", "triangles", "slots"} & part.keys()
    assert model.files[f"vehicles/{VEHICLE}/{VEHICLE}.jbeam"] == model_with_driver.files[f"vehicles/{VEHICLE}/{VEHICLE}.jbeam"]


def test_every_arm_piece_is_a_controller_prop_on_the_wheel_frame(model, spec):
    part = json.loads(model.files[DRIVER_JBEAM])[driver.MODEL_PART]
    rows = part["props"][1:]
    meshes = {m["prop"]: m["mesh"] for m in spec["meshes"] if "prop" in m}
    assert sorted(r[1] for r in rows) == sorted(meshes.values())
    for row in rows:
        assert row[2:5] == ["lhr_sw_ref", "lhr_sw_x", "lhr_sw_y"]
        name = next(k for k, v in meshes.items() if v == row[1])
        pivot = row[12]["baseTranslationGlobal"]
        assert [pivot[k] for k in "xyz"] == pytest.approx(b.to_beamng(spec["animations"][name]["point_m"]))
        # The controller sets the turn, the move and the value 1, so the hand follows its own table, not the wheel.
        assert row[0] == spec["animations"][name]["func"] and row[8:12] == [0, 1, 0, 1]


def test_controller_config_covers_the_lock(model):
    part = json.loads(model.files[DRIVER_JBEAM])[driver.MODEL_PART]
    assert part["controller"][1] == [driver.CONTROLLER, {"name": driver.CONTROLLER_NAME}]
    cfg = part[driver.CONTROLLER_NAME]
    lock = model.derived["steering"]["steering_wheel_lock_deg"]
    assert cfg["steeringLockDeg"] == pytest.approx(lock) and lock == pytest.approx(LOCK, abs=0.1)
    for arm in cfg["arms"]:
        rows = arm["rows"]
        assert rows[0][0] <= -lock and rows[-1][0] >= lock and all(len(r) == 22 for r in rows)
        assert {"upper", "fore", "hand"} <= arm.keys()
        # A quaternion that flips sign between two rows would turn the arm the long way round.
        for cols in ([1, 2, 3, 4], [8, 9, 10, 11], [15, 16, 17, 18]):
            q = np.array(rows)[:, cols]
            assert (np.einsum("ij,ij->i", q[:-1], q[1:]) > 0.95).all()
    assert np.isclose(np.linalg.norm(cfg["head"]["neckAxis"]), 1) and np.isclose(np.linalg.norm(cfg["head"]["rollAxis"]), 1)


def test_lua_reads_the_config_that_the_generator_writes(model):
    lua = LUA.read_text(encoding="utf-8")
    cfg = json.loads(model.files[DRIVER_JBEAM])[driver.MODEL_PART][driver.CONTROLLER_NAME]
    used = {name for pattern in (r"\bcfg\.(\w+)", r"\bcfg\.head\.(\w+)", r"\bh\.(\w+)", r"\ba\.(\w+)")
            for name in re.findall(pattern, lua)}
    assert {"arms", "head", "steeringLockDeg"} <= used
    assert set(cfg["head"]) <= used and {"upper", "fore", "hand", "rows"} <= used
    assert f'lhr_orion_cockpit/{LUA.stem}' == driver.CONTROLLER
    # The Lua copies the reference model: the prop turn order, the soft limit and the filter.
    assert "atan2(-m[6], m[5]), atan2(-m[7], m[1]), asin(s)" in lua
    assert "limit * tanh(x / limit)" in lua and "1 - exp(-dt / h.tauS)" in lua
    assert f"lua/vehicle/controller/lhr_orion_cockpit/{LUA.name}" in model.files


def test_lua_euler_matches_the_reference_model():
    # propEuler reads a row-major turn with 1-based indices.
    m = driver_pose.euler_matrix(0.3, -0.5, 0.7)
    flat = [None, *m.ravel()]
    x, y, z = math.atan2(-flat[6], flat[5]), math.atan2(-flat[7], flat[1]), math.asin(flat[4])
    assert np.allclose((x, y, z), driver_pose.prop_euler(m))


def test_quaternions_round_trip():
    rng = np.random.default_rng(2012)
    for x, y, z in rng.uniform(-3.0, 3.0, (50, 3)):
        m = driver_pose.euler_matrix(x, y, z)
        q = driver_pose.quat_from_matrix(m)
        assert np.isclose(np.linalg.norm(q), 1) and np.allclose(driver_pose.matrix_from_quat(q), m, atol=1e-9)
        assert np.allclose(driver_pose.matrix_from_quat(-2.0 * q), m, atol=1e-9)
    lua = LUA.read_text(encoding="utf-8")
    assert "2 * (x * y - z * w), 2 * (x * z + y * w)" in lua
    # Row columns: the angle, then the turn and move of the upper arm (2 to 8), forearm (9 to 15) and hand (16 to 22).
    assert "quatMatrix(lerp[2], lerp[3], lerp[4], lerp[5])" in lua
    assert "place(arm.fore, x, y, z, lerp[13], lerp[14], lerp[15])" in lua
    assert "place(arm.hand, x, y, z, lerp[20], lerp[21], lerp[22])" in lua


def test_driver_view_hides_the_head_and_the_mannequin(spec):
    view = VIEW.read_text(encoding="utf-8")
    head = next(m["mesh"] for m in spec["meshes"] if m.get("prop") == "head")
    assert f'local MESHES = {{"{driver.MANNEQUIN_MESH}", "{head}"}}' in view


def test_driver_model_is_in_the_mod_only_with_its_dae_and_materials(tmp_path, spec):
    folder = tmp_path / "vehicles" / VEHICLE
    folder.mkdir(parents=True)
    assert not driver.in_mod(tmp_path)
    (folder / f"{spec['dae']}.dae").write_text("x")
    assert not driver.in_mod(tmp_path)
    (folder / spec["materials_file"]).write_text("{}")
    assert driver.in_mod(tmp_path)


def test_generator_cli_picks_the_driver_model_when_its_meshes_are_in_the_mod(tmp_path, spec):
    folder = tmp_path / "vehicles" / VEHICLE
    folder.mkdir(parents=True)

    def default():
        assert cli.main(["--out", str(tmp_path), "--no-meshes"]) == 0
        found = re.search(rf'"{driver.SLOT}",\s*"(\w*)"', "".join(p.read_text() for p in folder.glob("*.jbeam")))
        return found.group(1)

    assert default() == driver.MANNEQUIN_PART
    (folder / f"{spec['dae']}.dae").write_text("x")
    (folder / spec["materials_file"]).write_text("{}")
    assert default() == driver.MODEL_PART


def png(rgb, bits=8):
    from PIL import Image
    out = io.BytesIO()
    a = np.asarray(rgb)
    if bits == 16:
        Image.fromarray((a.astype(np.uint16) * 257)[..., 0]).save(out, "PNG")
        return out.getvalue()
    Image.fromarray(a.astype(np.uint8), "RGB").save(out, "PNG")
    return out.getvalue()


def rewrite_glb(path, edit):
    data = path.read_bytes()
    doc, binary = gltf._split_glb(path, data)
    blob = bytearray(binary)

    def add(raw):
        start = len(blob)
        blob.extend(raw)
        while len(blob) % 4:
            blob.append(0)
        doc["bufferViews"].append({"buffer": 0, "byteOffset": start, "byteLength": len(raw)})
        return len(doc["bufferViews"]) - 1

    edit(doc, add)
    doc["buffers"] = [{"byteLength": len(blob)}]
    text = json.dumps(doc).encode("utf-8")
    text += b" " * (-len(text) % 4)
    path.write_bytes(struct.pack("<4sII", b"glTF", 2, 28 + len(text) + len(blob))
                     + struct.pack("<II", len(text), gltf.CHUNK_JSON) + text
                     + struct.pack("<II", len(blob), gltf.CHUNK_BIN) + bytes(blob))


def two_node_glb(path, images=None, material=None):
    make_glb(path)

    def edit(doc, add):
        # Node 0 "arm" with a child "hand" that is moved 10 m along x, and a lone node "body".
        doc["nodes"] = [{"name": "arm", "mesh": 0, "children": [1], "extras": {"lhr_point": [0.0, 0.0, 0.0]}},
                        {"name": "hand", "mesh": 0, "translation": [10.0, 0.0, 0.0]},
                        {"name": "body", "mesh": 0, "translation": [0.0, 20.0, 0.0]}]
        doc["scenes"] = [{"nodes": [0, 2]}]
        if images:
            doc["images"] = [{"bufferView": add(raw), "mimeType": "image/png"} for raw in images]
            doc["textures"] = [{"source": i} for i in range(len(images))]
        if material:
            doc["materials"] = [material]
    rewrite_glb(path, edit)
    return path


def test_read_glb_takes_named_nodes_with_their_children(tmp_path):
    path = two_node_glb(tmp_path / "d.glb")
    arm = gltf.read_glb(path, nodes=["arm"])
    p = np.vstack([blk.positions for blk in arm.blocks])
    assert len(arm.primitives) == 2 and p[:, 0].max() == pytest.approx(11.0) and p[:, 1].max() == pytest.approx(1.0)
    body = gltf.read_glb(path, nodes=["body"])
    assert np.vstack([blk.positions for blk in body.blocks])[:, 1].min() == pytest.approx(19.0)
    assert len(gltf.read_glb(path).primitives) == 3
    with pytest.raises(gltf.GltfError, match="no scene node named leg"):
        gltf.read_glb(path, nodes=["arm", "leg"])
    assert gltf.read_node_extras(path)["arm"] == {"lhr_point": [0.0, 0.0, 0.0]}


def pbr_material(images):
    return {"name": "suit", "doubleSided": False,
            "normalTexture": {"index": 0, "scale": 0.8}, "occlusionTexture": {"index": 1},
            "pbrMetallicRoughness": {"baseColorTexture": {"index": 2}, "metallicRoughnessTexture": {"index": 1}},
            "extensions": {"KHR_materials_clearcoat": {"clearcoatFactor": 0.6, "clearcoatRoughnessFactor": 0.1}}}


def test_pbr_maps_become_beamng_maps(tmp_path):
    orm = np.zeros((4, 4, 3), np.uint8)
    orm[..., 0] = np.arange(16).reshape(4, 4) * 10     # occlusion varies
    orm[..., 1] = 128                                  # roughness is one value
    orm[..., 2] = np.arange(16).reshape(4, 4)          # metallic varies
    normal16 = png(np.full((4, 4, 3), 200), bits=16)
    images = [normal16, png(orm), png(np.full((4, 4, 3), 90))]
    path = two_node_glb(tmp_path / "d.glb", images, pbr_material(images))
    plain = gltf.read_glb(path)
    assert plain.materials[0].normal_texture is None and any("normalTexture is ignored" in w for w in plain.warnings)
    m = gltf.read_glb(path, pbr=True).materials[0]
    assert m.normal_scale == pytest.approx(0.8) and m.clearcoat == pytest.approx((0.6, 0.1))
    textures = {}
    maps, stage = vehicle.pbr_maps("x", m, textures)
    assert maps == {"normalMap": "x.normal.png", "metallicMap": "x_m.data.png", "ambientOcclusionMap": "x_ao.data.png"}
    assert stage == {"normalMapStrength": pytest.approx(0.8), "roughnessFactor": pytest.approx(128 / 255, abs=1e-4),
                     "clearCoatFactor": pytest.approx(0.6), "clearCoatRoughnessFactor": pytest.approx(0.1)}
    from PIL import Image
    assert textures["x.normal.png"][24] == 8
    assert np.array_equal(np.asarray(Image.open(io.BytesIO(textures["x_m.data.png"]))), orm[..., 2])
    assert np.array_equal(np.asarray(Image.open(io.BytesIO(textures["x_ao.data.png"]))), orm[..., 0])
    # A second material with the same normal map shares its file.
    more, _ = vehicle.pbr_maps("y", m, textures)
    assert more["normalMap"] == "x.normal.png"


@pytest.mark.parametrize(("value", "written"), [(128, True), (255, False)])
def test_uniform_occlusion_is_left_out_only_when_white(tmp_path, value, written):
    orm = np.full((4, 4, 3), 128, np.uint8)
    orm[..., 0] = value
    images = [png(np.full((4, 4, 3), 128)), png(orm), png(np.full((4, 4, 3), 90))]
    m = gltf.read_glb(two_node_glb(tmp_path / "d.glb", images, pbr_material(images)), pbr=True).materials[0]
    textures = {}
    maps, _ = vehicle.pbr_maps("x", m, textures)
    assert ("ambientOcclusionMap" in maps) is written and ("x_ao.data.png" in textures) is written


def test_16_bit_grey_map_keeps_its_values():
    from PIL import Image
    out = io.BytesIO()
    Image.fromarray(np.array([[0, 32896, 51400, 65535]], np.uint16)).save(out, "PNG")
    assert vehicle._channels(out.getvalue())[0].tolist() == [[0] * 3, [128] * 3, [200] * 3, [255] * 3]


def driver_spec(tmp_path, point):
    s = {"vehicle": "lhr_test", "dae": "lhr_test_driver", "material_prefix": "lhr_test_driver",
         "materials_file": "lhr_test_driver.materials.json", "source_dir": "", "pbr": True,
         "steering_column": {"point_m": [0.0, 0.0, 0.0], "axis": [0.0, 0.0, 1.0]},
         "animations": {"arm": {"frame": "steering_column", "point_m": point, "func": "x"}},
         "meshes": [{"source": "driver.glb", "nodes": ["arm"], "mesh": "lhr_test_arm", "prop": "arm"},
                    {"source": "driver.glb", "nodes": ["body"], "mesh": "lhr_test_body", "groups": ["g"]}]}
    path = tmp_path / "spec.json"
    path.write_text(json.dumps(s))
    return path


def test_driver_build_writes_one_dae_from_one_glb_and_checks_pivots(tmp_path):
    glb = two_node_glb(tmp_path / "in" / "d.glb")
    result = vehicle.build_vehicle(driver_spec(tmp_path, [0.0, 0.0, 0.0]), tmp_path / "out", glb=glb)
    assert result.meshes == 2 and (tmp_path / "out" / "vehicles" / "lhr_test" / "lhr_test_driver.dae").is_file()
    with pytest.raises(ValueError, match="lhr_test_arm: the GLB pivot"):
        vehicle.build_vehicle(driver_spec(tmp_path, [0.0, 0.0, 0.01]), tmp_path / "out", glb=glb)


def test_driver_target_needs_the_glb(monkeypatch, capsys):
    monkeypatch.delenv("LHR_DRIVER_GLB", raising=False)
    with pytest.raises(SystemExit):
        mesh_main(["driver", "--out", "unused"])
    assert "needs --driver-glb" in capsys.readouterr().err


def test_committed_driver_spec_names_one_mesh_for_each_node(spec):
    names = [m["mesh"] for m in spec["meshes"]]
    assert len(set(names)) == len(names) and all(n.startswith(f"{spec['material_prefix']}_") for n in names)
    nodes = [n for m in spec["meshes"] for n in m["nodes"]]
    assert len(set(nodes)) == len(nodes)
    assert {m["prop"] for m in spec["meshes"] if "prop" in m} == set(spec["animations"])
    basis = prop_basis(spec["steering_column"])[1]
    assert np.allclose(basis @ basis.T, np.eye(3))


def test_mod_carries_the_helmet_credit(model):
    text = model.files[driver.CREDITS]
    assert "Miopass" in text and "CC BY 4.0" in text and "f1-helmet-zhouguanyu-24" in text and "Changes:" in text
    assert text == driver.credits()


def test_each_driver_part_has_its_own_harness(model):
    cockpit_part = json.loads(model.files[f"vehicles/{VEHICLE}/{cockpit.PART}.jbeam"])[cockpit.PART]
    in_cockpit = [r[0] for r in cockpit_part["flexbodies"][1:]]
    parts = json.loads(model.files[DRIVER_JBEAM])
    suit = [r[0] for r in parts[driver.MODEL_PART]["flexbodies"][1:]]
    mannequin = [r[0] for r in parts[driver.MANNEQUIN_PART]["flexbodies"][1:]]
    assert "lhr_orion_harness" in suit and "lhr_orion_harness_mannequin" in mannequin
    assert not {"lhr_orion_harness", "lhr_orion_harness_mannequin"} & set(in_cockpit)
    # The empty slot has no driver and no harness.
    meshes = {m["mesh"]: m for m in cockpit.spec()["meshes"]}
    assert meshes["lhr_orion_harness"]["source"] == "props_harness.glb"
    assert meshes["lhr_orion_harness_mannequin"]["source"] == "props_harness_mannequin.glb"


def test_harness_over_the_driver_model_keeps_the_car_anchors():
    by_id = {p["id"]: p for p in props.load_spec()["props"]}
    harness = {k: p for k, p in by_id.items() if p.get("part") == "harness"}
    assert len(harness) == 10
    for pid, p in harness.items():
        old = by_id[f"{pid}_mannequin"]
        assert old["part"] == "harness_mannequin" and old["kind"] == p["kind"] and old["material"] == p["material"]
        assert old.get("width_m") == p.get("width_m")
        if pid.startswith(("belt_shoulder", "belt_lap", "belt_sub")):
            # The anchors on the car stay. The straps meet at the buckle, on the suit of the driver model.
            assert p["points"][0] == old["points"][0], pid
            buckle = by_id["belt_buckle"]
            assert np.linalg.norm(np.array(p["points"][-1]) - buckle["points"][0]) < buckle["radius_m"], pid
