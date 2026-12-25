"""Replay the EKF core on a recorded odometry seed, IMU, wheels, and timer ticks."""

import math

from lhr_state_estimation_core import (
    EkfConfig, EkfCore, IDX_V, IDX_X, IDX_Y, IDX_YAW, IDX_YAW_RATE, imu_sample, MAX_INTERVAL_S,
    rear_wheel_rates)
from lhr_vehicle import load_vehicle


def quat_to_yaw(q) -> float:
    """Extract the yaw angle (rad) from a quaternion."""
    return math.atan2(2.0 * (q.w * q.z + q.x * q.y),
                      1.0 - 2.0 * (q.y * q.y + q.z * q.z))


class _Replay:
    """Give the fields that the node publishes from the core's estimates."""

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
    """Feed the EKF core what ekf_node would receive and return what it publishes."""

    node_name = 'ekf_node'

    def __init__(self, params):
        vehicle = load_vehicle()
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
            'wheel_radius': params.get('wheel_radius', vehicle.wheel_radius_m),
            'init_x': params.get('init_x', 0.0),
            'init_y': params.get('init_y', 0.0),
            'init_yaw': params.get('init_yaw', 0.0),
            'await_initial_pose': bool(init_pose_topic),
            'max_interval_s': MAX_INTERVAL_S,
        }
        self._lidar_rpy_rad = vehicle.lidar_rpy_rad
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
        """
        Decode the fields the estimator uses from one bag message.

        Raises ValueError for a sensor message that the node drops.
        """
        if name == 'init_pose':
            pose = msg.pose.pose
            return (pose.position.x, pose.position.y, quat_to_yaw(pose.orientation))
        if name == 'imu':
            accel, gyro = msg.linear_acceleration, msg.angular_velocity
            frame = msg.header.frame_id
            sample = imu_sample(frame, (accel.x, accel.y, accel.z), (gyro.x, gyro.y, gyro.z),
                                self._lidar_rpy_rad)
            if sample is None:
                raise ValueError(f'IMU frame {frame!r} is not known or a value is not finite')
            return (sample.accel_x, sample.yaw_rate)
        if name == 'wheel':
            rates = rear_wheel_rates(msg.name, msg.velocity, self._rear_names)
            if rates is None:
                raise ValueError(f'no finite velocity for each of {self._rear_names}')
            return tuple(rates)
        raise ValueError(f'unknown input {name!r}')

    def core(self):
        """Start a replay with a fresh filter."""
        config = EkfConfig()
        for key, value in self._core_config.items():
            setattr(config, key, value)
        return _Replay(EkfCore(config, 0), self.tick_period_ns, self._frame_id,
                       self._child_frame_id, self._publish_tf)
