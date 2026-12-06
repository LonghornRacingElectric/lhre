"""Compare the skidpad planners on the same odometry and cone inputs."""

import json
import math
import weakref

import lhr_skidpad_planner_core
from lhr_track_builder.skidpad_planner import (
    _yaw, nose_m, PLANNER_DEFAULTS, SkidpadPlanner, TOPIC_DEFAULTS,
)
from lhr_vehicle import load_vehicle
import numpy as np
import rclpy
from rclpy.context import Context
from rclpy.logging import LoggingSeverity
from rclpy.parameter import Parameter


def _pose(msg):
    position = msg.pose.pose.position
    pose = (position.x, position.y, _yaw(msg.pose.pose.orientation))
    if msg.header.frame_id != 'map' or not all(map(math.isfinite, pose)):
        raise ValueError('Odometry must contain a finite pose in map.')
    return pose


def _close(node, context):
    node.destroy_node()
    context.try_shutdown()


class _Python:
    """Run the Python node callbacks with a replay clock and capture their outputs."""

    def __init__(self, params):
        context = Context()
        rclpy.init(args=[], context=context)
        try:
            self.node = SkidpadPlanner(context=context, enable_rosout=False, parameter_overrides=[
                Parameter(name, value=value) for name, value in params.items()])
        except Exception:
            context.try_shutdown()
            raise
        weakref.finalize(self, _close, self.node, context)
        self.node.get_logger().set_level(LoggingSeverity.FATAL)
        self.output = {}
        output = self.output
        self.node._path_pub.publish = lambda msg: output.update(
            path=[[p.pose.position.x, p.pose.position.y] for p in msg.poses])
        self.node._layout_pub.publish = lambda msg: output.update(layout=True)
        self.node._markers_pub.publish = lambda msg: None
        self.node._status_pub.publish = lambda msg: output.update(status=json.loads(msg.data))
        self.node._emergency_pub.publish = lambda msg: output.update(emergency=msg.data)
        clock = [0.0]
        self.clock = clock
        self.node._now = lambda: clock[0]

    def feed(self, name, data, stamp_ns):
        """Feed one decoded input and return a layout if one was published."""
        self.clock[0] = stamp_ns * 1e-9
        if name == 'cones_colors':
            layout = self.feed('cones', data[0], stamp_ns)
            self.feed('colors', data[1], stamp_ns)
            return layout
        if name == 'odom':
            self.node._receive_pose(data)
        elif name == 'colors':
            self.node._colors = data
        else:
            self.node._receive_cones(data)
            if self.output.pop('layout', False):
                return {'layout': self.node._layout.tolist()}
        return None

    def tick(self, stamp_ns):
        """Return one timer output."""
        self.clock[0] = stamp_ns * 1e-9
        self.output.clear()
        self.node._tick()
        return dict(self.output, emergency=self.output.get('emergency', False))


class _Cpp:
    """Run the bound C++ core with the same replay clock."""

    def __init__(self, params):
        self.core = lhr_skidpad_planner_core.SkidpadCore(params)

    def feed(self, name, data, stamp_ns):
        """Feed one decoded input and return a layout if one was published."""
        if name == 'cones_colors':
            layout = self.feed('cones', data[0], stamp_ns)
            self.feed('colors', data[1], stamp_ns)
            return layout
        if name == 'odom':
            self.core.odom(data, stamp_ns * 1e-9)
        elif name == 'colors':
            self.core.colors(data[0], data[1].tolist())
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
    """Replay skidpad planner inputs and compare layout, path and status fields."""

    node_name = 'skidpad_planner'
    tick_period_ns = 50_000_000

    def __init__(self, params):
        defaults = {**PLANNER_DEFAULTS, **TOPIC_DEFAULTS}
        self.params = {name: type(default)(params.get(name, default))
                       for name, default in defaults.items()}
        self.inputs = {'odom': '/lhr/vehicle/odom', 'cones': self.params['cone_topic']}
        color_topic = self.params['color_topic']
        if color_topic == self.params['cone_topic']:
            self.inputs = {'odom': self.inputs['odom'], 'cones_colors': color_topic}
        elif color_topic:
            self.inputs['colors'] = color_topic
        self.cpp_params = dict(self.params, nose_m=nose_m(load_vehicle()))

    def decode(self, name, msg):
        """Decode each message once for both cores."""
        if name == 'odom':
            return _pose(msg)
        if name == 'colors':
            return SkidpadPlanner._decode_colors(msg)
        cones = np.ascontiguousarray(SkidpadPlanner._points(msg)[0])
        if name == 'cones_colors':
            return cones, SkidpadPlanner._decode_colors(msg)
        return cones

    def python(self):
        """Return a Python replay planner."""
        return _Python(self.params)

    def cpp(self):
        """Return a C++ replay planner."""
        return _Cpp(self.cpp_params)
