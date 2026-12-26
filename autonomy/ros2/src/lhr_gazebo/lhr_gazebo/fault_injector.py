#!/usr/bin/env python3
"""
Inject one fault into a running Gazebo stack, to test lhr_safety (#117).

Sim only, and only started when the launch sets fault:=<kind>. A topic
fault works by relaying: the launch remaps the producer onto an input topic
and this node republishes it, dropping, freezing or corrupting it once the
fault starts. A process fault kills or pauses a node instead. A phone fault is
done by the phone of the run (testing/tools/gate/phone_go.py), and remote_stop
by the plant. In each case
the node publishes one event on /lhr/sim/fault at the moment the fault
starts (and another when a timed fault ends), which the analysis measures
from.

The fault starts fault_after_s after the mission first reports DRIVING, and
once the car is at least fault_min_speed_mps fast (0 = any speed) in a turn of
at least fault_min_curvature (1/m, 0 = also on a straight), and lasts
fault_duration_s (0 = until shutdown). Both come from the clean plant
odometry the launch wires to PLANT_ODOM, never the estimate a fault corrupts.
A time alone is not enough: on the oval the 8 m/s tier was at a tight end,
doing 5.3 m/s, every time 25 s came round (#207).
"""

from array import array
from dataclasses import dataclass
import math
import signal
import subprocess
from typing import Optional, Tuple

from ackermann_msgs.msg import AckermannDriveStamped
from nav_msgs.msg import Odometry
import numpy as np
import rclpy
from rclpy.duration import Duration
from rclpy.node import Node
from rclpy.qos import DurabilityPolicy, QoSProfile, ReliabilityPolicy
from rclpy.serialization import deserialize_message
from rclpy.time import Time
from sensor_msgs.msg import Imu, JointState, PointCloud2
from std_msgs.msg import Bool, String


@dataclass(frozen=True)
class FaultKind:
    """What one fault kind does and what catches it: a safety check, the phone or the mission."""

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


EKF = 'lib/lhr_state_estimation/ekf_node_cpp'
CONTROLLER = 'lib/lhr_control/pursuit_node_cpp'
MISSION = 'lib/lhr_mission_manager/mission_manager_cpp'
# The launch starts one of the two, by the event.
PLANNER = 'lib/lhr_(track_builder/track_builder|skidpad_planner/skidpad_planner)_cpp'
DETECTOR = 'lib/lhr_lidar_cone_detector/lidar_cone_detector_cpp'
FUSION = 'lib/lhr_camera_lidar_fusion/camera_lidar_fusion_cpp'
ODOM = '/lhr/vehicle/odom'
CMD = '/lhr/vehicle/cmd'
IMU = '/lhr/imu/data'
WHEELS = '/lhr/sensor/wheel_speeds'
CLOUD = '/lhr/lidar/points'
# How old lidar_old makes a cloud. safety_node accepts 0.5 s.
OLD_CLOUD_S = 2.0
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
        'LIDAR_STALE', CLOUD + '_raw', CLOUD, PointCloud2, needs=(('perception', 'lidar'),)),
    # A covered window: the clouds arrive at their rate, but no beam comes
    # back. The Mid-360 puts such a beam at the origin (#614).
    'lidar_blind': FaultKind(
        'LIDAR_BLIND', CLOUD + '_raw', CLOUD, PointCloud2, needs=(('perception', 'lidar'),)),
    # The clouds arrive at their rate, but each one is an old scan (#614).
    'lidar_old': FaultKind(
        'LIDAR_STALE', CLOUD + '_raw', CLOUD, PointCloud2, needs=(('perception', 'lidar'),)),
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
    # No EMERGENCY follows: the node that would go there is dead. Each
    # plant's stand-in for the car's hardware loop stops the car (#290).
    'mission_kill': FaultKind('MISSION_STALE', process=MISSION, sig=signal.SIGKILL),
    # The controller keeps the last path until it is 1 s old (#614).
    'planner_kill': FaultKind('PATH_STALE', process=PLANNER, sig=signal.SIGKILL),
    # The planner still sends a path, from the last cone map that it got (#353).
    'detector_kill': FaultKind(
        'PERCEPTION_STALE', process=DETECTOR, sig=signal.SIGKILL,
        needs=(('perception', 'lidar'),)),
    'fusion_kill': FaultKind(
        'PERCEPTION_STALE', process=FUSION, sig=signal.SIGKILL,
        needs=(('perception', 'lidar'), ('enable_camera_lidar_fusion', 'true'))),
    # A person presses STOP, or the phone goes silent (#619). The checker of the
    # phone catches both, not safety_node.
    'phone_stop': FaultKind('PHONE_ESTOP', needs=(('phone_estop', 'true'),)),
    'phone_lost': FaultKind('PHONE_ESTOP', needs=(('phone_estop', 'true'),)),
    # The relay of the remote stop opens the shutdown circuit, and no node of the
    # stack says so. Only mission_manager can see it (#649).
    'remote_stop': FaultKind('SHUTDOWN_OPEN', needs=(('plant', 'fmu'), ('safety', 'true'))),
}


def blind_cloud(cloud: PointCloud2) -> PointCloud2:
    """Return the cloud with every point at the origin, as beams that did not come back."""
    points = np.array(cloud.data, dtype=np.uint8).reshape(-1, cloud.point_step)
    for field in cloud.fields:
        if field.name in ('x', 'y', 'z'):
            points[:, field.offset:field.offset + 4] = 0
    cloud.data = array('B', points.tobytes())
    return cloud


