#!/usr/bin/env python3
"""Sensor simulation: FOV-limited cone detection with accumulation."""

from copy import copy, deepcopy
import math
import random

from geometry_msgs.msg import Point
from nav_msgs.msg import Odometry
import rclpy
from rclpy.node import Node
from rclpy.qos import DurabilityPolicy, QoSProfile, ReliabilityPolicy
from std_msgs.msg import ColorRGBA
from visualization_msgs.msg import Marker, MarkerArray


def quat_to_yaw(q) -> float:
    """Extract yaw from a quaternion."""
    siny_cosp = 2.0 * (q.w * q.z + q.x * q.y)
    cosy_cosp = 1.0 - 2.0 * (q.y * q.y + q.z * q.z)
    return math.atan2(siny_cosp, cosy_cosp)


def moved_copy(marker: Marker) -> Marker:
    """
    Copy a marker so that its pose, header and color can change.

    A cone mesh has hundreds of points, and nothing here changes them, so the
    copy shares them. A full copy of a track takes seconds.
    """
    m = copy(marker)
    m.header = deepcopy(marker.header)
    m.pose = deepcopy(marker.pose)
    m.color = deepcopy(marker.color)
    return m


class SensorSim(Node):
    """Filter ground-truth cones by vehicle FOV, accumulate over time."""

    def __init__(self):
        super().__init__('sensor_sim')

        # --- Parameters ---
        self.declare_parameter('fov_deg', 200.0)
        self.declare_parameter('max_range_m', 20.0)
        self.declare_parameter('min_range_m', 0.5)
        self.declare_parameter('detection_hz', 10.0)
        self.declare_parameter('noise_std_m', 0.0)
        self.declare_parameter('false_negative_rate', 0.0)
        self.declare_parameter('seed', 1)

        self._fov_rad = math.radians(
            self.get_parameter('fov_deg').get_parameter_value().double_value)
        self._max_range = self.get_parameter(
            'max_range_m').get_parameter_value().double_value
        self._min_range = self.get_parameter(
            'min_range_m').get_parameter_value().double_value
        detection_hz = self.get_parameter(
            'detection_hz').get_parameter_value().double_value
        self._noise_std = self.get_parameter(
            'noise_std_m').get_parameter_value().double_value
        self._fn_rate = self.get_parameter(
            'false_negative_rate').get_parameter_value().double_value
        seed = int(self.get_parameter('seed').value)

        # A node-local stream, not the process-global `random`: anything
        # else drawing from the global one interleaves with these draws
        # and no run repeats. Identical output also needs identical
        # message timing, which the kinematic stack can promise and
        # Gazebo cannot.
        self._rng = random.Random(seed)

        # --- State ---
        self._all_cones: list = []          # latest ground-truth MarkerArray
        self._veh_x = 0.0
        self._veh_y = 0.0
        self._veh_yaw = 0.0
        self._have_odom = False
        self._accumulated: dict = {}        # (ns, id) -> Marker
        self._published = False             # the detections went out at least once
        self._dimmed: dict = {}             # (ns, id) -> dim colors of an unseen cone
        self._viewers = 0                   # subscribers that have the current cones_viz

        # --- QoS ---
        latch_qos = QoSProfile(
            depth=1,
            reliability=ReliabilityPolicy.RELIABLE,
            durability=DurabilityPolicy.TRANSIENT_LOCAL,
        )

        # --- Subscribers ---
        self.create_subscription(
            MarkerArray, '/lhr/track/cones', self._cones_cb, latch_qos)
        self.create_subscription(
            Odometry, '/lhr/vehicle/odom', self._odom_cb, 10)

        # --- Publishers ---
        self._det_pub = self.create_publisher(
            MarkerArray, '/lhr/sensor/cones_detected', latch_qos)
        self._fov_pub = self.create_publisher(
            MarkerArray, '/lhr/sensor/fov_viz', 10)
        self._viz_pub = self.create_publisher(
            MarkerArray, '/lhr/sensor/cones_viz', 10)

        # --- Timer ---
        self.create_timer(1.0 / detection_hz, self._detect)
        self.get_logger().info(
            f'SensorSim ready  (fov={math.degrees(self._fov_rad):.0f}deg, '
            f'range=[{self._min_range}, {self._max_range}]m, '
            f'hz={detection_hz}, seed={seed}, '
            f'noise={self._noise_std}m, fn={self._fn_rate})')

    # ------------------------------------------------------------------
    def _cones_cb(self, msg: MarkerArray):
        self._all_cones = msg.markers
        self._dimmed.clear()
        self._viewers = 0

    def _odom_cb(self, msg: Odometry):
        self._veh_x = msg.pose.pose.position.x
        self._veh_y = msg.pose.pose.position.y
        self._veh_yaw = quat_to_yaw(msg.pose.pose.orientation)
        self._have_odom = True

    # ------------------------------------------------------------------
    def _detect(self):
        if not self._have_odom or not self._all_cones:
            return

        half_fov = self._fov_rad / 2.0
        known = len(self._accumulated)

        for marker in self._all_cones:
            key = (marker.ns, marker.id)
            if key in self._accumulated:
                continue  # already seen

            cx = marker.pose.position.x
            cy = marker.pose.position.y
            dx = cx - self._veh_x
            dy = cy - self._veh_y
            dist = math.hypot(dx, dy)

            if dist < self._min_range or dist > self._max_range:
                continue

            angle = math.atan2(dy, dx) - self._veh_yaw
            # normalise to [-pi, pi]
            angle = math.atan2(math.sin(angle), math.cos(angle))

            if abs(angle) > half_fov:
                continue

            # false negative
            if self._fn_rate > 0.0 and self._rng.random() < self._fn_rate:
                continue

            # store (with optional noise)
            # The copy keeps the noise off the scene message.
            m = moved_copy(marker)
            m.pose.orientation.w = 1.0

            if self._noise_std > 0.0:
                m.pose.position.x += self._rng.gauss(0, self._noise_std)
                m.pose.position.y += self._rng.gauss(0, self._noise_std)

            self._accumulated[key] = m

        # The meshes make these messages megabytes long, and a late subscriber
        # gets the last detections from the latched topic. So send only news.
        new = len(self._accumulated) > known
        if new or not self._published:
            self._publish_accumulated()
            self._published = True
        self._publish_fov_viz()
        viewers = self._viz_pub.get_subscription_count()
        if viewers and (new or viewers != self._viewers):
            self._publish_cones_viz()
        self._viewers = viewers

    # ------------------------------------------------------------------
    def _publish_accumulated(self):
        msg = MarkerArray()
        # Sort by namespace then ID for deterministic output.
        sorted_markers = sorted(
            self._accumulated.values(), key=lambda m: (m.ns, m.id))
        msg.markers = sorted_markers
        self._det_pub.publish(msg)

    def _publish_cones_viz(self):
        """Publish all cones: detected at full color, unseen dim/transparent."""
        msg = MarkerArray()
        now = self.get_clock().now().to_msg()
        for marker in self._all_cones:
            key = (marker.ns, marker.id)
            detected = key in self._accumulated

            m = moved_copy(marker)
            m.header.frame_id = 'map'
            m.header.stamp = now
            m.ns = marker.ns + '_viz'
            m.action = Marker.ADD
            m.pose.orientation.w = 1.0

            if not detected:
                # dim: same hue but low alpha and desaturated
                c = marker.color
                if key not in self._dimmed:
                    self._dimmed[key] = [
                        ColorRGBA(r=c.r * .4 + .2, g=c.g * .4 + .2, b=c.b * .4 + .2, a=c.a)
                        for c in marker.colors]
                m.colors = self._dimmed[key]
                m.color = ColorRGBA(
                    r=c.r * 0.4 + 0.2,
                    g=c.g * 0.4 + 0.2,
                    b=c.b * 0.4 + 0.2,
                    a=0.25)

            msg.markers.append(m)
        self._viz_pub.publish(msg)

    def _publish_fov_viz(self):
        """Publish FOV frustum as a LINE_STRIP arc + two range lines."""
        half_fov = self._fov_rad / 2.0
        arc_steps = 30

        arc = Marker()
        arc.header.frame_id = 'map'
        arc.header.stamp = self.get_clock().now().to_msg()
        arc.ns = 'fov'
        arc.id = 0
        arc.type = Marker.LINE_STRIP
        arc.action = Marker.ADD
        arc.scale.x = 0.08
        arc.color = ColorRGBA(r=1.0, g=1.0, b=0.0, a=0.5)
        arc.pose.orientation.w = 1.0

        # start ray
        arc.points.append(Point(x=self._veh_x, y=self._veh_y, z=0.0))

        # outer arc
        for i in range(arc_steps + 1):
            a = self._veh_yaw - half_fov + self._fov_rad * i / arc_steps
            arc.points.append(Point(
                x=self._veh_x + self._max_range * math.cos(a),
                y=self._veh_y + self._max_range * math.sin(a),
                z=0.0))

        # close back to vehicle
        arc.points.append(Point(x=self._veh_x, y=self._veh_y, z=0.0))

        msg = MarkerArray()
        msg.markers.append(arc)
        self._fov_pub.publish(msg)


def main():
    """Entry point."""
    rclpy.init()
    node = SensorSim()
    try:
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    node.destroy_node()
    rclpy.try_shutdown()
