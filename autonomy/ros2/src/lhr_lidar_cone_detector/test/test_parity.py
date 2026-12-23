"""Recorded messages exercise both detector cores and expose deliberate drift."""

import importlib.util
import math
from pathlib import Path

from geometry_msgs.msg import TransformStamped
from lhr_cpp import bags, parity
from lhr_lidar_cone_detector.parity import DetectorAdapter
from lhr_perception.transforms import rpy_quaternion
from lhr_vehicle import load_vehicle
from nav_msgs.msg import Odometry
import numpy as np
import pytest
from sensor_msgs.msg import PointField
from sensor_msgs_py import point_cloud2
from std_msgs.msg import Header
from tf2_msgs.msg import TFMessage

TOLERANCES = parity.Tolerances.from_yaml(
    Path(__file__).parents[1] / 'parity_tolerances.yaml')


def _transform(parent, child, sec, x=0., nanosec=0, z=0., yaw=0., roll=0.):
    transform = TransformStamped()
    transform.header.frame_id, transform.child_frame_id = parent, child
    transform.header.stamp.sec, transform.header.stamp.nanosec = sec, nanosec
    translation = transform.transform.translation
    translation.x, translation.z = x, z
    rotation = transform.transform.rotation
    rotation.x, rotation.y, rotation.z, rotation.w = rpy_quaternion(roll, 0., yaw)
    return transform


def _odom(sec, x, nanosec=0, y=0., yaw=0.):
    message = Odometry()
    message.header.frame_id, message.child_frame_id = 'map', 'base_link'
    message.header.stamp.sec, message.header.stamp.nanosec = sec, nanosec
    message.pose.pose.position.x, message.pose.pose.position.y = x, y
    orientation = message.pose.pose.orientation
    orientation.z, orientation.w = math.sin(yaw / 2.), math.cos(yaw / 2.)
    return message


def _cloud(points, sec, nanosec=0):
    header = Header(frame_id='lidar')
    header.stamp.sec, header.stamp.nanosec = sec, nanosec
    return point_cloud2.create_cloud_xyz32(header, np.asarray(points, dtype=np.float32))


def _replay(implementation, adapter, bag):
    """Feed one bag to one implementation, as parity.run does, and return its outputs."""
    outputs = []
    for event in parity.replay_events(adapter, bag):
        if event[0] == 'tick':
            output = implementation.tick(event[1])
            if output is not None:
                outputs.append(output)
        else:
            _, name, message, stamp = event
            implementation.feed(name, adapter.decode(name, message), stamp)
    return outputs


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


def test_bag_parity_uses_scan_time_transforms_after_delayed_pose(bag):
    adapter = DetectorAdapter({'min_cluster_points': 1, 'classify_sides': False})
    report = parity.run(adapter, [bag], TOLERANCES)
    assert report.passed, report.summary()
    assert report.outputs == 1
    for implementation in (adapter.python(), adapter.cpp()):
        outputs = _replay(implementation, adapter, bag)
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
    adapter = DetectorAdapter({'min_cluster_points': 1, 'classify_sides': False})
    report = parity.run(adapter, [path], TOLERANCES)
    assert report.passed, report.summary()
    assert report.outputs == 1
    for implementation in (adapter.python(), adapter.cpp()):
        assert _replay(implementation, adapter, path)[0]['map'] == [
            {'x': 5., 'y': 2., 'count': 1}, {'x': 5., 'y': -2., 'count': 1}]


def test_rotated_track_matches_within_tolerances(tmp_path):
    """Compare 40 scans of a turning car through tilted mounts, with side classification on."""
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
    adapter = DetectorAdapter({})
    report = parity.run(adapter, [path], TOLERANCES)
    assert report.passed, report.summary()
    assert report.outputs == 39
    # Parity compares side labels only if the run makes some.
    assert any(_replay(adapter.python(), adapter, path)[-1]['sides'])


@pytest.mark.parametrize('stamp_offset_ns', [
    -10**8, 0], ids=['stamped at first point', 'stamped at last point'])
