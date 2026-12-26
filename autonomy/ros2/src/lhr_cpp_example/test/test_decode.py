"""The adapter's cloud decoder reads and refuses the clouds the shell does."""

from lhr_cpp_example.parity import cloud_to_xyz
import numpy as np
import pytest
from sensor_msgs.msg import PointField
from sensor_msgs_py import point_cloud2
from std_msgs.msg import Header


def test_refuses_a_cloud_without_xyz():
    fields = [PointField(name='intensity', offset=0, datatype=PointField.FLOAT32, count=1)]
    cloud = point_cloud2.create_cloud(Header(), fields, np.zeros((1, 1), np.float32))
    with pytest.raises(ValueError, match='no x field'):
        cloud_to_xyz(cloud)


def test_reads_a_cloud_whose_first_field_is_not_a_float():
    # A uint16 ring ahead of x, y, z: the shell reads by name and counts it,
    # so the decoder must too (read_points_numpy refused this cloud).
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
    np.testing.assert_array_equal(cloud_to_xyz(cloud),
                                  np.array([[3.0, 4.0, 1.0], [0.1, 0.0, 2.0]], np.float32))


def test_an_empty_cloud_decodes_to_no_points():
    cloud = point_cloud2.create_cloud_xyz32(Header(), [])
    assert cloud_to_xyz(cloud).shape == (0, 3)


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
def test_refuses_the_clouds_the_shell_refuses(make_cloud, why):
    # The same cases as test_range_count_shell.cpp, so both skip them.
    with pytest.raises(ValueError, match=why):
        cloud_to_xyz(make_cloud())
