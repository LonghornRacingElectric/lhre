"""fault_injector: timing, corruption, and how the launch splices it in."""

import importlib.util
import math
from pathlib import Path
import re
from types import SimpleNamespace

from ackermann_msgs.msg import AckermannDriveStamped
from launch import LaunchContext
from launch.actions import DeclareLaunchArgument
from launch.utilities import (
    normalize_to_list_of_substitutions,
    perform_substitutions,
)
from launch_ros.actions import Node
from launch_ros.utilities import evaluate_parameters
from lhr_gazebo.fault_injector import FaultClock, FaultInjector, FAULTS
from lhr_safety.parity import lidar_sees
from lhr_safety_core import Fault
from nav_msgs.msg import Odometry
import numpy as np
import pytest
import rclpy
from rclpy.qos import ReliabilityPolicy
from rclpy.serialization import serialize_message
from sensor_msgs.msg import Imu, JointState, PointCloud2, PointField
from std_msgs.msg import String


# ----- FaultClock ------------------------------------------------------------

def test_fault_waits_for_driving_then_the_delay():
    clock = FaultClock(after_s=30.0, duration_s=0.0)
    assert clock.update(0.0, driving=False) == ''
    assert clock.update(100.0, driving=False) == ''
    assert clock.update(100.0, driving=True) == ''
    assert clock.update(129.9, driving=True) == ''
    assert clock.update(130.0, driving=True) == 'start'
    assert clock.active
    assert clock.update(500.0, driving=False) == ''
    assert clock.active


def test_fault_waits_for_the_speed_too():
    # On the oval the 8 m/s tier is at 5.3 m/s in the tight end when 25 s
    # comes round; the fault waits for the flat side instead (#207).
    clock = FaultClock(after_s=25.0, duration_s=0.0, min_speed_mps=7.6)
    clock.update(0.0, driving=True, speed=0.0)
    assert clock.update(10.0, driving=True, speed=8.0) == ''   # too early
    assert clock.update(25.0, driving=True, speed=5.3) == ''   # too slow
    assert clock.update(31.0, driving=True, speed=7.59) == ''
    assert clock.update(31.5, driving=True, speed=7.6) == 'start'
    assert clock.started_at == 31.5


def test_no_speed_gate_starts_at_any_speed():
    clock = FaultClock(after_s=5.0, duration_s=0.0)
    clock.update(0.0, driving=True, speed=0.0)
    assert clock.update(5.0, driving=True, speed=0.0) == 'start'


def test_no_speed_gate_ignores_a_nan_speed():
    # NaN compares false with everything, so it must not hold an unset gate.
    clock = FaultClock(after_s=5.0, duration_s=0.0)
    clock.update(0.0, driving=True, speed=math.nan)
    assert clock.update(5.0, driving=True, speed=math.nan) == 'start'


def test_clock_says_when_only_the_speed_holds_the_fault():
    clock = FaultClock(after_s=25.0, duration_s=0.0, min_speed_mps=7.6)
    clock.update(0.0, driving=True, speed=8.0)
    clock.update(10.0, driving=True, speed=8.0)
    assert not clock.waiting, 'still inside the delay'
    clock.update(25.0, driving=True, speed=5.3)
    assert clock.waiting
    assert clock.update(30.0, driving=True, speed=7.6) == 'start'
    assert not clock.waiting


def test_fault_waits_for_a_turn_too():
    clock = FaultClock(after_s=25.0, duration_s=0.0, min_speed_mps=4.6, min_curvature=0.1)
    clock.update(0.0, driving=True, speed=5.0, curvature=0.11)
    assert clock.update(25.0, driving=True, speed=5.0, curvature=0.024) == ''  # flat side
    assert clock.waiting
    assert clock.update(26.0, driving=True, speed=4.5, curvature=0.11) == ''   # too slow
    assert clock.update(27.0, driving=True, speed=5.0, curvature=math.nan) == ''
    assert clock.update(28.0, driving=True, speed=5.0, curvature=0.1) == 'start'
    assert not clock.waiting


def test_timed_fault_ends_once():
    clock = FaultClock(after_s=0.0, duration_s=3.0)
    clock.update(10.0, driving=True)
    assert clock.update(10.0, driving=True) == 'start'
    assert clock.update(12.9, driving=True) == ''
    assert clock.update(13.0, driving=True) == 'end'
    assert not clock.active
    assert clock.update(20.0, driving=True) == ''


# ----- the fault table -------------------------------------------------------

