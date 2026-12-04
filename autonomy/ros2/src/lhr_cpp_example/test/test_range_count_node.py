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
