import json
import math
from datetime import datetime
from types import SimpleNamespace

import numpy as np
import pytest

from beamng.drive.backend import DriveError
from beamng.drives import boxes, cli, game, motion, recorder, scenario, sweep
from beamng.drives.rig import Pose, quaternion, rig, rotation
from beamng.drives.shared import load, vehicle

CAR = vehicle()
RIG = rig(CAR)
LEFT, RIGHT = RIG.cameras
DATA = {"course": {"file": "autonomy/ros2/src/lhr_gazebo/worlds/amz_fsg.sdf", "level": "hirochi_raceway",
                   "area": "paddock"},
        "light": {"name": "noon", "sun_elevation_deg": 60, "sun_bearing_deg": 180}}


def flat(x=0.0, y=0.0, yaw=0.0):
    return Pose(rotation(0, 0, yaw), np.array([x, y, 0.0]))


def matrix(q):
    x, y, z, w = q
    return np.array([[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
                     [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
                     [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]])


def moving(t_ms, speed=0.0, yaw_rate=0.0, accel=0.0):
    """A car that drives a circle, or a line with a constant acceleration."""
    t = t_ms / 1000
    yaw = yaw_rate * t
    if yaw_rate:
        r = speed / yaw_rate
        at, v = (r * math.sin(yaw), r * (1 - math.cos(yaw))), speed
    else:
        v = speed + accel * t
        at = speed * t + accel * t * t / 2, 0.0
    return motion.Sample(t_ms, flat(*at, yaw), v * np.array([math.cos(yaw), math.sin(yaw), 0.0]),
                         np.array([0.0, 0.0, yaw_rate]), (v / CAR.wheel_radius_m,) * 4)


# The rig


@pytest.mark.parametrize("angles", [(0, 0, 0), (math.pi, 0.122, 0), (0.1, -0.2, 3.0), (0, math.pi, 0.3)])
def test_a_quaternion_gives_its_rotation_back(angles):
    r = rotation(*angles)
    np.testing.assert_allclose(matrix(quaternion(r)), r, atol=1e-12)


def test_the_right_camera_is_one_baseline_to_the_right_and_says_so_in_p():
    offset = LEFT.mount.rotation.T @ (RIGHT.mount.position - LEFT.mount.position)
    np.testing.assert_allclose(offset, [CAR.stereo_camera.baseline_m, 0, 0], atol=1e-12)
    left, right = LEFT.info({}), RIGHT.info({})
    assert left["p"][3] == 0
    assert right["p"][3] == pytest.approx(-CAR.stereo_camera.fx_px * CAR.stereo_camera.baseline_m)
    assert (left["k"][2], left["k"][5]) == ((LEFT.width - 1) / 2, (LEFT.height - 1) / 2)


def test_the_static_transforms_lead_from_base_link_to_every_mount():
    poses = {"base_link": Pose(np.eye(3), np.zeros(3))}
    for parent, child, pose in RIG.static:
        poses[child] = poses[parent] @ pose
    for camera in RIG.cameras:
        np.testing.assert_allclose(poses[camera.frame_id].position, camera.mount.position, atol=1e-12)
        np.testing.assert_allclose(poses[camera.frame_id].rotation, camera.mount.rotation, atol=1e-12)
    np.testing.assert_allclose(poses["livox_frame"].position, CAR.lidar_position_m)


# The truth


def test_the_fit_finds_the_body_pose_velocity_and_turn_of_the_chassis_nodes():
    rng = np.random.default_rng(1)
    rest = np.column_stack([rng.uniform(-1, 1, (8, 3)), rng.uniform(5, 20, 8)])
    frame = game.map_from_level(SimpleNamespace(x=100.0, y=-50.0, yaw=0.7), 25.0)
    fitter = motion.Fitter(rest, RIG.base_in_jbeam(), frame)
    body = Pose(rotation(0.02, -0.03, 1.1), np.array([12.0, 3.0, 0.1]))
    level = frame.inverse() @ body @ RIG.base_in_jbeam().inverse()
    points = level.apply(rest[:, :3])
    omega, speed = np.array([0.1, -0.2, 0.9]), np.array([6.0, 1.0, 0.2])
    in_map = speed + np.cross(omega, frame.apply(points) - body.position)
    sample = fitter.sample(5, points, in_map @ frame.rotation, (1, 2, 3, 4))
    np.testing.assert_allclose(sample.body.position, body.position, atol=1e-9)
    np.testing.assert_allclose(sample.body.rotation, body.rotation, atol=1e-9)
    np.testing.assert_allclose(sample.velocity, speed, atol=1e-9)
    np.testing.assert_allclose(sample.omega, omega, atol=1e-9)


def test_the_jbeam_axes_become_ahead_left_and_up_of_base_link():
    to_base = RIG.base_in_jbeam().inverse()
    np.testing.assert_allclose(to_base.apply([[0.0, 0.0, 0.0]])[0], [CAR.wheelbase_m, 0, 0], atol=1e-12)
    np.testing.assert_allclose(to_base.apply([[0.6, CAR.wheelbase_m, 0.0]])[0], [0, 0.6, 0], atol=1e-12)


def test_the_gyro_is_positive_in_a_left_turn_and_the_force_points_to_the_centre():
    reading = motion.inertial(moving(100, 5.0, 0.8), moving(105, 5.0, 0.8), Pose(np.eye(3), np.zeros(3)))
    np.testing.assert_allclose(reading.angular_rate, [0, 0, 0.8], atol=1e-9)
    np.testing.assert_allclose(reading.acceleration, [0, 5.0 * 0.8, motion.GRAVITY], atol=0.02)


def test_the_upside_down_lidar_imu_reads_gravity_and_yaw_with_the_other_sign():
    reading = motion.inertial(moving(0, 5.0, 0.8), moving(5, 5.0, 0.8), RIG.lidar)
    down = RIG.lidar.rotation.T @ [0, 0, 1]
    assert down[2] < -0.99
    assert reading.angular_rate @ down == pytest.approx(0.8)
    assert reading.acceleration[2] < -9.5


def test_the_imu_reads_the_acceleration_ahead():
    reading = motion.inertial(moving(0, 1.0, accel=2.0), moving(5, 1.0, accel=2.0), RIG.imu)
    np.testing.assert_allclose(reading.acceleration, [2, 0, motion.GRAVITY], atol=1e-9)


def test_the_track_gives_the_pose_between_two_samples_and_no_pose_outside():
    track = motion.Track()
    for t in (0, 5, 10):
        track.add(moving(t, 5.0, 0.8))
    np.testing.assert_allclose(track.at(7.5).rotation, rotation(0, 0, 0.8 * 0.0075), atol=1e-9)
    np.testing.assert_allclose(track.at(7.5).position, moving(7.5, 5.0, 0.8).body.position, atol=2e-5)
    with pytest.raises(ValueError, match="not inside the truth"):
        track.at(10.1)
    with pytest.raises(ValueError, match="went back"):
        track.add(moving(10))


def test_base_link_does_not_roll_or_pitch():
    tilted = motion.Sample(0, Pose(rotation(0.05, 0.03, 0.4), np.array([1.0, 2.0, 0.2])),
                           np.array([math.cos(0.4), math.sin(0.4), 0.5]), np.array([0.1, 0.2, 0.3]), ())
    pose, velocity, yaw_rate = tilted.planar()
    np.testing.assert_allclose(pose.rotation, rotation(0, 0, 0.4), atol=2e-3)
    np.testing.assert_allclose(pose.position, [1, 2, 0])
    np.testing.assert_allclose(velocity, [1, 0, 0], atol=2e-3)
    assert yaw_rate == 0.3


# The LiDAR


def room(pose, views=None, size=8.0, pixels=256):
    """The depth images of the ring inside a box of 2 * size metres, from a LiDAR pose."""
    views = views or sweep.ring()
    middle, focal = (pixels - 1) / 2, pixels / 2 / math.tan(math.radians(sweep.VIEW_FOV_DEG) / 2)
    rows, cols = np.mgrid[0:pixels, 0:pixels]
    out = []
    for view in views:
        rays = np.stack([np.ones(rows.shape), (middle - cols) / focal, (middle - rows) / focal], axis=-1)
        out.append(walls(pose, rays @ view.rotation.T, size))
    return sweep.Panorama(views, out)


def walls(pose, directions, size=8.0):
    d = directions @ pose.rotation.T
    with np.errstate(divide="ignore"):
        return ((np.copysign(size, d) - pose.position) / d).min(axis=-1)


def test_the_ring_sees_every_direction_of_the_mid360():
    directions = load("lhr_mid360").table_directions()
    pose = Pose(np.eye(3), np.zeros(3))
    error = room(pose).range(directions) / walls(pose, directions) - 1
    assert np.isfinite(error).all()
    assert np.percentile(np.abs(error), 99.9) < 2e-3


@pytest.mark.parametrize("speed, yaw_rate", [(0.0, 0.0), (15.0, 0.0), (6.0, 1.5)])
def test_each_beam_measures_from_the_place_of_the_lidar_at_its_own_time(speed, yaw_rate):
    track = motion.Track()
    for t in range(0, 25, 5):
        track.add(moving(t, speed, yaw_rate))
    lift = Pose(np.eye(3), np.zeros(3))
    scan = sweep.Sweep(lift, 0.0, 1, lambda points: np.zeros(len(points), bool))
    points, times = scan.slice(0, room(track.at(10) @ lift), track)
    hit = np.any(points != 0, axis=1)
    assert hit.mean() > 0.95
    assert times[-1] - times[0] == pytest.approx(20, abs=0.01)
    rotations, positions = track.poses(times[hit])
    ranges = np.linalg.norm(points[hit], axis=1)
    want = np.array([walls(Pose(r, p), (q / d)[None])[0] for r, p, q, d in
                     zip(rotations[::20], positions[::20], points[hit][::20], ranges[::20], strict=True)])
    assert np.percentile(np.abs(ranges[::20] - want), 99) < 0.01


def test_a_beam_on_the_car_keeps_its_range_when_the_car_moves():
    track = motion.Track()
    for t in range(0, 25, 5):
        track.add(moving(t, 20.0))
    lift = Pose(np.eye(3), np.zeros(3))
    scan = sweep.Sweep(lift, 0.0, 1, lambda points: np.ones(len(points), bool))
    points, _ = scan.slice(0, room(track.at(10) @ lift), track)
    hit = np.any(points != 0, axis=1)
    d = points[hit] / np.linalg.norm(points[hit], axis=1)[:, None]
    fixed = room(track.at(10) @ lift).range(d)
    np.testing.assert_allclose(np.linalg.norm(points[hit], axis=1), fixed, atol=1e-3)


def test_the_cloud_has_the_layout_of_livox_ros_driver2():
    points = np.array([[1.0, 2.0, 3.0], [0.0, 0.0, 0.0], [4.0, 5.0, 6.0]])
    message = sweep.cloud(points, np.array([100.0, 100.005, 100.01]), recorder.EPOCH_NS, {})
    layout = [(f["name"], f["offset"], f["datatype"]) for f in message["fields"]]
    assert layout == [("x", 0, 7), ("y", 4, 7), ("z", 8, 7), ("intensity", 12, 7), ("tag", 16, 2), ("line", 17, 2),
                      ("timestamp", 18, 8)]
    assert (message["point_step"], message["row_step"], message["width"], message["height"]) == (26, 78, 3, 1)
    raw = np.frombuffer(message["data"], sweep.POINT)
    # A float64 holds the time to 256 ns, as in the real driver.
    want = [recorder.EPOCH_NS + 100_000_000 + k * 5000 for k in range(3)]
    np.testing.assert_allclose(raw["timestamp"], want, rtol=0, atol=256)
    assert raw["line"].tolist() == [0, 1, 2]


# The labels


def cone(kind="blue", x=6.0, y=0.0, name=0):
    return {"id": name, "class": kind, "x": x, "y": y, "z": 0.0}


def scene(cones, eye, camera=LEFT):
    """The depth image of cones on an endless flat ground."""
    rows, cols = np.mgrid[0:camera.height, 0:camera.width]
    rays = np.stack([(cols - camera.cx) / camera.focal, (rows - camera.cy) / camera.focal, np.ones(cols.shape)], -1)
    down = rays @ eye.rotation[2]
    with np.errstate(divide="ignore"):
        depth = np.where(down < 0, -eye.position[2] / down, sweep.FAR_M)
    for c in cones:
        local = Pose(eye.rotation, eye.position - [c["x"], c["y"], c["z"]])
        depth = np.minimum(depth, boxes.cone_depth(c["class"], camera, local, cols, rows))
    return depth


def test_a_box_ends_at_the_outline_of_the_cone():
    eye, c = LEFT.mount, cone("orange_large", 5.0, 0.6)
    found = boxes.label(c, LEFT, eye, scene([c], eye))
    height, width, slab = boxes.cone_size("orange_large")
    half = width / 2
    outline = np.array([[c["x"], c["y"], height]] + [[c["x"] + i * half, c["y"] + j * half, z]
                                                      for i in (-1, 1) for j in (-1, 1) for z in (0, slab)])
    seen = (outline - eye.position) @ eye.rotation
    u, v = LEFT.focal * seen[:, 0] / seen[:, 2] + LEFT.cx, LEFT.focal * seen[:, 1] / seen[:, 2] + LEFT.cy
    x, y, w, h = found["box"]
    assert abs(x - u.min()) < 1.01 and abs(x + w - 1 - u.max()) < 1.01
    assert abs(y - v.min()) < 2 and abs(y + h - 1 - v.max()) < 1.01
    assert found["occlusion"] == 0 and not found["truncated"]


def test_a_cone_behind_another_is_partly_occluded_and_then_gone():
    eye = LEFT.mount
    front, back = cone("orange_large", 7.2, 0.3), cone("blue", 8.0, 0.2, name=1)
    alone = boxes.label(back, LEFT, eye, scene([back], eye))
    both = boxes.label(back, LEFT, eye, scene([front, back], eye))
    assert 0 < both["visible_px"] < alone["visible_px"]
    assert both["occlusion"] == pytest.approx(1 - both["visible_px"] / alone["visible_px"], abs=0.02)
    wall = np.full((LEFT.height, LEFT.width), 2.0)
    assert boxes.label(back, LEFT, eye, wall) is None


def test_a_cone_at_the_edge_is_truncated_and_a_cone_behind_the_camera_has_no_label():
    eye = LEFT.mount
    edge = cone("blue", 3.0, 3.4)
    found = boxes.label(edge, LEFT, eye, scene([edge], eye))
    assert found["truncated"] and found["box"][0] == 0
    assert boxes.label_image([cone(x=-5.0), cone(x=60.0, name=1)], LEFT, eye, scene([], eye)) == []


# The recorder


class Bag:
    def __init__(self):
        self.topics, self.messages = {}, []

    def topic(self, name, ros_type, depth=10, latched=False):
        self.topics[name] = ros_type

    def write(self, topic, message, log_ns):
        self.messages.append((topic, message, log_ns))

    def on(self, topic):
        return [(m, ns) for t, m, ns in self.messages if t == topic]


class Labels(list):
    write = list.append


def recorded(end_ms=200, speed=5.0, yaw_rate=0.8):
    bag, found = Bag(), Labels()
    cones = [cone(x=6.0)]
    sensors = recorder.Sensors(CAR, RIG, 1, bag, found, cones, sun=(0.0, 30.0, 0.0))
    sensors.static()
    sensors.truth([moving(0, speed, yaw_rate)])
    for t in range(0, end_ms, 10):
        body = moving(t, speed, yaw_rate).body
        if t % recorder.CAMERA_MS == 0:
            eye = body @ LEFT.mount
            colour = np.zeros((LEFT.height, LEFT.width, 4), np.uint8)
            colour[..., 0] = 200
            sensors.picture(t, LEFT, eye, {"colour": colour, "depth": scene(cones, eye)})
        if t % 20 == 10:
            pan = room(body @ RIG.lidar)
            sensors.waiting.append((t, pan))
        sensors.truth([moving(t + 5, speed, yaw_rate), moving(t + 10, speed, yaw_rate)])
    return bag, found


@pytest.fixture(scope="module")
def short_drive():
    return recorded()


def test_every_topic_runs_at_the_rate_of_its_sensor_and_in_time_order(short_drive):
    bag, found = short_drive
    count = {t: len(bag.on(t)) for t in bag.topics}
    assert count["/livox/imu"] == 40
    assert count["/lhr/imu/data"] == 20
    assert count["/lhr/sensor/wheel_speeds"] == count["/tf"] == count["/lhr/vehicle/odom_truth"] == 11
    assert count["/lhr/lidar/points"] == 2
    assert count["/lhr/sensor/zed2i/left/image_rect"] == count["/lhr/sensor/zed2i/left/camera_info"] == len(found) == 5
    logged = [ns for *_, ns in bag.messages]
    assert logged == sorted(logged) and logged[0] == recorder.EPOCH_NS


def test_a_cloud_is_stamped_at_its_first_point_and_logged_at_its_last(short_drive):
    bag, _ = short_drive
    (message, logged), _ = bag.on("/lhr/lidar/points")
    raw = np.frombuffer(message["data"], sweep.POINT)
    stamp = message["header"]["stamp"]["sec"] * 10**9 + message["header"]["stamp"]["nanosec"]
    assert raw["timestamp"][0] == stamp == recorder.EPOCH_NS
    assert logged == recorder.EPOCH_NS + 100_000_000 > raw["timestamp"][-1] > logged - 10_000


def test_the_inertial_and_wheel_messages_keep_the_signs_of_the_car(short_drive):
    bag, _ = short_drive
    car = [m for m, _ in bag.on("/lhr/imu/data")]
    assert np.mean([m["angular_velocity"]["z"] for m in car]) == pytest.approx(0.8, abs=0.02)
    assert np.mean([m["linear_acceleration"]["y"] for m in car]) == pytest.approx(4.0, abs=0.2)
    assert np.mean([m["linear_acceleration"]["z"] for m in car]) == pytest.approx(9.8, abs=0.1)
    livox = [m for m, _ in bag.on("/livox/imu")]
    assert np.mean([m["linear_acceleration"]["z"] for m in livox]) == pytest.approx(-1, abs=0.05)
    assert np.mean([m["angular_velocity"]["z"] for m in livox]) == pytest.approx(-0.8, abs=0.05)
    assert livox[0]["header"]["frame_id"] == "livox_frame"
    wheels = bag.on("/lhr/sensor/wheel_speeds")[3][0]
    assert wheels["name"] == ["fl", "fr", "rl", "rr"]
    np.testing.assert_allclose(wheels["velocity"], 5.0 / CAR.wheel_radius_m, atol=0.3)


def test_odometry_velocity_is_in_base_link_and_matches_its_positions(short_drive):
    bag, _ = short_drive
    rows = [m for m, _ in bag.on("/lhr/vehicle/odom_truth")]
    assert rows[5]["header"]["frame_id"] == "map" and rows[5]["child_frame_id"] == "base_link"
    twist = rows[5]["twist"]["twist"]
    assert (twist["linear"]["x"], twist["linear"]["y"]) == pytest.approx((5.0, 0.0), abs=1e-6)
    a, b = (rows[k]["pose"]["pose"]["position"] for k in (4, 6))
    assert math.hypot(b["x"] - a["x"], b["y"] - a["y"]) / 0.04 == pytest.approx(5.0, abs=0.01)


def test_an_image_is_opaque_bgra_with_the_stamp_of_its_labels(short_drive):
    bag, found = short_drive
    message, _ = bag.on("/lhr/sensor/zed2i/left/image_rect")[1]
    assert (message["encoding"], message["step"]) == ("bgra8", 1280 * 4)
    assert tuple(message["data"][:4]) == (0, 0, 200, 255)
    stamp = message["header"]["stamp"]["sec"] * 10**9 + message["header"]["stamp"]["nanosec"]
    assert found[1]["stamp_ns"] == stamp == recorder.EPOCH_NS + 40_000_000
    load("lhr_drive_labels").check_frame(found[1])


def test_the_sun_bearing_is_positive_to_the_left_and_180_behind():
    eye = flat(yaw=math.radians(90)) @ LEFT.mount
    # The car looks to +y in the map, and the map is not turned in the level. Compass 0 is +y and 90 is +x.
    assert recorder.sun_bearing(eye, 0, 0.0) == pytest.approx(0, abs=1e-9)
    assert recorder.sun_bearing(eye, 270, 0.0) == pytest.approx(90)
    assert abs(recorder.sun_bearing(eye, 180, 0.0)) == pytest.approx(180)


# The game


class FakeBackend:
    """Answers the Lua of sensorrig for a car that drives straight at 10 m/s."""

    def __init__(self, late=0, slip_ms=0.0):
        self.t, self.sent, self.late, self.slip_ms, self.commands = 7.0, 7.0, late, slip_ms, []

    def advance(self, seconds):
        self.t = round(self.t + seconds, 6)

    def _points(self, t):
        base = np.random.default_rng(3).uniform(-1, 1, (game.NODES, 3))
        return base + [10 * t, 0, 0]

    def _ge(self, code):
        self.commands.append(code)
        if ".state()" not in code:
            return "ok"
        if self.late:
            self.late -= 1
            rows = ""
        else:
            rows = []
            while self.sent < self.t - 1e-9:
                self.sent = round(self.sent + 0.005, 6)
                values = [v for p in self._points(self.sent) for v in (*p, 10, 0, 0)]
                rows.append(",".join(f"{v:.6f}" for v in (self.sent, *values, 1, 1, 1, 1)))
            rows = ";".join(rows)
        shown = self._points(self.t + self.slip_ms / 1000)
        return ",".join(f"{v:.6f}" for p in shown for v in p) + "|" + rows


def test_each_step_returns_the_truth_of_the_instant_in_the_picture():
    world = game.Game(FakeBackend(late=3), RIG, sleep=lambda s: None)
    first = world.start_truth()
    assert (first.t_ms, world.t_ms) == (0, 0)
    assert [r.t_ms for r in world.step()] == [5, 10]
    assert [r.t_ms for r in world.step()] == [15, 20]
    np.testing.assert_allclose(world.step()[-1].velocities[:, 0], 10)


def test_a_picture_from_another_instant_stops_the_recording():
    world = game.Game(FakeBackend(slip_ms=5.0), RIG, sleep=lambda s: None)
    with pytest.raises(DriveError, match="50.0 mm from its true place"):
        world.start_truth()


def test_a_shot_looks_along_the_optical_axis_with_up_in_the_image():
    _, position, ahead, up = game.optical_shot(0, LEFT.mount)
    pitch = CAR.stereo_camera.rpy_rad[1]
    np.testing.assert_allclose(ahead, [math.cos(pitch), 0, -math.sin(pitch)], atol=1e-9)
    np.testing.assert_allclose(up, [math.sin(pitch), 0, math.cos(pitch)], atol=1e-9)
    np.testing.assert_allclose(position, LEFT.mount.position)


class FakeGame:
    """The game as the recorder sees it: one cone ahead of a car that drives straight."""

    def __init__(self, backend, rig, **_):
        self.t_ms, self.calls, self.rest = 0, backend, np.random.default_rng(2).uniform(-1, 1, (8, 4))
        self.rest[:, 3] = 10
        self.placement = SimpleNamespace(x=0.0, y=0.0, yaw=0.0)

    def __getattr__(self, name):
        return lambda *args, **_: self.calls.append((name, self.t_ms, args))

    def scene(self, spec, plan):
        return [25.0], 25.0, {"cones": 1}

    def add_sensors(self, exposure):
        return self.rest

    def _truth(self, t_ms):
        level = game.map_from_level(self.placement, 25.0).inverse() @ moving(t_ms, 5.0).body
        points = (level @ RIG.base_in_jbeam().inverse()).apply(self.rest[:, :3])
        return game.Truth(t_ms, points, np.tile([5.0, 0.0, 0.0], (8, 1)), (20.0,) * 4)

    def start_truth(self):
        return self._truth(0)

    def step(self):
        self.t_ms += 10
        return [self._truth(self.t_ms - 5), self._truth(self.t_ms)]

    def shoot(self, shots):
        self.calls.append(("shoot", self.t_ms, shots))
        out = []
        for number, position, ahead, up in shots:
            if number >= 2:
                out.append({"depth": np.full((64, 64), 9.0)})
                continue
            eye = Pose(np.stack([np.cross(ahead, up), -up, ahead], axis=1), position - [0, 0, 25.0])
            out.append({"colour": np.zeros((LEFT.height, LEFT.width, 4), np.uint8),
                        "depth": scene([cone(x=6.0)], eye, RIG.cameras[number])})
        return out

    def hits(self):
        return 0


@pytest.fixture
def one_cone(monkeypatch):
    monkeypatch.setattr(game, "Game", FakeGame)
    monkeypatch.setattr(recorder, "provenance", dict)
    spec = scenario.Scenario("short", "one.sdf", "level", "area", scenario.Light("noon", 60, 180), still_s=0.1,
                             moving_s=0.1, drive=scenario.Drive(inputs=((0.05, 0.1, 0.2, 0.0),)))
    course = SimpleNamespace(name="one", cones=[SimpleNamespace(kind="blue", x=6.0, y=0.0)])
    plan = scenario.Plan(course, SimpleNamespace(x=0.0, y=0.0, yaw=0.0), 25.0, (0, 0, 0), {}, 270.0)
    return spec, plan


def test_a_recording_has_the_bag_the_labels_the_cones_and_the_summary(one_cone, tmp_path):
    spec, plan = one_cone
    calls = []
    summary = recorder.record(calls, plan, spec, CAR, RIG, tmp_path / "short", say=lambda _: None,
                              sleep=lambda _: None, compression="")
    assert (summary["images"], summary["clouds"], summary["light"]) == (10, 2, "noon")
    labels = load("lhr_drive_labels")
    frames = labels.read_frames(tmp_path / "short")
    assert len(frames) == 10
    for frame in frames.values():
        # The labels exist only when the camera is at its mount in the level and in the map.
        assert [c["class"] for c in frame["cones"]] == ["blue"] and frame["cones"][0]["occlusion"] == 0
        assert frame["sun_bearing_deg"] in (pytest.approx(180), pytest.approx(-180))
    assert labels.read_cones(tmp_path / "short") == [{"id": 0, "class": "blue", "x": 6.0, "y": 0.0, "z": 0.0}]
    assert labels.read_drive(tmp_path / "short")["cones_hit"] == 0
    stamps = {}
    for topic, _, message in load("lhr_ros_bag").BagReader(tmp_path / "short" / "bag").messages():
        if "header" in message:
            stamps.setdefault(topic, []).append(load("lhr_ros_bag").stamp_ns(message))
    assert stamps["/lhr/sensor/zed2i/left/image_rect"] == stamps["/lhr/sensor/zed2i/right/image_rect"]
    assert {(t, n) for t, n in frames if "left" in t} == {
        ("/lhr/sensor/zed2i/left/image_rect", n) for n in stamps["/lhr/sensor/zed2i/left/image_rect"]}
    assert [(t, args) for name, t, args in calls if name == "inputs"] == [(150, (0.1, 0.2, 0.0))]
    looks = [t for name, t, _ in calls if name == "look"]
    assert looks == [0, 0, 40, 80, 120, 160]


def test_a_stopped_recording_cleans_up_and_leaves_no_summary(one_cone, tmp_path, monkeypatch):
    spec, plan = one_cone
    calls = []

    def step(world):
        raise DriveError("the car sends no truth")
    monkeypatch.setattr(FakeGame, "step", step)
    with pytest.raises(DriveError, match="no truth"):
        recorder.record(calls, plan, spec, CAR, RIG, tmp_path / "short", say=lambda _: None, sleep=lambda _: None,
                        compression="")
    assert [name for name, *_ in calls][-3:] == ["stop_driver", "stop_truth", "remove_sensors"]
    assert not (tmp_path / "short" / "drive.json").exists()


# The scenarios and the command line


def test_every_scenario_in_the_folder_is_valid_and_has_its_own_light_course_or_speed():
    specs = [scenario.read(p) for p in sorted(scenario.FOLDER.glob("*.yml"))]
    assert len(specs) >= 8
    assert len({json.dumps(s.source, sort_keys=True) for s in specs}) == len(specs)


@pytest.mark.parametrize("change, message", [
    ({"speed": 3}, "unknown keys"),
    ({"light": {"name": "x", "sun_elevation_deg": 60}}, "sun_bearing_deg"),
    ({"light": {"name": "x", "sun_elevation_deg": 95, "sun_bearing_deg": 0}}, "from 0 to 90"),
    ({"light": {"name": "x", "time": "2027-04-17T23:30-05:00"}}, "below the horizon"),
    ({"light": {"name": "x", "time": "2027-04-17T09:30"}}, "UTC offset"),
    ({"moving_s": 2.05}, "multiple of 0.1 s"),
    ({"exposure": "bright"}, "exposure"),
    ({"seed": -1}, "seed"),
    ({"drive": {"top_mps": 5, "inputs": [[0, 0, 0, 0]]}}, "cannot go with"),
    ({"drive": {"inputs": [[1, 0, 0, 0], [0.5, 0, 0, 0]]}}, "out of order"),
])
def test_a_bad_scenario_says_what_is_wrong(change, message):
    with pytest.raises(scenario.ScenarioError, match=message):
        scenario.parse({**DATA, **change}, "bad")


def test_the_time_of_day_gives_the_sun_of_austin():
    # NOAA's solar calculator for 30.27 N, 97.74 W.
    elevation, azimuth = scenario.sun_position(datetime.fromisoformat("2027-06-21T13:33-05:00"))
    assert elevation == pytest.approx(83.2, abs=0.3)
    morning = scenario.sun_position(datetime.fromisoformat("2027-04-17T08:00-05:00"))
    assert 5 < morning[0] < 20 and 75 < morning[1] < 95


@pytest.fixture(scope="module")
def noon():
    spec = scenario.parse(DATA, "noon")
    return spec, scenario.plan(spec)


def test_the_plan_puts_the_sun_at_its_bearing_from_the_car(noon):
    _, plan = noon
    heading = plan.start[2]
    towards = math.radians(90 - plan.sun_azimuth_deg)
    assert math.cos(towards - heading) == pytest.approx(-1)
    assert max(plan.line["v"]) <= 7.0 + 1e-6


def test_the_plan_command_needs_no_game(capsys):
    def no_game(**_):
        raise AssertionError("--plan must not open the game")
    assert cli.main(["noon", "--plan"], open_backend=no_game) == 0
    assert json.loads(capsys.readouterr().out)["cones"] == 186


def test_a_drive_that_does_not_fit_on_the_disk_does_not_start(noon):
    spec, _ = noon
    cli.room_for(spec, "out", 10, free=lambda _: 12e9)
    with pytest.raises(DriveError, match="needs about 1.1 GB"):
        cli.room_for(spec, "out", 10, free=lambda _: 11e9)


def test_a_finished_drive_is_not_overwritten(tmp_path, capsys):
    (tmp_path / "noon").mkdir()
    assert cli.main(["noon", "--out", str(tmp_path)], open_backend=lambda **_: None) == 2
    assert "already recorded" in capsys.readouterr().err


def test_an_unknown_scenario_lists_the_known_ones(capsys):
    assert cli.main(["dawn"]) == 2
    assert "low_sun_ahead" in capsys.readouterr().err
