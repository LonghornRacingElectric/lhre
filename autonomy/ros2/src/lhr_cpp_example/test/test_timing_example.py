"""The timing harness's core mode, run end to end on the example's real core."""

from lhr_cpp import bags, timing
from lhr_cpp_example.parity import RangeCountAdapter
import numpy as np
from sensor_msgs.msg import PointField
from sensor_msgs_py import point_cloud2
from std_msgs.msg import Header

TOPIC = '/lhr/lidar/points'


def _cloud(rng, n=2000):
    fields = [PointField(name=name, offset=4 * i, datatype=PointField.FLOAT32, count=1)
              for i, name in enumerate('xyz')]
    points = rng.uniform(-30.0, 30.0, size=(n, 3)).astype(np.float32)
    return point_cloud2.create_cloud(Header(frame_id='lidar'), fields, points)


def test_core_timing_covers_every_cloud(tmp_path):
    rng = np.random.default_rng(5)
    bag = tmp_path / 'clouds'
    bags.write_messages(bag, [(TOPIC, _cloud(rng), 10**9 + i * 10**8) for i in range(6)])
    samples, messages = timing.time_core(RangeCountAdapter({}), [bag], repeats=2)
    clocks = {'clocks': 'unknown', 'power_mode': 'unknown', 'stock': False}
    before = timing.core_report(samples, messages, 2, [bag], clocks)
    points = before['sources']['points']
    # Only counts are checked: the times are this machine's.
    assert messages == 6
    assert points['n'] == 12
    assert points['p50_us'] > 0
    after = timing.core_report(samples, messages, 2, [bag], clocks, before)
    assert after['sources']['points']['speedup_p50'] == 1.0
