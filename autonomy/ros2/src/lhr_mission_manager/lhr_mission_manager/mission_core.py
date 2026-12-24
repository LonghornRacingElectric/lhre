"""
What mission_manager decides between its messages and its topics.

The FSAE driverless state machine (DO.1.1): OFF, READY, DRIVING, FINISHED
and EMERGENCY, each mission's completion and the skidpad lap count, free of
ROS so mission_manager_node.py and the C++ shell are only ROS around one
object and the parity harness compares everything the node decides (#379).

Time comes in as the node clock's nanoseconds, and is turned into seconds
the two ways the node always did: the safety heartbeat in float seconds
(ns * 1e-9), the READY hold and the inspection timer as a duration
(nanoseconds / 1e9). Log lines come back as notes for the node to log.

Between the mission completing and the car standing still the state stays
DRIVING (FINISHED means stopped) and /lhr/mission/complete tells the
controller to brake. Skidpad is counted here, not in the planner: every
odometry pose goes to its own lap counter, in the layout the skidpad planner
fitted, and the mission completes on the crossing that ends the fourth lap
in the order the rules require (2 right, then 2 left).

A NaN or an infinity in an odometry pose leaves the pose and the lap count at
their last finite values. One in the velocity leaves the speed at its last
finite value (#563). The manager raises no fault of its own for either:
safety_node and pure_pursuit watch the same topic (README.md).
"""

from dataclasses import dataclass, fields
import math

from lhr_trackgen.skidpad_geometry import SkidpadLaps, to_layout

STATE_OFF = 'OFF'
STATE_READY = 'READY'
STATE_DRIVING = 'DRIVING'
STATE_FINISHED = 'FINISHED'
STATE_EMERGENCY = 'EMERGENCY'

MISSIONS = [
    'inspection', 'manual', 'ebs_test',
    'acceleration', 'skidpad', 'autocross',
]
# The missions that may leave OFF. In manual a person drives, and nothing
# plans the EBS test's run yet, so neither may command motion.
DRIVEN_MISSIONS = ['inspection', 'acceleration', 'skidpad', 'autocross']

# Acceleration finishes when the nose crosses the finish line: 75 m from the
# start line (FSAE D.9.1) plus the 0.30 m the nose is staged behind it
# (DD.4.2.2). That is also how far base_link travels, whatever the overhang.
ACCEL_FINISH_M = 75.0 + 0.30

# Inspection drives 25 to 30 s (FSAE rules); finish in the middle.
INSPECTION_S = 28.0

# Below this the car counts as stopped, so a completed mission is FINISHED.
STOPPED_MPS = 0.5

# safety_node beats at 20 Hz while its checks pass. Silence longer than this
# means that a check failed or that the node died: the settle period starts
# over, and READY or DRIVING ends. The simulated plants fire their brake at
# the same limit and hold it until OFF, so a longer limit here would leave the
# mission in DRIVING with the brake on.
HEARTBEAT_GAP_S = 0.25

# Numeric mapping for PlotJuggler (plot /lhr/debug/mission_state)
STATE_NUM = {
    STATE_OFF: 0.0,
    STATE_READY: 1.0,
    STATE_DRIVING: 2.0,
    STATE_FINISHED: 3.0,
    STATE_EMERGENCY: 4.0,
}


@dataclass(frozen=True)
class MissionConfig:
    """The node parameters the state machine runs on (status_hz is the node's timer)."""

    mission: str = 'autocross'
    auto_go: bool = True
    ready_hold_sec: float = 5.0
    # With safety_node running, READY waits for its heartbeat to have been
    # steady this long. Arming on the first centerline would arm in the
    # busiest moment of startup, when a sensor that is merely late reads as
    # stale and latches an emergency.
    require_safety_heartbeat: bool = False
    safety_settle_s: float = 2.0


PARAMETERS = tuple(f.name for f in fields(MissionConfig))


