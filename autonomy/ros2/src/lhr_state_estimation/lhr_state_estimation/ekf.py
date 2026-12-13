"""
Extended Kalman filter over the planar vehicle state.

The filter carries ``[x, y, yaw, v, yaw_rate]``: IMU acceleration drives the
prediction, and the gyro and the wheel-derived speed correct it. There is no
absolute position measurement yet, so position is dead reckoned and its
covariance grows without bound until GNSS lands.

Deliberately free of rclpy so the math runs under plain pytest with no ROS
environment (ADR-009 flags an EKF as the kind of code that earns real unit
tests rather than lint alone).
"""

from dataclasses import dataclass
import math

from lhr_state_estimation.wheel_odometry import body_speed
import numpy as np

IDX_X = 0
IDX_Y = 1
IDX_YAW = 2
IDX_V = 3
IDX_YAW_RATE = 4
STATE_DIM = 5


def wrap_angle(angle: float) -> float:
    """Wrap an angle into [-pi, pi)."""
    return (angle + math.pi) % (2.0 * math.pi) - math.pi


class VehicleEkf:
    """
    Five-state EKF for a planar vehicle.

    Gyro bias is not estimated yet. It can be constrained without GNSS by
    comparing the gyro with rear-wheel differential yaw rate, and by taking
    zero-rate measurements while stationary. Both need slip and standstill
    checks before adding a bias state.
    """

    def __init__(self, sigma_accel: float = 1.0,
                 sigma_yaw_accel: float = 1.0) -> None:
        self.sigma_accel = sigma_accel
        self.sigma_yaw_accel = sigma_yaw_accel
        self.x = np.zeros(STATE_DIM)
        self.P = self._initial_covariance()

    @staticmethod
    def _initial_covariance() -> np.ndarray:
        return np.diag([1.0, 1.0, 0.1, 0.1, 0.1])

    def reset(self, x: float = 0.0, y: float = 0.0, yaw: float = 0.0) -> None:
        """Re-seed the pose and zero the velocity states."""
        self.x = np.array([x, y, wrap_angle(yaw), 0.0, 0.0], dtype=float)
        self.P = self._initial_covariance()

    @property
    def pose(self) -> tuple:
        """Return the estimated ``(x, y, yaw)``."""
        return (self.x[IDX_X], self.x[IDX_Y], self.x[IDX_YAW])

    @property
    def twist(self) -> tuple:
        """Return the estimated ``(v, yaw_rate)`` in the body frame."""
        return (self.x[IDX_V], self.x[IDX_YAW_RATE])

    def predict(self, dt: float, accel_x: float = 0.0) -> None:
        """Propagate the state forward by ``dt`` seconds."""
        if dt <= 0.0:
            return
        yaw = self.x[IDX_YAW]
        v = self.x[IDX_V]
        yaw_rate = self.x[IDX_YAW_RATE]

        self.x[IDX_X] = self.x[IDX_X] + v * math.cos(yaw) * dt
        self.x[IDX_Y] = self.x[IDX_Y] + v * math.sin(yaw) * dt
        self.x[IDX_YAW] = wrap_angle(yaw + yaw_rate * dt)
        self.x[IDX_V] = v + accel_x * dt

        F = np.eye(STATE_DIM)
        F[IDX_X, IDX_YAW] = -v * math.sin(yaw) * dt
        F[IDX_X, IDX_V] = math.cos(yaw) * dt
        F[IDX_Y, IDX_YAW] = v * math.cos(yaw) * dt
        F[IDX_Y, IDX_V] = math.sin(yaw) * dt
        F[IDX_YAW, IDX_YAW_RATE] = dt

        # White acceleration noise, mapped into every state it touches over dt.
        G = np.zeros((STATE_DIM, 2))
        G[IDX_X, 0] = 0.5 * math.cos(yaw) * dt * dt
        G[IDX_Y, 0] = 0.5 * math.sin(yaw) * dt * dt
        G[IDX_V, 0] = dt
        G[IDX_YAW, 1] = 0.5 * dt * dt
        G[IDX_YAW_RATE, 1] = dt
        noise = np.diag([self.sigma_accel ** 2, self.sigma_yaw_accel ** 2])

        self.P = F @ self.P @ F.T + G @ noise @ G.T

    def update_speed(self, speed: float, variance: float) -> None:
        """Correct the longitudinal speed from a wheel-derived measurement."""
        self._update_scalar(IDX_V, speed, variance)

    def update_yaw_rate(self, yaw_rate: float, variance: float) -> None:
        """Correct the yaw rate from a gyro measurement."""
        self._update_scalar(IDX_YAW_RATE, yaw_rate, variance)

    def _update_scalar(self, index: int, measurement: float,
                       variance: float) -> None:
        H = np.zeros((1, STATE_DIM))
        H[0, index] = 1.0
        innovation = measurement - self.x[index]
        S = (H @ self.P @ H.T).item() + variance
        K = (self.P @ H.T) / S

        self.x = self.x + (K * innovation).ravel()
        self.x[IDX_YAW] = wrap_angle(self.x[IDX_YAW])

        # Joseph form: stays symmetric positive-definite under bad tuning.
        I_KH = np.eye(STATE_DIM) - K @ H
        self.P = I_KH @ self.P @ I_KH.T + (K @ K.T) * variance
        self.P = 0.5 * (self.P + self.P.T)