@pytest.mark.parametrize('kind', sorted(FAULTS))
def test_every_fault_names_a_real_safety_check(kind):
    fault = FAULTS[kind]
    if kind.startswith('phone_'):
        # The phone does it, and its checker catches it. This node only says when.
        assert (fault.expect, fault.src, fault.process) == ('PHONE_ESTOP', None, None)
        return
    if kind == 'remote_stop':
        # The plant does it, and mission_manager catches it.
        assert (fault.expect, fault.src, fault.process) == ('SHUTDOWN_OPEN', None, None)
        return
    assert fault.expect in Fault.__members__
    is_topic = fault.src is not None
    assert is_topic == (fault.dst is not None) == (fault.msg is not None)
    assert is_topic != (fault.process is not None)


@pytest.mark.parametrize('kind, expect', [
    ('planner_kill', 'PATH_STALE'), ('lidar_blind', 'LIDAR_BLIND'), ('lidar_old', 'LIDAR_STALE'),
    ('detector_kill', 'PERCEPTION_STALE'), ('fusion_kill', 'PERCEPTION_STALE')])
def test_a_silent_failure_expects_its_own_check(kind, expect):
    # The matrix must fail when another check stops the car later (#614, #619).
    assert FAULTS[kind].expect == expect


# ----- corruption ------------------------------------------------------------

@pytest.fixture
def injector(request):
    rclpy.init(args=['--ros-args', '-p', f'fault:={request.param}'])
    try:
        node = FaultInjector()
        yield node
        node.destroy_node()
    finally:
        # Always, so one failure cannot poison every later rclpy test.
        rclpy.shutdown()


@pytest.mark.parametrize(
    'injector', sorted(k for k, f in FAULTS.items() if f.src), indirect=True)
def test_relay_is_reliable(injector):
    # A best-effort relay never connects to a reliable consumer, so the
    # car silently loses that input before the fault even starts.
    assert injector._out.qos_profile.reliability == ReliabilityPolicy.RELIABLE


@pytest.mark.parametrize('injector', ['odom_spike'], indirect=True)
def test_odom_spike_is_one_sample(injector):
    first = injector._corrupt(Odometry())
    assert first.twist.twist.linear.x == 410.0
    assert injector._corrupt(Odometry()).twist.twist.linear.x == 0.0


@pytest.mark.parametrize('injector', ['odom_nan'], indirect=True)
def test_odom_nan(injector):
    assert math.isnan(injector._corrupt(Odometry()).pose.pose.position.x)


@pytest.mark.parametrize('injector', ['lidar_drop'], indirect=True)
def test_lidar_drop_drops(injector):
    assert injector._corrupt(b'cloud bytes') is None


def _cloud(names=('x', 'y', 'z', 'intensity', 'timestamp')):
    """Return a cloud of 1000 returns at 5 m, with fields of the Livox driver."""
    kinds = {'timestamp': ('<f8', PointField.FLOAT64)}
    points = np.zeros(1000, dtype=[(n, kinds.get(n, ('<f4',))[0]) for n in names])
    points['x'], points['y'], points['z'] = 3.0, 4.0, 0.0
    if 'intensity' in names:
        points['intensity'] = 7.0
    if 'timestamp' in names:
        points['timestamp'] = 10.0e9 + np.arange(1000)
    msg = PointCloud2(height=1, width=1000, point_step=points.itemsize,
                      row_step=points.nbytes, data=points.tobytes())
    msg.fields = [PointField(name=n, offset=points.dtype.fields[n][1], count=1,
                             datatype=kinds.get(n, (None, PointField.FLOAT32))[1])
                  for n in names]
    msg.header.stamp.sec = 10
    return msg, points


@pytest.mark.parametrize('injector', ['lidar_blind'], indirect=True)
def test_lidar_blind_keeps_the_cloud_but_no_return(injector):
    msg, points = _cloud()
    assert lidar_sees(msg)
    out = injector._corrupt(serialize_message(msg))
    # A covered Mid-360 still sends each of its points, at the origin.
    assert out.width == 1000 and out.header.stamp.sec == 10
    assert not lidar_sees(out)
    left = np.frombuffer(bytes(out.data), dtype=points.dtype)
    for name in ('x', 'y', 'z'):
        assert not left[name].any()
    for name in ('intensity', 'timestamp'):
        np.testing.assert_array_equal(left[name], points[name])


