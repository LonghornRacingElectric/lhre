"""safety_node's parity adapter, end to end on a recorded sim-time bag."""

import dataclasses
import math
from pathlib import Path
import struct

from ackermann_msgs.msg import AckermannDriveStamped
from lhr_cpp import bags, parity
from lhr_safety import parity as safety_parity
from lhr_safety.parity import lidar_sees, SafetyAdapter
from lhr_vehicle import load_vehicle
from nav_msgs.msg import Odometry
from nav_msgs.msg import Path as PathMsg
import pytest
from rosgraph_msgs.msg import Clock
from sensor_msgs.msg import Imu, JointState, PointCloud2, PointField
from std_msgs.msg import Header, String

MS = 1_000_000
# What the Python core gave on these runs before its removal (#382).
GOLDEN = Path(__file__).with_name('parity_golden.json')
# The numbers of vehicle/ on 2026-12-23. They are fixed here, so an edit of
# the vehicle does not change the golden.
VEHICLE = dataclasses.replace(
    load_vehicle(), wheelbase_m=1.5494, max_speed_mps=15.0, max_steer_rate_rad_s=10.0,
    max_steer_rad=0.55)


@pytest.fixture(autouse=True)
def _fixed_vehicle(monkeypatch):
    monkeypatch.setattr(safety_parity, 'load_vehicle', lambda: VEHICLE)


def _clock(ns):
    msg = Clock()
    msg.clock.sec, msg.clock.nanosec = divmod(ns, 1_000_000_000)
    return msg


def _odom(t):
    msg = Odometry()
    msg.pose.pose.position.x = 2.0 * t
    msg.pose.pose.position.y = 0.1 * t
    msg.twist.twist.linear.x = 2.0
    msg.twist.twist.angular.z = 0.05
    msg.pose.covariance[0] = msg.pose.covariance[7] = 0.01
    return msg


def _cone_map(t):
    msg = Header()
    msg.stamp.sec, msg.stamp.nanosec = divmod(int(t * 1e9), 1_000_000_000)
    return msg


def _cloud(t, returns=1000, distance=10.0):
    """Return a cloud with this many returns, and 1000 beams without one."""
    data = struct.pack('<3f', 0.0, distance, 0.0) * returns + bytes(12 * 1000)
    msg = PointCloud2(
        height=1, width=returns + 1000, point_step=12, row_step=len(data), data=data,
        fields=[PointField(name=name, offset=4 * i, datatype=PointField.FLOAT32, count=1)
                for i, name in enumerate('xyz')])
    msg.header.stamp.sec, msg.header.stamp.nanosec = divmod(int(t * 1e9), 1_000_000_000)
    return msg


def _imu():
    msg = Imu()
    msg.header.frame_id = 'base_link'
    msg.angular_velocity.z = 0.05
    return msg


def _wheels():
    return JointState(name=['fl', 'fr', 'rl', 'rr'], velocity=[10.0] * 4)


def _messages(odom_until_ms=None, cloud_age_s=0.0):
    """
    Return six seconds of a gate run's safety inputs.

    The car arms at 1.5 s and drives at 3.0 s; with ``odom_until_ms`` the
    odometry stops then, and each cloud is ``cloud_age_s`` old when it arrives.
    """
    messages = []
    for ms in range(1000, 7000, 10):
        ns, t = ms * MS, ms / 1000.0
        messages.append(('/clock', _clock(ns), ns))
        if ms % 20 == 0 and (odom_until_ms is None or ms < odom_until_ms):
            messages.append(('/lhr/vehicle/odom', _odom(t), ns))
        if ms % 20 == 0:
            messages.append(('/lhr/imu/data', _imu(), ns))
            messages.append(('/lhr/sensor/wheel_speeds', _wheels(), ns))
        if ms % 50 == 0:
            messages.append(('/lhr/vehicle/cmd', AckermannDriveStamped(), ns))
            # One message without a position, which the node ignores.
            steering = JointState(position=[] if ms == 2000 else [0.0])
            messages.append(('/lhr/vehicle/steering_measured', steering, ns))
        if ms % 200 == 0:
            messages.append(('/lhr/track/centerline', PathMsg(), ns))
        if ms % 100 == 0:
            messages.append(('/lhr/lidar/points', _cloud(t - cloud_age_s), ns))
            messages.append(('/lhr/track/centerline/cone_map', _cone_map(t - 0.05), ns))
            state = 'DRIVING' if ms >= 3000 else 'READY' if ms >= 1500 else 'IDLE'
            messages.append(('/lhr/mission/status', String(data=state), ns))
    return messages


def _run(params, bag):
    """Return a run's recording and its tick outputs."""
    recording = parity.record(SafetyAdapter(params), [bag], sim_time=True)
    return recording, recording.outputs()


@pytest.fixture
def healthy(tmp_path):
    path = tmp_path / 'healthy'
    bags.write_messages(path, _messages())
    return path


@pytest.fixture
def odom_dies(tmp_path):
    path = tmp_path / 'odom_dies'
    bags.write_messages(path, _messages(odom_until_ms=5000))
    return path


