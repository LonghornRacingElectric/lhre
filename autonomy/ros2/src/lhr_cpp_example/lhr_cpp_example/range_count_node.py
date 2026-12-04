"""
The example's Python node: the version a C++ port replaces.

Same node name, topics, QoS and parameters as the C++ shell, which is what
lets the launch switch swap one for the other.
"""

from lhr_cpp_example import range_count
import rclpy
from rclpy.executors import ExternalShutdownException
from rclpy.node import Node
from rclpy.qos import qos_profile_sensor_data
from sensor_msgs.msg import PointCloud2
from std_msgs.msg import UInt32


class RangeCountNode(Node):
    """Publishes how many points of each cloud are in the configured range band."""

    def __init__(self):
        super().__init__('range_count')
        defaults = range_count.RangeConfig()
        self.config = range_count.RangeConfig(
            min_range=float(self.declare_parameter('min_range', defaults.min_range).value),
            max_range=float(self.declare_parameter('max_range', defaults.max_range).value))
        self._count_pub = self.create_publisher(UInt32, 'count', 10)
        self.create_subscription(PointCloud2, 'points', self.on_cloud, qos_profile_sensor_data)

    def on_cloud(self, cloud):
        """Publish the count for one cloud, or skip a cloud without x, y, z."""
        try:
            xyz = range_count.cloud_to_xyz(cloud)
        except (ValueError, AssertionError) as error:
            self.get_logger().warn(f'Skipping a cloud: {error}', throttle_duration_sec=5.0)
            return
        self._count_pub.publish(UInt32(data=range_count.count_in_range(xyz, self.config)))


def main(args=None):
    """Run the node until shutdown."""
    rclpy.init(args=args)
    node = RangeCountNode()
    try:
        rclpy.spin(node)
    except (KeyboardInterrupt, ExternalShutdownException):
        pass
    finally:
        node.destroy_node()
        rclpy.try_shutdown()
