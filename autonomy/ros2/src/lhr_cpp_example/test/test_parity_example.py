"""The parity harness, run end to end on the example: real cores, a recorded bag."""

from lhr_cpp import bags, parity
from lhr_cpp_example.parity import RangeCountAdapter
import numpy as np
import pytest
from sensor_msgs.msg import PointField
from sensor_msgs_py import point_cloud2
from std_msgs.msg import Header

TOPIC = '/lhr/lidar/points'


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


def test_cpp_core_matches_python_on_every_cloud(bag):
    report = parity.run(RangeCountAdapter({}), [bag])
    assert report.passed, report.summary()
    assert (report.messages, report.outputs) == (25, 25)


def test_a_core_that_drifts_fails_with_the_cloud_and_field(bag):
    class Drifted(RangeCountAdapter):
        def cpp(self):
            cpp = super().cpp()
            cpp.config.max_range = 24.9
            return cpp

    report = parity.run(Drifted({}), [bag])
    assert not report.passed
    assert report.mismatched > 0 and report.problems[0]['path'] == 'count'


def test_parameters_reach_both_cores(bag):
    narrow = RangeCountAdapter({'min_range': 2.0, 'max_range': 10.0})
    report = parity.run(narrow, [bag])
    assert report.passed
    default = parity.run(RangeCountAdapter({}), [bag])
    assert report.outputs == default.outputs


def test_command_line_reads_a_bag_under_another_topic(tmp_path, capsys):
    rng = np.random.default_rng(3)
    path = tmp_path / 'renamed'
    bags.write_messages(path, [('/points', _cloud(rng), 10**9 + i * 10**8) for i in range(3)])
    code = parity.main(['--adapter', 'lhr_cpp_example.parity:RangeCountAdapter',
                        '--bag', str(path), '--topic', 'points=/points'])
    assert code == 0, capsys.readouterr().out
