"""mission_manager's parity adapter, end to end on recorded sim-time bags."""

import copy
import math
from operator import attrgetter
from pathlib import Path as FilePath

from geometry_msgs.msg import PoseStamped
from lhr_cpp import bags, parity
from lhr_mission_manager.parity import MissionAdapter
from nav_msgs.msg import Odometry, Path
import pytest
from rosgraph_msgs.msg import Clock
from std_msgs.msg import Bool, UInt32
from visualization_msgs.msg import Marker, MarkerArray

MS = 1_000_000
# What the C++ core gave when the brake request came in. Before that, the Python
# core's outputs from before its removal (#382).
GOLDEN = FilePath(__file__).with_name('parity_golden.json')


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
    return messages


def _skidpad():
    """Return a skidpad run: the layout once, the entry, four laps and 5 s of standstill."""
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
    for k in range(len(poses) + 600):
        ms = 500 + 10 * k
        ns = ms * MS
        messages.append(('/clock', _clock(ns), ns))
        if k == 5:
            messages.append(('/lhr/skidpad/layout', pose_msg, ns))
        if k % 10 == 0:
            messages.append(('/lhr/track/centerline', _path(), ns))
            messages.append(('/lhr/mission/emergency', Bool(data=False), ns))
        # The car waits at the first pose until DRIVING (1 s in), then drives.
        i = min(max(k - 100, 0), len(poses) - 1)
        x, y, yaw = poses[i]
        speed = 0.0 if i == len(poses) - 1 else 5.0
        mx, my = layout[0] + c * x - s * y, layout[1] + s * x + c * y
        messages.append(('/lhr/vehicle/odom', _odom(mx, my, yaw + layout[2], speed), ns))
    return messages


def _autocross():
    """
    Return an autocross run on a circle of 20 m radius, 126 m round.

    The centerline starts at 0.5 s and the car waits at its start, on its way
    at 5 m/s from 3 s. It brakes when it is 14 m past its start again.
    """
    messages = []
    driven, speed = 0.0, 0.0
    for ms in range(500, 40000, 20):
        ns = ms * MS
        messages.append(('/clock', _clock(ns), ns))
        if ms % 100 == 0:
            messages.append(('/lhr/track/centerline', _path(), ns))
            messages.append(('/lhr/mission/emergency', Bool(data=False), ns))
        if ms >= 3000:
            speed = 5.0 if driven < 40.0 * math.pi + 14.0 else max(0.0, speed - 0.04)
        driven += speed * 0.02
        a = driven / 20.0
        messages.append((
            '/lhr/vehicle/odom',
            _odom(20.0 * math.sin(a), 20.0 * (1.0 - math.cos(a)), a, speed), ns))
    return messages


def _cones(places):
    """Return a cone map as the detector sends it, with a marker that is no cone."""
    markers = [Marker(ns='cones', id=9, action=Marker.DELETE), Marker(ns='boundary')]
    for i, (x, y) in enumerate(places):
        marker = Marker(ns=('left_cones', 'right_cones', 'cones')[i % 3], id=i)
        marker.pose.position.x, marker.pose.position.y = x, y
        markers.append(marker)
    return MarkerArray(markers=markers)


def _run(adapter, bag):
    """Return a run's recording and its tick outputs alone."""
    recording = parity.record(adapter, [bag], sim_time=True)
    return recording, [step.output for step in recording.steps if step.source == 'tick']


ACCEL = {'mission': 'acceleration', 'require_safety_heartbeat': True, 'safety_settle_s': 2.0,
         'auto_go': True, 'ready_hold_sec': 2.0}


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


def test_an_acceleration_run_gives_the_recorded_ticks(accel):
    run, ticks = _run(MissionAdapter(ACCEL), accel)
    assert not parity.check_golden(GOLDEN, 'acceleration', run.outputs())
    # A tick every 100 ms of the bag's clock, after the first one.
    assert run.ticks == len(ticks) == (19990 - 500) // 100
    states = [t['state'] for t in ticks]
    assert states[0] == 'OFF' and states[-1] == 'FINISHED'
    assert 'READY' in states and 'DRIVING' in states
    # The brake request comes in DRIVING, 0.5 s before FINISHED, and stays.
    held = [t['hold_brake'] for t in ticks]
    assert held.index(True) == states.index('FINISHED') - 5 and all(held[held.index(True):])


def test_a_trip_gives_the_recorded_ticks(tripped):
    run, ticks = _run(MissionAdapter(ACCEL), tripped)
    assert not parity.check_golden(GOLDEN, 'trip', run.outputs())
    assert ticks[-1]['state'] == 'EMERGENCY' and not ticks[-1]['complete']
    assert not any(tick['hold_brake'] for tick in ticks)


@pytest.mark.parametrize('entry, silent_ms, states', [
    # Silent in READY, then back: the wait and the hold start again.
    ('silent_in_ready', (4000, 4500), ['OFF', 'READY', 'OFF', 'READY', 'DRIVING']),
    # Silent in DRIVING with no emergency, then back: no new drive.
    ('silent_in_driving', (8000, 8300), ['OFF', 'READY', 'DRIVING', 'EMERGENCY']),
])
def test_a_heartbeat_that_stops_gives_the_recorded_ticks(tmp_path, entry, silent_ms, states):
    bag = tmp_path / 'silent'
    bags.write_messages(bag, _acceleration(silent_ms=silent_ms))
    run, ticks = _run(MissionAdapter(ACCEL), bag)
    assert not parity.check_golden(GOLDEN, entry, run.outputs())
    seen = [tick['state'] for tick in ticks]
    assert [s for s, before in zip(seen, [None, *seen]) if s != before] == states


