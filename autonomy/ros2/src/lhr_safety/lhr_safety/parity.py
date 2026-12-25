"""
safety_node's parity adapter: the SafetyCore on the node's recorded inputs.

``ros2 run lhr_cpp parity --adapter lhr_safety.parity:SafetyAdapter --sim-time``
replays gate and fault-matrix bags through the core and compares every tick
with an earlier build's: the emergency, the heartbeat, the fault shown and
live, and the status text (lhr_cpp's README, "Parity harness"). The node
subscribes to what its parameters say, so the adapter does too: give the
run's parameters with ``--params`` (the README says how for gate bags).
/lhr/mission/reset is not an input, since gated runs never publish it and
the harness refuses a bag without an input topic; the unit tests cover reset.
"""

from lhr_safety_core import (
    LIDAR_FAR_M,
    LIDAR_NEAR_M,
    MIN_LIDAR_RETURNS,
    SafetyConfig,
    SafetyCore,
    status_fields,
)
from lhr_state_estimation_core import imu_sample, rear_wheel_rates
from lhr_vehicle import load_vehicle
import numpy as np
from sensor_msgs.msg import PointField
from visualization_msgs.msg import Marker

# SafetyConfig's fields that come from the vehicle files; every other one is
# a node parameter of the same name, here in the order that the core has them.
VEHICLE_FIELDS = ('wheelbase_m', 'max_speed_mps', 'max_steer_rate_rad_s', 'max_steer_rad')
PARAMETERS = tuple(name for name in vars(SafetyConfig)
                   if not name.startswith('_') and name not in VEHICLE_FIELDS)

# The node's topic parameters and their defaults (safety_shell.cpp).
TOPIC_DEFAULTS = {
    'lidar_topic': '/lhr/lidar/points',
    'cone_topic': '/lhr/sensor/cones_detected',
    'imu_topic': '/lhr/imu/data',
    'wheel_topic': '/lhr/sensor/wheel_speeds',
    'steering_measured_topic': '/lhr/vehicle/steering_measured',
}


def config_from_params(params, vehicle):
    """
    Return the SafetyConfig that safety_node runs with.

    ``params`` maps parameter names to values, the defaults filling any that
    are missing; ``vehicle`` is lhr_vehicle's Vehicle.
    """
    numbers = {name: getattr(vehicle, name) for name in VEHICLE_FIELDS}
    defaults = SafetyConfig(**numbers)
    values = {}
    for name in PARAMETERS:
        default = getattr(defaults, name)
        value = params.get(name, default)
        values[name] = bool(value) if isinstance(default, bool) else float(value)
    return SafetyConfig(**numbers, **values)


def newest_cone_stamp(msg):
    """Return the newest ADD marker's stamp in seconds, or None, as the node reads it."""
    stamps = [m.header.stamp.sec + m.header.stamp.nanosec * 1e-9
              for m in msg.markers if m.action == Marker.ADD]
    return max(stamps, default=None)


def lidar_sees(cloud):
    """Return whether a cloud has enough returns in range, by the same rule as the node."""
    fields = {field.name: field for field in cloud.fields}
    offsets = []
    for name in ('x', 'y', 'z'):
        field = fields.get(name)
        if (field is None or field.datatype != PointField.FLOAT32
                or field.offset + 4 > cloud.point_step):
            return False
        offsets.append(field.offset)
    if (cloud.is_bigendian or cloud.width * cloud.point_step > cloud.row_step
            or cloud.row_step * cloud.height != len(cloud.data)):
        return False
    points = np.ndarray((cloud.height, cloud.width), buffer=memoryview(cloud.data), dtype={
        'names': ['x', 'y', 'z'], 'formats': ['<f4'] * 3, 'offsets': offsets,
        'itemsize': cloud.point_step}, strides=(cloud.row_step, cloud.point_step))
    range_sq = sum(points[name].astype(np.float64) ** 2 for name in ('x', 'y', 'z'))
    seen = (LIDAR_NEAR_M ** 2 <= range_sq) & (range_sq <= LIDAR_FAR_M ** 2)
    return np.count_nonzero(seen) >= MIN_LIDAR_RETURNS


class _Node:
    """A SafetyCore fed the way safety_node feeds it."""

    def __init__(self, config):
        # The node is built before Gazebo's first /clock, when sim time reads 0.
        self.core = SafetyCore(config, 0.0)
        # Each input's handler, looked up once, so the timing harness times
        # the call and not the lookup (a fresh binding wrapper for the
        # monitor on every message).
        monitor = self.core.monitor
        self._handlers = {
            # The age of the cloud by its stamp, and whether it sees.
            'lidar': lambda now, data: monitor.on_lidar(now, now - data[0], data[1]),
            'cones': monitor.on_cone_map,
            'imu': monitor.on_imu,
            'wheels': lambda now, _: monitor.on_wheels(now),
            'cmd': monitor.on_command,
            'path': lambda now, _: monitor.on_path(now),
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
        level, message, values = status_fields(tick)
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
    """Feeds a SafetyCore what safety_node would receive and returns its ticks."""

    node_name = 'safety_node'

    def __init__(self, params):
        vehicle = load_vehicle()
        self.config = config_from_params(params, vehicle)
        self._lidar_rpy_rad = vehicle.lidar_rpy_rad
        self._rear_names = params.get('rear_wheel_names', ['rl', 'rr'])
        topics = {name: params.get(name, default) for name, default in TOPIC_DEFAULTS.items()}
        # What the node subscribes to with these parameters.
        self.inputs = {
            'odom': '/lhr/vehicle/odom',
            'cmd': '/lhr/vehicle/cmd',
            'path': '/lhr/track/centerline',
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
        # The shell's timer truncates the period to whole nanoseconds.
        self.tick_period_ns = int(1.0 / float(params.get('rate_hz', 20.0)) * 1e9)

    def decode(self, name, msg):
        # The node feeds nothing for a message that raises here, so the core
        # does not see it.
        if name == 'path':
            return None  # only arrival matters
        if name == 'lidar':
            stamp = msg.header.stamp
            return stamp.sec + stamp.nanosec * 1e-9, lidar_sees(msg)
        if name == 'wheels':
            if rear_wheel_rates(msg.name, msg.velocity, self._rear_names) is None:
                raise ValueError('wheel message that the EKF drops')
            return None
        if name == 'cones':
            return newest_cone_stamp(msg)
        if name == 'imu':
            accel, gyro = msg.linear_acceleration, msg.angular_velocity
            sample = imu_sample(msg.header.frame_id, (accel.x, accel.y, accel.z),
                                (gyro.x, gyro.y, gyro.z), self._lidar_rpy_rad)
            if sample is None:
                raise ValueError('IMU message that the EKF drops')
            return sample.yaw_rate
        if name == 'cmd':
            return msg.drive.steering_angle
        if name == 'steering':
            if not msg.position:
                raise ValueError('measured steering message without a position')
            return msg.position[0]
        if name == 'odom':
            pose, twist = msg.pose, msg.twist.twist
            return (pose.pose.position.x, pose.pose.position.y, twist.linear.x,
                    twist.linear.y, twist.angular.z, pose.covariance[0], pose.covariance[7])
        if name == 'status':
            return msg.data
        raise ValueError(f'unknown input {name}')

    def core(self):
        return _Node(self.config)
