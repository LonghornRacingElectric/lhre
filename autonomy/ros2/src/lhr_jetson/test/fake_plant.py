"""The kinematic simulator on the wall clock. For fake_car.launch.py only."""

import math

from lhr_sim_kinematic.sim_node import SimKinematic
import rclpy


class WallClockPlant(SimKinematic):
    """
    Move the car for the time that went by, and not for a fixed step.

    On a busy computer, a step can come late. With a fixed step, the wheel speeds of
    inertial_sim are then up to 20 times too high, and safety_node trips on EKF_DIVERGED.
    """

    def __init__(self):
        super().__init__()
        self._on_supports = self.declare_parameter('on_supports', False).value
        self._last = self.get_clock().now()

    def _step(self):
        now = self.get_clock().now()
        self._dt = (now - self._last).nanoseconds * 1e-9
        self._last = now
        start = self._x, self._y, self._yaw
        self._advance()
        if self._on_supports:
            # The wheels turn, and the car does not. inertial_sim makes the wheel speeds from the
            # pose, so the pose goes straight ahead as far as the wheels roll.
            x, y, self._yaw = start
            self._x, self._y = x + math.hypot(self._x - x, self._y - y), y
            self._yaw_rate = 0.0
        self._publish_state(now.to_msg())


if __name__ == '__main__':
    rclpy.init()
    rclpy.spin(WallClockPlant())
