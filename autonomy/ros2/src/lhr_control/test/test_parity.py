"""pure_pursuit's parity adapter on a sim-time bag and on random inputs, against golden outputs."""

import math
from pathlib import Path
import random

from geometry_msgs.msg import PoseStamped
from lhr_control.parity import PursuitAdapter
import lhr_control_core
from lhr_cpp import bags, parity
from nav_msgs.msg import Odometry, Path as PathMessage
from rosgraph_msgs.msg import Clock
from std_msgs.msg import Bool, String

MS = 1_000_000
# The Python core gave the first entries, before its removal (#382). The C++
# core gave each entry again that a later change of the command changed: the
# speed in corners and near the end of an open path, the steering limit (#617),
# and the first 3 s of DRIVING (#608).
GOLDEN = Path(__file__).with_name('parity_golden.json')
# The numbers of vehicle/ on 2026-12-23. They are fixed here, so an edit of
# the vehicle does not change the golden.
VEHICLE = {'wheelbase': 1.5494, 'max_steer': 0.55}
BAG_PARAMS = {**VEHICLE, 'closed_path': False, 'wait_for_mission': True, 'v_max': 6.0}
TOLERANCES = Path(__file__).resolve().parents[1] / 'config' / 'pursuit_parity_tolerances.yaml'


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


def _path(points):
    msg = PathMessage()
    for x, y in points:
        pose = PoseStamped()
        pose.pose.position.x, pose.pose.position.y = x, y
        msg.poses.append(pose)
    return msg


def _track(s):
    """Return the point s metres along a straight that bends left into a 12 m radius arc."""
    if s < 20.0:
        return (s, 0.0)
    a = (s - 20.0) / 12.0
    return (20.0 + 12.0 * math.sin(a), 12.0 * (1.0 - math.cos(a)))


def _drive(params):
    """
    Return a closed-loop run on the core as bag messages.

    The mission is OFF for 1 s, then DRIVING. The car stands still for the
    first 3 s of DRIVING. The path is a 15 m forward prefix of the track,
    sampled every metre, at 10 Hz. A kinematic car follows the commands at
    50 Hz odometry. Completion arrives at 12 s, so the run ends braking, and
    the path stops at 12.5 s, so it ends stale.
    """
    adapter = PursuitAdapter(params)
    core = adapter.core()
    wheelbase = adapter.values['wheelbase']
    messages, x, y, yaw, s_car, speed, steer = [], 0.0, 0.0, 0.0, 0.0, 0.0, 0.0
    next_tick = None
    for ms in range(0, 14000, 10):
        ns = 10_000 * MS + ms * MS
        messages.append(('/clock', _clock(ns), ns))
        next_tick = ns + adapter.tick_period_ns if next_tick is None else next_tick
        while next_tick <= ns:
            out = core.tick(next_tick)
            if out is not None:
                speed, steer = out['cmd']['speed'], out['cmd']['steering_angle']
            next_tick += adapter.tick_period_ns
        if ms % 100 == 0:
            status = 'OFF' if ms < 1000 else 'DRIVING'
            messages.append(('/lhr/mission/status', String(data=status), ns))
            messages.append(('/lhr/mission/complete', Bool(data=ms >= 12000), ns))
            core.feed('status', status, ns)
            core.feed('complete', ms >= 12000, ns)
            if ms < 12500:
                start = math.floor(s_car)
                points = [_track(float(start + k)) for k in range(16)]
                messages.append(('/lhr/track/centerline', _path(points), ns))
                core.feed('centerline', points, ns)
        if ms % 20 == 0:
            x += speed * 0.02 * math.cos(yaw)
            y += speed * 0.02 * math.sin(yaw)
            yaw += speed * 0.02 * math.tan(steer) / wheelbase
            s_car += speed * 0.02
            messages.append(('/lhr/vehicle/odom', _odom(x, y, yaw, speed), ns))
            half = yaw / 2.0
            core.feed('odom', (x, y, 0.0, 0.0, math.sin(half), math.cos(half), speed), ns)
    return messages, s_car


def _replay(params, messages, bag):
    """Replay the messages as a sim-time bag; return the recording and the golden's problems."""
    bags.write_messages(bag, messages)
    recording = parity.record(PursuitAdapter(params), [bag], sim_time=True)
    problems = parity.check_golden(
        GOLDEN, 'closed_loop', recording.outputs(), parity.Tolerances.from_yaml(TOLERANCES))
    return recording, problems


def test_parity_on_a_closed_loop_sim_time_bag(tmp_path):
    messages, travelled = _drive(BAG_PARAMS)
    assert travelled > 15.0, 'the synthetic car barely moved'
    run, problems = _replay(BAG_PARAMS, messages, tmp_path / 'pursuit')
    assert not problems
    clocks = sum(1 for topic, _, _ in messages if topic == '/clock')
    assert run.messages == len(messages) - clocks
    assert run.skipped == 0
    # A 20 Hz timer over 14 s, every tick answered: stopped, driving, braking or stale.
    assert run.ticks == len(run.outputs()) == 279


