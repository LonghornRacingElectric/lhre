#!/usr/bin/env python3
"""Track builder node: subscribes to cones, publishes centerline Path."""

from dataclasses import asdict
import math
from typing import List, Tuple

from builtin_interfaces.msg import Time
from geometry_msgs.msg import Point, PoseStamped
from lhr_track_builder.track_builder_core import (
    LEFT, PathPoint, RIGHT, TrackBuilderConfig, TrackBuilderCore, UNKNOWN,
)
from nav_msgs.msg import Odometry, Path
import rclpy
from rclpy.node import Node
from rclpy.qos import DurabilityPolicy, QoSProfile, ReliabilityPolicy
from std_msgs.msg import ColorRGBA, Header
from visualization_msgs.msg import Marker, MarkerArray

CONE_SIDES = {'left_cones': LEFT, 'right_cones': RIGHT, 'cones': UNKNOWN}


def cone_observations(msg: MarkerArray) -> List[Tuple[int, int, float, float]]:
    """Return (side, id, x, y) for each added marker in a cone namespace."""
    return [
        (CONE_SIDES[marker.ns], marker.id,
         marker.pose.position.x, marker.pose.position.y)
        for marker in msg.markers
        if marker.action == Marker.ADD and marker.ns in CONE_SIDES
    ]


def odom_pose(msg: Odometry) -> Tuple[float, float, float]:
    """Return the planar (x, y, yaw) of an odometry message."""
    q = msg.pose.pose.orientation
    yaw = math.atan2(
        2.0 * (q.w * q.z + q.x * q.y),
        1.0 - 2.0 * (q.y * q.y + q.z * q.z))
    if not all(math.isfinite(value) for value in (q.x, q.y, q.z, q.w)):
        yaw = math.nan  # atan2 of an infinity can be finite
    return msg.pose.pose.position.x, msg.pose.pose.position.y, yaw


def uncolored_warning(count: int, pairing_strategy: str) -> str:
    """Return the warning for cones in the uncolored namespace."""
    if pairing_strategy in ('boundary', 'boundary_graph'):
        handling = 'Boundary pairing uses geometry for these cones.'
    else:
        handling = (
            f'{pairing_strategy.capitalize()} pairing ignores these cones; select '
            'pairing_strategy:=boundary to use geometry-based pairing.'
        )
    return f'Received {count} uncolored cones (namespace "cones"). {handling}'


class TrackBuilder(Node, TrackBuilderCore):
    """Subscribe to cone markers, compute midpoints, publish centerline."""

    def __init__(self):
        """Read the parameters, then configure the core, subscriptions and publishers."""
        Node.__init__(self, 'track_builder')
        for name, default in asdict(TrackBuilderConfig()).items():
            self.declare_parameter(name, default)
        config = TrackBuilderConfig(**{
            name: self.get_parameter(name).value
            for name in asdict(TrackBuilderConfig())
        })
        TrackBuilderCore.__init__(self, config)
        self._frame_id = config.frame_id

        # Match the cone publisher, which latches.
        sub_qos = QoSProfile(
            depth=1,
            reliability=ReliabilityPolicy.RELIABLE,
            durability=DurabilityPolicy.TRANSIENT_LOCAL,
        )
        # Republished at publish_hz, so latching is unnecessary.
        pub_qos = QoSProfile(
            depth=1,
            reliability=ReliabilityPolicy.RELIABLE,
            durability=DurabilityPolicy.VOLATILE,
        )

        self.create_subscription(
            MarkerArray, config.cone_topic, self._cones_cb, sub_qos)
        self.create_subscription(
            Odometry, '/lhr/vehicle/odom', self._odom_cb, 10)

        self._path_pub = self.create_publisher(
            Path, '/lhr/track/centerline', pub_qos)
        self._debug_pub = self.create_publisher(
            MarkerArray, '/lhr/track/centerline_markers', pub_qos)

        self.create_timer(1.0 / config.publish_hz, self._on_timer)
        self.get_logger().info(
            f'TrackBuilder ready  (strategy={self._pairing_strategy}, '
            f'hz={config.publish_hz}, max_points={self._max_points})')

    def _cones_cb(self, msg: MarkerArray):
        """Replace the core's cone map and warn about dropped and uncolored cones."""
        self.cones(cone_observations(msg))
        if self.dropped_cones:
            self.get_logger().warning(
                f'Dropped {self.dropped_cones} cones with a NaN or an infinite position.',
                throttle_duration_sec=5.0,
            )
        if self._unknown_cones:
            self.get_logger().warning(
                uncolored_warning(len(self._unknown_cones), self._pairing_strategy),
                throttle_duration_sec=5.0,
            )

    def _odom_cb(self, msg: Odometry):
        self.odom(*odom_pose(msg))

    def _on_timer(self):
        """Compute centerline and publish Path + debug markers."""
        midpoints = self.tick()
        if not self.odom_finite:
            self.get_logger().warning(
                'Published no centerline: the odometry has a NaN or an infinity.',
                throttle_duration_sec=5.0)
            return
        if not midpoints:
            self._publish_path([], self.get_clock().now().to_msg())
            return

        now = self.get_clock().now().to_msg()
        self._publish_path(midpoints, now)
        self._publish_debug_markers(midpoints, now)

    def _make_header(self, stamp: Time) -> Header:
        header = Header()
        header.stamp = stamp
        header.frame_id = self._frame_id
        return header

    def _publish_path(self, midpoints: List[PathPoint], stamp: Time):
        path = Path()
        path.header = self._make_header(stamp)
        for x, y in midpoints:
            ps = PoseStamped()
            ps.header = self._make_header(stamp)
            ps.pose.position.x = x
            ps.pose.position.y = y
            ps.pose.position.z = 0.0
            ps.pose.orientation.w = 1.0
            path.poses.append(ps)
        self._path_pub.publish(path)

    def _publish_debug_markers(
        self, midpoints: List[PathPoint], stamp: Time,
    ):
        markers = MarkerArray()

        for i, (x, y) in enumerate(midpoints):
            m = Marker()
            m.header = self._make_header(stamp)
            m.ns = 'centerline_points'
            m.id = i
            m.type = Marker.SPHERE
            m.action = Marker.ADD
            m.pose.position = Point(x=x, y=y, z=0.0)
            m.pose.orientation.w = 1.0
            m.scale.x = 0.2
            m.scale.y = 0.2
            m.scale.z = 0.2
            m.color = ColorRGBA(r=0.0, g=1.0, b=0.0, a=1.0)
            markers.markers.append(m)

        line = Marker()
        line.header = self._make_header(stamp)
        line.ns = 'centerline_line'
        line.id = 0
        line.type = Marker.LINE_STRIP
        line.action = Marker.ADD
        line.scale.x = 0.08
        line.color = ColorRGBA(r=0.0, g=1.0, b=0.0, a=0.8)
        line.pose.orientation.w = 1.0
        for x, y in midpoints:
            line.points.append(Point(x=x, y=y, z=0.0))
        markers.markers.append(line)

        self._debug_pub.publish(markers)


def main():
    """Entry point."""
    rclpy.init()
    node = TrackBuilder()
    try:
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    finally:
        node.destroy_node()
        rclpy.try_shutdown()
