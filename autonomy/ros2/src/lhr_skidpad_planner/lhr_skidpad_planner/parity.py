"""
The skidpad planner's parity adapter: the SkidpadCore on the node's recorded inputs.

``ros2 run lhr_cpp parity --adapter lhr_skidpad_planner.parity:SkidpadAdapter
--sim-time`` replays skidpad bags through the core. It compares each layout,
path, emergency flag and status field with an earlier build's (lhr_cpp's
README, "Parity harness"). Give the run's parameters with ``--params``,
because the topics that the node reads depend on them.
"""

import json
import math

from lhr_skidpad_planner.defaults import PLANNER_DEFAULTS, TOPIC_DEFAULTS
from lhr_skidpad_planner_core import SkidpadCore
from lhr_vehicle import load_vehicle
import numpy as np
from visualization_msgs.msg import Marker


def nose_m(vehicle):
    """Return how far the car's foremost point is ahead of base_link, as the world uses."""
    return max(vehicle.body_front_x_m, vehicle.wheelbase_m + vehicle.wheel_radius_m)


def _yaw(q):
    return math.atan2(2 * (q.w * q.z + q.x * q.y), 1 - 2 * (q.y * q.y + q.z * q.z))


def _pose(msg):
    position = msg.pose.pose.position
    pose = (position.x, position.y, _yaw(msg.pose.pose.orientation))
    if msg.header.frame_id != 'map' or not all(map(math.isfinite, pose)):
        raise ValueError('Odometry must contain a finite pose in map.')
    return pose


def _points(msg, namespaces=None):
    """Return the finite cones of the map frame as an (N, 2) array, and their namespaces."""
    points, names = [], []
    for marker in msg.markers:
        if (marker.action != Marker.ADD or marker.header.frame_id != 'map'
                or (namespaces is not None and marker.ns not in namespaces)):
            continue
        point = (marker.pose.position.x, marker.pose.position.y)
        if all(map(math.isfinite, point)):
            points.append(point)
            names.append(marker.ns)
    return np.asarray(points, dtype=float).reshape(-1, 2), names


def _colored_points(msg):
    """Return the blue and yellow cones, and a list with 0 for blue and 1 for yellow."""
    points, names = _points(msg, ('blue_cones', 'yellow_cones'))
    return points, [0 if name == 'blue_cones' else 1 for name in names]


class _Node:
    """A SkidpadCore fed the way the skidpad planner node feeds it."""

    def __init__(self, params):
        self.core = SkidpadCore(params)

    def feed(self, name, data, stamp_ns):
        """Feed one decoded input and return a layout if one was published."""
        if name == 'cones_colors':
            layout = self.feed('cones', data[0], stamp_ns)
            self.feed('colors', data[1], stamp_ns)
            return layout
        if name == 'odom':
            self.core.odom(data, stamp_ns * 1e-9)
        elif name == 'mission':
            self.core.mission(data)
        elif name == 'colors':
            self.core.colors(*data)
        else:
            layout = self.core.cones(data)
            if layout is not None:
                return {'layout': layout}
        return None

    def tick(self, stamp_ns):
        """Return one timer output."""
        path, emergency, status = self.core.tick(stamp_ns * 1e-9)
        return {'path': path, 'emergency': emergency, 'status': json.loads(status)}


class SkidpadAdapter:
    """Feeds a SkidpadCore what the node would receive and returns its outputs."""

    node_name = 'skidpad_planner'
    tick_period_ns = 50_000_000
    # A bag with no mission manager. The core then keeps its first layout.
    optional_inputs = ('mission',)

    def __init__(self, params):
        defaults = {**PLANNER_DEFAULTS, **TOPIC_DEFAULTS}
        self.params = {name: type(default)(params.get(name, default))
                       for name, default in defaults.items()}
        self.inputs = {'odom': '/lhr/vehicle/odom', 'cones': self.params['cone_topic']}
        color_topic = self.params['color_topic']
        if color_topic == self.params['cone_topic']:
            # One message goes to both handlers, the cones first.
            self.inputs = {'odom': self.inputs['odom'], 'cones_colors': color_topic}
        elif color_topic:
            self.inputs['colors'] = color_topic
        self.inputs['mission'] = '/lhr/mission/status'
        self.core_params = dict(self.params, nose_m=nose_m(load_vehicle()))

    def decode(self, name, msg):
        """Decode one message as the node does. ValueError marks odometry that it ignores."""
        if name == 'odom':
            return _pose(msg)
        if name == 'mission':
            return msg.data
        if name == 'colors':
            return _colored_points(msg)
        cones = _points(msg)[0]
        if name == 'cones_colors':
            return cones, _colored_points(msg)
        return cones

    def core(self):
        """Return a fresh C++ core."""
        return _Node(self.core_params)
