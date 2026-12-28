"""
mission_manager's parity adapter: the MissionCore on the node's recorded inputs.

``ros2 run lhr_cpp parity --adapter lhr_mission_manager.parity:MissionAdapter
--sim-time`` replays gate and fault-matrix bags through the MissionCore and
compares every tick with a recording of an earlier build: the state,
completion, the brake request, the plot number, the log lines, the
acceleration distance, the skidpad laps and, under autocross, the distance and
the angle that the car drove, plus the notes each odometry message and cone map
logs (lhr_cpp's README, "Parity harness"). The node subscribes to what its parameters say, so the
adapter does too: give the run's parameters with ``--params``.

/lhr/mission/go and /lhr/mission/reset are not inputs: gated runs never
publish them, and the harness refuses a bag without an input topic. The unit
tests cover both. The gate runners record neither the
emergency, the heartbeat nor the skidpad layout by default; add them with
RECORD_TOPICS (this package's README says how).
"""

from lhr_mission_manager_core import MissionConfig, MissionCore
from visualization_msgs.msg import Marker

# MissionConfig's fields, which are the node's parameters but for status_hz.
PARAMETERS = tuple(name for name in dir(MissionConfig) if not name.startswith('_'))


def config_from_params(params):
    """
    Return the MissionConfig mission_manager runs with.

    ``params`` maps parameter names to values, the defaults filling any that
    are missing.
    """
    defaults = MissionConfig()
    values = {}
    for name in PARAMETERS:
        default = getattr(defaults, name)
        value = params.get(name, default)
        if isinstance(default, bool):
            values[name] = bool(value)
        elif isinstance(default, float):
            values[name] = float(value)
        else:
            values[name] = str(value)
    return MissionConfig(**values)


class _Node:
    """The MissionCore fed the way mission_manager feeds it."""

    def __init__(self, config):
        self.core = MissionCore(config)
        core = self.core
        # Every method and the lap counter looked up once, so the timing
        # harness times the call and not the lookup (on the binding, each
        # lookup builds a new wrapper).
        on_go, on_emergency, on_reset = core.on_go, core.on_emergency, core.on_reset
        on_centerline, on_odom = core.on_centerline, core.on_odom
        on_layout, on_heartbeat, on_cones = core.on_layout, core.on_heartbeat, core.on_cones
        self._tick, self._distance = core.tick, core.distance_driven
        self._laps = core.skidpad_laps
        self._autocross = core.autocross_lap if config.mission == 'autocross' else None
        self._handlers = {
            'go': lambda data, _: on_go(data),
            'emergency': lambda data, _: on_emergency(data),
            'reset': lambda data, _: on_reset(data),
            'centerline': lambda data, _: on_centerline(data),
            'odom': lambda data, _: [(n.level, n.text) for n in on_odom(*data)],
            'cones': lambda data, _: [(n.level, n.text) for n in on_cones(data)],
            'layout': lambda data, _: on_layout(*data),
            'heartbeat': lambda _, stamp_ns: on_heartbeat(stamp_ns),
            'shutdown_closed': core.on_shutdown_closed,
            'brake_applied': core.on_brake_applied,
        }

    def feed(self, name, data, stamp_ns):
        return self._handlers[name](data, stamp_ns)

    def tick(self, stamp_ns):
        tick = self._tick(stamp_ns)
        out = {
            'state': tick.state,
            'complete': tick.complete,
            'hold_brake': tick.hold_brake,
            'state_num': tick.state_num,
            'notes': [(n.level, n.text) for n in tick.notes],
            # Not published, but what acceleration and skidpad complete on.
            'distance': self._distance(),
            'laps': list(self._laps.laps),
        }
        if self._autocross is not None:
            # What autocross completes on, with the place beside the start.
            out['travel'] = self._autocross.travel
            out['turn'] = self._autocross.turn
        return out


class MissionAdapter:
    """Feeds the MissionCore what mission_manager would receive and returns its ticks."""

    node_name = 'mission_manager'

    def __init__(self, params):
        self.config = config_from_params(params)
        # What the node subscribes to with these parameters.
        self.inputs = {
            'emergency': '/lhr/mission/emergency',
            'centerline': '/lhr/track/centerline',
            'odom': '/lhr/vehicle/odom',
        }
        if self.config.require_safety_heartbeat:
            self.inputs['heartbeat'] = '/lhr/safety/heartbeat'
        if self.config.require_shutdown_circuit:
            self.inputs['shutdown_closed'] = '/lhr/vehicle/shutdown_closed'
            self.inputs['brake_applied'] = '/lhr/vehicle/brake_applied'
        if self.config.mission == 'skidpad':
            self.inputs['layout'] = '/lhr/skidpad/layout'
        self.optional_inputs = ()
        if self.config.mission == 'autocross' and not self.config.keep_lapping:
            self.inputs['cones'] = '/lhr/sensor/cones_detected'
            # Without a cone map, the lap ends on the odometry alone.
            self.optional_inputs = ('cones',)
        # The shell's timer truncates the period to whole nanoseconds.
        self.tick_period_ns = int(1.0 / float(params.get('status_hz', 10.0)) * 1e9)

    def decode(self, name, msg):
        if name in ('go', 'emergency', 'reset', 'shutdown_closed', 'brake_applied'):
            return msg.data
        if name == 'centerline':
            return len(msg.poses)
        if name == 'odom':
            p, q = msg.pose.pose.position, msg.pose.pose.orientation
            v = msg.twist.twist.linear
            return (p.x, p.y, q.x, q.y, q.z, q.w, v.x, v.y)
        if name == 'cones':
            return [
                (marker.pose.position.x, marker.pose.position.y) for marker in msg.markers
                if marker.action == Marker.ADD and
                marker.ns in ('left_cones', 'right_cones', 'cones')]
        if name == 'layout':
            p, q = msg.pose.position, msg.pose.orientation
            return (p.x, p.y, q.x, q.y, q.z, q.w)
        if name == 'heartbeat':
            return None  # only arrival matters
        raise ValueError(f'unknown input {name}')

    def core(self):
        return _Node(self.config)
