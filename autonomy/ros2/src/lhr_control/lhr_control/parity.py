"""
pursuit_node's parity adapter: both pursuit cores on the node's recorded inputs.

``ros2 run lhr_cpp parity --adapter lhr_control.parity:PursuitAdapter
--sim-time`` replays bags through the Python PursuitCore and the C++ one in
lockstep and compares every control tick: the drive command, the goal point
and the curvature and speed the debug topics carry (lhr_cpp's README,
"Parity harness"). Give the run's parameters with ``--params``: the demo
launches set closed_path and the speed limits.
"""

from dataclasses import fields

from lhr_control import pursuit
from lhr_control.pursuit_node import path_points
import lhr_control_core
from lhr_vehicle import load_vehicle


class _Replay:
    """One core fed the way pursuit_node feeds it."""

    def __init__(self, core):
        # Each method looked up once, so the timing harness times the call
        # and not the lookup (on the binding, each lookup builds a wrapper).
        centerline, odom = core.centerline, core.odom
        status, complete = core.mission_status, core.mission_complete
        self._tick = core.tick
        self._feed = {
            'centerline': centerline,
            'odom': lambda data, _: odom(*data),
            'status': lambda data, _: status(data),
            'complete': lambda data, _: complete(data),
        }

    def feed(self, name, data, stamp_ns):
        self._feed[name](data, stamp_ns)

    def tick(self, stamp_ns):
        command = self._tick(stamp_ns)
        if command is None:
            return None
        output = {'cmd': {'stamp_ns': stamp_ns, 'speed': command.speed,
                          'steering_angle': command.steering_angle}}
        target = command.target
        if target is not None:
            output['lookahead'] = {'x': target.x, 'y': target.y}
            output['curvature'] = target.curvature
            output['v_cmd'] = command.speed
        return output


class PursuitAdapter:
    """Feeds both pursuit cores what pursuit_node would receive and compares its ticks."""

    node_name = 'pure_pursuit'
    inputs = {
        'centerline': '/lhr/track/centerline',
        'odom': '/lhr/vehicle/odom',
        'status': '/lhr/mission/status',
        'complete': '/lhr/mission/complete',
    }

    def __init__(self, params):
        vehicle = load_vehicle()
        defaults = pursuit.PursuitConfig(
            max_steer=vehicle.max_steer_rad, wheelbase=vehicle.wheelbase_m)
        self.values = {field.name: params.get(field.name, getattr(defaults, field.name))
                       for field in fields(pursuit.PursuitConfig)}
        # rclpy's create_timer truncates the period to whole nanoseconds.
        self.tick_period_ns = int(1.0 / float(self.values['control_hz']) * 1e9)

    def decode(self, name, msg):
        """Decode the fields the controller uses from one bag message."""
        if name == 'centerline':
            return path_points(msg)
        if name == 'odom':
            p, q = msg.pose.pose.position, msg.pose.pose.orientation
            return (p.x, p.y, q.x, q.y, q.z, q.w)
        if name in ('status', 'complete'):
            return msg.data
        raise ValueError(f'unknown input {name!r}')

    def python(self):
        """Start a Python replay with a fresh core."""
        return _Replay(pursuit.PursuitCore(pursuit.PursuitConfig(**self.values)))

    def cpp(self):
        """Start a C++ replay with a fresh core."""
        return _Replay(lhr_control_core.PursuitCore(
            lhr_control_core.PursuitConfig(**self.values)))