def test_a_core_that_drifts_fails_on_the_field(tmp_path, monkeypatch):
    # Never write these outputs over the entry of the closed-loop run.
    monkeypatch.delenv(parity.RECORD_GOLDEN, raising=False)
    messages, _ = _drive(BAG_PARAMS)
    _, problems = _replay({**BAG_PARAMS, 'wheelbase': 1.5495}, messages, tmp_path / 'pursuit')
    # The wheelbase changes the steering angle and nothing else.
    assert {path for path, *_ in problems} == {'cmd.steering_angle.sums'}


def test_a_recording_of_a_dead_mission_manager_stops():
    """The core gets the time of each state, as in the node (#678)."""
    core = PursuitAdapter({**BAG_PARAMS, 'path_timeout_sec': 100.0}).core()
    core.feed('centerline', [(float(x), 0.0) for x in range(60)], 0)
    core.feed('odom', (0.0, 0.0, 0.0, 0.0, 0.0, 1.0), 0)
    for tick in range(80):
        if tick % 2 == 0:
            core.feed('status', 'DRIVING', 50 * tick * MS)
        core.tick(50 * tick * MS)
    last = 78 * 50 * MS
    assert core.tick(last + 600 * MS)['cmd']['speed'] > 0.5
    assert core.tick(last + 650 * MS)['cmd']['speed'] == 0.0


def test_decoding_reads_every_input():
    adapter = PursuitAdapter({})
    assert adapter.tick_period_ns == 50_000_000
    assert adapter.decode('centerline', _path([(1.0, 2.0), (3.0, -4.0)])) == [
        (1.0, 2.0), (3.0, -4.0)]
    msg = _odom(1.5, -2.5, 0.0, 3.5)
    q = msg.pose.pose.orientation
    q.x, q.y, q.z, q.w = 0.1, 0.2, 0.3, 0.9
    assert adapter.decode('odom', msg) == (1.5, -2.5, 0.1, 0.2, 0.3, 0.9, 3.5)
    assert adapter.decode('status', String(data='DRIVING')) == 'DRIVING'
    assert adapter.decode('complete', Bool(data=True)) is True


def _random_path(rng):
    kind = rng.choice(['circle', 'arc', 'line', 'random', 'empty', 'short'])
    n = rng.randint(3, 120)
    if kind == 'empty':
        return []
    if kind == 'short':
        return [(rng.uniform(-5, 5), rng.uniform(-5, 5)) for _ in range(rng.randint(1, 3))]
    if kind == 'random':
        return [(rng.uniform(-30, 30), rng.uniform(-30, 30)) for _ in range(n)]
    cx, cy, r = rng.uniform(-20, 20), rng.uniform(-20, 20), rng.uniform(0.5, 40)
    if kind == 'line':
        h = rng.uniform(-math.pi, math.pi)
        return [(cx + k * 0.7 * math.cos(h), cy + k * 0.7 * math.sin(h)) for k in range(n)]
    span = 2 * math.pi if kind == 'circle' else rng.uniform(0.2, 4)
    d = rng.choice([-1, 1])
    return [(cx + r * math.cos(d * span * k / n), cy + r * math.sin(d * span * k / n))
            for k in range(n)]


def _random_params(rng):
    params = {}
    for name, chance, value in (
            ('closed_path', 0.5, lambda: False),
            ('wait_for_mission', 0.3, lambda: True),
            ('curvature_window', 0.3, lambda: rng.randint(-3, 130)),
            ('lookahead_dist', 0.3, lambda: rng.uniform(2.0, 8.0)),
            ('path_timeout_sec', 0.3, lambda: rng.uniform(0.05, 1.0)),
            ('kappa_eps', 0.2, lambda: rng.uniform(1e-4, 0.1))):
        if rng.random() < chance:
            params[name] = value()
    return params


def _tick(replay, stamp):
    """Tick once. The golden also gets the ticks that send nothing."""
    output = replay.tick(stamp)
    return output, {'answered': output is not None, **(output or {})}


def _send_status(rng, names, replay, stamp, last):
    """
    Send a random state, and skip the 3 s in which the car stands still after it.

    A new state comes after 0.8 s on average. With the 3 s, almost no tick would
    follow the path. test_start_hold.cpp and the closed-loop run test the 3 s.
    The state also has no time, because with one it would be too old after 0.6 s.
    test_mission_timeout.cpp tests that.
    """
    status = rng.choice(names)
    replay.core.mission_status(status)
    if status == 'DRIVING' != last:
        replay.tick(stamp - 3_000 * MS)
    return status


