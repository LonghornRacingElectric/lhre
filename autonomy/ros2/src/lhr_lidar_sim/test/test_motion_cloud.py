"""Motion clouds carry the time of each point, as the Mid-360 driver's clouds do."""

from lhr_lidar_sim.lidar_sim_node import LidarSimNode
from nav_msgs.msg import Odometry
import numpy as np
import pytest
import rclpy
from sensor_msgs.msg import PointField
from sensor_msgs_py import point_cloud2
from visualization_msgs.msg import Marker, MarkerArray


@pytest.fixture(params=[True, False], ids=['motion', 'snapshot'])
def scan(request):
    """Drive 0.2 s at 10 m/s past one cone and return (motion, cloud)."""
    rclpy.init(args=['--ros-args', '-p', 'self_occlusion:=none',
                     '-p', f'motion_distortion:={str(request.param).lower()}'])
    node = LidarSimNode()
    clouds = []
    node._cloud_pub.publish = clouds.append
    try:
        cones = MarkerArray()
        cone = Marker(ns='left_cones', text='blue')
        cone.pose.position.x, cone.pose.position.y = 8., 1.
        cones.markers.append(cone)
        node._cones_cb(cones)
        for step in range(21):
            odom = Odometry()
            odom.header.stamp.sec, odom.header.stamp.nanosec = 5, step * 10_000_000
            odom.pose.pose.position.x = step * .1
            odom.pose.pose.orientation.w = 1.
            node._odom_cb(odom)
        node._tick()
        yield request.param, clouds[-1]
    finally:
        node.destroy_node()
        rclpy.shutdown()


def test_each_point_has_the_time_of_its_beam_group(scan):
    motion, cloud = scan
    stamp_ns = 5 * 10**9 + 200_000_000
    names = [field.name for field in cloud.fields]
    if not motion:
        assert names == ['x', 'y', 'z']
        return
    assert names == ['x', 'y', 'z', 'timestamp']
    assert cloud.fields[3].datatype == PointField.FLOAT64
    times = point_cloud2.read_points(cloud, field_names=('timestamp',))['timestamp']
    assert len(times) > 0
    # Ten chronological groups over the 100 ms before the stamp, at their centres.
    expected = stamp_ns - 100_000_000 + (np.arange(10) + .5) * 10_000_000
    assert np.unique(times) == pytest.approx(expected, abs=1.)
    assert np.all(np.diff(times) >= 0.)
