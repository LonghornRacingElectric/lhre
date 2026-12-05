"""
What safety_node decides between its messages and its topics.

The checks (monitors.py), the latch (latch.py), the mission state they act
on and the status text, so safety_node.py and the C++ shell are only ROS
around one object and the parity harness compares everything the node
decides, not only the checks (#380). Free of ROS imports like the other two.
"""

from dataclasses import dataclass, fields

from lhr_safety.latch import ARMED_STATES, Decision, SafetyLatch
from lhr_safety.monitors import Fault, SafetyConfig, SafetyMonitor

# SafetyConfig's fields that come from vehicle.yaml; every other one is a
# node parameter of the same name.
VEHICLE_FIELDS = ('wheelbase_m', 'max_speed_mps', 'max_steer_rate_rad_s', 'max_steer_rad')
PARAMETERS = tuple(f.name for f in fields(SafetyConfig) if f.name not in VEHICLE_FIELDS)


def config_from_params(params, vehicle) -> SafetyConfig:
    """
    Return the SafetyConfig safety_node runs with.

    ``params`` maps parameter names to values, the defaults filling any that
    are missing; ``vehicle`` is lhr_vehicle's Vehicle. The node and the
    parity adapter both build their config here, so they cannot disagree.
    """
    defaults = SafetyConfig(wheelbase_m=vehicle.wheelbase_m, max_speed_mps=vehicle.max_speed_mps)
    values = {}
    for name in PARAMETERS:
        default = getattr(defaults, name)
        value = params.get(name, default)
        values[name] = bool(value) if isinstance(default, bool) else float(value)
    return SafetyConfig(wheelbase_m=vehicle.wheelbase_m, max_speed_mps=vehicle.max_speed_mps,
                        max_steer_rate_rad_s=vehicle.max_steer_rate_rad_s,
                        max_steer_rad=vehicle.max_steer_rad, **values)


@dataclass(frozen=True)
class Tick:
    """One timer tick: what the node publishes and logs."""

    decision: Decision
    # What the checks see now. While latched, decision.shown is what tripped.
    live: Fault
    # Heartbeats so far, for the status message.
    counter: int
    mission_state: str


class SafetyCore:
    """The checks, the latch and the mission state, fed by the node."""

    def __init__(self, config: SafetyConfig, now: float):
        self.monitor = SafetyMonitor(config, now)
        self.latch = SafetyLatch()
        self.mission_state = ''

    def on_mission_status(self, now: float, state: str):
        """Feed one /lhr/mission/status."""
        self.mission_state = state
        self.monitor.on_mission(now, state in ARMED_STATES, state == 'DRIVING')

    def on_reset(self, requested: bool) -> Fault:
        """Feed one /lhr/mission/reset; return what it cleared (NONE if nothing)."""
        if not requested:
            return Fault.NONE
        return self.latch.reset()

    def tick(self, now: float) -> Tick:
        """Run the checks and the latch once, as the node's timer does."""
        fault = self.monitor.check(now)
        decision = self.latch.step(fault, self.mission_state)
        if decision.newly_armed:
            self.monitor.anchor_geofence()
        return Tick(decision, fault, self.latch.counter, self.mission_state)


def status_fields(tick: Tick):
    """Return the status message's level ('OK' or 'ERROR'), message and key/value pairs."""
    shown = tick.decision.shown
    return ('OK' if shown == Fault.NONE else 'ERROR', shown.name, [
        ('code', str(int(shown))),
        ('latched', str(tick.decision.emergency)),
        # While latched, message shows what tripped; this is what the checks see now.
        ('live', tick.live.name),
        ('heartbeat', str(tick.counter)),
        ('mission_state', tick.mission_state),
    ])
