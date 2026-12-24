"""mission_manager's parity adapter, end to end on recorded sim-time bags."""

import copy
import dataclasses
import math
from operator import attrgetter

from geometry_msgs.msg import PoseStamped
from lhr_cpp import bags, parity
from lhr_mission_manager.parity import MissionAdapter
from nav_msgs.msg import Odometry, Path
import pytest
from rosgraph_msgs.msg import Clock
from std_msgs.msg import Bool, UInt32

MS = 1_000_000


def _clock(ns):
    msg = Clock()
    msg.clock.sec, msg.clock.nanosec = divmod(ns, 1_000_000_000)
    return msg


def _odom(x, y, yaw, speed):
    msg = Odometry()
    msg.pose.pose.position.x, msg.pose.pose.position.y = x, y
    msg.pose.pose.orientation.z = math.sin(yaw / 2.0)
    msg.pose.pose.orientation.w = math.cos(yaw / 2.0)
    msg.twist.twist.linear.x = speed
    return msg


def _path():
    return Path(poses=[PoseStamped()])


def _acceleration(trip_ms=None, reset_ms=None, silent_ms=None):
    """
    Return an acceleration run's mission inputs, with the safety heartbeat.

    The heartbeat starts at 1 s and the centerline at 1.5 s, so the car is
    READY at 3 s and DRIVING at 5 s. It drives off at 10 m/s from x = -2 at
    6 s, crosses the finish at x = 73.3 and brakes from x = 80. With
    ``trip_ms`` the heartbeat stops then and the emergency arrives every
    50 ms. With ``silent_ms`` only the heartbeat stops, from the first time to
    the second, as when safety_node dies or hangs.
    """
    messages = []
    x, speed = -2.0, 0.0
    for ms in range(500, 20000, 10):
        ns = ms * MS
        messages.append(('/clock', _clock(ns), ns))
        silent = silent_ms is not None and silent_ms[0] <= ms < silent_ms[1]
        if ms >= 1000 and ms % 50 == 0 and (trip_ms is None or ms < trip_ms) and not silent:
            messages.append(('/lhr/safety/heartbeat', UInt32(data=ms // 50), ns))
        if ms % 50 == 0:
            # A bag write needs a message to have the topic, as a gate bag
            # has it from safety_node's publisher; false changes nothing.
            tripped = trip_ms is not None and ms >= trip_ms
            messages.append(('/lhr/mission/emergency', Bool(data=tripped), ns))
        if ms >= 1500 and ms % 100 == 0:
            messages.append(('/lhr/track/centerline', _path(), ns))
        if ms % 20 == 0:
            if ms >= 6000 and x < 80.0:
                speed = 10.0
            elif x >= 80.0:
                speed = max(0.0, speed - 0.4)
            x += speed * 0.02
            messages.append(('/lhr/vehicle/odom', _odom(x, 0.01 * x, 0.01, speed), ns))
        if ms % 100 == 0:
            messages.append(('/lhr/metrics/lap_complete', Bool(data=False), ns))
    return messages


def _skidpad():
    """Return a skidpad run: the layout once, then the entry and four laps."""
    layout = (12.0, -40.0, 2.2)
    c, s = math.cos(layout[2]), math.sin(layout[2])
    poses = [(0.0, y, math.pi / 2) for y in (-3.0, -1.0, -0.1, 0.1, 1.0)]
    for sign in (1, 1, -1, -1):
        for i in range(1, 121):
            a = 2 * math.pi * i / 120 + 0.02
            poses.append((sign * (9.125 - 9.125 * math.cos(a)), 9.125 * math.sin(a),
                          math.pi / 2 - sign * a))
    poses += [(0.0, 2.0 + 0.5 * i, math.pi / 2) for i in range(10)]
    messages = []
    pose_msg = PoseStamped()
    pose_msg.pose.position.x, pose_msg.pose.position.y = layout[:2]
    pose_msg.pose.orientation.z = math.sin(layout[2] / 2)
    pose_msg.pose.orientation.w = math.cos(layout[2] / 2)
    for k in range(len(poses) + 300):
        ms = 500 + 10 * k
        ns = ms * MS
        messages.append(('/clock', _clock(ns), ns))
        if k == 5:
            messages.append(('/lhr/skidpad/layout', pose_msg, ns))
        if k % 10 == 0:
            messages.append(('/lhr/track/centerline', _path(), ns))
            messages.append(('/lhr/mission/emergency', Bool(data=False), ns))
            messages.append(('/lhr/metrics/lap_complete', Bool(data=False), ns))
        # The car waits at the first pose until DRIVING (1 s in), then drives.
        i = min(max(k - 100, 0), len(poses) - 1)
        x, y, yaw = poses[i]
        speed = 0.2 if i == len(poses) - 1 else 5.0
        mx, my = layout[0] + c * x - s * y, layout[1] + s * x + c * y
        messages.append(('/lhr/vehicle/odom', _odom(mx, my, yaw + layout[2], speed), ns))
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
            python.feed(name, adapter.decode(name, msg), stamp)
    return out


ACCEL = {'mission': 'acceleration', 'require_safety_heartbeat': True, 'safety_settle_s': 2.0,
         'ready_hold_sec': 2.0}


@pytest.fixture
def accel(tmp_path):
    path = tmp_path / 'accel'
    bags.write_messages(path, _acceleration())
    return path


@pytest.fixture
def tripped(tmp_path):
    path = tmp_path / 'tripped'
    bags.write_messages(path, _acceleration(trip_ms=6000))
    return path


@pytest.fixture
def skidpad(tmp_path):
    path = tmp_path / 'skidpad'
    bags.write_messages(path, _skidpad())
    return path


def test_both_cores_agree_on_every_tick_of_an_acceleration_run(accel):
    adapter = MissionAdapter(ACCEL)
    report = parity.run(adapter, [accel], sim_time=True)
    assert report.passed, report.summary()
    # A tick every 100 ms of the bag's clock, after the first one.
    assert report.ticks == (19990 - 500) // 100
    states = [t['state'] for t in _ticks(adapter, accel)]
    assert states[0] == 'OFF' and states[-1] == 'FINISHED'
    assert 'READY' in states and 'DRIVING' in states


def test_both_cores_agree_through_a_trip(tripped):
    adapter = MissionAdapter(ACCEL)
    report = parity.run(adapter, [tripped], sim_time=True)
    assert report.passed, report.summary()
    ticks = _ticks(adapter, tripped)
    assert ticks[-1]['state'] == 'EMERGENCY' and not ticks[-1]['complete']


@pytest.mark.parametrize('silent_ms, states', [
    # Silent in READY, then back: the wait and the hold start again.
    ((4000, 4500), ['OFF', 'READY', 'OFF', 'READY', 'DRIVING']),
    # Silent in DRIVING with no emergency, then back: no new drive.
    ((8000, 8300), ['OFF', 'READY', 'DRIVING', 'EMERGENCY']),
])
def test_both_cores_agree_when_only_the_heartbeat_stops(tmp_path, silent_ms, states):
    bag = tmp_path / 'silent'
    bags.write_messages(bag, _acceleration(silent_ms=silent_ms))
    adapter = MissionAdapter(ACCEL)
    report = parity.run(adapter, [bag], sim_time=True)
    assert report.passed, report.summary()
    seen = [t['state'] for t in _ticks(adapter, bag)]
    assert [s for s, before in zip(seen, [None, *seen]) if s != before] == states


def test_both_cores_agree_on_a_skidpad_run(skidpad):
    adapter = MissionAdapter({'mission': 'skidpad', 'ready_hold_sec': 0.5})
    assert set(adapter.inputs) == {'emergency', 'centerline', 'odom', 'lap_complete', 'layout'}
    report = parity.run(adapter, [skidpad], sim_time=True)
    assert report.passed, report.summary()
    ticks = _ticks(adapter, skidpad)
    assert ticks[-1]['laps'] == ['right', 'right', 'left', 'left']
    assert ticks[-1]['state'] == 'FINISHED'


def test_both_cores_agree_with_non_finite_odometry(tmp_path):
    """Every 7th sample is bad, one field at a time. The laps are the clean run's."""
    messages = _skidpad()
    fields = [('pose.pose.position', 'x'), ('pose.pose.position', 'y'),
              ('pose.pose.orientation', 'z'), ('twist.twist.linear', 'x')]
    seen = bad = 0
    mixed = []
    for topic, msg, stamp in messages:
        mixed.append((topic, msg, stamp))
        if topic != '/lhr/vehicle/odom':
            continue
        seen += 1
        if seen % 7 == 0:
            broken = copy.deepcopy(msg)
            path, name = fields[bad % len(fields)]
            setattr(attrgetter(path)(broken), name, (math.nan, math.inf, -math.inf)[bad % 3])
            mixed.append((topic, broken, stamp + 1))
            bad += 1
    assert bad > 100
    bag = tmp_path / 'mixed'
    bags.write_messages(bag, mixed)
    adapter = MissionAdapter({'mission': 'skidpad', 'ready_hold_sec': 0.5})
    report = parity.run(adapter, [bag], sim_time=True)
    assert report.passed, report.summary()
    ticks = _ticks(adapter, bag)
    assert ticks[-1]['laps'] == ['right', 'right', 'left', 'left']
    assert ticks[-1]['state'] == 'FINISHED'


def test_a_core_that_drifts_fails_on_the_field(accel):
    class Drifted(MissionAdapter):
        def cpp(self):
            honest = self.config
            self.config = dataclasses.replace(honest, ready_hold_sec=honest.ready_hold_sec + 0.5)
            try:
                return super().cpp()
            finally:
                self.config = honest

    report = parity.run(Drifted(ACCEL), [accel], sim_time=True)
    assert not report.passed
    assert {p['path'] for p in report.problems} & {'state', 'state_num', 'notes'}


def test_inputs_follow_the_parameters():
    assert set(MissionAdapter({}).inputs) == {
        'emergency', 'centerline', 'odom', 'lap_complete'}
    assert MissionAdapter({'require_safety_heartbeat': True}).inputs['heartbeat'] == (
        '/lhr/safety/heartbeat')
    assert MissionAdapter({'mission': 'skidpad'}).inputs['layout'] == '/lhr/skidpad/layout'
    assert MissionAdapter({}).tick_period_ns == 100_000_000
    assert MissionAdapter({'status_hz': 30.0}).tick_period_ns == int(1.0 / 30.0 * 1e9)


def test_decode_reads_what_the_node_reads():
    adapter = MissionAdapter({})
    odom = _odom(1.0, 2.0, 0.5, 3.0)
    odom.twist.twist.linear.y = 4.0
    assert adapter.decode('odom', odom) == (
        1.0, 2.0, 0.0, 0.0, math.sin(0.25), math.cos(0.25), 3.0, 4.0)
    assert adapter.decode('centerline', Path(poses=[PoseStamped()] * 3)) == 3
    assert adapter.decode('emergency', Bool(data=True)) is True
    assert adapter.decode('heartbeat', UInt32(data=9)) is None
    with pytest.raises(ValueError):
        adapter.decode('status', None)
