"""
The Python node hands the core its parameters and each message's fields.

The core's tests feed it numbers. These build the MissionManager node and
send it messages, so a field read in the wrong order, a quaternion's above
all, fails here rather than on a skidpad run under mission_impl:=python.
Not rerun on the C++ core (test_cpp_core.py): the shell has its own gtests.
"""

from contextlib import contextmanager
from itertools import permutations
import math
from unittest.mock import Mock

from geometry_msgs.msg import PoseStamped
from lhr_mission_manager.mission_core import MissionConfig, yaw_from_quaternion
from lhr_mission_manager.mission_manager_node import MissionManager
from nav_msgs.msg import Odometry
import rclpy

# Distinct components, so a quaternion read in another order gives another
# yaw. The one exception is the full reversal: yaw(x, y, z, w) equals
# yaw(w, z, y, x) for every quaternion, so reading it reversed changes nothing.
_NORM = math.sqrt(0.1 ** 2 + 0.3 ** 2 + 0.5 ** 2 + 0.8 ** 2)
Q = (0.1 / _NORM, 0.3 / _NORM, 0.5 / _NORM, 0.8 / _NORM)  # x, y, z, w


@contextmanager
def node(**params):
    args = ['--ros-args']
    for name, value in params.items():
        args += ['-p', f'{name}:={value}']
    rclpy.init(args=args)
    try:
        manager = MissionManager()
        try:
            yield manager
        finally:
            manager.destroy_node()
    finally:
        rclpy.shutdown()


def test_any_order_but_the_reversal_changes_the_yaw():
    # What makes the two message tests below catch a swapped field.
    yaw = yaw_from_quaternion(*Q)
    for order in permutations(Q):
        if order == Q or order == Q[::-1]:
            assert yaw_from_quaternion(*order) == yaw
        else:
            assert abs(yaw_from_quaternion(*order) - yaw) > 0.1


def test_default_parameters_make_the_default_config():
    with node() as manager:
        assert manager._core.config == MissionConfig()


def test_parameters_reach_the_core_config():
    with node(mission='skidpad', auto_go='false', ready_hold_sec='2.5',
              require_safety_heartbeat='true', safety_settle_s='1.5') as manager:
        assert manager._core.config == MissionConfig(
            mission='skidpad', auto_go=False, ready_hold_sec=2.5,
            require_safety_heartbeat=True, safety_settle_s=1.5)


def test_odometry_reaches_the_core_field_by_field():
    msg = Odometry()
    p = msg.pose.pose.position
    p.x, p.y, p.z = 12.5, -3.25, 40.0
    q = msg.pose.pose.orientation
    q.x, q.y, q.z, q.w = Q
    v = msg.twist.twist.linear
    v.x, v.y, v.z = 3.0, 4.0, 50.0  # z is not part of the speed
    with node() as manager:
        manager._odom_cb(msg)
        assert manager._core.pose == (12.5, -3.25, yaw_from_quaternion(*Q))
        assert manager._core.current_speed == 5.0


def test_a_nan_is_ignored_with_a_throttled_warning():
    good, bad = Odometry(), Odometry()
    good.pose.pose.position.x = 12.5
    good.twist.twist.linear.x = 3.0
    bad.pose.pose.position.x = math.nan
    bad.twist.twist.linear.x = math.nan
    with node() as manager:
        logger = Mock()
        manager.get_logger = lambda: logger
        manager._odom_cb(good)
        logger.warning.assert_not_called()
        manager._odom_cb(bad)
        assert manager._core.pose[0] == 12.5
        assert manager._core.current_speed == 3.0
        logger.warning.assert_called_once()
        assert logger.warning.call_args.kwargs == {'throttle_duration_sec': 5.0}


def test_layout_reaches_the_core_field_by_field():
    msg = PoseStamped()
    p = msg.pose.position
    p.x, p.y, p.z = -7.5, 20.0, 40.0
    q = msg.pose.orientation
    q.x, q.y, q.z, q.w = Q
    with node(mission='skidpad') as manager:
        manager._layout_cb(msg)
        assert manager._core.skidpad_layout == (-7.5, 20.0, yaw_from_quaternion(*Q))