@pytest.mark.parametrize('injector', ['lidar_old'], indirect=True)
@pytest.mark.parametrize('names', [('x', 'y', 'z'), ('x', 'y', 'z', 'timestamp')])
def test_lidar_old_moves_the_scan_two_seconds_back(injector, names):
    msg, points = _cloud(names)
    out = injector._corrupt(serialize_message(msg))
    assert (out.header.stamp.sec, out.header.stamp.nanosec) == (8, 0)
    assert lidar_sees(out)
    old = np.frombuffer(bytes(out.data), dtype=points.dtype)
    np.testing.assert_array_equal(old['x'], points['x'])
    if 'timestamp' in names:
        np.testing.assert_array_equal(old['timestamp'], points['timestamp'] - 2.0e9)


@pytest.mark.parametrize('injector, msg', [('imu_drop', Imu()), ('wheel_drop', JointState())],
                         indirect=['injector'])
def test_sensor_drops_drop(injector, msg):
    assert injector._corrupt(msg) is None


@pytest.mark.parametrize('injector', ['cmd_nan'], indirect=True)
def test_cmd_nan(injector):
    msg = AckermannDriveStamped()
    msg.drive.steering_angle = 0.2
    assert math.isnan(injector._corrupt(msg).drive.steering_angle)


@pytest.mark.parametrize('injector', ['steer_freeze'], indirect=True)
def test_steer_freeze_holds_the_angle_at_the_fault(injector):
    for angle in (0.1, 0.4, -0.3):
        msg = AckermannDriveStamped()
        msg.drive.steering_angle = angle
        assert injector._corrupt(msg).drive.steering_angle == 0.1


def test_unknown_fault_is_rejected():
    rclpy.init(args=['--ros-args', '-p', 'fault:=meteor'])
    try:
        with pytest.raises(ValueError):
            FaultInjector()
    finally:
        rclpy.shutdown()


def test_speed_gate_reads_the_plant_odometry():
    rclpy.init(args=['--ros-args', '-p', 'fault:=ekf_kill',
                     '-p', 'fault_min_speed_mps:=7.6'])
    try:
        node = FaultInjector()
        try:
            assert node._fault_clock.min_speed_mps == 7.6
            assert node._speed == 0.0, 'no odometry yet must read as standing still'
            assert '/lhr/sim/plant_odom' in [s.topic_name for s in node.subscriptions]
            odom = Odometry()
            odom.twist.twist.linear.x, odom.twist.twist.linear.y = 6.0, 8.0
            node._plant_cb(odom)
            assert node._speed == pytest.approx(10.0)
        finally:
            node.destroy_node()
    finally:
        rclpy.shutdown()


class _Log:
    """Stands in for the node's logger to catch its warnings."""

    def __init__(self):
        self.warnings = []

    def warning(self, text):
        self.warnings.append(text)

    def error(self, text):
        raise AssertionError(text)


def test_tick_holds_the_fault_until_the_plant_is_at_speed(monkeypatch):
    # Pins the wiring from _plant_cb through _tick: a tick that stopped
    # passing the speed would open the gate at once, at any speed.
    # cmd_nan is a topic fault, so a start here signals no process.
    rclpy.init(args=['--ros-args', '-p', 'fault:=cmd_nan', '-p', 'fault_after_s:=1.0',
                     '-p', 'fault_min_speed_mps:=7.6'])
    try:
        node = FaultInjector()
        try:
            now = [0.0]
            log = _Log()
            monkeypatch.setattr(node, '_now', lambda: now[0])
            monkeypatch.setattr(node, 'get_logger', lambda: log)
            warnings = log.warnings
            node._status_cb(String(data='DRIVING'))
            node._tick()
            now[0] = 2.0
            node._tick()
            assert node._fault_clock.started_at is None, 'no odometry must hold the fault'
            odom = Odometry()
            odom.twist.twist.linear.x = 7.0
            node._plant_cb(odom)
            node._tick()
            assert node._fault_clock.started_at is None, '7.0 m/s is under the gate'
            odom.twist.twist.linear.x = 7.7
            node._plant_cb(odom)
            now[0] = 2.5
            node._tick()
            assert node._fault_clock.started_at == 2.5
            waits = [w for w in warnings if 'waits for 7.6 m/s' in w]
            assert len(waits) == 1, warnings
            assert '/lhr/sim/plant_odom' in waits[0], 'say no plant odometry arrived'
        finally:
            node.destroy_node()
    finally:
        rclpy.shutdown()


