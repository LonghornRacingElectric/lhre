"""The Mid-360 drawn on the car has the housing Livox's manual gives it."""

from lhr_lidar_sim.lidar_sim_node import LidarSimNode
import pytest
import rclpy
from visualization_msgs.msg import Marker


@pytest.fixture
def node():
    rclpy.init(args=['--ros-args', '-p', 'self_occlusion:=none'])
    sensor = LidarSimNode()
    yield sensor
    sensor.destroy_node()
    rclpy.shutdown()


def _extent(marker, axis):
    centre = (marker.pose.position.x, marker.pose.position.y, marker.pose.position.z)[axis]
    size = (marker.scale.x, marker.scale.y, marker.scale.z)[axis]
    return centre - size / 2.0, centre + size / 2.0


def test_the_housing_sits_around_the_optical_centre_as_the_manual_draws_it(node):
    body, dome, connector = node._sensor_marker().markers
    assert all(m.header.frame_id == 'lidar' and m.frame_locked for m in (body, dome, connector))
    # The optical centre is 47.0 mm above the mounting face (manual p. 19).
    assert body.type == Marker.CUBE
    assert _extent(body, 2) == pytest.approx((-.047, -.0075))
    assert (body.scale.x, body.scale.y) == pytest.approx((.065, .065))
    assert dome.type == Marker.CYLINDER
    assert _extent(dome, 2) == pytest.approx((-.0075, .013))
    assert dome.scale.x == pytest.approx(.045)
    # The M12 connector stands 8 mm off the -x face, 14.3 mm above the mounting face.
    assert connector.pose.position.x == pytest.approx(-.0365)
    assert connector.pose.position.z == pytest.approx(-.047 + .0143)
    assert connector.scale.z == pytest.approx(.008)
