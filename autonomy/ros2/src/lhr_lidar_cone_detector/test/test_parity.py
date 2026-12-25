"""Recorded messages give the recorded detector outputs and expose deliberate drift."""

import dataclasses
import math
from pathlib import Path

from geometry_msgs.msg import TransformStamped
import ground_scenes
from ground_scenes import CONES_XY, Scene
from lhr_cpp import bags, component, parity
from lhr_lidar_cone_detector import replay
from lhr_lidar_cone_detector.parity import DetectorAdapter
import lhr_lidar_cone_detector_core as core
from lhr_vehicle import load_vehicle
from nav_msgs.msg import Odometry
import numpy as np
import pytest
from scipy.spatial.transform import Rotation
from sensor_msgs.msg import PointField
from sensor_msgs_py import point_cloud2
from std_msgs.msg import Header
from tf2_msgs.msg import TFMessage

TOLERANCES = parity.Tolerances.from_yaml(
    Path(__file__).parents[1] / 'parity_tolerances.yaml')
# What the detector gave on these bags. Each entry names the code that wrote it: the Python core
# before its removal (#382), or the C++ core of the last change that moved the outputs.
GOLDEN = Path(__file__).with_name('parity_golden.json')
# The numbers of vehicle/ on 2026-12-23. They are fixed here, so an edit of
# the vehicle does not change the golden.
VEHICLE = dataclasses.replace(
    load_vehicle(), wheelbase_m=1.5494, track_m=1.212221534912, wheel_radius_m=0.2045,
    wheel_width_m=0.15, body_length_m=2.9208, body_center_x_m=1.0940,
    lidar_position_m=(0.609, 0.0, 1.06))


@pytest.fixture(autouse=True)
def _fixed_vehicle(monkeypatch):
    for module in (replay, ground_scenes):
        monkeypatch.setattr(module, 'load_vehicle', lambda: VEHICLE)


def _transform(parent, child, sec, x=0., nanosec=0, z=0., yaw=0., roll=0.):
    transform = TransformStamped()
    transform.header.frame_id, transform.child_frame_id = parent, child
    transform.header.stamp.sec, transform.header.stamp.nanosec = sec, nanosec
    translation = transform.transform.translation
    translation.x, translation.z = x, z
    rotation = transform.transform.rotation
    rotation.x, rotation.y, rotation.z, rotation.w = (
        Rotation.from_euler('xyz', (roll, 0., yaw)).as_quat().tolist())
    return transform


def _odom(sec, x, nanosec=0, y=0., yaw=0.):
    message = Odometry()
    message.header.frame_id, message.child_frame_id = 'map', 'base_link'
    message.header.stamp.sec, message.header.stamp.nanosec = sec, nanosec
    message.pose.pose.position.x, message.pose.pose.position.y = x, y
    orientation = message.pose.pose.orientation
    orientation.z, orientation.w = math.sin(yaw / 2.), math.cos(yaw / 2.)
    # This explains every step between the poses of the bags, so none is a jump.
    message.twist.twist.linear.x = 40.
    return message


def _cloud(points, sec, nanosec=0):
    header = Header(frame_id='lidar')
    header.stamp.sec, header.stamp.nanosec = sec, nanosec
    return point_cloud2.create_cloud_xyz32(header, np.asarray(points, dtype=np.float32))


def _run(params, bag):
    """Return the outputs of the scans that one bag gives."""
    return parity.record(DetectorAdapter(params), [bag]).outputs()


def _check(name, outputs):
    return parity.check_golden(GOLDEN, name, outputs, TOLERANCES)


@pytest.fixture
def bag(tmp_path):
    cloud = _cloud([[4., 2., .25], [4., -2., .25], [4., 0., 0.]], 10, 500_000_000)
    messages = [
        ('/tf_static', TFMessage(transforms=[_transform('base_link', 'mount', 10)]), 10**10),
        ('/tf', TFMessage(transforms=[_transform('mount', 'lidar', 10)]), 10**10 + 10**7),
        ('/lhr/vehicle/odom', _odom(10, 0.), 10**10 + 2 * 10**7),
        ('/lhr/lidar/points', cloud, 10**10 + 2 * 10**8),
        ('/tf', TFMessage(transforms=[_transform('mount', 'lidar', 11)]), 10**10 + 3 * 10**8),
        ('/lhr/vehicle/odom', _odom(11, 2.), 10**10 + 3 * 10**8),
        ('/lhr/vehicle/odom', _odom(12, 20.), 10**10 + 5 * 10**8),
    ]
    path = tmp_path / 'detector'
    bags.write_messages(path, messages)
    return path


