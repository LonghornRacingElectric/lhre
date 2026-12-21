#!/usr/bin/env python3
"""
Adapter: AckermannDriveStamped -> individual joint commands for Gazebo.

Publishes:
  - 2x Float64 for steering joint positions (Ackermann-corrected angles)
  - 4x Float64 for wheel joint velocities (differential-corrected speeds)
  - /lhr/vehicle/steering_measured: the steering joints' actual angles from
    Gazebo, as the one bicycle-equivalent angle the car's steering encoder
    will report. safety_node checks it against the command (#208).

Gazebo's joint controllers hold their last target, so without a timeout a
dead controller would leave the car driving on its last command. The real
car's actuators stop when commands stop (the VCU watchdog and the hardware
safety loop), so the adapter does the same: no command for cmd_timeout_s
zeroes the wheel speeds. Steering holds where it was.

The wheel joints follow their velocity command with up to 1e6 N m, so a
step to speed 0 would lock all four wheels at speed and slide the car at
about 1 g, harder than any brake Orion has. The locked front tyres also
knock Gazebo's 0.1 kg steering knuckles off their commanded angle, out to
the joint stops, and safety_node reads that as a stuck actuator. A falling
speed command therefore ramps down no faster than autonomy.yml's spring
brake (ebs_decel_mps2), which keeps the tyres rolling.

On the car, a safety heartbeat that stops opens the hardware loop and fires
the spring brake, whatever software is still alive. The FMU plant stands in
for that loop in sim_fmu. On this plant the adapter does it (#290): no
/lhr/safety/heartbeat for heartbeat_timeout_s, while the mission can move,
ramps the wheels down at ebs_decel_mps2 until the mission resets to OFF.
It follows sim_fmu's ShutdownLoop heartbeat rule, but only that rule: a
latch or EMERGENCY still stops the car through mission_manager here.
"""

import math

from ackermann_msgs.msg import AckermannDriveStamped
from lhr_vehicle import load_vehicle
import rclpy
from rclpy.node import Node
from sensor_msgs.msg import JointState
from std_msgs.msg import Float64, String, UInt32

STEERING_JOINTS = ('front_left_steering_joint', 'front_right_steering_joint')
# The mission states in which the car can move. The heartbeat stop counts only
# in them, as sim_fmu's ShutdownLoop does, so the tail of a reset cannot brake
# the next run.
ARMED = ('READY', 'DRIVING')


def bicycle_angle(left: float, right: float) -> float:
    """
    Return the center steering angle that puts the wheels at left and right.

    The inverse of _ackermann_angles: the turn radius is the mean of the
    two wheels' L / tan(angle), so tan(center) is the harmonic mean of
    their tangents, whatever the track.
    """
    tl, tr = math.tan(left), math.tan(right)
    if abs(tl + tr) < 1e-12:
        return 0.0
    return math.atan(2.0 * tl * tr / (tl + tr))