def test_a_healthy_run_gives_the_recorded_ticks(healthy):
    run, ticks = _run({}, healthy)
    assert not parity.check_golden(GOLDEN, 'healthy', ticks)
    # A tick every 50 ms of the bag's clock, after the first one.
    assert run.ticks == (6990 - 1000) // 50
    assert len(ticks) == run.ticks
    assert run.skipped == 1
    assert not any(t['emergency'] for t in ticks)
    assert ticks[-1]['status']['values'][-1] == ('mission_state', 'DRIVING')
    assert ticks[-1]['heartbeat'] > 0


def test_a_trip_gives_the_recorded_ticks(odom_dies):
    _, ticks = _run({}, odom_dies)
    assert not parity.check_golden(GOLDEN, 'trip', ticks)
    tripped = [t for t in ticks if t['newly_tripped']]
    assert [t['shown'] for t in tripped] == ['ODOM_STALE']
    # Latched to the end: no heartbeat, the emergency every tick.
    assert ticks[-1]['emergency'] and ticks[-1]['heartbeat'] is None


def test_a_core_that_drifts_fails_on_the_field(odom_dies, monkeypatch):
    # Compares even while the golden file is recorded.
    monkeypatch.delenv(parity.RECORD_GOLDEN, raising=False)
    _, ticks = _run({'odom_timeout_s': 0.35}, odom_dies)
    problems = parity.check_golden(GOLDEN, 'trip', ticks)
    assert {p[0].rpartition('.')[0] for p in problems} & {'emergency', 'newly_tripped', 'shown'}


def test_inputs_follow_the_monitor_flags_and_topics():
    everything = SafetyAdapter({})
    assert set(everything.inputs) == {
        'odom', 'cmd', 'path', 'steering', 'status', 'lidar', 'cone_map', 'imu', 'wheels'}
    assert everything.inputs['cone_map'] == '/lhr/track/centerline/cone_map'
    truth = SafetyAdapter({'lidar_topic': '/test/points', 'monitor_imu': False,
                           'monitor_wheels': False})
    assert truth.inputs['lidar'] == '/test/points'
    assert 'imu' not in truth.inputs and 'wheels' not in truth.inputs
    sim = SafetyAdapter({'monitor_lidar': False, 'monitor_perception': False})
    assert set(sim.inputs) == {'odom', 'cmd', 'path', 'steering', 'status', 'imu', 'wheels'}
    assert SafetyAdapter({'rate_hz': 30.0}).tick_period_ns == int(1.0 / 30.0 * 1e9)


def test_a_sensor_message_that_the_ekf_drops_does_not_reach_the_core():
    adapter = SafetyAdapter({})
    assert adapter.decode('imu', _imu()) == 0.05
    assert adapter.decode('wheels', _wheels()) is None
    no_frame, nan_gyro, nan_wheel = _imu(), _imu(), _wheels()
    no_frame.header.frame_id = ''
    nan_gyro.angular_velocity.z = math.nan
    nan_wheel.velocity[2] = math.nan
    for name, dropped in (('imu', no_frame), ('imu', nan_gyro), ('wheels', JointState()),
                          ('wheels', nan_wheel)):
        with pytest.raises(ValueError, match='EKF drops'):
            adapter.decode(name, dropped)


def test_a_cloud_gives_its_stamp_and_whether_it_sees():
    adapter = SafetyAdapter({})
    assert adapter.decode('lidar', _cloud(2.5)) == (2.5, True)
    assert adapter.decode('lidar', _cloud(2.5, returns=999)) == (2.5, False)
    assert not lidar_sees(PointCloud2())
    assert not lidar_sees(_cloud(0.0, distance=0.79))
    assert lidar_sees(_cloud(0.0, distance=0.81))
    assert not lidar_sees(_cloud(0.0, distance=20.1))
    for field, value in (('is_bigendian', True), ('row_step', 1), ('height', 2)):
        cloud = _cloud(0.0)
        setattr(cloud, field, value)
        assert not lidar_sees(cloud), field


@pytest.mark.parametrize('age, shown', [(0.45, 'NONE'), (0.55, 'LIDAR_STALE')])
def test_the_core_gets_the_age_of_a_cloud(tmp_path, age, shown):
    bags.write_messages(tmp_path / 'bag', _messages(cloud_age_s=age))
    _, ticks = _run({}, tmp_path / 'bag')
    assert ticks[-1]['shown'] == shown


def test_parameters_reach_the_core(healthy):
    # The car drives 2 m/s from where it armed, so a 5 m fence trips.
    _, ticks = _run({'geofence_radius_m': 5}, healthy)
    assert not parity.check_golden(GOLDEN, 'fence', ticks)
    assert [t['shown'] for t in ticks if t['newly_tripped']] == ['GEOFENCE']


def test_a_map_that_the_planner_does_not_get_trips(tmp_path):
    """The golden runs trip on other faults, so this shows that the stamp reaches the core."""
    assert SafetyAdapter({}).decode('cone_map', _cone_map(19.7)) == pytest.approx(19.7)
    # The planner has its last new map at 5 s, and the clouds go on to the end at 6.9 s.
    messages = [(topic, _cone_map(4.95) if topic.endswith('/cone_map') and ns > 5000 * MS else msg,
                 ns) for topic, msg, ns in _messages()]
    bags.write_messages(tmp_path / 'bag', messages)
    _, ticks = _run({}, tmp_path / 'bag')
    assert [t['shown'] for t in ticks if t['newly_tripped']] == ['PERCEPTION_STALE']