def test_bag_replay_uses_scan_time_transforms_after_delayed_pose(bag):
    outputs = _run({'min_cluster_points': 1, 'min_cone_sightings': 1, 'classify_sides': False}, bag)
    assert not _check('delayed_pose', outputs)
    assert len(outputs) == 1
    assert outputs[0]['map'] == [
        {'x': 5., 'y': 2., 'count': 1}, {'x': 5., 'y': -2., 'count': 1}]
    assert outputs[0]['last_scan_ns'] == 10_500_000_000
    # The map names its scan by receive time, not by the tick that processed it.
    assert outputs[0]['scan_received'] == [
        {'stamp': {'sec': 10, 'nanosec': 200_000_000}, 'frame_id': ''}]


def test_bag_without_tf_uses_static_mount_and_odometry(tmp_path):
    """The 10/4 Mid-360 bags have /tf_static and odometry, but no /tf."""
    cloud = _cloud([[4., 2., .25], [4., -2., .25], [4., 0., 0.]], 10, 500_000_000)
    path = tmp_path / 'no_tf'
    bags.write_messages(path, [
        ('/tf_static', TFMessage(transforms=[_transform('base_link', 'lidar', 10)]), 10**10),
        ('/lhr/vehicle/odom', _odom(10, 0.), 10**10 + 2 * 10**7),
        ('/lhr/lidar/points', cloud, 10**10 + 2 * 10**8),
        ('/lhr/vehicle/odom', _odom(11, 2.), 10**10 + 3 * 10**8),
        ('/lhr/vehicle/odom', _odom(12, 20.), 10**10 + 5 * 10**8),
    ])
    outputs = _run({'min_cluster_points': 1, 'min_cone_sightings': 1, 'classify_sides': False}, path)
    assert not _check('no_tf', outputs)
    assert len(outputs) == 1
    assert outputs[0]['map'] == [
        {'x': 5., 'y': 2., 'count': 1}, {'x': 5., 'y': -2., 'count': 1}]


def test_rotated_track_gives_the_recorded_map(tmp_path):
    """Replay 40 scans of a turning car through tilted mounts, with side classification on."""
    rng = np.random.default_rng(372)
    cones = [(x, side * 1.7 + .1 * math.sin(x)) for x in np.arange(1., 30., 2.7)
             for side in (1., -1.)]
    messages = [('/tf_static', TFMessage(transforms=[_transform(
        'base_link', 'mount', 10, 1.13, z=.37, yaw=.013, roll=.021)]), 10**10)]
    for scan in range(40):
        stamp = 10**10 + scan * 10**8
        sec, nanosec = divmod(stamp, 10**9)
        x, y, yaw = .4 * scan, .03 * scan, .02 * scan
        messages.append(('/tf', TFMessage(transforms=[_transform(
            'mount', 'lidar', sec, nanosec=nanosec, z=.05)]), stamp))
        messages.append(('/lhr/vehicle/odom', _odom(sec, x, nanosec, y, yaw), stamp + 1))
        points = []
        for cone_x, cone_y in cones:
            dx, dy = cone_x - x, cone_y - y
            forward = math.cos(yaw) * dx + math.sin(yaw) * dy - 1.13
            lateral = -math.sin(yaw) * dx + math.cos(yaw) * dy
            for _ in range(8):
                points.append([forward + rng.normal(0., .04), lateral + rng.normal(0., .04),
                               rng.uniform(-.3, 0.)])
        messages.append(('/lhr/lidar/points', _cloud(points, sec, nanosec), stamp + 2 * 10**7))
    path = tmp_path / 'rotated'
    bags.write_messages(path, messages)
    outputs = _run({'min_cone_sightings': 1}, path)
    assert not _check('rotated', outputs)
    assert len(outputs) == 39
    # The golden file holds side labels only if the run makes some.
    assert any(outputs[-1]['sides'])


@pytest.mark.parametrize('stamp_offset_ns', [
    -10**8, 0], ids=['stamped at first point', 'stamped at last point'])