@dataclass(frozen=True)
class EkfEstimate:
    """State and covariance diagonal for one publication."""

    x: float
    y: float
    yaw: float
    v: float
    yaw_rate: float
    variance: tuple


class EkfCore:
    """Apply sensor updates and predict on the publication clock."""

    def __init__(self, config: dict, start_ns: int) -> None:
        self._wheel_radius = config['wheel_radius']
        if not math.isfinite(self._wheel_radius) or self._wheel_radius <= 0.0:
            raise ValueError('Set wheel_radius to a finite positive value in metres.')
        self._filter = VehicleEkf(config['sigma_accel'], config['sigma_yaw_accel'])
        self._filter.reset(config['init_x'], config['init_y'], config['init_yaw'])
        self._awaiting_initial_pose = config['await_initial_pose']
        self._speed_variance = config['speed_variance']
        self._yaw_rate_variance = config['yaw_rate_variance']
        self._accel_x = 0.0
        self._last_predict_ns = start_ns

    @property
    def awaiting_initial_pose(self) -> bool:
        """Return whether the core still needs a pose seed."""
        return self._awaiting_initial_pose

    @property
    def x(self) -> np.ndarray:
        """Return a copy of the full filter state."""
        return self._filter.x.copy()

    @property
    def P(self) -> np.ndarray:
        """Return a copy of the full filter covariance."""
        return self._filter.P.copy()

    def seed_pose(self, x: float, y: float, yaw: float) -> bool:
        """Accept the first pose if the core needs a seed."""
        if not self._awaiting_initial_pose:
            return False
        self._filter.reset(x, y, yaw)
        self._awaiting_initial_pose = False
        return True

    def imu(self, accel_x: float, yaw_rate: float) -> None:
        """Store longitudinal acceleration and correct yaw rate."""
        self._accel_x = accel_x
        self._filter.update_yaw_rate(yaw_rate, self._yaw_rate_variance)

    def wheels(self, rear_left_rad_s: float, rear_right_rad_s: float) -> None:
        """Correct longitudinal speed from the two rear wheel rates."""
        speed = body_speed(rear_left_rad_s, rear_right_rad_s, self._wheel_radius)
        self._filter.update_speed(speed, self._speed_variance)

    def tick(self, stamp_ns: int) -> EkfEstimate | None:
        """Advance the publication clock and predict after the pose is ready."""
        dt = (stamp_ns - self._last_predict_ns) * 1e-9
        self._last_predict_ns = stamp_ns
        if self._awaiting_initial_pose:
            return None
        self._filter.predict(dt, self._accel_x)
        return EkfEstimate(*self._filter.pose, *self._filter.twist,
                           tuple(self._filter.P.diagonal()))
