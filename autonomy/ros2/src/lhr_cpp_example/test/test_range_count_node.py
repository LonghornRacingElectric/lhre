"""The Python node: parameters from the shared defaults, one count per cloud."""

from lhr_cpp_example import range_count
from lhr_cpp_example.range_count_node import RangeCountNode
import numpy as np
import pytest
import rclpy
from sensor_msgs.msg import PointField
from sensor_msgs_py import point_cloud2
from std_msgs.msg import Header


@pytest.fixture
def node():
    rclpy.init()
    made = RangeCountNode()
    sent = []
    made._count_pub = type('Recorder', (), {'publish': staticmethod(sent.append)})()
    made.sent = sent
    yield made
    made.destroy_node()
    rclpy.shutdown()


def test_declares_parameters_with_the_core_defaults(node):
    assert node.get_name() == 'range_count'
    assert node.get_parameter('min_range').value == range_count.RangeConfig().min_range
    assert node.get_parameter('max_range').value == range_count.RangeConfig().max_range


def test_publishes_the_count_for_each_cloud(node):
    cloud = point_cloud2.create_cloud_xyz32(Header(), [[3.0, 4.0, 0.0], [0.1, 0.0, 0.0]])
    node.on_cloud(cloud)
    assert [msg.data for msg in node.sent] == [1]


def test_skips_a_cloud_without_xyz(node):
    fields = [PointField(name='intensity', offset=0, datatype=PointField.FLOAT32, count=1)]
    node.on_cloud(point_cloud2.create_cloud(Header(), fields, np.zeros((1, 1), np.float32)))
    assert node.sent == []


def test_counts_a_cloud_whose_first_field_is_not_a_float(node):
    # A uint16 ring ahead of x, y, z: the shell reads by name and counts it,
    # so the Python node must too (read_points_numpy refused this cloud).
    fields = [PointField(name='ring', offset=0, datatype=PointField.UINT16, count=1),
              PointField(name='x', offset=4, datatype=PointField.FLOAT32, count=1),
              PointField(name='y', offset=8, datatype=PointField.FLOAT32, count=1),
              PointField(name='z', offset=12, datatype=PointField.FLOAT32, count=1)]
    rows = np.zeros(2, dtype={'names': ['ring', 'x', 'y', 'z'],
                              'formats': [np.uint16, np.float32, np.float32, np.float32],
                              'offsets': [0, 4, 8, 12], 'itemsize': 16})
    rows['ring'] = 7
    rows['x'], rows['y'], rows['z'] = [3.0, 0.1], [4.0, 0.0], [1.0, 2.0]
    cloud = point_cloud2.create_cloud(Header(), fields, rows)
    np.testing.assert_array_equal(range_count.cloud_to_xyz(cloud),
                                  np.array([[3.0, 4.0, 1.0], [0.1, 0.0, 2.0]], np.float32))
    node.on_cloud(cloud)
    assert [msg.data for msg in node.sent] == [1]


def test_an_empty_cloud_decodes_to_no_points():
    cloud = point_cloud2.create_cloud_xyz32(Header(), [])
    assert range_count.cloud_to_xyz(cloud).shape == (0, 3)


def _xyz_cloud(n=2):
    return point_cloud2.create_cloud_xyz32(Header(), [[3.0, 4.0, 0.0]] * n)


def _float64_x():
    fields = [PointField(name='x', offset=0, datatype=PointField.FLOAT64, count=1),
              PointField(name='y', offset=8, datatype=PointField.FLOAT32, count=1),
              PointField(name='z', offset=12, datatype=PointField.FLOAT32, count=1)]
    rows = np.zeros(1, dtype=[('x', np.float64), ('y', np.float32), ('z', np.float32)])
    return point_cloud2.create_cloud(Header(), fields, rows)


def _z_outside_the_point():
    cloud = _xyz_cloud()
    cloud.fields[2].offset = cloud.point_step - 2
    return cloud


def _padded_rows():
    cloud = _xyz_cloud()
    cloud.row_step += 4
    cloud.data = bytes(cloud.data) + bytes(4)
    return cloud


def _short_data():
    cloud = _xyz_cloud()
    cloud.data = bytes(cloud.data)[:-1]
    return cloud


@pytest.mark.parametrize('make_cloud, why', [
    (_float64_x, 'not a float32'),
    (_z_outside_the_point, 'not a float32 inside the point'),
    (_padded_rows, "doesn't match its width and height"),
    (_short_data, "doesn't match its width and height"),
])
def test_refuses_and_skips_the_clouds_the_shell_refuses(node, make_cloud, why):
    # The same cases as test_range_count_shell.cpp, so either node skips them.
    with pytest.raises(ValueError, match=why):
        range_count.cloud_to_xyz(make_cloud())
    node.on_cloud(make_cloud())
    assert node.sent == []