def test_timed_moving_scans_give_the_recorded_map(tmp_path, stamp_offset_ns):
    """Replay deskewed scans of a car at 10 m/s and 1 rad/s."""
    fields = [PointField(name=name, offset=4 * index, datatype=PointField.FLOAT32, count=1)
              for index, name in enumerate('xyz')]
    fields.append(PointField(name='timestamp', offset=12, datatype=PointField.FLOAT64, count=1))
    rng = np.random.default_rng(478)
    cones = [(x, side * 1.7) for x in np.arange(4., 16., 3.) for side in (1., -1.)]

    def pose(time_s):
        yaw = time_s
        return 10. * math.sin(yaw), 10. * (1. - math.cos(yaw)), yaw

    messages = [('/tf_static', TFMessage(transforms=[_transform('base_link', 'lidar', 10)]),
                 10**10)]
    for step in range(-10, 52):
        stamp = 10**10 + step * 10**7
        x, y, yaw = pose(step / 100)
        sec, nanosec = divmod(stamp, 10**9)
        messages.append(('/lhr/vehicle/odom', _odom(sec, x, nanosec, y, yaw), stamp))
    for scan in range(1, 6):
        end = 10**10 + scan * 10**8
        rows = []
        for cone_x, cone_y in cones:
            for time_s in np.sort(rng.uniform(scan / 10 - .1, scan / 10, 8)):
                x, y, yaw = pose(time_s)
                dx = cone_x + rng.normal(0., .04) - x
                dy = cone_y + rng.normal(0., .04) - y
                rows.append((math.cos(yaw) * dx + math.sin(yaw) * dy,
                             -math.sin(yaw) * dx + math.cos(yaw) * dy, .25,
                             10**10 + time_s * 1e9))
        header = Header(frame_id='lidar')
        header.stamp.sec, header.stamp.nanosec = divmod(end + stamp_offset_ns, 10**9)
        messages.append(('/lhr/lidar/points', point_cloud2.create_cloud(header, fields, rows),
                         end + 2 * 10**7))
    messages.sort(key=lambda message: message[2])
    path = tmp_path / 'timed'
    bags.write_messages(path, messages)
    outputs = _run(
        {'classify_sides': False, 'ground_model': 'band', 'min_cone_sightings': 1}, path)
    assert not _check('timed_first_point' if stamp_offset_ns else 'timed_last_point', outputs)
    assert len(outputs) >= 4
    mapped = np.array([[cone['x'], cone['y']] for cone in outputs[-1]['map']])
    assert len(mapped) == len(cones)
    for cone in cones:
        assert np.linalg.norm(mapped - cone, axis=1).min() < .05


def test_tilted_ground_plane_fit_gives_the_recorded_map(tmp_path):
    """Replay scans of a rolled and pitched body, where the default plane fit cuts heights."""
    mount = VEHICLE.lidar_position_m
    messages = [('/tf_static', TFMessage(transforms=[_transform(
        'base_link', 'mount', 10, mount[0], z=mount[2])]), 10**10)]
    for scan in range(6):
        stamp = 10**10 + scan * 10**8
        sec, nanosec = divmod(stamp, 10**9)
        messages.append(('/tf', TFMessage(transforms=[_transform(
            'mount', 'lidar', sec, nanosec=nanosec)]), stamp))
        messages.append(('/lhr/vehicle/odom', _odom(sec, 0., nanosec), stamp + 1))
        ground, cones, _ = ground_scenes.scan(
            Scene(roll_deg=1., pitch_deg=1.5, seed=scan + 1))
        points = np.concatenate([ground, cones]) - [mount[0], 0., mount[2]]
        messages.append(('/lhr/lidar/points', _cloud(points, sec, nanosec), stamp + 2 * 10**7))
    path = tmp_path / 'tilted'
    bags.write_messages(path, messages)
    outputs = _run({'min_cone_sightings': 1}, path)
    assert not _check('tilted', outputs)
    # The last scan arrives after the last timer tick.
    assert len(outputs) == 5
    assert outputs[-1]['ground']['reason'] == 'ok'
    assert outputs[-1]['ground']['frames'] == 5
    assert len(outputs[-1]['map']) >= len(CONES_XY)


def test_a_core_that_drifts_fails_on_the_map(bag, monkeypatch):
    # Compares even while the golden file is recorded.
    monkeypatch.delenv(parity.RECORD_GOLDEN, raising=False)
    params = {'min_cluster_points': 1, 'min_cone_sightings': 1, 'classify_sides': False,
              'max_range': 2.}
    (problem,) = _check('delayed_pose', _run(params, bag))
    # Both cones are beyond the range, so the map has none of their fields.
    assert 'map[*].x' in problem[1]


def test_binding_defaults_match_the_node():
    """The adapter's publish_hz default is the core's, so the two must agree."""
    declared = component.start('lhr_lidar_cone_detector').parameters
    config = core.DetectorConfig()
    checked = 0
    for name, value in declared.items():
        if (name in ('use_sim_time', 'start_type_description_service', 'trace_replay_lineage')
                or name.startswith('qos_overrides.')):
            continue  # the core has no such value
        fit_field = name.removeprefix('ground_fit_')
        owner = config.ground_fit if fit_field != name else config
        assert getattr(owner, fit_field) == value, name
        checked += 1
    assert checked == 38


@pytest.mark.parametrize('name, value', [
    ('publish_hz', 0.), ('publish_hz', float('nan')),
    ('publish_hz', 2e9), ('stack_window_sec', -1.),
    ('sensor_transform_source', 'latest'), ('height_filter_frame', 'map'),
    ('ground_model', 'mesh'), ('height_filter_frame', 'sensor'),
    ('ground_fit_window', 0.), ('ground_fit_min_inliers', 2),
])
def test_replay_rejects_invalid_parameters(name, value):
    with pytest.raises(ValueError):
        DetectorAdapter({name: value}).core()
