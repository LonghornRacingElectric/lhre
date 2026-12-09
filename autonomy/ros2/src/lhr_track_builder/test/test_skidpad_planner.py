"""The skidpad planner node: acquire from staging, publish the route, escalate faults."""

import math

from lhr_track_builder.skidpad_planner import nose_m, PLANNER_DEFAULTS, SkidpadPlanner
from lhr_trackgen.skidpad_geometry import (
    from_layout, route_points, skidpad_cones, staging_y)
from lhr_vehicle import load_vehicle
from nav_msgs.msg import Odometry
import numpy as np
import pytest
import rclpy
from visualization_msgs.msg import Marker, MarkerArray

LAYOUT = (30.0, -12.0, 0.6)
# Staged where the world stages Orion, from vehicle.yaml's body box.
NOSE = nose_m(load_vehicle())


@pytest.fixture
def make():
    nodes = []

    def build(**params):
        args = ['--ros-args']
        for name, value in params.items():
            args += ['-p', f'{name}:={value}']
        rclpy.init(args=args)
        node = SkidpadPlanner()
        node.sent = {'path': [], 'emergency': []}
        node._path_pub.publish = lambda msg: node.sent['path'].append(msg)
        node._emergency_pub.publish = lambda msg: node.sent['emergency'].append(msg.data)
        nodes.append(node)
        return node
    try:
        yield build
    finally:
        for node in nodes:
            node.destroy_node()
        if nodes:
            rclpy.shutdown()


def _odom(node, x, y, yaw, layout=LAYOUT):
    mx, my = from_layout(x, y, layout)
    msg = Odometry()
    msg.header.frame_id = 'map'
    msg.pose.pose.position.x, msg.pose.pose.position.y = mx, my
    heading = yaw + layout[2]
    msg.pose.pose.orientation.z = math.sin(heading / 2)
    msg.pose.pose.orientation.w = math.cos(heading / 2)
    node._odom_cb(msg)


def _cones(layout=LAYOUT, shift=(0.0, 0.0), colors=None):
    msg = MarkerArray()
    for kind, points in skidpad_cones().items():
        for i, (x, y) in enumerate(points):
            marker = Marker(action=Marker.ADD, id=len(msg.markers))
            marker.header.frame_id = 'map'
            marker.ns = (colors or {}).get(kind, 'cones')
            marker.pose.position.x, marker.pose.position.y = from_layout(
                x + shift[0], y + shift[1], layout)
            msg.markers.append(marker)
    return msg


def _stage(node):
    _odom(node, 0.0, staging_y(NOSE), math.pi / 2)


def _acquire(node, frames=None):
    for _ in range(frames or PLANNER_DEFAULTS['fit_stable_frames']):
        node._cones_cb(_cones())
        node._tick()


def test_no_path_until_the_fit_is_steady_then_the_route_from_staging(make):
    node = make()
    _stage(node)
    for _ in range(PLANNER_DEFAULTS['fit_stable_frames'] - 1):
        node._cones_cb(_cones())
        node._tick()
        assert node.sent['path'][-1].poses == []  # the mission manager stays OFF
    _acquire(node, 1)
    assert node._route is not None
    assert node._layout[:2] == pytest.approx(LAYOUT[:2], abs=1e-6)
    path = node.sent['path'][-1].poses
    first = path[0].pose.position
    # The path starts at the parked car and runs up the entry lane.
    car = from_layout(0.0, staging_y(NOSE), LAYOUT)
    assert math.dist((first.x, first.y), car) < 0.6
    assert len(path) > 40 and not node.sent['emergency']


def test_contradicting_camera_colors_stop_acquisition(make):
    node = make()
    _stage(node)
    wrong = _cones(colors={'blue': 'yellow_cones', 'yellow': 'blue_cones'})
    node._colors_cb(wrong)
    _acquire(node, 2 * PLANNER_DEFAULTS['fit_stable_frames'])
    assert node._route is None
    node._colors_cb(_cones(colors={'blue': 'blue_cones', 'yellow': 'yellow_cones'}))
    _acquire(node)
    assert node._route is not None and node._color_counts[1] == 0


def test_the_path_follows_the_car_round_the_route(make):
    node = make()
    _stage(node)
    _acquire(node)
    points, _ = route_points(staging_y(NOSE), PLANNER_DEFAULTS['exit_distance_m'], spacing=0.4)
    for a, b in zip(points, points[1:]):
        _odom(node, *b, math.atan2(b[1] - a[1], b[0] - a[0]))
        node._tick()
        assert not node._fault, node._fault
    assert node._route.laps.complete and node._route.done
    assert node.sent['path'][-1].poses  # still there, so pursuit stops at its end


def test_a_fault_escalates_as_an_emergency_every_tick(make):
    node = make()
    _stage(node)
    _acquire(node)
    _odom(node, 2.0, staging_y(NOSE) + 0.5, math.pi / 2)
    node._tick()
    node._tick()
    assert 'off the route' in node._fault
    assert node.sent['emergency'] == [True, True]
    assert node.sent['path'][-1].poses == []


def test_stale_odometry_withholds_the_path_without_a_fault(make):
    node = make(odom_timeout_s=0.5)
    _stage(node)
    _acquire(node)
    node._odom_time -= 1.0
    node._tick()
    assert node.sent['path'][-1].poses == [] and not node._fault


def test_refits_move_the_layout_in_small_steps(make):
    node = make()
    _stage(node)
    _acquire(node)
    before = node._layout.copy()
    node._cones_cb(_cones(shift=(0.1, 0.0)))
    assert node._refits == 1
    moved = np.linalg.norm(node._layout[:2] - before[:2])
    assert moved == pytest.approx(PLANNER_DEFAULTS['refit_gain'] * 0.1, abs=0.005)
    # A jump bigger than a refit step is not followed.
    node._cones_cb(_cones(shift=(1.0, 0.0)))
    assert node._refits == 1


@pytest.mark.parametrize('params', [{'refit_gain': 1.5}, {'max_cte_m': 0.0},
                                    {'fit_min_cones_per_circle': 2}])
def test_bad_limits_refuse_to_start(params):
    args = ['--ros-args']
    for name, value in params.items():
        args += ['-p', f'{name}:={value}']
    rclpy.init(args=args)
    try:
        with pytest.raises(ValueError):
            SkidpadPlanner()
    finally:
        rclpy.shutdown()
