"""
Orion's two brakes on the FMU's one friction pedal, and the loop that fires the EBS.

The car brakes with rear regen in normal driving and with a spring-preloaded
pedal behind a front line valve in an emergency. The FMU's only brake input
is a friction pedal that scales one combined torque, split between the axles
by the compiled bias. Both brakes are therefore torques on that pedal, sized
from the FMU's own vehicle file so the car decelerates at autonomy.yml's
requirement numbers. The axle split is the approximation; see the README.
"""

import math

# The pedal scales this combined torque. The 11/29 artifact keeps it in the
# vehicle record's controller block; older exports named the record pVCU.
TORQUE_LIMIT = ('pVehicle.controller.mechanicalBrakeTorqueLimit',
                'pVehicle.pVCU.mechanicalBrakeTorqueLimit')
FRONT_BIAS = ('pVehicle.brakes.frontBrakeBias',)
# The mapping assumes the pedal is friction only. The exported VCU has a
# regen path behind this flag, off in the build; see the README follow-up.
REGEN_ENABLE = 'vcu.enableRegenerativeBraking'
# The mission states in which the car can move. The loop ignores a latch
# outside them, as mission_manager does, so the tail of a reset trip cannot
# brake the next run.
ARMED = ('READY', 'DRIVING')
# The mission states in which a brake request at the end of a run counts. The
# request comes just before FINISHED. In OFF it is the tail of a reset run.
HOLDABLE = ('DRIVING', 'FINISHED')
FINISH_REASON = 'mission_finished'
# Why the loop is open without the stack: before the crew closes it at the start
# of the day, and when the relay of the remote stop opens.
POWER_ON = 'power_on'
REMOTE_STOP = 'remote_stop'


def brake_parameters(description):
    """Read the compiled pedal torque scale and front bias before loading native code."""
    variables = {v.name: v for v in description.modelVariables}

    def start(names):
        for name in names:
            variable = variables.get(name)
            if variable is not None and variable.start is not None:
                return float(variable.start)
        listed = ', '.join(names)
        raise ValueError(f'FMU exports no start value for any of {listed}; '
                         'the brake model needs it')
    torque, bias = start(TORQUE_LIMIT), start(FRONT_BIAS)
    regen = variables.get(REGEN_ENABLE)
    if regen is not None and str(regen.start).lower() == 'true':
        raise ValueError(f'FMU has {REGEN_ENABLE} on; the brake model assumes a friction pedal')
    if not math.isfinite(torque) or torque <= 0:
        raise ValueError('FMU mechanical brake torque limit must be finite and positive')
    if not 0 <= bias <= 1:
        raise ValueError('FMU front brake bias must be in [0, 1]')
    return torque, bias


def equivalent_mass_kg(data, wheel_radius_m):
    """
    Return the mass a wheel brake torque decelerates, from BobSim's vehicle file.

    Every body, the driver BobSim keeps in the FMU, and the parts the brakes
    also spin down (tires, halfshafts, the differential and the motor rotor
    through the final drive), referred to the wheel radius.
    """
    driver = data.get('driver_mass') or {}
    mass = data['sprung_mass']['mass_kg'] + driver.get('mass_kg', 0.)
    spin = 0.
    for axle in ('front', 'rear'):
        # Axle records describe one corner; BobLib mirrors them to both sides.
        mass += 2*sum(part['mass_kg'] for part in data[axle]['masses'].values())
        spin += 2*data[axle]['tire']['wheel_inertia_kg_m2']
    motor, driveline = data['powertrain']['pMotor'], data['powertrain']['pDriveline']
    spin += (motor['rotorJ']*driveline['finalDriveRatio']**2 + driveline['diffInputRotorJ']
             + driveline['halfshaftLeftJEquivalent'] + driveline['halfshaftRightJEquivalent'])
    return mass + spin/wheel_radius_m**2


