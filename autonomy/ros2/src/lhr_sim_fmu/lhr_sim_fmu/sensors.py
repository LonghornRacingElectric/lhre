"""Seeded IMU and wheel-speed errors on the FMU's modeled sensor outputs, free of ROS."""

import math

import numpy as np

# The IMU's TF frame. The FMU reads it at the chassis mount, not at base_link.
IMU_FRAME = 'imu'


def imu_mount_m(geometry):
    """Return the IMU's (forward, up) position in base_link: the chassis link origin."""
    return geometry.chassis_center_x_m, geometry.chassis_z_m


class SensorModel:
    """Apply #171's IMU errors and wheel-speed noise to accepted FMU samples."""

    def __init__(self, imu, step_sec, *, seed=1, imu_noise=False, startup_bias=True,
                 gyro_bias=0., wheel_scale=1., wheel_noise_std=0.):
        if not 0 <= seed <= 2**32 - 1:
            raise ValueError('imu_seed requires an unsigned 32-bit integer')
        if not math.isfinite(gyro_bias):
            raise ValueError('gyro_bias must be finite')
        if not math.isfinite(wheel_scale):
            raise ValueError('wheel_scale_error must be finite')
        if not math.isfinite(wheel_noise_std) or wheel_noise_std < 0:
            raise ValueError('wheel_speed_noise_std must be finite and non-negative')
        self._rng = np.random.default_rng(seed)
        # Its own stream, so wheel noise never shifts a seed's IMU draws.
        self._wheel_rng = np.random.default_rng([seed, 1])
        bandwidth = min(imu.noise_bandwidth_hz, .5/step_sec) if imu_noise else 0.
        self.accel_std = imu.accel_noise_density_m_s2_sqrt_hz * math.sqrt(bandwidth)
        self.gyro_std = imu.gyro_noise_density_rad_s_sqrt_hz * math.sqrt(bandwidth)
        self.accel_bias = self._rng.normal(
            0., imu.accel_bias_stddev_m_s2 if imu_noise else 0., 3)
        self.gyro_bias = self._rng.normal(
            0., imu.gyro_bias_stddev_rad_s if imu_noise else 0., 3)
        if not startup_bias:
            # Drawn and dropped, so a seed's white noise is the same either way.
            self.accel_bias[:] = self.gyro_bias[:] = 0.
        self.gyro_bias[2] += gyro_bias
        self.wheel_scale, self.wheel_std = wheel_scale, wheel_noise_std

    def imu(self, sample):
        """Return specific force (m/s²) and angular rate (rad/s) with bias and white noise."""
        accel = np.add(sample.acceleration, self.accel_bias) + self._rng.normal(
            0., self.accel_std, 3)
        rate = np.add(sample.angular_rate, self.gyro_bias) + self._rng.normal(
            0., self.gyro_std, 3)
        return accel, rate

    def wheels(self, sample):
        """Return the four hub rates (rad/s) with the scale error and white noise."""
        noise = self._wheel_rng.normal(0., self.wheel_std, 4)
        return [float(speed*self.wheel_scale + n) for speed, n in zip(sample.wheel_speed, noise)]
