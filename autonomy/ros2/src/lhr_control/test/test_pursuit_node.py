"""
The Python node hands the core its parameters and each message's fields.

The core's tests feed it numbers. These build the PurePursuit node and send
it messages, so a field read in the wrong order fails here. Not rerun on the
C++ core (test_cpp_core.py): the C++ shell has its own gtests.
"""

from contextlib import contextmanager
from dataclasses import fields
import math
from unittest.mock import Mock

from geometry_msgs.msg import PoseStamped
from lhr_control.pursuit import PursuitConfig, PursuitCore
from lhr_control.pursuit_node import PurePursuit
from lhr_vehicle import load_vehicle
from nav_msgs.msg import Odometry, Path
import pytest
import rclpy
from rclpy.parameter import Parameter
from std_msgs.msg import Bool, String

# Distinct components, so a quaternion read in another order gives another yaw.
_NORM = math.sqrt(0.1 ** 2 + 0.3 ** 2 + 0.5 ** 2 + 0.8 ** 2)
Q = (0.1 / _NORM, 0.3 / _NORM, 0.5 / _NORM, 0.8 / _NORM)  # x, y, z, w
ARC = [(3.0 + 20.0 * math.sin(a / 20.0), -1.0 + 20.0 * (1.0 - math.cos(a / 20.0)))
       for a in range(40)]


class Capture:
    """Stands in for a publisher."""

    def __init__(self):
        self.messages = []

    def publish(self, message):
        self.messages.append(message)


@contextmanager
def node(**params):
    rclpy.init()
    try:
        pursuit = PurePursuit(parameter_overrides=[
            Parameter(name, value=value) for name, value in params.items()])
        for name in ('_cmd_pub', '_la_pub', '_curv_pub', '_vcmd_pub'):
            setattr(pursuit, name, Capture())
        try:
            yield pursuit
        finally:
            pursuit.destroy_node()
    finally:
        rclpy.shutdown()


def vehicle_defaults():
    vehicle = load_vehicle()
    return PursuitConfig(max_steer=vehicle.max_steer_rad, wheelbase=vehicle.wheelbase_m)


def test_declares_the_parameters_with_the_core_defaults():
    defaults = vehicle_defaults()
    with node() as pursuit:
        for field in fields(PursuitConfig):
            value = pursuit.get_parameter(field.name).value
            assert value == getattr(defaults, field.name), field.name
            assert type(value) is type(getattr(defaults, field.name)), field.name
        assert pursuit.get_parameter('target_speed').value == 5.0
        assert pursuit._core.config == defaults


def test_parameters_reach_the_core():
    overrides = {
        'lookahead_dist': 6.0, 'lookahead_min': 3.0, 'lookahead_curvature_gain': 4.0,
        'max_steer': 0.3, 'wheelbase': 1.7, 'control_hz': 50.0, 'closed_path': False,
        'path_timeout_sec': 2.0, 'wait_for_mission': True, 'a_lat_max': 4.0,
        'v_min': 3.0, 'v_max': 8.0, 'kappa_eps': 0.01, 'curvature_window': 3,
        'max_accel': 3.0, 'max_decel': 4.0,
    }
    assert set(overrides) == {field.name for field in fields(PursuitConfig)}
    with node(**overrides) as pursuit:
        assert pursuit._core.config == PursuitConfig(**overrides)


def test_a_non_finite_parameter_stops_the_node_at_startup():
    with pytest.raises(ValueError, match='a_lat_max'):
        with node(a_lat_max=math.nan):
            pass


def test_messages_reach_the_core_and_every_topic_is_published():
    path = Path()
    for x, y in ARC:
        pose = PoseStamped()
        pose.pose.position.x, pose.pose.position.y = x, y
        path.poses.append(pose)
    odom = Odometry()
    odom.pose.pose.position.x, odom.pose.pose.position.y = 3.2, -0.9
    o = odom.pose.pose.orientation
    o.x, o.y, o.z, o.w = Q
    with node() as pursuit:
        pursuit._path_cb(path)
        pursuit._odom_cb(odom)
        pursuit._status_cb(String(data='DRIVING'))
        pursuit._control_loop()
        expected = PursuitCore(vehicle_defaults())
        expected.centerline(ARC, 0)
        expected.odom(3.2, -0.9, *Q)
        expected.mission_status('DRIVING')
        want = expected.tick(0)
        (cmd,) = pursuit._cmd_pub.messages
        assert cmd.drive.speed == want.speed
        assert cmd.drive.steering_angle == want.steering_angle
        assert want.steering_angle != 0.0
        (marker,) = pursuit._la_pub.messages
        assert (marker.pose.position.x, marker.pose.position.y) == (
            want.target.x, want.target.y)
        assert marker.header.frame_id == 'map'
        assert marker.header.stamp == cmd.header.stamp
        assert pursuit._curv_pub.messages[0].data == want.target.curvature
        assert pursuit._vcmd_pub.messages[0].data == want.speed

        pursuit._complete_cb(Bool(data=True))
        pursuit._control_loop()
        assert pursuit._cmd_pub.messages[-1].drive.speed == 0.0
        pursuit._status_cb(String(data='READY'))
        pursuit._control_loop()
        brake, stop = (message.drive for message in pursuit._cmd_pub.messages[-2:])
        assert stop.speed == 0.0
        # A stop holds the last steering angle.
        assert stop.steering_angle == brake.steering_angle != 0.0
        # A stop publishes no goal point.
        assert len(pursuit._la_pub.messages) == 2


def test_a_nan_pose_publishes_nothing_and_warns_with_a_throttle():
    path = Path()
    for x in range(31):
        pose = PoseStamped()
        pose.pose.position.x = float(x)
        path.poses.append(pose)
    odom = Odometry()
    odom.pose.pose.position.x = math.nan
    odom.pose.pose.orientation.w = 1.0
    with node() as pursuit:
        logger = Mock()
        pursuit.get_logger = Mock(return_value=logger)
        pursuit._path_cb(path)
        pursuit._odom_cb(odom)
        pursuit._control_loop()
        # #554: this was full left lock at v_min.
        assert pursuit._cmd_pub.messages == []
        logger.warning.assert_called_once()
        assert 'odom' in logger.warning.call_args.args[0]
        assert logger.warning.call_args.kwargs == {'throttle_duration_sec': 5.0}

        odom.pose.pose.position.x = 2.0
        pursuit._odom_cb(odom)
        pursuit._control_loop()
        (cmd,) = pursuit._cmd_pub.messages
        assert cmd.drive.steering_angle == 0.0
        assert cmd.drive.speed > 0.0
        logger.warning.assert_called_once()