def test_a_skidpad_run_gives_the_recorded_ticks(skidpad):
    adapter = MissionAdapter({'mission': 'skidpad', 'auto_go': True, 'ready_hold_sec': 0.5})
    assert set(adapter.inputs) == {'emergency', 'centerline', 'odom', 'layout'}
    run, ticks = _run(adapter, skidpad)
    assert not parity.check_golden(GOLDEN, 'skidpad', run.outputs())
    assert ticks[-1]['laps'] == ['right', 'right', 'left', 'left']
    assert ticks[-1]['state'] == 'FINISHED'


def test_non_finite_odometry_gives_the_recorded_ticks(tmp_path):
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
    adapter = MissionAdapter({'mission': 'skidpad', 'auto_go': True, 'ready_hold_sec': 0.5})
    run, ticks = _run(adapter, bag)
    assert not parity.check_golden(GOLDEN, 'skidpad_bad_odom', run.outputs())
    assert ticks[-1]['laps'] == ['right', 'right', 'left', 'left']
    assert ticks[-1]['state'] == 'FINISHED'


def test_an_autocross_run_finishes_on_the_nodes_inputs(tmp_path):
    bag = tmp_path / 'autocross'
    bags.write_messages(bag, _autocross())
    run, ticks = _run(MissionAdapter({'auto_go': True, 'ready_hold_sec': 1.0}), bag)
    done = next(i for i, tick in enumerate(ticks) if tick['complete'])
    # The finish is 10 m ahead of the start, which is 10.5 m of the circle, and a
    # tick is 0.5 m of driving.
    assert ticks[done]['travel'] == pytest.approx(40.0 * math.pi + 10.8, abs=0.6)
    assert ticks[done]['turn'] == pytest.approx(ticks[done]['travel'] / 20.0, abs=1e-3)
    assert ticks[done]['state'] == 'DRIVING' and ticks[-1]['state'] == 'FINISHED'
    # The note goes with the pose that ended the lap.
    notes = [note for step in run.steps if step.source == 'odom' for note in step.output]
    assert [level for level, _ in notes] == ['info']
    assert notes[0][1].startswith('Autocross: crossed the finish after 136 m')


def test_the_cone_map_moves_the_finish_of_an_autocross_run(tmp_path):
    """The estimate jumps by 2.7 m in the lap, and the cones put the finish back."""
    # Cones at even distances on a circle look the same everywhere.
    circle = [(20.0 * math.sin(a), 20.0 * (1.0 - math.cos(a)), a)
              for a in (i * math.pi / 15 + 0.05 * math.sin(3.0 * i) for i in range(30))]
    world = [(x - y * math.sin(a), z + y * math.cos(a)) for x, z, a in circle for y in (-2, 2)]
    world += [(x, y) for x in (4.0, 6.0) for y in (-3.0, 4.0)]
    messages, driven = [], 0.0
    for topic, msg, ns in _autocross():
        if topic == '/lhr/vehicle/odom':
            driven += msg.twist.twist.linear.x * 0.02
            jump = -2.7 if driven > 30.0 else 0.0
            msg.pose.pose.position.x += jump
            if ns % (100 * MS) == 0:
                messages.append(('/lhr/sensor/cones_detected', _cones(
                    [(x + jump, y) for x, y in world]), ns - 1))
        messages.append((topic, msg, ns))
    bag = tmp_path / 'autocross_cones'
    bags.write_messages(bag, messages)
    run, ticks = _run(MissionAdapter({'auto_go': True, 'ready_hold_sec': 1.0}), bag)
    done = next(tick for tick in ticks if tick['complete'])
    # The finish of the odometry is 2.7 m farther.
    assert done['travel'] == pytest.approx(40.0 * math.pi + 10.8, abs=0.6)
    notes = [note for step in run.steps if step.source == 'cones' for note in step.output or []]
    assert notes == [('info', 'Autocross: found the cones of the start again. The pose drifted '
                      '3 m, so the finish moved')]


def test_a_core_that_drifts_fails_on_the_field(accel, monkeypatch):
    # Never write these outputs over the entry of the acceleration run.
    monkeypatch.delenv(parity.RECORD_GOLDEN, raising=False)
    drifted = {**ACCEL, 'ready_hold_sec': ACCEL['ready_hold_sec'] + 0.5}
    run, _ = _run(MissionAdapter(drifted), accel)
    problems = parity.check_golden(GOLDEN, 'acceleration', run.outputs())
    assert {'state.exact', 'state_num.sums'} <= {path for path, *_ in problems}


def test_inputs_follow_the_parameters():
    # Nothing from the sim's scorer.
    assert set(MissionAdapter({}).inputs) == {'emergency', 'centerline', 'odom', 'cones'}
    assert set(MissionAdapter({'keep_lapping': True}).inputs) == {
        'emergency', 'centerline', 'odom'}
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
    assert adapter.decode('cones', _cones([(1.0, 2.0)])) == [(1.0, 2.0)]
    assert adapter.decode('heartbeat', UInt32(data=9)) is None
    with pytest.raises(ValueError):
        adapter.decode('status', None)