def config_from_params(params) -> MissionConfig:
    """
    Return the MissionConfig mission_manager runs with.

    ``params`` maps parameter names to values, the defaults filling any that
    are missing. The node and the parity adapter both build their config
    here, so they cannot disagree.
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


@dataclass(frozen=True)
class Note:
    """One log line the node writes: level 'info', 'warn' or 'error', and the text."""

    level: str
    text: str


@dataclass(frozen=True)
class Tick:
    """One timer tick: what the node publishes, and what it logged on the way."""

    state: str
    complete: bool
    state_num: float
    notes: tuple


def yaw_from_quaternion(x, y, z, w):
    """Return the yaw of a quaternion, as the node reads odometry and the layout."""
    return math.atan2(2.0 * (w * z + x * y), 1.0 - 2.0 * (y * y + z * z))


class MissionCore:
    """The mission state machine, fed by the node's callbacks and ticked by its timer."""

    def __init__(self, config: MissionConfig):
        self.config = config
        self.state = STATE_OFF
        self.ready_enter_ns = None
        self.driving_enter_ns = None

        # Cached inputs
        self.path_available = False
        self.go_received = False
        self.emergency_received = False
        self.reset_received = False
        self.lap_complete = False
        self.complete = False
        self.current_speed = 0.0
        self.speed_known = True     # False if FINISHED must not use current_speed
        self.odom_finite = True     # the last odometry sample was finite
        self.pose = None            # (x, y, yaw) from odometry
        self.start_pose = None      # pose on entering DRIVING
        self.skidpad_layout = None  # (x, y, yaw) of the fitted layout
        self.skidpad_laps = SkidpadLaps()
        self.last_heartbeat = None  # seconds
        self.healthy_since = None   # start of the current unbroken run
        self.heartbeat_broken = False  # a run ended since READY began
        self.waiting_logged = False    # why the car waits in OFF

    @property
    def known_mission(self) -> bool:
        """Return whether the mission is one of MISSIONS (the node refuses any other)."""
        return self.config.mission in MISSIONS

    @property
    def driven_mission(self) -> bool:
        """Return whether the mission is one of DRIVEN_MISSIONS."""
        return self.config.mission in DRIVEN_MISSIONS

    # ------------------------------------------------------------------
    # Inputs: update cached state only
    # ------------------------------------------------------------------
    def on_go(self, data: bool):
        """Feed one /lhr/mission/go."""
        # A go only means something in READY. Keeping one sent in any other
        # state would start the car by itself at the next READY, also after
        # a reset.
        if data and self.state == STATE_READY:
            self.go_received = True

    def on_emergency(self, data: bool):
        """Feed one /lhr/mission/emergency."""
        if data:
            self.emergency_received = True

    def on_reset(self, data: bool):
        """Feed one /lhr/mission/reset."""
        # A reset only means something in EMERGENCY. Latching one sent in
        # any other state would end the next emergency the moment it began.
        if data and self.state == STATE_EMERGENCY:
            self.reset_received = True

    def on_centerline(self, poses: int):
        """Feed one /lhr/track/centerline, by its number of poses."""
        self.path_available = poses > 0

    def on_odom(self, x, y, qx, qy, qz, qw, vx, vy) -> list:
        """
        Feed one /lhr/vehicle/odom; return the skidpad count's notes.

        The pose and the speed are checked apart. A car with a good pose and
        a NaN velocity still drives, so its finish must still count. The node
        warns when ``odom_finite`` is False.
        """
        speed = math.hypot(vx, vy)
        yaw = yaw_from_quaternion(qx, qy, qz, qw)
        # The quaternion too: an infinite component can give a finite yaw.
        pose_finite = all(math.isfinite(v) for v in (x, y, qx, qy, qz, qw, yaw))
        speed_finite = math.isfinite(speed)
        self.odom_finite = pose_finite and speed_finite
        if speed_finite:
            self.current_speed = speed
            self.speed_known = True
        elif not self.complete:
            # The car can be fast by the time the mission completes. After
            # that it only brakes, so the last finite speed stays good.
            self.speed_known = False
        if not pose_finite:
            return []
        self.pose = (x, y, yaw)
        # The count starts in DRIVING, then follows the car in every state,
        # as the planner's route does: a car that rolls on after a trip has
        # moved along both.
        if (self.config.mission == 'skidpad' and self.skidpad_layout is not None
                and (self.state == STATE_DRIVING or self.skidpad_laps.started)):
            return self._count_skidpad()
        return []

    def on_lap_complete(self, data: bool):
        """Feed one /lhr/metrics/lap_complete."""
        if data:
            self.lap_complete = True

    def on_layout(self, x, y, qx, qy, qz, qw):
        """Feed the skidpad planner's latched /lhr/skidpad/layout."""
        self.skidpad_layout = (x, y, yaw_from_quaternion(qx, qy, qz, qw))

    def on_heartbeat(self, now_ns: int):
        """Feed one /lhr/safety/heartbeat, received at ``now_ns``."""
        now = now_ns * 1e-9
        if not self._heartbeat_alive(now):
            self.healthy_since = now
            # A gap can end between two ticks. The plants brake on that gap
            # too, so the next tick must still see it.
            self.heartbeat_broken = True
        self.last_heartbeat = now

    def _heartbeat_alive(self, now) -> bool:
        if self.last_heartbeat is None:
            return False
        # A clock that goes back (sim time restarting) says nothing about how
        # long the heartbeat has been silent, so it counts as lost.
        return 0.0 <= now - self.last_heartbeat <= HEARTBEAT_GAP_S

    def _count_skidpad(self) -> list:
        laps = self.skidpad_laps
        was_failed = bool(laps.failed)
        event = laps.update(*to_layout(*self.pose, self.skidpad_layout))
        notes = []
        if event == 'start':
            notes.append(Note('info', 'Skidpad: crossed the timing line, laps start'))
        elif event is not None:
            notes.append(Note('info', f'Skidpad: lap {len(laps.laps)} done, {event}'))
        if laps.failed and not was_failed:
            # Incorrect laps are a DNF (DD.4.3): the run never completes.
            notes.append(Note('error', f'Skidpad: {laps.failed}; this run cannot complete'))
        return notes

    def safety_settled(self, now_ns: int) -> bool:
        """Return whether safety_node has said all is well, unbroken, for the settle time."""
        if not self.config.require_safety_heartbeat:
            return True
        now = now_ns * 1e-9
        return (self._heartbeat_alive(now)
                and now - self.healthy_since >= self.config.safety_settle_s)

    def safety_lost(self, now_ns: int) -> bool:
        """Return whether that heartbeat has stopped since READY began, also if it is back."""
        if not self.config.require_safety_heartbeat:
            return False
        return self.heartbeat_broken or not self._heartbeat_alive(now_ns * 1e-9)

    # ------------------------------------------------------------------
    # State machine tick
    # ------------------------------------------------------------------
    def tick(self, now_ns: int) -> Tick:
        """Evaluate transitions as the node's timer does; return what it publishes."""
        notes = []
        if self.state == STATE_OFF:
            self._tick_off(now_ns, notes)
        elif self.state == STATE_READY:
            self._tick_ready(now_ns, notes)
        elif self.state == STATE_DRIVING:
            self._tick_driving(now_ns, notes)
        elif self.state == STATE_EMERGENCY:
            self._tick_emergency(notes)
        # FINISHED is terminal (no automatic transitions out)
        return Tick(self.state, self.complete, STATE_NUM.get(self.state, -1.0), tuple(notes))

    def _tick_off(self, now_ns, notes):
        """OFF -> READY for a driven mission with a centerline and a settled heartbeat."""
        # An e-stop that arrived before READY (including the tail of the
        # one just reset) is stale. A supervisor that is still tripped,
        # like safety_node, keeps sending it and trips READY again.
        self.emergency_received = False
        if not self.driven_mission:
            if not self.waiting_logged:
                notes.append(Note('info', f'The {self.config.mission} mission commands no '
                                          'motion: staying in OFF'))
                self.waiting_logged = True
            return
        if not self.path_available:
            return
        if not self.safety_settled(now_ns):
            # A sensor that never comes up keeps the car here, in OFF,
            # rather than arming safety and latching an emergency.
            if not self.waiting_logged:
                notes.append(Note('info', 'Waiting for a steady safety heartbeat before READY'))
                self.waiting_logged = True
            return
        self.waiting_logged = False
        # An e-stop on the same tick as a go wins and leaves that go unused.
        self.go_received = False
        self.heartbeat_broken = False
        self._transition(STATE_READY, notes)
        self.ready_enter_ns = now_ns

    def _tick_ready(self, now_ns, notes):
        """READY -> EMERGENCY on e-stop, OFF on a lost heartbeat, else DRIVING on go or auto-go."""
        if self.emergency_received:
            # Going via DRIVING would command one tick of motion first.
            self.emergency_received = False
            self._transition(STATE_EMERGENCY, notes)
            return
        if self.safety_lost(now_ns):
            # The car stands still, so this needs no reset. OFF waits for a
            # steady heartbeat again, and it releases the brake that the
            # plants hold after a gap. A go in READY would drive against that
            # brake.
            notes.append(Note('info', 'Safety heartbeat lost in READY'))
            self._transition(STATE_OFF, notes)
            return
        if self.go_received:
            self.go_received = False
            self._start_driving(now_ns, notes)
            return
        if self.config.auto_go and self.ready_enter_ns is not None:
            elapsed = (now_ns - self.ready_enter_ns) / 1e9
            if elapsed >= self.config.ready_hold_sec:
                self._start_driving(now_ns, notes)

    def _start_driving(self, now_ns, notes):
        self._transition(STATE_DRIVING, notes)
        self.driving_enter_ns = now_ns
        # The course is fixed: the first drive's start is the reference for
        # the rest of this launch. Re-arming after an emergency mid-course
        # must not move the finish 75 m past wherever the car stopped.
        if self.start_pose is None:
            self.start_pose = self.pose

    def _tick_driving(self, now_ns, notes):
        """DRIVING -> EMERGENCY on e-stop or a lost heartbeat, FINISHED once done and stopped."""
        if self.emergency_received:
            self.emergency_received = False
            self._transition(STATE_EMERGENCY, notes)
            return
        if self.safety_lost(now_ns):
            # Latched like any other trip, so the car does not start again by
            # itself when safety_node comes back.
            notes.append(Note('error', 'Safety heartbeat lost in DRIVING'))
            self._transition(STATE_EMERGENCY, notes)
            return
        if self.start_pose is None:
            self.start_pose = self.pose  # odometry arrived after the go
        if not self.complete and self._mission_complete(now_ns):
            self.complete = True
            notes.append(Note('info', 'Mission complete, braking'))
        if self.complete and self.speed_known and self.current_speed < STOPPED_MPS:
            self._transition(STATE_FINISHED, notes)

    def _tick_emergency(self, notes):
        """EMERGENCY -> OFF on reset signal."""
        if self.reset_received:
            self.reset_received = False
            self.emergency_received = False
            self.lap_complete = False
            # The skidpad count stays, like acceleration's start pose. The
            # planner keeps its place on the route across a reset, so a
            # count started again would wait for laps the route no longer
            # has, and the car would stop at the end of the exit lane still
            # DRIVING.
            self.complete = False
            self.path_available = False
            self._transition(STATE_OFF, notes)

    # ------------------------------------------------------------------
    # Mission completion
    # ------------------------------------------------------------------
    def _mission_complete(self, now_ns) -> bool:
        """Return True when the active mission's completion criteria are met."""
        mission = self.config.mission
        if mission == 'autocross':
            return self.lap_complete
        if mission == 'inspection':
            if self.driving_enter_ns is None:
                return False
            return (now_ns - self.driving_enter_ns) / 1e9 >= INSPECTION_S
        if mission == 'acceleration':
            return self.distance_driven() >= ACCEL_FINISH_M
        if mission == 'skidpad':
            return self.skidpad_laps.complete
        # The other missions never drive (DRIVEN_MISSIONS).
        return False

    def distance_driven(self) -> float:
        """Distance along the heading the car had when DRIVING began."""
        if self.start_pose is None or self.pose is None:
            return 0.0
        x0, y0, yaw0 = self.start_pose
        x, y, _ = self.pose
        return (x - x0) * math.cos(yaw0) + (y - y0) * math.sin(yaw0)

    def _transition(self, new_state, notes):
        notes.append(Note('info', f'State: {self.state} -> {new_state}'))
        self.state = new_state