class JointCmdAdapter(Node):

    def __init__(self):
        super().__init__('joint_cmd_adapter')

        veh = load_vehicle()
        self._wheelbase = veh.wheelbase_m
        self._track = veh.track_m
        self._wheel_radius = veh.wheel_radius_m
        self._max_steer = veh.max_steer_rad
        self._max_decel = veh.brakes.ebs_decel_mps2
        self._speed = 0.0  # the speed the wheels were last sent

        # 0 disables the timeout.
        self.declare_parameter('cmd_timeout_s', 0.3)
        self._cmd_timeout = float(self.get_parameter('cmd_timeout_s').value)
        self._last_cmd = None
        self._timed_out = False
        self._steer = 0.0  # the steering angle last sent, after the clamp

        # The hardware loop's heartbeat watchdog. 0 disables it.
        self.declare_parameter('heartbeat_timeout_s', 0.25)
        self._heartbeat_timeout = float(self.get_parameter('heartbeat_timeout_s').value)
        if not math.isfinite(self._heartbeat_timeout) or self._heartbeat_timeout < 0.0:
            raise ValueError('heartbeat_timeout_s must be finite and not negative (0 disables)')
        self._last_heartbeat = None
        # The last mission status persists, so a dead mission_manager still
        # counts as armed.
        self._mission = None
        self._braking = False  # the heartbeat stop is open
        self._ramp_time = None  # when the brake ramp last advanced

        self._sub = self.create_subscription(
            AckermannDriveStamped, '/lhr/vehicle/cmd', self._cmd_cb, 10)
        self.create_subscription(
            JointState, '/lhr/vehicle/steering_joint_states', self._joints_cb, 10)
        self._pub_measured = self.create_publisher(
            JointState, '/lhr/vehicle/steering_measured', 10)
        if self._heartbeat_timeout > 0.0:
            self.create_subscription(
                UInt32, '/lhr/safety/heartbeat',
                lambda _msg: self._on_heartbeat(self._now()), 10)
            self.create_subscription(
                String, '/lhr/mission/status', lambda msg: self._on_mission(msg.data), 10)

        # Steering position publishers
        self._pub_steer_fl = self.create_publisher(
            Float64,
            '/model/fsae_vehicle/joint/front_left_steering_joint/cmd_pos', 10)
        self._pub_steer_fr = self.create_publisher(
            Float64,
            '/model/fsae_vehicle/joint/front_right_steering_joint/cmd_pos', 10)

        # Wheel velocity publishers
        self._pub_vel_fl = self.create_publisher(
            Float64,
            '/model/fsae_vehicle/joint/front_left_wheel_joint/cmd_vel', 10)
        self._pub_vel_fr = self.create_publisher(
            Float64,
            '/model/fsae_vehicle/joint/front_right_wheel_joint/cmd_vel', 10)
        self._pub_vel_rl = self.create_publisher(
            Float64,
            '/model/fsae_vehicle/joint/rear_left_wheel_joint/cmd_vel', 10)
        self._pub_vel_rr = self.create_publisher(
            Float64,
            '/model/fsae_vehicle/joint/rear_right_wheel_joint/cmd_vel', 10)

        # The heartbeat stop brakes on this timer, so it does not need
        # commands to arrive.
        if self._cmd_timeout > 0.0 or self._heartbeat_timeout > 0.0:
            self.create_timer(0.05, lambda: self._tick(self._now()))

        self.get_logger().info(
            f'JointCmdAdapter ready  (L={self._wheelbase}, '
            f'track={self._track}, max_steer={self._max_steer}, '
            f'cmd_timeout={self._cmd_timeout}s, '
            f'heartbeat_timeout={self._heartbeat_timeout}s)')

    def _now(self) -> float:
        return self.get_clock().now().nanoseconds * 1e-9

    # ------------------------------------------------------------------
    def _tick(self, now: float):
        if self._cmd_timeout > 0.0:
            self._watchdog(now)
        self._heartbeat_watch(now)

    def _watchdog(self, now: float):
        """Zero the wheel speeds once commands have stopped arriving."""
        if self._last_cmd is None or self._timed_out:
            return
        age = now - self._last_cmd
        # A clock that jumped backwards (a sim reset) is treated as a
        # timeout too, rather than as a command from the future.
        if age > self._cmd_timeout or age < 0.0:
            self._timed_out = True
            self._speed = 0.0
            self.get_logger().warning(
                f'No command for {self._cmd_timeout:.2f} s, stopping wheels')
            for pub in (self._pub_vel_fl, self._pub_vel_fr,
                        self._pub_vel_rl, self._pub_vel_rr):
                pub.publish(Float64(data=0.0))

    def _on_heartbeat(self, now: float):
        """Record a safety heartbeat. Only its arrival time matters."""
        self._last_heartbeat = now

    def _on_mission(self, state: str):
        """Follow the mission state. OFF, which comes only after a reset, closes the stop."""
        self._mission = state
        if state == 'OFF' and self._braking:
            self._braking = False
            self._ramp_time = None
            self.get_logger().info('Mission reset to OFF: heartbeat stop released')

    def _heartbeat_watch(self, now: float):
        """Open the heartbeat stop when the heartbeat stalls, and brake while it is open."""
        if self._heartbeat_timeout <= 0.0:
            return
        if (not self._braking and self._mission in ARMED
                and self._last_heartbeat is not None):
            gap = now - self._last_heartbeat
            # A clock that jumped backwards (a sim reset) opens it too, as it
            # stops the wheels in _watchdog.
            if gap > self._heartbeat_timeout or gap < 0.0:
                self._braking = True
                self._ramp_time = now
                lost = ('Clock jumped back past the last safety heartbeat' if gap < 0.0
                        else f'No safety heartbeat for {gap:.2f} s')
                self.get_logger().warning(
                    f'{lost}: braking at {self._max_decel:.1f} m/s^2 until the '
                    'mission resets to OFF')
        if self._braking:
            self._ramp(now)
            self._send_wheels()

    def _ramp(self, now: float) -> float:
        """Bring the wheel speed toward 0 at the spring brake's rate, up to now."""
        dt = now - self._ramp_time
        self._ramp_time = now
        if dt < 0.0:
            # A clock that jumped backwards leaves nothing to ramp from: stop.
            self._speed = 0.0
        elif self._speed > 0.0:
            self._speed = max(0.0, self._speed - self._max_decel * dt)
        else:
            self._speed = min(0.0, self._speed + self._max_decel * dt)
        return self._speed

    def _joints_cb(self, msg: JointState):
        angles = dict(zip(msg.name, msg.position))
        if not all(name in angles for name in STEERING_JOINTS):
            return
        out = JointState()
        out.header = msg.header
        out.name = ['steering']
        out.position = [bicycle_angle(*(angles[name] for name in STEERING_JOINTS))]
        self._pub_measured.publish(out)

    def _cmd_cb(self, msg: AckermannDriveStamped):
        self._apply(msg.drive.speed, msg.drive.steering_angle, self._now())

    def _apply(self, speed: float, steering_angle: float, now: float):
        if self._timed_out:
            self.get_logger().info('Commands resumed')
        if self._braking:
            # The loop is open: the spring brake sets the speed, not the
            # controller. Steering still follows the command.
            self._ramp(now)
        else:
            self._brake_limited(speed, now)
        self._last_cmd = now
        self._timed_out = False
        self._steer = max(-self._max_steer, min(self._max_steer, steering_angle))

        left_angle, right_angle = self._ackermann_angles(self._steer)
        self._pub_steer_fl.publish(Float64(data=left_angle))
        self._pub_steer_fr.publish(Float64(data=right_angle))
        self._send_wheels()

    def _send_wheels(self):
        """Publish the four wheel speeds for the current speed and steering."""
        fl_vel, fr_vel, rl_vel, rr_vel = self._wheel_velocities(self._speed, self._steer)
        self._pub_vel_fl.publish(Float64(data=fl_vel))
        self._pub_vel_fr.publish(Float64(data=fr_vel))
        self._pub_vel_rl.publish(Float64(data=rl_vel))
        self._pub_vel_rr.publish(Float64(data=rr_vel))

    def _brake_limited(self, speed: float, now: float) -> float:
        """Return the speed to send: a falling command no faster than the spring brake."""
        dt = None if self._last_cmd is None else now - self._last_cmd
        # Speeding up, holding, or no earlier command or a clock that jumped
        # backwards (a sim reset) to ramp from: follow the command.
        if speed >= self._speed or self._speed <= 0.0 or dt is None or dt < 0.0:
            self._speed = speed
        else:
            self._speed = max(speed, self._speed - self._max_decel * dt)
        return self._speed

    # ------------------------------------------------------------------
    def _ackermann_angles(self, steer_center: float):
        """
        Return (left_angle, right_angle) using Ackermann geometry.

        Positive steer = turn left.  When turning left the left wheel is
        the inner wheel (turns more) and the right is outer (turns less).
        """
        if abs(steer_center) < 1e-6:
            return 0.0, 0.0

        L, half_track = self._wheelbase, self._track / 2.0
        R = L / math.tan(abs(steer_center))
        inner = math.atan(L / (R - half_track))
        outer = math.atan(L / (R + half_track))

        if steer_center > 0:          # turning left
            return inner, outer
        else:                          # turning right
            return -outer, -inner

    # ------------------------------------------------------------------
    def _wheel_velocities(self, speed: float, steer_center: float):
        """
        Return (fl, fr, rl, rr) angular velocities in rad/s.

        Accounts for different turn radii at each wheel.
        """
        L, half_track, r = self._wheelbase, self._track / 2.0, self._wheel_radius
        omega_base = speed / r

        if abs(steer_center) < 1e-6:
            return omega_base, omega_base, omega_base, omega_base

        R = L / math.tan(abs(steer_center))
        omega_yaw = speed / R          # yaw rate of the vehicle

        # Rear wheels
        rl_omega = omega_yaw * (R - half_track) / r
        rr_omega = omega_yaw * (R + half_track) / r

        # Front wheels (further from ICR due to wheelbase offset)
        R_fl = math.sqrt(L**2 + (R - half_track)**2)
        R_fr = math.sqrt(L**2 + (R + half_track)**2)
        fl_omega = omega_yaw * R_fl / r
        fr_omega = omega_yaw * R_fr / r

        if steer_center < 0:           # turning right, swap inner/outer
            rl_omega, rr_omega = rr_omega, rl_omega
            fl_omega, fr_omega = fr_omega, fl_omega

        return fl_omega, fr_omega, rl_omega, rr_omega


def main(args=None):
    rclpy.init(args=args)
    node = JointCmdAdapter()
    rclpy.spin(node)
    node.destroy_node()
    rclpy.try_shutdown()


if __name__ == '__main__':
    main()
