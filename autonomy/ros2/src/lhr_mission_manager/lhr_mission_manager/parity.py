"""
mission_manager's parity adapter: both MissionCores on the node's recorded inputs.

``ros2 run lhr_cpp parity --adapter lhr_mission_manager.parity:MissionAdapter
--sim-time`` replays gate and fault-matrix bags through the Python
MissionCore and the C++ one in lockstep and compares every tick: the state,
completion, the plot number, the log lines, the acceleration distance and the
skidpad laps, plus the notes each odometry message logs (lhr_cpp's README,
"Parity harness"). The node subscribes to what its parameters say, so the
adapter does too: give the run's parameters with ``--params``.

/lhr/mission/go and /lhr/mission/reset are not inputs: gated runs never
publish them, and the harness refuses a bag without an input topic. The unit
tests cover both on both cores. The gate runners record neither the
emergency, the heartbeat nor the skidpad layout by default; add them with
RECORD_TOPICS (this package's README says how).
"""

from lhr_mission_manager import mission_core
import lhr_mission_manager_core


class _Node:
    """One MissionCore fed the way mission_manager feeds it."""

    def __init__(self, module, config):
        self.core = module.MissionCore(config)
        core = self.core
        # Each input's handler, looked up once, so the timing harness times
        # the call and not the lookup.
        self._handlers = {
            'go': lambda data, _: core.on_go(data),
            'emergency': lambda data, _: core.on_emergency(data),
            'reset': lambda data, _: core.on_reset(data),
            'centerline': lambda data, _: core.on_centerline(data),
            'odom': lambda data, _: [(n.level, n.text) for n in core.on_odom(*data)],
            'lap_complete': lambda data, _: core.on_lap_complete(data),
            'layout': lambda data, _: core.on_layout(*data),
            'heartbeat': lambda _, stamp_ns: core.on_heartbeat(stamp_ns),
        }

    def feed(self, name, data, stamp_ns):
        return self._handlers[name](data, stamp_ns)

    def tick(self, stamp_ns):
        tick = self.core.tick(stamp_ns)
        return {
            'state': tick.state,
            'complete': tick.complete,
            'state_num': tick.state_num,
            'notes': [(n.level, n.text) for n in tick.notes],
            # Not published, but what acceleration and skidpad complete on.
            'distance': self.core.distance_driven(),
            'laps': list(self.core.skidpad_laps.laps),
        }


class MissionAdapter:
    """Feeds both MissionCores what mission_manager would receive and compares its ticks."""

    node_name = 'mission_manager'

    def __init__(self, params):
        self.config = mission_core.config_from_params(params)
        # What the node subscribes to with these parameters.
        self.inputs = {
            'emergency': '/lhr/mission/emergency',
            'centerline': '/lhr/track/centerline',
            'odom': '/lhr/vehicle/odom',
            'lap_complete': '/lhr/metrics/lap_complete',
        }
        if self.config.require_safety_heartbeat:
            self.inputs['heartbeat'] = '/lhr/safety/heartbeat'
        if self.config.mission == 'skidpad':
            self.inputs['layout'] = '/lhr/skidpad/layout'
        # rclpy's create_timer truncates the period to whole nanoseconds.
        self.tick_period_ns = int(1.0 / float(params.get('status_hz', 10.0)) * 1e9)

    def decode(self, name, msg):
        if name in ('go', 'emergency', 'reset', 'lap_complete'):
            return msg.data
        if name == 'centerline':
            return len(msg.poses)
        if name == 'odom':
            p, q = msg.pose.pose.position, msg.pose.pose.orientation
            v = msg.twist.twist.linear
            return (p.x, p.y, q.x, q.y, q.z, q.w, v.x, v.y)
        if name == 'layout':
            p, q = msg.pose.position, msg.pose.orientation
            return (p.x, p.y, q.x, q.y, q.z, q.w)
        if name == 'heartbeat':
            return None  # only arrival matters
        raise ValueError(f'unknown input {name}')

    def python(self):
        return _Node(mission_core, self.config)

    def cpp(self):
        config = lhr_mission_manager_core.MissionConfig(**{
            name: getattr(self.config, name) for name in mission_core.PARAMETERS})
        return _Node(lhr_mission_manager_core, config)