def test_timed_moving_scans_match_within_tolerances(tmp_path, stamp_offset_ns):
    """Compare deskewed scans of a car at 10 m/s and 1 rad/s."""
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
    adapter = DetectorAdapter({'classify_sides': False, 'ground_model': 'band'})
    report = parity.run(adapter, [path], TOLERANCES)
    assert report.passed, report.summary()
    assert report.outputs >= 4
    mapped = np.array([[cone['x'], cone['y']]
                       for cone in _replay(adapter.cpp(), adapter, path)[-1]['map']])
    assert len(mapped) == len(cones)
    for cone in cones:
        assert np.linalg.norm(mapped - cone, axis=1).min() < .05


def _ground_scenes():
    path = Path(__file__).parents[2] / 'lhr_perception' / 'test' / 'ground_scenes.py'
    spec = importlib.util.spec_from_file_location('ground_scenes_for_parity', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_tilted_ground_plane_fit_matches_within_tolerances(tmp_path):
    """Compare scans of a rolled and pitched body, where the default plane fit cuts heights."""
    scenes = _ground_scenes()
    mount = load_vehicle().lidar_position_m
    messages = [('/tf_static', TFMessage(transforms=[_transform(
        'base_link', 'mount', 10, mount[0], z=mount[2])]), 10**10)]
    for scan in range(6):
        stamp = 10**10 + scan * 10**8
        sec, nanosec = divmod(stamp, 10**9)
        messages.append(('/tf', TFMessage(transforms=[_transform(
            'mount', 'lidar', sec, nanosec=nanosec)]), stamp))
        messages.append(('/lhr/vehicle/odom', _odom(sec, 0., nanosec), stamp + 1))
        ground, cones, _ = scenes.scan(scenes.Scene(roll_deg=1., pitch_deg=1.5, seed=scan + 1))
        points = np.concatenate([ground, cones]) - [mount[0], 0., mount[2]]
        messages.append(('/lhr/lidar/points', _cloud(points, sec, nanosec), stamp + 2 * 10**7))
    path = tmp_path / 'tilted'
    bags.write_messages(path, messages)
    adapter = DetectorAdapter({})
    report = parity.run(adapter, [path], TOLERANCES)
    assert report.passed, report.summary()
    # The last scan arrives after the last timer tick.
    assert report.outputs == 5
    python = adapter.python()
    _replay(python, adapter, path)
    assert python.node._ground_record['reason'] == 'ok'
    assert python.node._ground_record['frames'] == 5
    assert len(python.node._cone_map) >= len(scenes.CONES_XY)


def test_drift_in_real_cpp_core_fails_parity(bag):
    class Drifted(DetectorAdapter):
        def cpp(self):
            implementation = super().cpp()
            implementation.node._max_range = 2.
            return implementation

    report = parity.run(Drifted({'min_cluster_points': 1}), [bag], TOLERANCES)
    assert not report.passed
    assert report.mismatched > 0
    assert any(problem['path'] == 'map' for problem in report.problems)


def test_binding_defaults_match_original_node():
    """The adapter's publish_hz default is the core's, so the two must agree."""
    import lhr_lidar_cone_detector_core as core

    replay = DetectorAdapter({}).python()
    config = core.DetectorConfig()
    for name, parameter in replay.node.get_parameters_by_prefix('').items():
        if name in ('use_sim_time', 'start_type_description_service'):
            continue  # rclpy declares these on every node
        fit_field = name.removeprefix('ground_fit_')
        owner = config.ground_fit if fit_field != name else config
        assert getattr(owner, fit_field) == parameter.value, name


@pytest.mark.parametrize('name, value', [
    ('publish_hz', 0.), ('publish_hz', float('nan')),
    ('publish_hz', 2e9), ('stack_window_sec', -1.),
    ('sensor_transform_source', 'latest'), ('height_filter_frame', 'map'),
    ('ground_model', 'mesh'), ('height_filter_frame', 'sensor'),
    ('ground_fit_window', 0.), ('ground_fit_min_inliers', 2),
])
def test_replay_rejects_invalid_parameters(name, value):
    with pytest.raises(ValueError):
        DetectorAdapter({name: value}).python()
