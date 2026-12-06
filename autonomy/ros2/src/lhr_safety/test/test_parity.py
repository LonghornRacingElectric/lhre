"""safety_node's parity adapter, end to end on a recorded sim-time bag."""

import dataclasses

from ackermann_msgs.msg import AckermannDriveStamped
from lhr_cpp import bags, parity
from lhr_safety.parity import newest_cone_stamp, SafetyAdapter
from nav_msgs.msg import Odometry
import pytest
from rosgraph_msgs.msg import Clock
from sensor_msgs.msg import Imu, JointState, PointCloud2
from std_msgs.msg import String
from visualization_msgs.msg import Marker, MarkerArray

MS = 1_000_000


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


def _cones(t):
    marker = Marker(action=Marker.ADD)
    marker.header.stamp.sec, marker.header.stamp.nanosec = divmod(int(t * 1e9), 1_000_000_000)
    return MarkerArray(markers=[Marker(action=Marker.DELETEALL), marker])


def _imu():
    msg = Imu()
    msg.angular_velocity.z = 0.05
    return msg


def _messages(odom_until_ms=None):
    """
    Return six seconds of a gate run's safety inputs.

    The car arms at 1.5 s and drives at 3.0 s; with ``odom_until_ms`` the
    odometry stops then.
    """
    messages = []
    for ms in range(1000, 7000, 10):
        ns, t = ms * MS, ms / 1000.0
        messages.append(('/clock', _clock(ns), ns))
        if ms % 20 == 0 and (odom_until_ms is None or ms < odom_until_ms):
            messages.append(('/lhr/vehicle/odom', _odom(t), ns))
        if ms % 20 == 0:
            messages.append(('/lhr/imu/data', _imu(), ns))
            messages.append(('/lhr/sensor/wheel_speeds', JointState(), ns))
        if ms % 50 == 0:
            messages.append(('/lhr/vehicle/cmd', AckermannDriveStamped(), ns))
            # One message without a position, which both nodes ignore.
            steering = JointState(position=[] if ms == 2000 else [0.0])
            messages.append(('/lhr/vehicle/steering_measured', steering, ns))
        if ms % 100 == 0:
            messages.append(('/lhr/lidar/points', PointCloud2(), ns))
            messages.append(('/lhr/sensor/cones_detected', _cones(t - 0.05), ns))
            state = 'DRIVING' if ms >= 3000 else 'READY' if ms >= 1500 else 'IDLE'
            messages.append(('/lhr/mission/status', String(data=state), ns))
    return messages


def _ticks(adapter, bag):
    """Return the Python core's tick outputs, to check what the run went through."""
    python = adapter.python()
    out = []
    for step in parity.replay_events(adapter, bag, sim_time=True):
        if step[0] == 'tick':
            out.append(python.tick(step[1]))
        else:
            _, name, msg, stamp = step
            try:
                python.feed(name, adapter.decode(name, msg), stamp)
            except ValueError:
                pass
    return out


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


def test_both_cores_agree_on_every_tick_of_a_healthy_run(healthy):
    adapter = SafetyAdapter({})
    report = parity.run(adapter, [healthy], sim_time=True)
    assert report.passed, report.summary()
    # A tick every 50 ms of the bag's clock, after the first one.
    assert report.ticks == (6990 - 1000) // 50
    assert report.outputs == report.ticks
    assert report.skipped == 1
    ticks = _ticks(adapter, healthy)
    assert not any(t['emergency'] for t in ticks)
    assert ticks[-1]['status']['values'][-1] == ('mission_state', 'DRIVING')
    assert ticks[-1]['heartbeat'] > 0


def test_both_cores_agree_through_a_trip(odom_dies):
    adapter = SafetyAdapter({})
    report = parity.run(adapter, [odom_dies], sim_time=True)
    assert report.passed, report.summary()
    ticks = _ticks(adapter, odom_dies)
    tripped = [t for t in ticks if t['newly_tripped']]
    assert [t['shown'] for t in tripped] == ['ODOM_STALE']
    # Latched to the end: no heartbeat, the emergency every tick.
    assert ticks[-1]['emergency'] and ticks[-1]['heartbeat'] is None


def test_a_core_that_drifts_fails_on_the_field(odom_dies):
    class Drifted(SafetyAdapter):
        def cpp(self):
            honest = self.config
            self.config = dataclasses.replace(honest, odom_timeout_s=honest.odom_timeout_s + 0.1)
            try:
                return super().cpp()
            finally:
                self.config = honest

    report = parity.run(Drifted({}), [odom_dies], sim_time=True)
    assert not report.passed
    assert {p['path'] for p in report.problems} & {'emergency', 'newly_tripped', 'shown'}


def test_inputs_follow_the_monitor_flags_and_topics():
    everything = SafetyAdapter({})
    assert set(everything.inputs) == {
        'odom', 'cmd', 'steering', 'status', 'lidar', 'cones', 'imu', 'wheels'}
    fused = SafetyAdapter({'cone_topic': '/lhr/perception/cones_classified',
                           'monitor_imu': False, 'monitor_wheels': False})
    assert fused.inputs['cones'] == '/lhr/perception/cones_classified'
    assert 'imu' not in fused.inputs and 'wheels' not in fused.inputs
    sim = SafetyAdapter({'monitor_lidar': False, 'monitor_perception': False})
    assert set(sim.inputs) == {'odom', 'cmd', 'steering', 'status', 'imu', 'wheels'}
    assert SafetyAdapter({'rate_hz': 30.0}).tick_period_ns == int(1.0 / 30.0 * 1e9)


def test_parameters_reach_both_cores(healthy):
    # The car drives 2 m/s from where it armed, so a 5 m fence trips; both
    # cores agreeing on that tick means both got the parameter.
    adapter = SafetyAdapter({'geofence_radius_m': 5})
    report = parity.run(adapter, [healthy], sim_time=True)
    assert report.passed, report.summary()
    tripped = [t['shown'] for t in _ticks(adapter, healthy) if t['newly_tripped']]
    assert tripped == ['GEOFENCE']


def test_cone_map_stamp_is_the_newest_add():
    def marker(sec, nanosec, action=Marker.ADD):
        m = Marker(action=action)
        m.header.stamp.sec, m.header.stamp.nanosec = sec, nanosec
        return m
    snapshot = MarkerArray(markers=[
        marker(30, 0, Marker.DELETEALL), marker(19, 500_000_000), marker(19, 700_000_000)])
    assert newest_cone_stamp(snapshot) == pytest.approx(19.7)
    assert newest_cone_stamp(MarkerArray(markers=[marker(21, 0, Marker.DELETE)])) is None