@pytest.mark.parametrize('v, yaw_rate, starts', [
    (5.0, 0.5, True), (5.0, -0.5, True),   # a right turn is a turn too
    (5.0, 0.49, False), (0.4, 0.4, False)])  # near standstill, the yaw rate is only noise
def test_tick_holds_the_fault_until_the_plant_turns(monkeypatch, v, yaw_rate, starts):
    rclpy.init(args=['--ros-args', '-p', 'fault:=cmd_nan', '-p', 'fault_after_s:=1.0',
                     '-p', 'fault_min_curvature:=0.1'])
    try:
        node = FaultInjector()
        try:
            now = [0.0]
            monkeypatch.setattr(node, '_now', lambda: now[0])
            node._status_cb(String(data='DRIVING'))
            node._tick()
            now[0] = 2.0
            node._tick()
            assert node._fault_clock.started_at is None, 'no odometry must hold the fault'
            odom = Odometry()
            odom.twist.twist.linear.x, odom.twist.twist.angular.z = v, yaw_rate
            node._plant_cb(odom)
            node._tick()
            assert (node._fault_clock.started_at is not None) == starts
        finally:
            node.destroy_node()
    finally:
        rclpy.shutdown()


def test_a_phone_fault_is_only_announced(monkeypatch):
    rclpy.init(args=['--ros-args', '-p', 'fault:=phone_stop', '-p', 'fault_after_s:=1.0'])
    try:
        node = FaultInjector()
        try:
            now, events = [0.0], []
            monkeypatch.setattr(node, '_now', lambda: now[0])
            monkeypatch.setattr(node, '_event_pub', SimpleNamespace(
                publish=lambda msg: events.append(msg.data)))
            monkeypatch.setattr(node, '_signal', lambda sig: pytest.fail('it signals a process'))
            node._status_cb(String(data='DRIVING'))
            for now[0] in (0.0, 0.9, 1.0, 1.1):
                node._tick()
            assert events == ['start phone_stop PHONE_ESTOP']
        finally:
            node.destroy_node()
    finally:
        rclpy.shutdown()


def test_a_remote_stop_opens_the_relay_and_closes_it_again(monkeypatch):
    rclpy.init(args=['--ros-args', '-p', 'fault:=remote_stop', '-p', 'fault_after_s:=1.0',
                     '-p', 'fault_duration_s:=1.0'])
    try:
        node = FaultInjector()
        try:
            now, relay = [0.0], []
            assert node._relay_pub.topic_name == '/lhr/sim/remote_stop'
            monkeypatch.setattr(node, '_now', lambda: now[0])
            monkeypatch.setattr(node, '_relay_pub', SimpleNamespace(
                publish=lambda msg: relay.append((now[0], msg.data))))
            monkeypatch.setattr(node, '_signal', lambda sig: pytest.fail('it signals a process'))
            node._status_cb(String(data='DRIVING'))
            for now[0] in (0.0, 0.9, 1.0, 1.5, 2.0, 2.5):
                node._tick()
            assert relay == [(1.0, True), (2.0, False)]
        finally:
            node.destroy_node()
    finally:
        rclpy.shutdown()


@pytest.mark.parametrize('gate', ['fault_min_speed_mps', 'fault_min_curvature'])
@pytest.mark.parametrize('value', ['-1.0', 'nan', 'inf'])
def test_bad_gate_is_rejected(gate, value):
    rclpy.init(args=['--ros-args', '-p', 'fault:=ekf_kill', '-p', f'{gate}:={value}'])
    try:
        with pytest.raises(ValueError, match=gate):
            FaultInjector()
    finally:
        rclpy.shutdown()


# ----- launch wiring ---------------------------------------------------------

def _text(context, value):
    return perform_substitutions(
        context, normalize_to_list_of_substitutions(value))


def _launch(monkeypatch, **overrides):
    launch_path = Path(__file__).parents[1] / 'launch/gazebo_demo.launch.py'
    spec = importlib.util.spec_from_file_location('gazebo_demo', launch_path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, '_find_world', lambda context: '/tmp/test.sdf')
    monkeypatch.setattr(module, 'get_package_share_directory',
                        lambda package: str(Path(__file__).parents[1]))
    context = LaunchContext()
    for action in module.generate_launch_description().entities:
        if isinstance(action, DeclareLaunchArgument):
            action.execute(context)
    assert set(overrides) <= set(context.launch_configurations)
    context.launch_configurations.update(overrides)
    nodes = [a for a in module._launch_setup(context) if isinstance(a, Node)]
    remaps = {}
    for node in nodes:
        rules = [(_text(context, a), _text(context, b))
                 for a, b in node._Node__remappings]
        remaps[node.node_executable] = rules
    return context, nodes, remaps


