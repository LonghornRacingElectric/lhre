#!/usr/bin/env python3
"""
Stop the car when the software stack stops being trustworthy.

The software half of the PDR safety loop: the checks in monitors.py, a
heartbeat that only advances while they pass, and a latched trip onto the
emergency topic mission_manager already handles (latch.py). The rule from
the PDR: software may only ever keep the stop loop from firing by actively
saying all is well. It can never block a stop, so silence, a crash or a
hang all read as a fault to whatever listens to the heartbeat.
"""

from ackermann_msgs.msg import AckermannDriveStamped
from diagnostic_msgs.msg import DiagnosticStatus, KeyValue
from lhr_safety.monitors import Fault, SafetyConfig
from lhr_safety.safety_core import (
    config_from_params, PARAMETERS, SafetyCore, status_fields)
from lhr_vehicle import load_vehicle
from nav_msgs.msg import Odometry
import rclpy
from rclpy.node import Node
from rclpy.qos import (
    DurabilityPolicy, qos_profile_sensor_data, QoSProfile, ReliabilityPolicy)
from sensor_msgs.msg import Imu, JointState, PointCloud2
from std_msgs.msg import Bool, String, UInt32
from visualization_msgs.msg import Marker, MarkerArray


class SafetyNode(Node):
    """Run the fault checks and act on them."""

    def __init__(self):
        super().__init__('safety_node')

        vehicle = load_vehicle()
        defaults = SafetyConfig(wheelbase_m=vehicle.wheelbase_m,
                                max_speed_mps=vehicle.max_speed_mps)
        self.declare_parameter('rate_hz', 20.0)
        # The steering encoder's angle; in sim joint_cmd_adapter converts
        # Gazebo's steering joints to it.
        self.declare_parameter('steering_measured_topic', '/lhr/vehicle/steering_measured')
        self.declare_parameter('lidar_topic', '/lhr/lidar/points')
        # The cone map the planner reads (track_builder's cone_topic).
        self.declare_parameter('cone_topic', '/lhr/sensor/cones_detected')
        # The EKF's inputs (lhr_state_estimation's ekf_node defaults).
        self.declare_parameter('imu_topic', '/lhr/imu/data')
        self.declare_parameter('wheel_topic', '/lhr/sensor/wheel_speeds')
        self.declare_parameter('monitor_lidar', defaults.monitor_lidar)
        self.declare_parameter('monitor_imu', defaults.monitor_imu)
        self.declare_parameter('monitor_wheels', defaults.monitor_wheels)
        self.declare_parameter('monitor_perception', defaults.monitor_perception)
        self.declare_parameter('lidar_timeout_s', defaults.lidar_timeout_s)
        self.declare_parameter('perception_timeout_s', defaults.perception_timeout_s)
        self.declare_parameter('odom_timeout_s', defaults.odom_timeout_s)
        self.declare_parameter('imu_timeout_s', defaults.imu_timeout_s)
        self.declare_parameter('wheel_timeout_s', defaults.wheel_timeout_s)
        self.declare_parameter('mission_timeout_s', defaults.mission_timeout_s)
        self.declare_parameter('cmd_timeout_s', defaults.cmd_timeout_s)
        self.declare_parameter('max_position_std_m', defaults.max_position_std_m)
        self.declare_parameter('max_speed_factor', defaults.max_speed_factor)
        self.declare_parameter('geofence_radius_m', defaults.geofence_radius_m)
        self.declare_parameter('steer_angle_tol_rad', defaults.steer_angle_tol_rad)
        self.declare_parameter('steer_angle_window_s', defaults.steer_angle_window_s)
        self.declare_parameter('steer_angle_timeout_s', defaults.steer_angle_timeout_s)
        # Not a Gazebo launch argument on purpose: Gazebo always publishes the
        # measured angle, so requiring it is never optional there.
        self.declare_parameter('require_steer_measurement', defaults.require_steer_measurement)
        self.declare_parameter('steer_min_speed_mps', defaults.steer_min_speed_mps)
        self.declare_parameter('steer_yaw_rate_tol', defaults.steer_yaw_rate_tol)
        self.declare_parameter('steer_rel_tol', defaults.steer_rel_tol)
        self.declare_parameter('steer_window_s', defaults.steer_window_s)

        def param(name):
            return self.get_parameter(name).value

        self._config = config_from_params({name: param(name) for name in PARAMETERS}, vehicle)
        self._core = SafetyCore(self._config, self._now())
        self._monitor = self._core.monitor

        self._emergency_pub = self.create_publisher(
            Bool, '/lhr/mission/emergency', 10)
        self._heartbeat_pub = self.create_publisher(
            UInt32, '/lhr/safety/heartbeat', 10)
        self._status_pub = self.create_publisher(
            DiagnosticStatus, '/lhr/safety/status', 10)

        if self._config.monitor_lidar:
            # Only arrival matters, so skip deserializing a cloud that can
            # be close to a megabyte.
            self.create_subscription(
                PointCloud2, param('lidar_topic'), self._lidar_cb,
                qos_profile_sensor_data, raw=True)
        if self._config.monitor_perception:
            # The planner's own QoS, so the latched map arrives as it would there.
            self.create_subscription(
                MarkerArray, param('cone_topic'), self._cones_cb,
                QoSProfile(depth=1, reliability=ReliabilityPolicy.RELIABLE,
                           durability=DurabilityPolicy.TRANSIENT_LOCAL))
        if self._config.monitor_imu:
            self.create_subscription(Imu, param('imu_topic'), self._imu_cb, 10)
        if self._config.monitor_wheels:
            # Only arrival matters, like the cloud.
            self.create_subscription(
                JointState, param('wheel_topic'), self._wheels_cb, 10, raw=True)
        self.create_subscription(
            Odometry, '/lhr/vehicle/odom', self._odom_cb, 10)
        self.create_subscription(
            AckermannDriveStamped, '/lhr/vehicle/cmd', self._cmd_cb, 10)
        self.create_subscription(
            JointState, param('steering_measured_topic'), self._steering_cb, 10)
        self.create_subscription(
            String, '/lhr/mission/status', self._status_cb, 10)
        self.create_subscription(
            Bool, '/lhr/mission/reset', self._reset_cb, 10)

        self.create_timer(1.0 / float(param('rate_hz')), self._tick)
        on = {True: 'on', False: 'off'}
        cones = param('cone_topic') if self._config.monitor_perception else 'off'
        self.get_logger().info(
            f'Safety monitor up (lidar check {on[self._config.monitor_lidar]}, '
            f'cone map {cones}, IMU {on[self._config.monitor_imu]}, wheel speeds '
            f'{on[self._config.monitor_wheels]}, geofence '
            f'{self._config.geofence_radius_m:.0f} m)')

    def _now(self) -> float:
        return self.get_clock().now().nanoseconds * 1e-9

    def _lidar_cb(self, _msg):
        self._monitor.on_lidar(self._now())

    def _cones_cb(self, msg: MarkerArray):
        stamps = [m.header.stamp.sec + m.header.stamp.nanosec * 1e-9
                  for m in msg.markers if m.action == Marker.ADD]
        self._monitor.on_cone_map(self._now(), max(stamps, default=None))

    def _imu_cb(self, msg: Imu):
        self._monitor.on_imu(self._now(), msg.angular_velocity.z)

    def _wheels_cb(self, _msg):
        self._monitor.on_wheels(self._now())

    def _cmd_cb(self, msg: AckermannDriveStamped):
        self._monitor.on_command(self._now(), msg.drive.steering_angle)

    def _steering_cb(self, msg: JointState):
        if msg.position:
            self._monitor.on_steering(self._now(), msg.position[0])

    def _odom_cb(self, msg: Odometry):
        pose, twist = msg.pose, msg.twist.twist
        self._monitor.on_odom(
            self._now(),
            pose.pose.position.x, pose.pose.position.y,
            twist.linear.x, twist.linear.y, twist.angular.z,
            pose.covariance[0], pose.covariance[7])

    def _status_cb(self, msg: String):
        self._core.on_mission_status(self._now(), msg.data)

    def _reset_cb(self, msg: Bool):
        cleared = self._core.on_reset(msg.data)
        if cleared != Fault.NONE:
            self.get_logger().info(f'Reset clears latched {cleared.name}')

    def _tick(self):
        tick = self._core.tick(self._now())
        decision = tick.decision
        if decision.newly_tripped:
            self.get_logger().error(
                f'Safety trip: {tick.live.name} in {tick.mission_state}')
        if decision.emergency:
            self._emergency_pub.publish(Bool(data=True))
        if decision.heartbeat is not None:
            self._heartbeat_pub.publish(UInt32(data=decision.heartbeat))
        self._status_pub.publish(self._status(tick))

    def _status(self, tick) -> DiagnosticStatus:
        level, message, values = status_fields(tick)
        status = DiagnosticStatus()
        status.name = 'lhr_safety'
        status.hardware_id = 'safety_node'
        status.level = DiagnosticStatus.OK if level == 'OK' else DiagnosticStatus.ERROR
        status.message = message
        status.values = [KeyValue(key=key, value=value) for key, value in values]
        return status


def main():
    """Entry point."""
    rclpy.init()
    node = SafetyNode()
    try:
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    node.destroy_node()
    rclpy.try_shutdown()


if __name__ == '__main__':
    main()
