"""The parity harness, run end to end on the example: real cores, a recorded bag."""

from pathlib import Path

from lhr_cpp import bags, parity
from lhr_cpp_example.parity import RangeCountAdapter
import numpy as np
import pytest
from sensor_msgs.msg import PointField
from sensor_msgs_py import point_cloud2
from std_msgs.msg import Header

TOPIC = '/lhr/lidar/points'
# What this package's Python core gave on the bag before its removal (#382).
GOLDEN = Path(__file__).with_name('parity_golden.json')


def _cloud(rng, n=3000):
    points = rng.uniform(-30.0, 30.0, size=(n, 3)).astype(np.float32)
    # x, y, intensity, z: the decoder must find z by name, not by position.
    fields = [PointField(name=name, offset=4 * i, datatype=PointField.FLOAT32, count=1)
              for i, name in enumerate(('x', 'y', 'intensity', 'z'))]
    rows = np.column_stack([points[:, 0], points[:, 1], np.full(n, 7.0), points[:, 2]])
    return point_cloud2.create_cloud(Header(frame_id='lidar'), fields, rows.astype(np.float32))


@pytest.fixture
def bag(tmp_path):
    rng = np.random.default_rng(11)
    path = tmp_path / 'clouds'
    bags.write_messages(path, [(TOPIC, _cloud(rng), 10**9 + i * 10**8) for i in range(25)])
    return path


def test_core_gives_the_recorded_count_on_every_cloud(bag):
    recording = parity.record(RangeCountAdapter({}), [bag])
    assert (recording.messages, len(recording.outputs())) == (25, 25)
    assert not parity.check_golden(GOLDEN, 'clouds', recording.outputs())


def test_a_core_that_drifts_fails_with_the_cloud_and_field(bag, monkeypatch):
    # Compares even while the golden file is recorded.
    monkeypatch.delenv(parity.RECORD_GOLDEN, raising=False)
    before = parity.record(RangeCountAdapter({}), [bag])
    report = parity.run(RangeCountAdapter({'max_range': 24.9}), [bag], before)
    assert not report.passed
    assert report.mismatched > 0 and report.problems[0]['path'] == 'count'
    drifted = parity.record(RangeCountAdapter({'max_range': 24.9}), [bag])
    assert [p[0] for p in parity.check_golden(GOLDEN, 'clouds', drifted.outputs())]


def test_parameters_reach_the_core(bag):
    narrow = parity.record(RangeCountAdapter({'min_range': 2.0, 'max_range': 10.0}), [bag])
    assert not parity.check_golden(GOLDEN, 'narrow', narrow.outputs())
    default = parity.record(RangeCountAdapter({}), [bag])
    assert all(n['count'] < d['count']
               for n, d in zip(narrow.outputs(), default.outputs(), strict=True))


def test_command_line_reads_a_bag_under_another_topic(tmp_path, capsys):
    rng = np.random.default_rng(3)
    path = tmp_path / 'renamed'
    bags.write_messages(path, [('/points', _cloud(rng), 10**9 + i * 10**8) for i in range(3)])
    arguments = ['--adapter', 'lhr_cpp_example.parity:RangeCountAdapter',
                 '--bag', str(path), '--topic', 'points=/points']
    kept = str(tmp_path / 'before.json')
    assert parity.main([*arguments, '--record', kept]) == 0, capsys.readouterr().err
    assert parity.main([*arguments, '--reference', kept]) == 0, capsys.readouterr().out
    assert '3 outputs compared' in capsys.readouterr().out