@pytest.mark.parametrize('perception', ['sim', 'lidar'])
def test_ekf_gets_the_seed_topic_and_fault_remap(monkeypatch, perception):
    context, nodes, remaps = _launch(
        monkeypatch, estimator='ekf', perception=perception, fault='odom_nan')
    (node,) = [n for n in nodes if n.node_package == 'lhr_state_estimation']
    assert node.node_executable == 'ekf_node_cpp'
    assert node._Node__node_name == 'ekf_node'
    params = evaluate_parameters(context, node._Node__parameters)[0]
    assert params['use_sim_time'] is True
    assert params['init_pose_topic'] == '/lhr/vehicle/odom_truth'
    assert remaps['ekf_node_cpp'] == [('/lhr/vehicle/odom', '/lhr/vehicle/odom_raw')]


@pytest.mark.parametrize('perception', ['sim', 'lidar'])
def test_truth_estimator_starts_no_ekf(monkeypatch, perception):
    _, nodes, _ = _launch(monkeypatch, estimator='truth', perception=perception)
    assert all(n.node_package != 'lhr_state_estimation' for n in nodes)


def test_no_fault_changes_nothing(monkeypatch):
    _, nodes, remaps = _launch(monkeypatch, estimator='ekf', perception='lidar')
    assert 'fault_injector' not in remaps
    assert all('_raw' not in b and '_actuated' not in b
               for rules in remaps.values() for _, b in rules)


@pytest.mark.parametrize('fault, estimator, owner, rule', [
    ('odom_nan', 'ekf', 'ekf_node_cpp',
     ('/lhr/vehicle/odom', '/lhr/vehicle/odom_raw')),
    ('odom_spike', 'truth', 'parameter_bridge',
     ('/lhr/vehicle/odom', '/lhr/vehicle/odom_raw')),
    ('lidar_drop', 'ekf', 'parameter_bridge',
     ('/lhr/lidar/points', '/lhr/lidar/points_raw')),
    ('lidar_blind', 'ekf', 'parameter_bridge',
     ('/lhr/lidar/points', '/lhr/lidar/points_raw')),
    ('lidar_old', 'ekf', 'parameter_bridge',
     ('/lhr/lidar/points', '/lhr/lidar/points_raw')),
    ('cmd_nan', 'ekf', 'pursuit_node_cpp',
     ('/lhr/vehicle/cmd', '/lhr/vehicle/cmd_raw')),
    ('steer_freeze', 'ekf', 'joint_cmd_adapter',
     ('/lhr/vehicle/cmd', '/lhr/vehicle/cmd_actuated')),
    ('imu_drop', 'ekf', 'parameter_bridge',
     ('/lhr/imu/data', '/lhr/imu/data_raw')),
    ('wheel_drop', 'ekf', 'inertial_sim',
     ('/lhr/sensor/wheel_speeds', '/lhr/sensor/wheel_speeds_raw')),
])
def test_topic_faults_splice_the_injector_in(monkeypatch, fault, estimator,
                                             owner, rule):
    context, nodes, remaps = _launch(
        monkeypatch, fault=fault, estimator=estimator, perception='lidar',
        fault_after_s='5', fault_duration_s='2')
    assert rule in remaps[owner]
    (inj,) = [n for n in nodes if n.node_executable == 'fault_injector']
    params = evaluate_parameters(context, inj._Node__parameters)[0]
    assert params['fault'] == fault
    assert params['fault_after_s'] == 5.0
    assert type(params['fault_after_s']) is float
    assert params['fault_duration_s'] == 2.0
    assert params['fault_min_speed_mps'] == 0.0
    assert params['fault_min_curvature'] == 0.0
    assert type(params['fault_min_speed_mps']) is float


@pytest.mark.parametrize('fault, estimator, plant', [
    ('ekf_kill', 'ekf', '/lhr/vehicle/odom_truth'),
    # Under truth the bridge's odometry is the plant, unless a fault
    # corrupts it: then the clean copy is the one it publishes as _raw.
    ('cmd_nan', 'truth', '/lhr/vehicle/odom'),
    ('odom_nan', 'truth', '/lhr/vehicle/odom_raw'),
])
def test_speed_gate_reaches_the_injector_on_the_plant_odometry(
        monkeypatch, fault, estimator, plant):
    context, nodes, remaps = _launch(
        monkeypatch, fault=fault, estimator=estimator, perception='lidar',
        fault_min_speed_mps='8', fault_min_curvature='1')
    assert ('/lhr/sim/plant_odom', plant) in remaps['fault_injector']
    (inj,) = [n for n in nodes if n.node_executable == 'fault_injector']
    params = evaluate_parameters(context, inj._Node__parameters)[0]
    assert params['fault_min_speed_mps'] == 8.0
    assert params['fault_min_curvature'] == 1.0
    assert type(params['fault_min_curvature']) is float
    assert type(params['fault_min_speed_mps']) is float


