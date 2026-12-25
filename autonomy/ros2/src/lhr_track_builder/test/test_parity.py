"""The track builder's parity adapter on a synthetic gate-like bag and its simulated clock."""

import math
from pathlib import Path

from lhr_cpp import bags, parity
from lhr_track_builder.parity import (
    GATE_CONE_TOPIC, odom_pose, PARAMETERS, TrackBuilderAdapter,
)
from lhr_track_builder_core import TrackBuilderConfig
from nav_msgs.msg import Odometry
import numpy as np
import pytest
from rosgraph_msgs.msg import Clock
from visualization_msgs.msg import Marker, MarkerArray

ODOM = '/lhr/vehicle/odom'
# What the Python core gave on these runs before its removal (#382).
GOLDEN = Path(__file__).with_name('parity_golden.json')
STRATEGIES = ['boundary', 'boundary_graph', 'nearest', 'classified']


def _clock(ns):
    msg = Clock()
    msg.clock.sec, msg.clock.nanosec = divmod(ns, 1_000_000_000)
    return msg


def _cones(rng, frame):
    """Return a curved corridor that grows as the car drives, with a repeated ID."""
    msg = MarkerArray()
    count = 6 + frame
    for i in range(count):
        s = 2.5 * i
        heading = 0.04 * s
        x = sum(2.5 * math.cos(0.04 * 2.5 * k) for k in range(i))
        y = sum(2.5 * math.sin(0.04 * 2.5 * k) for k in range(i))
        for side, sign in ((0, 1.0), (1, -1.0)):
            marker = Marker()
            colored = rng.random() < 0.6
            marker.ns = ('left_cones', 'right_cones')[side] if colored else 'cones'
            marker.id = 2 * i + side
            marker.action = Marker.ADD
            marker.pose.position.x = x - sign * 1.75 * math.sin(heading) + rng.normal(0.0, 0.05)
            marker.pose.position.y = y + sign * 1.75 * math.cos(heading) + rng.normal(0.0, 0.05)
            msg.markers.append(marker)
    repeated = Marker()
    repeated.ns, repeated.id, repeated.action = 'cones', 1, Marker.ADD
    repeated.pose.position.x = 1.0
    msg.markers.append(repeated)
    deleted = Marker()
    deleted.ns, deleted.action = 'cones', Marker.DELETEALL
    msg.markers.append(deleted)
    return msg


def _odom(x, yaw):
    msg = Odometry()
    msg.pose.pose.position.x = x
    msg.pose.pose.orientation.z = math.sin(yaw / 2.0)
    msg.pose.pose.orientation.w = math.cos(yaw / 2.0)
    return msg


