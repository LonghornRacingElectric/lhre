#!/usr/bin/env python3
"""
FSAE driverless mission state machine manager.

States (per FSAE Driverless Supplement 2026, DO.1.1):
    OFF       – system idle
    READY     – checks passed, waiting for go signal
    DRIVING   – executing selected mission
    FINISHED  – mission complete, vehicle stopped
    EMERGENCY – shutdown circuit opened

The state machine, each mission's completion and the skidpad lap count are
in mission_core.py, free of ROS, so this node and the C++ shell
(mission_manager_cpp) are the same decisions with ROS around them (#379).
"""

from geometry_msgs.msg import PoseStamped
from lhr_mission_manager.mission_core import (
    config_from_params, MissionCore, MISSIONS, PARAMETERS)
from nav_msgs.msg import Odometry, Path
import rclpy
from rclpy.node import Node
from rclpy.qos import DurabilityPolicy, QoSProfile, ReliabilityPolicy
from std_msgs.msg import Bool, Float32, String, UInt32


class MissionManager(Node):
    """Driverless mission state machine."""

    def __init__(self):
        super().__init__('mission_manager')

        # --- Parameters ---
        self.declare_parameter('mission', 'autocross')
        self.declare_parameter('auto_go', True)
        self.declare_parameter('ready_hold_sec', 5.0)
        self.declare_parameter('status_hz', 10.0)
        # With safety_node running, READY waits for its heartbeat to have
        # been steady this long (mission_core.MissionConfig says why), and a
        # heartbeat that stops ends READY and DRIVING.
        self.declare_parameter('require_safety_heartbeat', False)
        self.declare_parameter('safety_settle_s', 2.0)

        config = config_from_params(
            {name: self.get_parameter(name).value for name in PARAMETERS})
        status_hz = self.get_parameter('status_hz').get_parameter_value().double_value
        self._core = MissionCore(config)

        if not self._core.known_mission:
            raise ValueError(
                f'Unknown mission "{config.mission}", expected one of {MISSIONS}')

        # --- Subscribers ---
        self.create_subscription(
            Bool, '/lhr/mission/go', self._go_cb, 10)
        self.create_subscription(
            Bool, '/lhr/mission/emergency', self._emergency_cb, 10)
        self.create_subscription(
            Bool, '/lhr/mission/reset', self._reset_cb, 10)
        self.create_subscription(
            Path, '/lhr/track/centerline', self._centerline_cb, 10)
        self.create_subscription(
            Odometry, '/lhr/vehicle/odom', self._odom_cb, 10)
        self.create_subscription(
            Bool, '/lhr/metrics/lap_complete', self._lap_complete_cb, 10)
        if config.require_safety_heartbeat:
            self.create_subscription(
                UInt32, '/lhr/safety/heartbeat', self._heartbeat_cb, 10)
        if config.mission == 'skidpad':
            # Latched: the planner publishes the layout once it has a fit.
            self.create_subscription(PoseStamped, '/lhr/skidpad/layout', self._layout_cb,
                                     QoSProfile(depth=1, reliability=ReliabilityPolicy.RELIABLE,
                                                durability=DurabilityPolicy.TRANSIENT_LOCAL))

        # --- Publishers ---
        self._status_pub = self.create_publisher(
            String, '/lhr/mission/status', 10)
        self._complete_pub = self.create_publisher(
            Bool, '/lhr/mission/complete', 10)
        self._state_num_pub = self.create_publisher(
            Float32, '/lhr/debug/mission_state', 10)

        # --- Timer ---
        self.create_timer(1.0 / status_hz, self._tick)

        self.get_logger().info(
            f'MissionManager ready  (mission={config.mission}, '
            f'auto_go={config.auto_go}, '
            f'ready_hold={config.ready_hold_sec}s)')

    # ------------------------------------------------------------------
    # Callbacks: feed the core
    # ------------------------------------------------------------------
    def _go_cb(self, msg: Bool):
        self._core.on_go(msg.data)

    def _emergency_cb(self, msg: Bool):
        self._core.on_emergency(msg.data)

    def _reset_cb(self, msg: Bool):
        self._core.on_reset(msg.data)

    def _centerline_cb(self, msg: Path):
        self._core.on_centerline(len(msg.poses))

    def _odom_cb(self, msg: Odometry):
        p, q = msg.pose.pose.position, msg.pose.pose.orientation
        v = msg.twist.twist.linear
        self._log(self._core.on_odom(p.x, p.y, q.x, q.y, q.z, q.w, v.x, v.y))
        if not self._core.odom_finite:
            self.get_logger().warning(
                'Ignored a NaN or an infinity in the odometry.',
                throttle_duration_sec=5.0)

    def _lap_complete_cb(self, msg: Bool):
        self._core.on_lap_complete(msg.data)

    def _layout_cb(self, msg: PoseStamped):
        p, q = msg.pose.position, msg.pose.orientation
        self._core.on_layout(p.x, p.y, q.x, q.y, q.z, q.w)

    def _heartbeat_cb(self, _msg: UInt32):
        self._core.on_heartbeat(self._now_ns())

    def _now_ns(self) -> int:
        return self.get_clock().now().nanoseconds

    def _log(self, notes):
        logger = self.get_logger()
        for note in notes:
            # rclpy keeps one severity for each calling line and raises on
            # another one, so each level has its own line.
            if note.level == 'error':
                logger.error(note.text)
            elif note.level == 'warn':
                logger.warn(note.text)
            else:
                logger.info(note.text)

    # ------------------------------------------------------------------
    # State machine tick
    # ------------------------------------------------------------------
    def _tick(self):
        """Evaluate transitions, then publish current status."""
        tick = self._core.tick(self._now_ns())
        self._log(tick.notes)
        self._status_pub.publish(String(data=tick.state))
        self._complete_pub.publish(Bool(data=tick.complete))
        self._state_num_pub.publish(Float32(data=tick.state_num))


def main():
    """Entry point."""
    rclpy.init()
    node = MissionManager()
    try:
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    node.destroy_node()
    rclpy.try_shutdown()
