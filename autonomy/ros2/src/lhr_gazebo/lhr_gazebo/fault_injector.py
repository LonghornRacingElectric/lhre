#!/usr/bin/env python3
"""
Inject one fault into a running Gazebo stack, to test lhr_safety (#117).

Sim only, and only started when the launch sets fault:=<kind>. A topic
fault works by relaying: the launch remaps the producer onto an input topic
and this node republishes it, dropping, freezing or corrupting it once the
fault starts. A process fault kills or pauses a node instead. Either way
the node publishes one event on /lhr/sim/fault at the moment the fault
starts (and another when a timed fault ends), which the analysis measures
from.

The fault starts fault_after_s after the mission first reports DRIVING, and
once the car is at least fault_min_speed_mps fast (0 = any speed), and lasts
fault_duration_s (0 = until shutdown). Speed comes from the clean plant
odometry the launch wires to PLANT_ODOM, never the estimate a fault corrupts.
A time alone is not enough: on the oval the 8 m/s tier was at a tight end,
doing 5.3 m/s, every time 25 s came round (#207).
"""

from dataclasses import dataclass
import math
import signal
import subprocess
from typing import Optional, Tuple

from ackermann_msgs.msg import AckermannDriveStamped
from nav_msgs.msg import Odometry
import rclpy
from rclpy.node import Node
from rclpy.qos import DurabilityPolicy, QoSProfile, ReliabilityPolicy
from sensor_msgs.msg import Imu, JointState, PointCloud2
from std_msgs.msg import String


@dataclass(frozen=True)
class FaultKind:
    """What one fault kind does and which safety check should catch it."""

    expect: str
    # Topic faults: relay in -> out. The launch remaps the producer to `src`
    # (or a consumer to `dst`) to put this node in the middle.
    src: Optional[str] = None
    dst: Optional[str] = None
    msg: Optional[type] = None
    # Process faults: pkill -f pattern and the signal to send.
    process: Optional[str] = None
    sig: Optional[int] = None
    # Launch arguments without which the fault cannot trip its check. The
    # launch refuses the combination rather than score a guaranteed miss.
    needs: Tuple[Tuple[str, str], ...] = ()


EKF = 'lib/lhr_state_estimation/ekf_node'
# Also matches the C++ port's pursuit_node_cpp (#377), the launch default.
CONTROLLER = 'lib/lhr_control/pursuit_node'
# Also matches the C++ port's mission_manager_cpp (#379), the launch default.
MISSION = 'lib/lhr_mission_manager/mission_manager'
ODOM = '/lhr/vehicle/odom'
CMD = '/lhr/vehicle/cmd'
IMU = '/lhr/imu/data'
WHEELS = '/lhr/sensor/wheel_speeds'
# Remapped by the launch to the plant's own odometry.
PLANT_ODOM = '/lhr/sim/plant_odom'

FAULTS = {
    'ekf_kill': FaultKind(
        'ODOM_STALE', process=EKF, sig=signal.SIGKILL,
        needs=(('estimator', 'ekf'),)),
    'controller_kill': FaultKind(
        'CMD_STALE', process=CONTROLLER, sig=signal.SIGKILL),
    'controller_pause': FaultKind(
        'CMD_STALE', process=CONTROLLER, sig=signal.SIGSTOP),
    'odom_nan': FaultKind(
        'EKF_DIVERGED', ODOM + '_raw', ODOM, Odometry),
    'odom_spike': FaultKind(
        'EKF_DIVERGED', ODOM + '_raw', ODOM, Odometry),
    # safety_node only watches the LiDAR under perception:=lidar.
    'lidar_drop': FaultKind(
        'LIDAR_STALE', '/lhr/lidar/points_raw', '/lhr/lidar/points',
        PointCloud2, needs=(('perception', 'lidar'),)),
    'cmd_nan': FaultKind(
        'CMD_INVALID', CMD + '_raw', CMD, AckermannDriveStamped),
    # Only the actuators see the frozen command; safety_node still reads
    # the real one, so the measured steering angle stops following it.
    'steer_freeze': FaultKind(
        'STEER_TRACKING', CMD, CMD + '_actuated', AckermannDriveStamped),
    # The EKF keeps publishing fresh, finite odometry after these (#126), and
    # safety_node only watches its inputs under estimator:=ekf.
    'imu_drop': FaultKind(
        'IMU_STALE', IMU + '_raw', IMU, Imu, needs=(('estimator', 'ekf'),)),
    'wheel_drop': FaultKind(
        'WHEEL_STALE', WHEELS + '_raw', WHEELS, JointState,
        needs=(('estimator', 'ekf'),)),
    # Trips, but nothing in sim stops the car afterwards: the stop goes
    # through the dead node, and the hardware loop the heartbeat feeds on
    # the car is not modelled yet (#290).
    'mission_kill': FaultKind('MISSION_STALE', process=MISSION, sig=signal.SIGKILL),
}


class FaultClock:
    """Decide when the fault starts and ends. ROS-free so it is testable."""

    def __init__(self, after_s: float, duration_s: float, min_speed_mps: float = 0.0):
        self.after_s = after_s
        self._after = after_s
        self._duration = duration_s
        self.min_speed_mps = min_speed_mps
        self._driving_since: Optional[float] = None
        self.started_at: Optional[float] = None
        self.ended = False
        # The delay is over but the car is still under the speed gate.
        self.waiting_for_speed = False

    def update(self, now: float, driving: bool, speed: float = math.inf) -> str:
        """Return 'start', 'end' or '' for this instant."""
        if self._driving_since is None:
            if driving:
                self._driving_since = now
            return ''
        if self.started_at is None:
            if now - self._driving_since < self._after:
                return ''
            # No gate starts at any speed, NaN included.
            if self.min_speed_mps <= 0.0 or speed >= self.min_speed_mps:
                self.started_at = now
                self.waiting_for_speed = False
                return 'start'
            self.waiting_for_speed = True
            return ''
        if (not self.ended and self._duration > 0.0
                and now - self.started_at >= self._duration):
            self.ended = True
            return 'end'
        return ''

    @property
    def active(self) -> bool:
        return self.started_at is not None and not self.ended