def old_cloud(cloud: PointCloud2) -> PointCloud2:
    """Return the cloud with its stamp and its point times OLD_CLOUD_S earlier."""
    age = Duration(seconds=OLD_CLOUD_S)
    cloud.header.stamp = (Time.from_msg(cloud.header.stamp) - age).to_msg()
    for field in cloud.fields:
        if field.name == 'timestamp':
            points = np.array(cloud.data, dtype=np.uint8).reshape(-1, cloud.point_step)
            times = points[:, field.offset:field.offset + 8]
            times[:] = (times.copy().view(np.float64) - age.nanoseconds).view(np.uint8)
            cloud.data = array('B', points.tobytes())
    return cloud


class FaultClock:
    """Decide when the fault starts and ends. ROS-free so it is testable."""

    def __init__(self, after_s: float, duration_s: float, min_speed_mps: float = 0.0,
                 min_curvature: float = 0.0):
        self.after_s = after_s
        self._after = after_s
        self._duration = duration_s
        self.min_speed_mps = min_speed_mps
        self.min_curvature = min_curvature
        self._driving_since: Optional[float] = None
        self.started_at: Optional[float] = None
        self.ended = False
        # The delay is over but the car is too slow, or not in a turn.
        self.waiting = False

    def update(self, now: float, driving: bool, speed: float = math.inf,
               curvature: float = math.inf) -> str:
        """Return 'start', 'end' or '' for this instant."""
        if self._driving_since is None:
            if driving:
                self._driving_since = now
            return ''
        if self.started_at is None:
            if now - self._driving_since < self._after:
                return ''
            # No gate starts at any value, NaN included.
            if ((self.min_speed_mps <= 0.0 or speed >= self.min_speed_mps)
                    and (self.min_curvature <= 0.0 or curvature >= self.min_curvature)):
                self.started_at = now
                self.waiting = False
                return 'start'
            self.waiting = True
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
        self.declare_parameter('fault_min_curvature', 0.0)
        self._kind = self.get_parameter('fault').value
        if self._kind not in FAULTS:
            raise ValueError(
                f'Unknown fault {self._kind!r}, expected one of {sorted(FAULTS)}')
        self._fault = FAULTS[self._kind]
        # rclpy's Node keeps its own clock in an attribute named _clock.
        self._fault_clock = FaultClock(
            float(self.get_parameter('fault_after_s').value),
            float(self.get_parameter('fault_duration_s').value),
            float(self.get_parameter('fault_min_speed_mps').value),
            float(self.get_parameter('fault_min_curvature').value))
        for name in ('min_speed_mps', 'min_curvature'):
            gate = getattr(self._fault_clock, name)
            if not (math.isfinite(gate) and gate >= 0.0):
                # NaN never opens the gate and inf never closes it: either way
                # the fault would silently never fire.
                raise ValueError(f'fault_{name} must be a finite number >= 0, got {gate}')
        self._driving = False
        # No odometry yet reads as standing still, so each gate waits.
        self._speed = 0.0
        self._curvature = 0.0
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
            # Clouds pass through as bytes, and only a fault looks inside one.
            self._out = self.create_publisher(f.msg, f.dst, 10)
            self.create_subscription(f.msg, f.src, self._relay_cb, 10,
                                     raw=f.msg is PointCloud2)

        if self._kind == 'remote_stop':
            self._relay_pub = self.create_publisher(Bool, '/lhr/sim/remote_stop', latched)

        self.create_timer(0.02, self._tick)
        self.get_logger().warning(
            f'Fault injector armed: {self._kind} (expect {f.expect}), '
            f'{self._fault_clock.after_s:.1f} s after DRIVING, at '
            f'{self._fault_clock.min_speed_mps:g} m/s and '
            f'{self._fault_clock.min_curvature:g} 1/m or more')

    def _now(self) -> float:
        return self.get_clock().now().nanoseconds * 1e-9

    def _status_cb(self, msg: String):
        self._driving = msg.data == 'DRIVING'

    def _plant_cb(self, msg: Odometry):
        v = msg.twist.twist.linear
        self._speed = math.hypot(v.x, v.y)
        # Below 0.5 m/s, the noise of the yaw rate would look like a turn.
        self._curvature = (abs(msg.twist.twist.angular.z) / self._speed
                           if self._speed >= 0.5 else 0.0)
        self._plant_seen = True

    def _tick(self):
        clock = self._fault_clock
        edge = clock.update(self._now(), self._driving, self._speed, self._curvature)
        if clock.waiting and not self._told_waiting:
            # Once, so a gate that never opens is in the launch log, not
            # only a no_fault row.
            self._told_waiting = True
            source = ('' if self._plant_seen else
                      f', and nothing has arrived on {PLANT_ODOM}')
            self.get_logger().warning(
                f'{self._kind} is due but waits for {clock.min_speed_mps:g} m/s and '
                f'{clock.min_curvature:g} 1/m: the plant is at {self._speed:.2f} m/s and '
                f'{self._curvature:.3f} 1/m{source}')
        if not edge:
            return
        f = self._fault
        # Announce first: pkill blocks, and the scorer times from this event.
        self._event_pub.publish(String(data=f'{edge} {self._kind} {f.expect}'))
        self.get_logger().warning(f'Fault {edge}: {self._kind}')
        if self._kind == 'remote_stop':
            self._relay_pub.publish(Bool(data=edge == 'start'))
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
        if kind == 'lidar_blind':
            msg = blind_cloud(deserialize_message(msg, PointCloud2))
        elif kind == 'lidar_old':
            msg = old_cloud(deserialize_message(msg, PointCloud2))
        elif kind == 'odom_nan':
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
