"""Skidpad: the manager counts 2 right then 2 left laps, completes on the line, then stops."""

import math

from geometry_msgs.msg import PoseStamped
from lhr_mission_manager.mission_manager_node import (
    MissionManager, STATE_DRIVING, STATE_EMERGENCY, STATE_FINISHED, STATE_OFF)
from lhr_trackgen.skidpad_geometry import (
    CENTER_SEPARATION, from_layout, MID_RADIUS, SkidpadLaps, to_layout)
from nav_msgs.msg import Odometry, Path
import pytest
import rclpy
from std_msgs.msg import Bool

LAYOUT = (12.0, -40.0, 2.2)


@pytest.fixture
def mission():
    rclpy.init(args=['--ros-args', '-p', 'mission:=skidpad', '-p', 'ready_hold_sec:=0.0'])
    node = MissionManager()
    yield node
    node.destroy_node()
    rclpy.shutdown()


def _layout(node, layout=LAYOUT):
    msg = PoseStamped()
    msg.pose.position.x, msg.pose.position.y = layout[:2]
    msg.pose.orientation.z = math.sin(layout[2] / 2)
    msg.pose.orientation.w = math.cos(layout[2] / 2)
    node._layout_cb(msg)


def _odom(node, x, y, yaw, speed=5.0):
    """Report a layout-frame pose, as the EKF would in the map frame."""
    mx, my = from_layout(x, y, LAYOUT)
    msg = Odometry()
    msg.pose.pose.position.x, msg.pose.pose.position.y = mx, my
    msg.pose.pose.orientation.z = math.sin((yaw + LAYOUT[2]) / 2)
    msg.pose.pose.orientation.w = math.cos((yaw + LAYOUT[2]) / 2)
    msg.twist.twist.linear.x = speed
    node._odom_cb(msg)


def _drive(node):
    path = Path()
    path.poses.append(PoseStamped())
    node._centerline_cb(path)
    node._tick()
    node._tick()
    assert node._state == STATE_DRIVING


def _entry(node):
    for y in (-3.0, -1.0, -0.1, 0.1, 1.0):
        _odom(node, 0.0, y, math.pi / 2)
        node._tick()


def _lap(node, side, first=1, last=120, speed=5.0):
    """One circle from the line back over it, or steps first to last of it, ticking as it goes."""
    sign = 1 if side == 'right' else -1
    for i in range(first, last + 1):
        a = 2 * math.pi * i / 120 + 0.02
        x = sign * (CENTER_SEPARATION / 2 - MID_RADIUS * math.cos(a))
        y = MID_RADIUS * math.sin(a)
        heading = math.pi / 2 - sign * a
        _odom(node, x, y, heading, speed)
        node._tick()


def test_completes_on_the_crossing_that_ends_the_fourth_lap(mission):
    _layout(mission)
    _drive(mission)
    _entry(mission)
    for lap, side in enumerate(('right', 'right', 'left', 'left'), 1):
        assert not mission._complete, f'complete before lap {lap}'
        _lap(mission, side)
    assert mission._complete
    assert mission._state == STATE_DRIVING  # still moving: brake, then FINISHED
    _odom(mission, 0.0, 3.0, math.pi / 2, speed=0.2)
    mission._tick()
    assert mission._state == STATE_FINISHED


def test_wrong_order_never_completes(mission):
    _layout(mission)
    _drive(mission)
    _entry(mission)
    for side in ('right', 'left', 'right', 'left', 'left', 'left'):
        _lap(mission, side)
    assert mission._skidpad_laps.failed and not mission._complete
    _odom(mission, 0.0, 3.0, math.pi / 2, speed=0.0)
    mission._tick()
    assert mission._state == STATE_DRIVING


def test_no_count_without_a_layout_or_before_driving(mission):
    # Laps driven before the planner has a layout, or before DRIVING, count for nothing.
    _entry(mission)
    _lap(mission, 'right')
    assert not mission._skidpad_laps.started
    _layout(mission)
    _entry(mission)
    assert not mission._skidpad_laps.started
    _drive(mission)
    _entry(mission)
    assert mission._skidpad_laps.started and mission._skidpad_laps.laps == []


def test_a_lap_complete_from_metrics_does_not_finish_skidpad(mission):
    _layout(mission)
    _drive(mission)
    mission._lap_complete_cb(Bool(data=True))
    mission._tick()
    assert not mission._complete


def test_reset_after_an_emergency_keeps_the_count(mission):
    # The planner keeps its place on the route across a reset, so the count does too.
    _layout(mission)
    _drive(mission)
    _entry(mission)
    _lap(mission, 'right')
    assert mission._skidpad_laps.laps == ['right']
    mission._state = STATE_EMERGENCY
    mission._reset_received = True
    mission._tick_emergency()
    assert mission._state == STATE_OFF
    assert mission._skidpad_laps.laps == ['right'] and mission._skidpad_laps.started


def test_a_trip_and_reset_mid_sequence_finishes_with_the_planner_route(mission):
    # The planner's route counts every pose with SkidpadLaps; stand one in for it.
    route = SkidpadLaps()
    count = mission._odom_cb

    def odom(msg):
        p, q = msg.pose.pose.position, msg.pose.pose.orientation
        route.update(*to_layout(p.x, p.y, 2 * math.atan2(q.z, q.w), LAYOUT))
        count(msg)
    mission._odom_cb = odom
    _layout(mission)
    _drive(mission)
    _entry(mission)
    _lap(mission, 'right')
    _lap(mission, 'right', last=50)
    # Safety trips half way round the second right lap; the car brakes on round.
    mission._emergency_cb(Bool(data=True))
    mission._tick()
    assert mission._state == STATE_EMERGENCY
    _lap(mission, 'right', first=51, last=60, speed=1.0)
    _lap(mission, 'right', first=60, last=60, speed=0.0)
    mission._reset_cb(Bool(data=True))
    mission._tick()
    assert mission._state == STATE_OFF
    _drive(mission)
    # The car drives on along the route from where it stopped.
    _lap(mission, 'right', first=61)
    assert mission._skidpad_laps.laps == route.laps == ['right', 'right']
    for side in ('left', 'left'):
        assert not mission._complete
        _lap(mission, side)
    assert route.complete and mission._complete
    _odom(mission, 0.0, 3.0, math.pi / 2, speed=0.2)
    mission._tick()
    assert mission._state == STATE_FINISHED
