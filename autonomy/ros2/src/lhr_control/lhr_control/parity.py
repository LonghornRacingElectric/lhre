"""
pure_pursuit's parity adapter: the pursuit core on the node's recorded inputs.

``ros2 run lhr_cpp parity --adapter lhr_control.parity:PursuitAdapter
--sim-time`` replays bags through the PursuitCore and compares every control
tick with a recording of an earlier build: the drive command, the goal point
and the curvature and speed the debug topics carry (lhr_cpp's README,
"Parity harness"). Give the run's parameters with ``--params``: the demo
launches set closed_path and the speed limits.
"""

from lhr_control_core import PursuitConfig, PursuitCore
from lhr_vehicle import load_vehicle

# PursuitConfig's fields, which are the node's parameters.
PARAMETERS = tuple(name for name in dir(PursuitConfig) if not name.startswith('_'))


def path_points(msg):
    """Return the (x, y) points of a path message."""
    return [(ps.pose.position.x, ps.pose.position.y) for ps in msg.poses]


class _Replay:
    """The core fed the way pure_pursuit feeds it."""

    def __init__(self, core):
        self.core = core
        # Look up each method once, so the timing harness times only the call.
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
    """Feeds the pursuit core what pure_pursuit would receive and returns its ticks."""

    node_name = 'pure_pursuit'
    inputs = {
        'centerline': '/lhr/track/centerline',
        'odom': '/lhr/vehicle/odom',
        'status': '/lhr/mission/status',
        'complete': '/lhr/mission/complete',
    }

    def __init__(self, params):
        vehicle = load_vehicle()
        defaults = PursuitConfig(max_steer=vehicle.max_steer_rad, wheelbase=vehicle.wheelbase_m)
        self.values = {name: params.get(name, getattr(defaults, name)) for name in PARAMETERS}
        # The shell's timer truncates the period to whole nanoseconds.
        self.tick_period_ns = int(1.0 / float(self.values['control_hz']) * 1e9)

    def decode(self, name, msg):
        """Decode the fields the controller uses from one bag message."""
        if name == 'centerline':
            return path_points(msg)
        if name == 'odom':
            p, q = msg.pose.pose.position, msg.pose.pose.orientation
            return (p.x, p.y, q.x, q.y, q.z, q.w, msg.twist.twist.linear.x)
        if name in ('status', 'complete'):
            return msg.data
        raise ValueError(f'unknown input {name!r}')

    def core(self):
        """Start a replay with a fresh core."""
        return _Replay(PursuitCore(PursuitConfig(**self.values)))
