#!/usr/bin/env python3
"""Pure pursuit controller with curvature-based speed planning."""

from dataclasses import fields

from ackermann_msgs.msg import AckermannDriveStamped
from geometry_msgs.msg import Point
from lhr_control.pursuit import PursuitConfig, PursuitCore
from lhr_vehicle import load_vehicle
from nav_msgs.msg import Odometry, Path
import rclpy
from rclpy.node import Node
from std_msgs.msg import Bool, ColorRGBA, Float32, String
from visualization_msgs.msg import Marker


def path_points(msg: Path) -> list:
    """Return the (x, y) points of a path message."""
    return [(ps.pose.position.x, ps.pose.position.y) for ps in msg.poses]


def lookahead_marker(x: float, y: float, stamp) -> Marker:
    """Return the magenta sphere that marks the goal point."""
    m = Marker()
    m.header.stamp = stamp
    m.header.frame_id = 'map'
    m.ns = 'lookahead'
    m.id = 0
    m.type = Marker.SPHERE
    m.action = Marker.ADD
    m.pose.position = Point(x=x, y=y, z=0.3)
    m.pose.orientation.w = 1.0
    m.scale.x = 0.4
    m.scale.y = 0.4
    m.scale.z = 0.4
    m.color = ColorRGBA(r=1.0, g=0.0, b=1.0, a=1.0)
    return m


class PurePursuit(Node):
    """Feed PursuitCore the node's topics and publish its commands."""

    def __init__(self, **kwargs):
        super().__init__('pure_pursuit', **kwargs)

        veh = load_vehicle()
        defaults = PursuitConfig(max_steer=veh.max_steer_rad, wheelbase=veh.wheelbase_m)
        # wait_for_mission: launches that start a mission manager set it, so
        # the car never moves before that manager says DRIVING. Without it,
        # no status at all means "no manager, run freely", which at startup
        # let a path that arrived before the first OFF drive the car.
        config = PursuitConfig(**{
            field.name: self.declare_parameter(
                field.name, getattr(defaults, field.name)).value
            for field in fields(PursuitConfig)})
        # Legacy parameter, ignored, kept so old launch files still start.
        self.declare_parameter('target_speed', 5.0)
        self._core = PursuitCore(config)

        self.create_subscription(Path, '/lhr/track/centerline', self._path_cb, 10)
        self.create_subscription(Odometry, '/lhr/vehicle/odom', self._odom_cb, 10)
        self.create_subscription(String, '/lhr/mission/status', self._status_cb, 10)
        self.create_subscription(Bool, '/lhr/mission/complete', self._complete_cb, 10)

        self._cmd_pub = self.create_publisher(AckermannDriveStamped, '/lhr/vehicle/cmd', 10)
        self._la_pub = self.create_publisher(Marker, '/lhr/control/lookahead', 10)
        self._curv_pub = self.create_publisher(Float32, '/lhr/debug/curvature', 10)
        self._vcmd_pub = self.create_publisher(Float32, '/lhr/debug/v_cmd', 10)

        self.create_timer(1.0 / config.control_hz, self._control_loop)
        self.get_logger().info(
            f'PurePursuit ready  (ld=[{config.lookahead_min}..{config.lookahead_dist}], '
            f'v=[{config.v_min}..{config.v_max}], '
            f'a_lat_max={config.a_lat_max})')

    def _path_cb(self, msg: Path):
        self._core.centerline(path_points(msg), self.get_clock().now().nanoseconds)

    def _odom_cb(self, msg: Odometry):
        p, q = msg.pose.pose.position, msg.pose.pose.orientation
        self._core.odom(p.x, p.y, q.x, q.y, q.z, q.w)

    def _status_cb(self, msg: String):
        self._core.mission_status(msg.data)

    def _complete_cb(self, msg: Bool):
        self._core.mission_complete(msg.data)

    def _control_loop(self):
        now = self.get_clock().now()
        command = self._core.tick(now.nanoseconds)
        if command is None:
            return
        stamp = now.to_msg()
        cmd = AckermannDriveStamped()
        cmd.header.stamp = stamp
        cmd.drive.speed = command.speed
        cmd.drive.steering_angle = command.steering_angle
        self._cmd_pub.publish(cmd)
        target = command.target
        if target is None:
            return
        self._la_pub.publish(lookahead_marker(target.x, target.y, stamp))
        self._curv_pub.publish(Float32(data=target.curvature))
        self._vcmd_pub.publish(Float32(data=command.speed))


def main():
    """Entry point."""
    rclpy.init()
    node = PurePursuit()
    try:
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    node.destroy_node()
    rclpy.try_shutdown()
