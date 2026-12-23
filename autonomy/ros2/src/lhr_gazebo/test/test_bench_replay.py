"""
Restamp made-up clouds with replay.py (bench) and player.py (Orin headroom).

The detector deskews a cloud with its point times, and drops a cloud whose
point times are far from its stamp. So a replayed cloud's stamp and point
times (testing/2026-12-06-bench-session, testing/2026-12-05-orin-headroom)
must move together.
"""

import importlib.util
from pathlib import Path
import sys

from lhr_perception.lidar_cone_detector import read_cloud
import numpy as np
import pytest
from rclpy.serialization import deserialize_message, serialize_message
from sensor_msgs.msg import Imu, PointCloud2, PointField
from sensor_msgs_py import point_cloud2
from std_msgs.msg import Header

TESTING = Path(__file__).resolve().parents[4] / 'testing'
REPLAY = TESTING / '2026-12-06-bench-session/replay.py'
PLAYER = TESTING / '2026-12-05-orin-headroom/player.py'
CLOUD_TOPIC = '/lhr/lidar/points'
CLOUD_TYPE = 'sensor_msgs/msg/PointCloud2'
SENT = 1_800_000_000 * 1_000_000_000 + 7  # the replay's new stamp, nanoseconds
XYZ = [PointField(name=name, offset=4 * i, datatype=PointField.FLOAT32, count=1)
       for i, name in enumerate('xyz')]
# livox_ros_driver2's fields with xfer_format 0: the time is not on an 8-byte boundary.
LIVOX = XYZ + [
    PointField(name='intensity', offset=12, datatype=PointField.FLOAT32, count=1),
    PointField(name='tag', offset=16, datatype=PointField.UINT8, count=1),
    PointField(name='line', offset=17, datatype=PointField.UINT8, count=1),
    PointField(name='timestamp', offset=18, datatype=PointField.FLOAT64, count=1)]
OFFSETS = np.array([0., 50e6, 99.4e6])  # point time after the stamp, nanoseconds


def _load(path):
    spec = importlib.util.spec_from_file_location(f'{path.stem}_under_test', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope='module')
def replay():
    return _load(REPLAY)


@pytest.fixture(params=['replay', 'player'])
def send(request, monkeypatch):
    """Return one tool's restamping of a cloud, as its send loop does it."""
    if request.param == 'replay':
        tool = _load(REPLAY)
        return lambda raw: tool.restamped(raw, SENT, CLOUD_TYPE)
    monkeypatch.setattr('sys.path', sys.path[:])  # player.py adds the bench folder to it
    tool = _load(PLAYER)

    def restamp(raw):
        (topic, message), = tool.outgoing(CLOUD_TOPIC, raw, SENT, {CLOUD_TOPIC: CLOUD_TYPE})
        assert topic == CLOUD_TOPIC
        return message
    return restamp


def _header(ns):
    header = Header(frame_id='livox_frame')
    header.stamp.sec, header.stamp.nanosec = divmod(ns, 1_000_000_000)
    return header


def _cloud(fields, stamp_ns):
    data = np.zeros(len(OFFSETS), dtype=point_cloud2.dtype_from_fields(fields))
    data['x'] = [1., 2., 3.]
    if fields is LIVOX:
        data['tag'] = [4, 5, 6]
        data['timestamp'] = stamp_ns + OFFSETS
    return point_cloud2.create_cloud(_header(stamp_ns), fields, data)


@pytest.mark.parametrize('recorded_ns', [
    1_790_000_000 * 1_000_000_000, 338_316 * 1_000_000_000], ids=['host clock', 'power-on clock'])
def test_point_times_move_with_the_stamp(send, recorded_ns):
    raw = serialize_message(_cloud(LIVOX, recorded_ns))
    cloud = deserialize_message(send(raw), PointCloud2)
    assert cloud.header == _header(SENT)
    points, times = read_cloud(cloud)
    # A float64 time in ns since 1970 has steps of 256 ns.
    assert times - float(SENT) == pytest.approx(OFFSETS, abs=512)
    assert points[:, 0].tolist() == [1., 2., 3.]
    assert point_cloud2.read_points(cloud)['tag'].tolist() == [4, 5, 6]


def test_a_cloud_without_point_times_changes_only_its_stamp(send):
    raw = serialize_message(_cloud(XYZ, 338_316 * 1_000_000_000))
    cloud = deserialize_message(send(raw), PointCloud2)
    assert cloud == _cloud(XYZ, SENT)


def test_other_messages_change_only_their_stamp(replay):
    raw = serialize_message(Imu(header=_header(338_316 * 1_000_000_000)))
    moved = deserialize_message(replay.restamped(raw, SENT, 'sensor_msgs/msg/Imu'), Imu)
    assert moved == Imu(header=_header(SENT))