def _check_blocks(name, ticks_by_seed, seeds_per_block):
    """Compare each block of seeds with its own golden entry."""
    for first in range(0, len(ticks_by_seed), seeds_per_block):
        block = ticks_by_seed[first:first + seeds_per_block]
        entry = f'{name}_{first:03}'
        problems = parity.check_golden(GOLDEN, entry, [tick for ticks in block for tick in ticks])
        assert not problems, f'{entry}: {problems[:3]}'


def test_random_inputs_give_the_recorded_ticks():
    """Every tick of 300 random runs, stops and stale paths included."""
    outputs = 0
    ticks_by_seed = []
    for seed in range(300):
        rng = random.Random(seed)
        replay = PursuitAdapter({**VEHICLE, **_random_params(rng)}).core()
        ticks_by_seed.append([])
        stamp = 1_000_000_000
        status = ''
        for _ in range(400):
            stamp += rng.randint(1, 80 * MS)
            event = rng.random()
            if event < 0.08:
                feed = ('centerline', _random_path(rng))
            elif event < 0.4:
                yaw = rng.uniform(-4.0, 4.0)
                tilt = (rng.uniform(-0.2, 0.2), rng.uniform(-0.2, 0.2)) if rng.random() < 0.2 \
                    else (0.0, 0.0)
                feed = ('odom', (rng.uniform(-30, 30), rng.uniform(-30, 30), *tilt,
                                 math.sin(yaw / 2.0), math.cos(yaw / 2.0)))
            elif event < 0.45:
                status = _send_status(
                    rng, ['', 'DRIVING', 'DRIVING', 'READY', 'FINISHED'], replay, stamp, status)
                continue
            elif event < 0.48:
                feed = ('complete', rng.random() < 0.3)
            else:
                output, tick = _tick(replay, stamp)
                ticks_by_seed[-1].append(tick)
                outputs += output is not None
                continue
            replay.feed(*feed, stamp)
    assert outputs > 20_000
    _check_blocks('random', ticks_by_seed, 20)


def _spoil(rng, values):
    """Return the values with one of them made NaN or infinite."""
    values = list(values)
    values[rng.randrange(len(values))] = rng.choice([math.nan, math.inf, -math.inf])
    return tuple(values)


def test_non_finite_inputs_give_the_recorded_ticks():
    """The core sends nothing on the recorded ticks, and no target from a bad input (#554)."""
    refused = stops = 0
    ticks_by_seed = []
    for seed in range(100):
        rng = random.Random(554_000 + seed)
        replay = PursuitAdapter({**VEHICLE, **_random_params(rng)}).core()
        ticks_by_seed.append([])
        stamp = 1_000_000_000
        bad_pose = bad_path = False
        status = ''
        for _ in range(300):
            stamp += rng.randint(1, 80 * MS)
            event = rng.random()
            if event < 0.1:
                path = _random_path(rng)
                bad_path = bool(path) and rng.random() < 0.4
                if bad_path:
                    index = rng.randrange(len(path))
                    path[index] = _spoil(rng, path[index])
                feed = ('centerline', path)
            elif event < 0.4:
                yaw = rng.uniform(-4.0, 4.0)
                pose = (rng.uniform(-30, 30), rng.uniform(-30, 30), 0.0, 0.0,
                        math.sin(yaw / 2.0), math.cos(yaw / 2.0))
                bad_pose = rng.random() < 0.3
                feed = ('odom', _spoil(rng, pose) if bad_pose else pose)
            elif event < 0.45:
                status = _send_status(
                    rng, ['', 'DRIVING', 'DRIVING', 'READY'], replay, stamp, status)
                continue
            elif event < 0.48:
                feed = ('complete', rng.random() < 0.3)
            else:
                output, tick = _tick(replay, stamp)
                ticks_by_seed[-1].append(tick)
                if bad_pose or bad_path:
                    # Only a stop that reads neither input can go out.
                    assert output is None or 'lookahead' not in output, f'seed {seed}'
                    refused += output is None
                    stops += output is not None
                continue
            replay.feed(*feed, stamp)
    assert refused > 2_000
    assert stops > 500
    _check_blocks('non_finite', ticks_by_seed, 10)


def test_remaining_distance_gives_the_recorded_distances():
    """Random turns, sharp and flat, with repeated points and one-point paths (#617)."""
    rng = random.Random(617)
    outputs = []
    for _ in range(20_000):
        path = [(rng.uniform(-20., 20.), rng.uniform(-20., 20.))]
        for _ in range(rng.randrange(8)):
            x, y = path[-1]
            path.append(rng.choice([
                (x, y), (x + rng.uniform(0., 4.), y),
                (x + rng.gauss(0., 2.), y + rng.gauss(0., 2.))]))
        x, y = rng.choice(path)
        x, y = x + rng.gauss(0., 1.), y + rng.gauss(0., 1.)
        closest = lhr_control_core.closest_index(path, x, y)
        outputs.append({'closest': closest, 'remaining': lhr_control_core.remaining_distance(
            path, closest, x, y)})
    assert not parity.check_golden(GOLDEN, 'remaining_distance', outputs)
