"""Replay both EKF cores on the same odometry seed, IMU, wheels, and timer ticks."""

from dataclasses import dataclass
import math

from lhr_state_estimation.ekf import IDX_V, IDX_X, IDX_Y, IDX_YAW, IDX_YAW_RATE, VehicleEkf
from lhr_state_estimation.ekf_node import quat_to_yaw
from lhr_state_estimation.wheel_odometry import body_speed
import lhr_state_estimation_core
from lhr_vehicle import load_vehicle


@dataclass
class _Estimate:
    x: float
    y: float
    yaw: float
    v: float
    yaw_rate: float
    variance: tuple


class _PythonCore:
    """Drive VehicleEkf with the Python node's callback sequence."""

    def __init__(self, config):
        self._ekf = VehicleEkf(config['sigma_accel'], config['sigma_yaw_accel'])
        self._ekf.reset(config['init_x'], config['init_y'], config['init_yaw'])
        self._waiting = config['await_initial_pose']
        self._wheel_radius = config['wheel_radius']
        self._speed_variance = config['speed_variance']
        self._yaw_rate_variance = config['yaw_rate_variance']
        self._accel_x = 0.0
        self._previous_ns = 0

    def seed_pose(self, x, y, yaw):
        if self._waiting:
            self._ekf.reset(x, y, yaw)
            self._waiting = False

    def imu(self, accel_x, yaw_rate):
        self._accel_x = accel_x
        self._ekf.update_yaw_rate(yaw_rate, self._yaw_rate_variance)

    def wheels(self, left, right):
        self._ekf.update_speed(body_speed(left, right, self._wheel_radius),
                               self._speed_variance)

    def tick(self, stamp_ns):
        dt = (stamp_ns - self._previous_ns) * 1e-9
        self._previous_ns = stamp_ns
        if self._waiting:
            return None
        self._ekf.predict(dt, self._accel_x)
        return _Estimate(*self._ekf.pose, *self._ekf.twist, tuple(self._ekf.P.diagonal()))


class _Replay:
    """Compare the fields published from one core's estimates."""

    def __init__(self, core, period_ns, frame_id, child_frame_id, publish_tf):
        self._feed = {'init_pose': core.seed_pose, 'imu': core.imu, 'wheel': core.wheels}
        self._tick = core.tick
        self._period_ns = period_ns
        self._clock_origin_ns = None
        self._frame_id = frame_id
        self._child_frame_id = child_frame_id
        self._publish_tf = publish_tf

    def feed(self, name, data, stamp_ns):
        self._feed[name](*data)

    def tick(self, stamp_ns):
        # The first tick is one period after the first replay clock sample.
        # Shift the core clock to that sample. Keep the output stamp absolute.
        if self._clock_origin_ns is None:
            self._clock_origin_ns = stamp_ns - self._period_ns
        estimate = self._tick(stamp_ns - self._clock_origin_ns)
        if estimate is None:
            return None

        sec, nanosec = divmod(stamp_ns, 1_000_000_000)
        header = {'stamp': {'sec': sec, 'nanosec': nanosec}, 'frame_id': self._frame_id}
        position = {'x': estimate.x, 'y': estimate.y, 'z': 0.0}
        orientation = {'x': 0.0, 'y': 0.0, 'z': math.sin(estimate.yaw / 2.0),
                       'w': math.cos(estimate.yaw / 2.0)}
        variance = estimate.variance
        pose_covariance = [0.0] * 36
        pose_covariance[0] = variance[IDX_X]
        pose_covariance[7] = variance[IDX_Y]
        pose_covariance[35] = variance[IDX_YAW]
        twist_covariance = [0.0] * 36
        twist_covariance[0] = variance[IDX_V]
        twist_covariance[35] = variance[IDX_YAW_RATE]
        output = {'odom': {
            'header': header,
            'child_frame_id': self._child_frame_id,
            'pose': {'pose': {'position': position, 'orientation': orientation},
                     'covariance': pose_covariance},
            'twist': {'twist': {'linear': {'x': estimate.v, 'y': 0.0, 'z': 0.0},
                                'angular': {'x': 0.0, 'y': 0.0, 'z': estimate.yaw_rate}},
                      'covariance': twist_covariance},
        }}
        if self._publish_tf:
            output['tf'] = {'header': header, 'child_frame_id': self._child_frame_id,
                            'transform': {'translation': position, 'rotation': orientation}}
        return output


class EkfAdapter:
    """Compare the Python and C++ EKF cores on recorded inputs."""

    node_name = 'ekf_node'

    def __init__(self, params):
        init_pose_topic = params.get('init_pose_topic', '/lhr/vehicle/odom_truth')
        self.inputs = {
            'imu': params.get('imu_topic', '/lhr/imu/data'),
            'wheel': params.get('wheel_topic', '/lhr/sensor/wheel_speeds'),
        }
        if init_pose_topic:
            self.inputs['init_pose'] = init_pose_topic
        self._core_config = {
            'sigma_accel': params.get('sigma_accel', 1.0),
            'sigma_yaw_accel': params.get('sigma_yaw_accel', 1.0),
            'speed_variance': params.get('speed_variance', 0.01),
            'yaw_rate_variance': params.get('yaw_rate_variance', 0.0004),
            'wheel_radius': params.get('wheel_radius', load_vehicle().wheel_radius_m),
            'init_x': params.get('init_x', 0.0),
            'init_y': params.get('init_y', 0.0),
            'init_yaw': params.get('init_yaw', 0.0),
            'await_initial_pose': bool(init_pose_topic),
        }
        self._rear_names = params.get('rear_wheel_names', ['rl', 'rr'])
        hz = params.get('publish_hz', 50.0)
        if not math.isfinite(hz) or hz <= 0.0:
            raise ValueError('publish_hz must be finite and positive')
        self.tick_period_ns = int(1.0 / hz * 1e9)
        if self.tick_period_ns < 1:
            raise ValueError('publish_hz must give a period of at least 1 ns')
        self._frame_id = params.get('frame_id', 'map')
        self._child_frame_id = params.get('child_frame_id', 'base_link')
        self._publish_tf = params.get('publish_tf', True)

    def decode(self, name, msg):
        """Decode the fields the estimator uses from one bag message."""
        if name == 'init_pose':
            pose = msg.pose.pose
            return (pose.position.x, pose.position.y, quat_to_yaw(pose.orientation))
        if name == 'imu':
            return (msg.linear_acceleration.x, msg.angular_velocity.z)
        if name == 'wheel':
            if len(self._rear_names) < 2:
                raise ValueError('rear_wheel_names must contain at least two names')
            speeds = []
            for rear_name in self._rear_names:
                if rear_name not in msg.name:
                    raise ValueError(f'wheel joint {rear_name!r} is absent')
                index = msg.name.index(rear_name)
                if index >= len(msg.velocity):
                    raise ValueError(f'wheel joint {rear_name!r} has no velocity')
                speeds.append(msg.velocity[index])
            return (speeds[0], speeds[1])
        raise ValueError(f'unknown input {name!r}')

    def _replay(self, core):
        return _Replay(core, self.tick_period_ns, self._frame_id,
                       self._child_frame_id, self._publish_tf)

    def python(self):
        """Start a Python replay with a fresh filter."""
        return self._replay(_PythonCore(self._core_config))

    def cpp(self):
        """Start a C++ replay with a fresh filter."""
        config = lhr_state_estimation_core.EkfConfig()
        for key, value in self._core_config.items():
            setattr(config, key, value)
        return self._replay(lhr_state_estimation_core.EkfCore(config, 0))