@pytest.fixture
def bag(tmp_path):
    rng = np.random.default_rng(376)
    path = tmp_path / 'gate'
    events = []
    for step in range(40):
        clock_ns = 5_000_000_000 + step * 50_000_000
        events.append(('/clock', _clock(clock_ns)))
        events.append((ODOM, _odom(0.1 * step, 0.002 * step)))
        if step % 4 == 0:
            events.append((GATE_CONE_TOPIC, _cones(rng, step // 4)))
    bags.write_messages(path, [(topic, msg, 10_000_000_000 + i * 1000)
                               for i, (topic, msg) in enumerate(events)])
    return path


@pytest.mark.parametrize('entry, params', [
    ('default', {}),
    ('boundary_graph', {'pairing_strategy': 'boundary_graph'}),
    ('nearest_greedy', {'pairing_strategy': 'nearest', 'chaining_alg': 'greedy'}),
    ('classified_beam', {'pairing_strategy': 'classified',
                         'chaining_alg': 'fixed_width_beam_search'}),
    ('geometry_only', {'boundary_use_color': False, 'max_points': 12}),
])
def test_the_core_publishes_the_recorded_centerlines(bag, entry, params):
    """Compare every timer tick's centerline on the simulated clock."""
    run = parity.record(TrackBuilderAdapter(params), [bag], sim_time=True)
    outputs = run.outputs()
    assert not parity.check_golden(GOLDEN, entry, outputs)
    # 40 clock steps of 50 ms give 9 ticks of 200 ms after the first clock sample.
    assert (run.messages, run.ticks, len(outputs), run.skipped) == (50, 9, 9, 0)


@pytest.mark.parametrize('strategy', STRATEGIES)
def test_non_finite_odometry_gives_only_the_recorded_centerlines(tmp_path, strategy):
    """The pose is bad in ticks 3 to 5 of 9, and only those publish nothing."""
    rng = np.random.default_rng(565)
    events = [('/clock', _clock(5_000_000_000)), (GATE_CONE_TOPIC, _cones(rng, 4))]
    for step in range(1, 40):
        events.append((ODOM, _odom(math.nan if 9 <= step <= 20 else 0.1 * step, 0.0)))
        events.append(('/clock', _clock(5_000_000_000 + step * 50_000_000)))
    path = tmp_path / 'bad_odom'
    bags.write_messages(path, [(topic, msg, 10_000_000_000 + i * 1000)
                               for i, (topic, msg) in enumerate(events)])
    run = parity.record(TrackBuilderAdapter({'pairing_strategy': strategy}), [path], sim_time=True)
    outputs = run.outputs()
    assert not parity.check_golden(GOLDEN, f'bad_odom_{strategy}', outputs)
    assert (run.ticks, len(outputs)) == (9, 6)


def _random_map(rng):
    """Return a noisy corridor with gaps, stray, repeated and mislabeled cones."""
    observations = []
    bend = rng.uniform(-0.06, 0.06)
    x = y = heading = 0.0
    for i in range(int(rng.integers(0, 16))):
        for side, sign in ((0, 1.0), (1, -1.0)):
            if rng.random() < 0.1:
                continue
            label = side if rng.random() < 0.8 else int(rng.integers(0, 3))
            noise = rng.normal(0.0, 0.1, 2)
            observations.append((
                label, int(rng.integers(0, 40)) if rng.random() < 0.1 else 2 * i + side,
                float(x - sign * 1.75 * math.sin(heading) + noise[0]),
                float(y + sign * 1.75 * math.cos(heading) + noise[1])))
        x += 2.5 * math.cos(heading)
        y += 2.5 * math.sin(heading)
        heading += 2.5 * bend
    for observation in list(observations):
        if rng.random() < 0.05:
            observations.append((*observation[:2], math.nan, observation[3]))
    return observations


@pytest.mark.parametrize('chaining', ['greedy', 'constrained_greedy', 'fixed_width_beam_search'])
@pytest.mark.parametrize('strategy', STRATEGIES)
def test_random_maps_give_the_recorded_centerlines(strategy, chaining):
    """100 seeded maps, two poses each. One pose in five has a NaN or an infinity."""
    rng = np.random.default_rng(565)
    adapter = TrackBuilderAdapter({'pairing_strategy': strategy, 'chaining_alg': chaining})
    core = adapter.core().core
    outputs = []
    for _ in range(100):
        core.cones(_random_map(rng))
        for _ in range(2):
            pose = [float(v) for v in rng.uniform((-2.0, -1.0, -0.5), (20.0, 1.0, 0.5))]
            if rng.random() < 0.2:
                pose[rng.integers(3)] = float(rng.choice([math.nan, math.inf, -math.inf]))
            core.odom(*pose)
            outputs.append({'path': core.tick(), 'finite': core.odom_finite})
            assert core.odom_finite == all(map(math.isfinite, pose))
    assert not parity.check_golden(GOLDEN, f'random_maps_{strategy}_{chaining}', outputs)
    assert sum(len(output['path']) > 2 for output in outputs) > 25
    assert sum(not output['finite'] for output in outputs) > 20


def test_the_bag_gives_a_centerline(bag):
    """Keep the comparison meaningful: the core publishes points, not only empty paths."""
    outputs = parity.record(TrackBuilderAdapter({}), [bag], sim_time=True).outputs()
    assert max(len(output['centerline']['poses']) for output in outputs) >= 5


def test_a_core_with_other_settings_fails(bag, monkeypatch):
    # This run must never become the recorded one.
    monkeypatch.delenv(parity.RECORD_GOLDEN, raising=False)
    run = parity.record(TrackBuilderAdapter({'track_width': 3.0}), [bag], sim_time=True)
    problems = parity.check_golden(GOLDEN, 'default', run.outputs())
    assert any('poses' in problem[0] for problem in problems), problems


def test_command_line_reads_the_detector_topic(tmp_path, capsys):
    """--topic points the cone input at /lhr/sensor/cones_detected."""
    rng = np.random.default_rng(1)
    path = tmp_path / 'detected'
    events = [('/clock', _clock(1_000_000_000)), (ODOM, _odom(0.0, 0.0)),
              ('/lhr/sensor/cones_detected', _cones(rng, 2)),
              ('/clock', _clock(1_500_000_000))]
    bags.write_messages(path, [(topic, msg, 10**9 + i) for i, (topic, msg) in enumerate(events)])
    options = ['--adapter', 'lhr_track_builder.parity:TrackBuilderAdapter',
               '--bag', str(path), '--sim-time',
               '--topic', 'cones=/lhr/sensor/cones_detected']
    before = str(tmp_path / 'before.json')
    assert parity.main([*options, '--record', before]) == 0
    capsys.readouterr()
    code = parity.main([*options, '--reference', before])
    output = capsys.readouterr().out
    assert code == 0, output
    assert 'PASS: 2 outputs' in output


def test_adapter_reads_the_node_parameters():
    adapter = TrackBuilderAdapter({'cone_topic': '/cones', 'publish_hz': 20.0})
    assert adapter.inputs == {'cones': '/cones', 'odom': ODOM}
    assert adapter.tick_period_ns == 50_000_000
    assert TrackBuilderAdapter({}).inputs['cones'] == GATE_CONE_TOPIC
    with pytest.raises(ValueError):
        adapter.decode('imu', None)


def test_parameters_keep_their_names_types_and_defaults():
    """The node declares each parameter from TrackBuilderConfig, with these defaults."""
    expected = {
        'frame_id': 'map', 'publish_hz': 5.0, 'max_points': 200,
        'pairing_strategy': 'boundary', 'cone_topic': '/lhr/sensor/cones_detected',
        'track_width': 3.5, 'track_width_tolerance': 1.0, 'planning_horizon_m': 30.0,
        'max_path_gap_m': 4.0, 'max_path_turn_deg': 60.0, 'boundary_use_color': True,
        'chaining_alg': 'constrained_greedy', 'min_step_m': 0.3, 'max_step_m': 4.0,
        'max_turn_deg': 70.0, 'distance_weight': 1.0, 'heading_weight': 1.0,
        'beam_width': 3, 'beam_depth': 10,
    }
    assert set(PARAMETERS) == set(expected)
    config = TrackBuilderConfig()
    for name, value in expected.items():
        assert getattr(config, name) == value
        assert type(getattr(config, name)) is type(value)


@pytest.mark.parametrize('namespace, field', [
    ('left_cones', 'left_cones'), ('right_cones', 'right_cones'),
    ('cones', 'unknown_cones'),
])
@pytest.mark.parametrize('action', [Marker.DELETE, Marker.DELETEALL])
def test_cone_callback_ignores_deletion_markers(namespace, field, action):
    """Namespace cleanup markers must not replace current cone positions."""
    added = Marker(ns=namespace, id=1, action=Marker.ADD)
    added.pose.position.x = 2.0
    deleted = Marker(ns=namespace, id=1, action=action)
    adapter = TrackBuilderAdapter({'pairing_strategy': 'classified'})
    node = adapter.core()
    node.feed('cones', adapter.decode('cones', MarkerArray(markers=[added, deleted])), 0)
    assert getattr(node.core, field) == {1: (2.0, 0.0)}


def test_odometry_gives_the_planar_yaw():
    """Read yaw from a quaternion with roll and pitch."""
    msg = Odometry()
    msg.pose.pose.position.x = 3.0
    msg.pose.pose.position.y = -2.0
    scale = 1.0 / math.sqrt(30.0)
    q = msg.pose.pose.orientation
    q.x, q.y, q.z, q.w = scale, 2.0 * scale, 3.0 * scale, 4.0 * scale
    x, y, yaw = odom_pose(msg)
    assert (x, y) == (3.0, -2.0)
    assert yaw == pytest.approx(math.atan2(2.0 * (4.0 * 3.0 + 1.0 * 2.0) / 30.0,
                                           1.0 - 2.0 * (4.0 + 9.0) / 30.0))
    q.z = math.inf  # atan2 gives a finite yaw for this one
    assert math.isnan(odom_pose(msg)[2])
