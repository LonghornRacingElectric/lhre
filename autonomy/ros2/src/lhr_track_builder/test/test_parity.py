"""Check track builder parity with a synthetic gate-like bag and its simulated clock."""

import math

from lhr_cpp import bags, parity
from lhr_track_builder.parity import GATE_CONE_TOPIC, TrackBuilderAdapter
from nav_msgs.msg import Odometry
import numpy as np
import pytest
from rosgraph_msgs.msg import Clock
from visualization_msgs.msg import Marker, MarkerArray

ODOM = '/lhr/vehicle/odom'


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


@pytest.mark.parametrize('params', [
    {},
    {'pairing_strategy': 'boundary_graph'},
    {'pairing_strategy': 'nearest', 'chaining_alg': 'greedy'},
    {'pairing_strategy': 'classified', 'chaining_alg': 'fixed_width_beam_search'},
    {'boundary_use_color': False, 'max_points': 12},
])
def test_both_cores_publish_the_same_centerlines(bag, params):
    """Compare every timer tick's centerline on the simulated clock."""
    report = parity.run(TrackBuilderAdapter(params), [bag], sim_time=True)
    assert report.passed, report.summary()
    # 40 clock steps of 50 ms give 9 ticks of 200 ms after the first clock sample.
    assert (report.messages, report.ticks, report.outputs, report.skipped) == (50, 9, 9, 0)


@pytest.mark.parametrize('strategy', ['boundary', 'boundary_graph', 'nearest', 'classified'])
def test_both_cores_publish_nothing_for_non_finite_odometry(tmp_path, strategy):
    """The pose is bad in ticks 3 to 5 of 9, and both cores skip only those."""
    rng = np.random.default_rng(565)
    events = [('/clock', _clock(5_000_000_000)), (GATE_CONE_TOPIC, _cones(rng, 4))]
    for step in range(1, 40):
        events.append((ODOM, _odom(math.nan if 9 <= step <= 20 else 0.1 * step, 0.0)))
        events.append(('/clock', _clock(5_000_000_000 + step * 50_000_000)))
    path = tmp_path / 'bad_odom'
    bags.write_messages(path, [(topic, msg, 10_000_000_000 + i * 1000)
                               for i, (topic, msg) in enumerate(events)])
    report = parity.run(
        TrackBuilderAdapter({'pairing_strategy': strategy}), [path], sim_time=True)
    assert report.passed, report.summary()
    assert (report.ticks, report.outputs) == (9, 6)


def test_the_bag_gives_a_centerline(bag):
    """Keep the comparison meaningful: the cores publish points, not only empty paths."""
    adapter = TrackBuilderAdapter({})
    replay = adapter.python()
    lengths = []
    for step in parity.replay_events(adapter, bag, sim_time=True):
        if step[0] == 'tick':
            lengths.append(len(replay.tick(step[1])['centerline']['poses']))
        else:
            _, name, msg, stamp = step
            replay.feed(name, adapter.decode(name, msg), stamp)
    assert max(lengths) >= 5


def test_a_core_with_other_settings_fails(bag):
    class Drifted(TrackBuilderAdapter):
        def cpp(self):
            self._config.track_width = 3.0
            return super().cpp()

    report = parity.run(Drifted({}), [bag], sim_time=True)
    assert not report.passed


def test_command_line_reads_the_detector_topic(tmp_path, capsys):
    """--topic points the cone input at /lhr/sensor/cones_detected."""
    rng = np.random.default_rng(1)
    path = tmp_path / 'detected'
    events = [('/clock', _clock(1_000_000_000)), (ODOM, _odom(0.0, 0.0)),
              ('/lhr/sensor/cones_detected', _cones(rng, 2)),
              ('/clock', _clock(1_500_000_000))]
    bags.write_messages(path, [(topic, msg, 10**9 + i) for i, (topic, msg) in enumerate(events)])
    code = parity.main(['--adapter', 'lhr_track_builder.parity:TrackBuilderAdapter',
                        '--bag', str(path), '--sim-time',
                        '--topic', 'cones=/lhr/sensor/cones_detected'])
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