class FmuBrakes:
    """Turn a signed pedal demand into the car's regen-capped or EBS pedals."""

    # The spring is a fixed torque sized 5% over the floor. Sized exactly, it
    # gave a 5.956 m/s^2 mean on the 11/29 artifact: the vehicle file misses
    # some of the inertia the brakes spin down. A spring sized to clear the
    # floor covers that error without regulating on measured deceleration,
    # which a real spring cannot do and which would hide a sizing error.
    EBS_SIZING_MARGIN = 1.05

    def __init__(self, brakes, pedal_per_mps2):
        if not math.isfinite(pedal_per_mps2) or pedal_per_mps2 <= 0:
            raise ValueError('Brake pedal per m/s^2 must be finite and positive')
        self.service_pedal = pedal_per_mps2*brakes.service_max_decel_mps2
        self.ebs_pedal = pedal_per_mps2*brakes.ebs_decel_mps2*self.EBS_SIZING_MARGIN
        if self.ebs_pedal > 1 or self.service_pedal > 1:
            raise ValueError('The FMU brake torque limit cannot reach the required deceleration')
        self.reaction_s = brakes.ebs_reaction_s
        self.triggered_at = None

    @property
    def engaged(self):
        """Return whether the EBS has fired, whether or not its torque has arrived."""
        return self.triggered_at is not None

    def engage(self, time):
        """Fire the EBS at plant time; a second trigger does not restart its reaction."""
        if self.triggered_at is None:
            self.triggered_at = time

    def release(self):
        """Re-arm after a reset."""
        self.triggered_at = None

    def applied(self, time):
        """Return whether the spring torque acts at plant time."""
        return (self.triggered_at is not None
                and time - self.triggered_at >= self.reaction_s - 1e-9)

    def pedals(self, time, demand):
        """Return accelerator and brake for a step that starts at plant time."""
        if self.triggered_at is not None:
            # The open loop drops torque enable, so neither drive nor regen
            # acts while the valve opens and the spring takes up the pedal.
            return 0., self.ebs_pedal if self.applied(time) else 0.
        return max(0., min(1., demand)), max(0., min(self.service_pedal, -demand))


class ShutdownLoop:
    """
    Decide when the car's hardware safety loop would open, from what the stack publishes.

    On the car it opens when safety_node maps a latched fault onto it, in the
    mission's EMERGENCY state, and when the heartbeat it watchdogs stops,
    which covers a dead safety_node. It also opens when a finished car stands
    still and mission_manager asks for the brake. It stays open until
    mission_manager reports OFF: after a reset, or when the heartbeat stops in
    READY.

    Two contacts are not the stack's (#649). The relay of the remote stop opens
    and closes on its own. With start_open, the loop is open until the crew
    closes it, CREW_S after the first mission status, so that the stack sees the
    brake work.
    """

    CREW_S = 2.

    def __init__(self, heartbeat_timeout_s, start_open=False):
        if not math.isfinite(heartbeat_timeout_s) or heartbeat_timeout_s <= 0:
            raise ValueError('ebs_heartbeat_timeout_s must be finite and positive')
        self.heartbeat_timeout_s = heartbeat_timeout_s
        self.state = None
        self.last_heartbeat = None
        self.reason = None  # what the stack did
        self.remote_open = False
        self.start_open = start_open
        self.crew_closes_at = None
        self.first_reason = None  # of the current opening

    def heartbeat(self, time):
        """Record a heartbeat; only its arrival time matters."""
        self.last_heartbeat = time

    def emergency(self):
        """Open on safety_node's latch while the car can move."""
        if self.state in ARMED:
            self._open('safety_latch')

    def hold(self):
        """Open on mission_manager's brake request at the end of a run."""
        if self.state in HOLDABLE:
            self._open(FINISH_REASON)

    def mission(self, state):
        """Follow the mission state; EMERGENCY opens, OFF re-arms."""
        self.state = state
        if state == 'EMERGENCY':
            self._open('mission_emergency')
        elif state == 'OFF':
            self.reason = None

    def remote(self, is_open):
        """Open or close the relay of the remote stop. No message of the stack does this."""
        self.remote_open = is_open

    @property
    def others_closed(self):
        """Return whether every contact is closed that the stack does not open itself."""
        return not (self.remote_open or self.start_open)

    def poll(self, time):
        """Return the first reason of the current opening at plant time, or None."""
        if self.start_open and self.state is not None:
            if self.crew_closes_at is None:
                self.crew_closes_at = time + self.CREW_S
            self.start_open = time < self.crew_closes_at
        # The last state persists, so a dead mission_manager still counts as armed.
        if (self.state in ARMED and self.last_heartbeat is not None
                and time - self.last_heartbeat > self.heartbeat_timeout_s):
            self._open('heartbeat_lost')
        now = (self.reason or (REMOTE_STOP if self.remote_open else None)
               or (POWER_ON if self.start_open else None))
        self.first_reason = now and (self.first_reason or now)
        return self.first_reason

    def _open(self, reason):
        if self.reason is None:
            self.reason = reason
