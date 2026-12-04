"""
safety_node's parity adapter: both SafetyCores on the node's recorded inputs.

``ros2 run lhr_cpp parity --adapter lhr_safety.parity:SafetyAdapter --sim-time``
replays gate and fault-matrix bags through the Python SafetyCore and the C++
one in lockstep and compares every tick: the emergency, the heartbeat, the
fault shown and live, and the status text (lhr_cpp's README, "Parity
harness"). The node subscribes to what its parameters say, so the adapter
does too: give the run's parameters with ``--params`` (the README says how
for gate bags). /lhr/mission/reset is not an input, since gated runs never
publish it and the harness refuses a bag without an input topic; the unit
tests cover reset on both cores.
"""

import dataclasses

from lhr_safety import safety_core
import lhr_safety_core
from lhr_vehicle import load_vehicle
from visualization_msgs.msg import Marker

# The node's topic parameters and their defaults (safety_node.py).
TOPIC_DEFAULTS = {
    'lidar_topic': '/lhr/lidar/points',
    'cone_topic': '/lhr/sensor/cones_detected',
    'imu_topic': '/lhr/imu/data',
    'wheel_topic': '/lhr/sensor/wheel_speeds',
    'steering_measured_topic': '/lhr/vehicle/steering_measured',
}


def newest_cone_stamp(msg):
    """Return the newest ADD marker's stamp in seconds, or None, as the node reads it."""
    stamps = [m.header.stamp.sec + m.header.stamp.nanosec * 1e-9
              for m in msg.markers if m.action == Marker.ADD]
    return max(stamps, default=None)


class _Node:
    """One SafetyCore fed the way safety_node feeds it."""

    def __init__(self, core, config, status_fields):
        # The node is built before Gazebo's first /clock, when sim time reads 0.
        self.core = core(config, 0.0)
        self.status_fields = status_fields
        # Each input's handler, looked up once, so the timing harness times
        # the call and not the lookup (a fresh binding wrapper for the C++
        # monitor on every message).
        monitor = self.core.monitor
        self._handlers = {
            'lidar': lambda now, _: monitor.on_lidar(now),
            'cones': monitor.on_cone_map,
            'imu': monitor.on_imu,
            'wheels': lambda now, _: monitor.on_wheels(now),
            'cmd': monitor.on_command,
            'steering': monitor.on_steering,
            'odom': lambda now, data: monitor.on_odom(now, *data),
            'status': self.core.on_mission_status,
        }

    def feed(self, name, data, stamp_ns):
        self._handlers[name](stamp_ns * 1e-9, data)
        return None

    def tick(self, stamp_ns):
        tick = self.core.tick(stamp_ns * 1e-9)
        decision = tick.decision
        level, message, values = self.status_fields(tick)
        return {
            'emergency': decision.emergency,
            'heartbeat': decision.heartbeat,
            'newly_tripped': decision.newly_tripped,
            'newly_armed': decision.newly_armed,
            'shown': decision.shown.name,
            'live': tick.live.name,
            'status': {'level': level, 'message': message, 'values': list(values)},
        }


class SafetyAdapter:
    """Feeds both SafetyCores what safety_node would receive and compares its ticks."""

    node_name = 'safety_node'

    def __init__(self, params):
        self.config = safety_core.config_from_params(params, load_vehicle())
        topics = {name: params.get(name, default) for name, default in TOPIC_DEFAULTS.items()}
        # What the node subscribes to with these parameters.
        self.inputs = {
            'odom': '/lhr/vehicle/odom',
            'cmd': '/lhr/vehicle/cmd',
            'steering': topics['steering_measured_topic'],
            'status': '/lhr/mission/status',
        }
        if self.config.monitor_lidar:
            self.inputs['lidar'] = topics['lidar_topic']
        if self.config.monitor_perception:
            self.inputs['cones'] = topics['cone_topic']
        if self.config.monitor_imu:
            self.inputs['imu'] = topics['imu_topic']
        if self.config.monitor_wheels:
            self.inputs['wheels'] = topics['wheel_topic']
        # rclpy's create_timer truncates the period to whole nanoseconds.
        self.tick_period_ns = int(1.0 / float(params.get('rate_hz', 20.0)) * 1e9)

    def decode(self, name, msg):
        if name in ('lidar', 'wheels'):
            return None  # only arrival matters
        if name == 'cones':
            return newest_cone_stamp(msg)
        if name == 'imu':
            return msg.angular_velocity.z
        if name == 'cmd':
            return msg.drive.steering_angle
        if name == 'steering':
            if not msg.position:
                # The node feeds nothing for it, so neither core sees it.
                raise ValueError('measured steering message without a position')
            return msg.position[0]
        if name == 'odom':
            pose, twist = msg.pose, msg.twist.twist
            return (pose.pose.position.x, pose.pose.position.y, twist.linear.x,
                    twist.linear.y, twist.angular.z, pose.covariance[0], pose.covariance[7])
        if name == 'status':
            return msg.data
        raise ValueError(f'unknown input {name}')

    def python(self):
        return _Node(safety_core.SafetyCore, self.config, safety_core.status_fields)

    def cpp(self):
        config = lhr_safety_core.SafetyConfig(**dataclasses.asdict(self.config))
        return _Node(lhr_safety_core.SafetyCore, config, lhr_safety_core.status_fields)