class FaultInjector(Node):
    """Relay or kill according to the fault kind, and announce it."""

    def __init__(self):
        super().__init__('fault_injector')
        self.declare_parameter('fault', '')
        self.declare_parameter('fault_after_s', 30.0)
        self.declare_parameter('fault_duration_s', 0.0)
        self.declare_parameter('fault_min_speed_mps', 0.0)
        self._kind = self.get_parameter('fault').value
        if self._kind not in FAULTS:
            raise ValueError(
                f'Unknown fault {self._kind!r}, expected one of {sorted(FAULTS)}')
        self._fault = FAULTS[self._kind]
        # rclpy's Node keeps its own clock in an attribute named _clock.
        self._fault_clock = FaultClock(
            float(self.get_parameter('fault_after_s').value),
            float(self.get_parameter('fault_duration_s').value),
            float(self.get_parameter('fault_min_speed_mps').value))
        gate = self._fault_clock.min_speed_mps
        if not (math.isfinite(gate) and gate >= 0.0):
            # NaN never opens the gate and inf never closes it: either way
            # the fault would silently never fire.
            raise ValueError(f'fault_min_speed_mps must be a finite number >= 0, got {gate}')
        self._driving = False
        # No odometry yet reads as standing still, so a speed gate waits.
        self._speed = 0.0
        self._plant_seen = False
        self._told_waiting = False
        self._spiked = False
        self._frozen_steer: Optional[float] = None

        latched = QoSProfile(depth=10, reliability=ReliabilityPolicy.RELIABLE,
                             durability=DurabilityPolicy.TRANSIENT_LOCAL)
        self._event_pub = self.create_publisher(String, '/lhr/sim/fault', latched)
        self.create_subscription(String, '/lhr/mission/status',
                                 self._status_cb, 10)
        self.create_subscription(Odometry, PLANT_ODOM, self._plant_cb, 10)

        f = self._fault
        if f.src is not None:
            # Reliable like the producers it stands in for: a best-effort
            # relay is invisible to reliable consumers (lidar_cone_detector).
            # Clouds pass through as bytes; nothing here looks inside one.
            self._out = self.create_publisher(f.msg, f.dst, 10)
            self.create_subscription(f.msg, f.src, self._relay_cb, 10,
                                     raw=f.msg is PointCloud2)

        self.create_timer(0.02, self._tick)
        self.get_logger().warning(
            f'Fault injector armed: {self._kind} (expect {f.expect}), '
            f'{self._fault_clock.after_s:.1f} s after DRIVING, at '
            f'{self._fault_clock.min_speed_mps:g} m/s or more')

    def _now(self) -> float:
        return self.get_clock().now().nanoseconds * 1e-9

    def _status_cb(self, msg: String):
        self._driving = msg.data == 'DRIVING'

    def _plant_cb(self, msg: Odometry):
        v = msg.twist.twist.linear
        self._speed = math.hypot(v.x, v.y)
        self._plant_seen = True

    def _tick(self):
        clock = self._fault_clock
        edge = clock.update(self._now(), self._driving, self._speed)
        if clock.waiting_for_speed and not self._told_waiting:
            # Once, so a gate that never opens is in the launch log, not
            # only a no_fault row.
            self._told_waiting = True
            source = ('' if self._plant_seen else
                      f', and nothing has arrived on {PLANT_ODOM}')
            self.get_logger().warning(
                f'{self._kind} is due but waits for {clock.min_speed_mps:g} m/s: '
                f'the plant is at {self._speed:.2f} m/s{source}')
        if not edge:
            return
        f = self._fault
        # Announce first: pkill blocks, and the scorer times from this event.
        self._event_pub.publish(String(data=f'{edge} {self._kind} {f.expect}'))
        self.get_logger().warning(f'Fault {edge}: {self._kind}')
        if f.process is not None:
            if edge == 'start':
                self._signal(f.sig)
            elif f.sig == signal.SIGSTOP:
                self._signal(signal.SIGCONT)

    def _signal(self, sig: int):
        done = subprocess.run(
            ['pkill', f'-{int(sig)}', '-f', self._fault.process], check=False)
        if done.returncode != 0:
            self.get_logger().error(
                f'pkill -{int(sig)} matched no {self._fault.process}: '
                'this run injected nothing')

    def _relay_cb(self, msg):
        if self._fault_clock.active:
            msg = self._corrupt(msg)
            if msg is None:
                return
        self._out.publish(msg)

    def _corrupt(self, msg):
        """Return the faulted message, or None to drop it."""
        kind = self._kind
        if kind in ('lidar_drop', 'imu_drop', 'wheel_drop'):
            return None
        if kind == 'odom_nan':
            msg.pose.pose.position.x = math.nan
        elif kind == 'odom_spike' and not self._spiked:
            # One bad sample, the case the held-sample check exists for.
            self._spiked = True
            msg.twist.twist.linear.x = 410.0
        elif kind == 'cmd_nan':
            msg.drive.steering_angle = math.nan
        elif kind == 'steer_freeze':
            if self._frozen_steer is None:
                self._frozen_steer = msg.drive.steering_angle
            msg.drive.steering_angle = self._frozen_steer
        return msg


def main():
    """Entry point."""
    rclpy.init()
    node = FaultInjector()
    try:
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    node.destroy_node()
    rclpy.try_shutdown()


if __name__ == '__main__':
    main()
