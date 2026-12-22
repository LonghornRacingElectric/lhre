"""pursuit_node's parity adapter, end to end on a sim-time bag, and on random inputs."""

import math
from pathlib import Path
import random

from geometry_msgs.msg import PoseStamped
from lhr_control.parity import PursuitAdapter
from lhr_cpp import bags, parity
from nav_msgs.msg import Odometry, Path as PathMessage
from rosgraph_msgs.msg import Clock
from std_msgs.msg import Bool, String

MS = 1_000_000
TOLERANCES = Path(__file__).resolve().parents[1] / 'config' / 'pursuit_parity_tolerances.yaml'


def _clock(ns):
    msg = Clock()
    msg.clock.sec, msg.clock.nanosec = divmod(ns, 1_000_000_000)
    return msg


def _odom(x, y, yaw):
    msg = Odometry()
    msg.pose.pose.position.x, msg.pose.pose.position.y = x, y
    msg.pose.pose.orientation.z = math.sin(yaw / 2.0)
    msg.pose.pose.orientation.w = math.cos(yaw / 2.0)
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
    Return a closed-loop run on the Python core as bag messages.

    The mission is OFF for 1 s, then DRIVING. The path is a 15 m forward
    prefix of the track, sampled every metre, at 10 Hz. A kinematic car
    follows the commands at 50 Hz odometry. Completion arrives at 9 s, so
    the run ends braking, and the path stops at 9.5 s, so it ends stale.
    """
    adapter = PursuitAdapter(params)
    core = adapter.python()
    wheelbase = adapter.values['wheelbase']
    messages, x, y, yaw, s_car, speed, steer = [], 0.0, 0.0, 0.0, 0.0, 0.0, 0.0
    next_tick = None
    for ms in range(0, 11000, 10):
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
            messages.append(('/lhr/mission/complete', Bool(data=ms >= 9000), ns))
            core.feed('status', status, ns)
            core.feed('complete', ms >= 9000, ns)
            if ms < 9500:
                start = math.floor(s_car)
                points = [_track(float(start + k)) for k in range(16)]
                messages.append(('/lhr/track/centerline', _path(points), ns))
                core.feed('centerline', points, ns)
        if ms % 20 == 0:
            x += speed * 0.02 * math.cos(yaw)
            y += speed * 0.02 * math.sin(yaw)
            yaw += speed * 0.02 * math.tan(steer) / wheelbase
            s_car += speed * 0.02
            messages.append(('/lhr/vehicle/odom', _odom(x, y, yaw), ns))
            core.feed('odom', (x, y, 0.0, 0.0, math.sin(yaw / 2.0), math.cos(yaw / 2.0)), ns)
    return messages, s_car


def test_parity_on_a_closed_loop_sim_time_bag(tmp_path):
    params = {'closed_path': False, 'wait_for_mission': True, 'v_max': 6.0}
    messages, travelled = _drive(params)
    assert travelled > 15.0, 'the synthetic car barely moved'
    bag = tmp_path / 'pursuit'
    bags.write_messages(bag, messages)
    report = parity.run(PursuitAdapter(params), [bag], parity.Tolerances.from_yaml(TOLERANCES),
                        sim_time=True)
    assert report.passed, report.summary()
    clocks = sum(1 for topic, _, _ in messages if topic == '/clock')
    assert report.messages == len(messages) - clocks
    assert report.skipped == 0
    # A 20 Hz timer over 11 s, every tick answered: stopped, driving, braking or stale.
    assert report.ticks == report.outputs == 219


def test_decoding_reads_every_input():
    adapter = PursuitAdapter({})
    assert adapter.tick_period_ns == 50_000_000
    assert adapter.decode('centerline', _path([(1.0, 2.0), (3.0, -4.0)])) == [
        (1.0, 2.0), (3.0, -4.0)]
    msg = _odom(1.5, -2.5, 0.0)
    q = msg.pose.pose.orientation
    q.x, q.y, q.z, q.w = 0.1, 0.2, 0.3, 0.9
    assert adapter.decode('odom', msg) == (1.5, -2.5, 0.1, 0.2, 0.3, 0.9)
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


def test_cores_agree_exactly_on_random_inputs():
    """Every output of 300 random runs matches to the bit, stops and stale paths included."""
    exact = parity.Tolerances()
    outputs = 0
    for seed in range(300):
        rng = random.Random(seed)
        adapter = PursuitAdapter(_random_params(rng))
        replays = (adapter.python(), adapter.cpp())
        stamp = 1_000_000_000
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
                feed = ('status', rng.choice(['', 'DRIVING', 'DRIVING', 'READY', 'FINISHED']))
            elif event < 0.48:
                feed = ('complete', rng.random() < 0.3)
            else:
                expected, actual = (replay.tick(stamp) for replay in replays)
                problems = parity.compare(expected, actual, exact)
                assert not problems, f'seed {seed}: {problems[:3]}'
                outputs += expected is not None
                continue
            for replay in replays:
                replay.feed(*feed, stamp)
    assert outputs > 20_000


def _spoil(rng, values):
    """Return the values with one of them made NaN or infinite."""
    values = list(values)
    values[rng.randrange(len(values))] = rng.choice([math.nan, math.inf, -math.inf])
    return tuple(values)


def test_cores_agree_on_non_finite_inputs():
    """Both cores send nothing on the same ticks, and send no target from a bad input (#554)."""
    exact = parity.Tolerances()
    refused = stops = 0
    for seed in range(100):
        rng = random.Random(554_000 + seed)
        adapter = PursuitAdapter(_random_params(rng))
        replays = (adapter.python(), adapter.cpp())
        stamp = 1_000_000_000
        bad_pose = bad_path = False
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
                feed = ('status', rng.choice(['', 'DRIVING', 'DRIVING', 'READY']))
            elif event < 0.48:
                feed = ('complete', rng.random() < 0.3)
            else:
                expected, actual = (replay.tick(stamp) for replay in replays)
                problems = parity.compare(expected, actual, exact)
                assert not problems, f'seed {seed}: {problems[:3]}'
                if bad_pose or bad_path:
                    # Only a stop that reads neither input can go out.
                    assert expected is None or 'lookahead' not in expected, f'seed {seed}'
                    refused += expected is None
                    stops += expected is not None
                continue
            for replay in replays:
                replay.feed(*feed, stamp)
    assert refused > 2_000
    assert stops > 500