@pytest.mark.parametrize('fault', ['ekf_kill', 'mission_kill', 'planner_kill'])
def test_process_faults_need_no_rewiring(monkeypatch, fault):
    _, nodes, remaps = _launch(monkeypatch, fault=fault, estimator='ekf')
    assert 'fault_injector' in remaps
    assert all('_raw' not in b for rules in remaps.values() for _, b in rules)


@pytest.mark.parametrize('fault, package, node_name, track', [
    ('mission_kill', 'lhr_mission_manager', 'mission_manager', 'autocross'),
    ('ekf_kill', 'lhr_state_estimation', 'ekf_node', 'autocross'),
    ('planner_kill', 'lhr_track_builder', 'track_builder', 'autocross'),
    ('planner_kill', 'lhr_track_builder', 'track_builder', 'acceleration'),
    ('planner_kill', 'lhr_skidpad_planner', 'skidpad_planner', 'skidpad'),
])
def test_process_faults_find_the_launched_executable(
        monkeypatch, fault, package, node_name, track):
    _, nodes, _ = _launch(monkeypatch, fault=fault, estimator='ekf', track_style=track)
    (node,) = [n for n in nodes if n.node_package == package]
    # pkill -f searches the command line, including the executable path.
    command = (f'/ws/install/{package}/lib/{package}/{node.node_executable} '
               f'--ros-args -r __node:={node_name}')
    assert re.search(FAULTS[fault].process, command)


@pytest.mark.parametrize('fault, package, node_name', [
    ('detector_kill', 'lhr_lidar_cone_detector', 'lidar_cone_detector'),
    ('fusion_kill', 'lhr_camera_lidar_fusion', 'camera_lidar_fusion')])
def test_perception_faults_find_the_launched_executable(monkeypatch, fault, package, node_name):
    gate = {'perception': 'lidar', 'enable_stereo_camera': 'true',
            'enable_camera_lidar_fusion': 'true'}
    _, nodes, _ = _launch(monkeypatch, fault=fault, estimator='ekf', **gate)
    commands = [f'/ws/install/{n.node_package}/lib/{n.node_package}/{n.node_executable}'
                for n in nodes]
    assert [c for c in commands if re.search(FAULTS[fault].process, c)] == [
        f'/ws/install/{package}/lib/{package}/{node_name}_cpp']


def test_no_fusion_node_means_no_fusion_fault(monkeypatch):
    with pytest.raises(RuntimeError, match='enable_camera_lidar_fusion:=true'):
        _launch(monkeypatch, fault='fusion_kill', estimator='ekf', perception='lidar')


def test_unknown_fault_fails_the_launch(monkeypatch):
    with pytest.raises(RuntimeError):
        _launch(monkeypatch, fault='meteor')


@pytest.mark.parametrize('fault, estimator, perception', [
    ('ekf_kill', 'truth', 'lidar'),   # no ekf_node to kill
    ('lidar_drop', 'ekf', 'sim'),     # safety_node ignores the LiDAR
    ('lidar_blind', 'ekf', 'sim'),
    ('lidar_old', 'ekf', 'sim'),
    ('detector_kill', 'ekf', 'sim'),  # no detector to kill
    ('imu_drop', 'truth', 'lidar'),   # nothing reads the IMU, so it is not watched
    ('wheel_drop', 'truth', 'lidar'),  # no wheel speeds without the EKF
    ('phone_stop', 'ekf', 'lidar'),   # no phone in this launch
    ('phone_lost', 'ekf', 'lidar'),
    ('remote_stop', 'ekf', 'lidar'),  # only the FMU plant has a shutdown circuit
])
def test_fault_that_cannot_trip_fails_the_launch(monkeypatch, fault,
                                                 estimator, perception):
    with pytest.raises(RuntimeError, match='can only trip'):
        _launch(monkeypatch, fault=fault, estimator=estimator,
                perception=perception)
