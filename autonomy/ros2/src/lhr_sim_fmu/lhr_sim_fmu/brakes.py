"""
Orion's two brakes on the FMU's one friction pedal, and the loop that fires the EBS.

The car brakes with rear regen in normal driving and with a spring-preloaded
pedal behind a front line valve in an emergency. The FMU's only brake input
is a friction pedal that scales one combined torque, split between the axles
by the compiled bias. Both brakes are therefore torques on that pedal, sized
from the FMU's own vehicle file so the car decelerates at vehicle.yaml's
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

    # The spring's preload is set on the car until the stop meets the floor.
    # The sized torque gave a 5.96 m/s^2 mean on the 11/29 artifact (inertia
    # the vehicle file does not show), so the plant does the same: it raises the
    # spring torque on the measured deceleration, never lowers it below the
    # sized value, and stops at TRIM_MAX. It aims 1% over the floor, as a
    # preload set to clear it would, so the lag of the trim cannot leave the
    # mean under it. It skips the tires' first 0.1 s and the last metres,
    # where the stop itself sets the deceleration.
    TRIM_DELAY_S, TRIM_TIME_S, TRIM_MIN_SPEED_MPS, TRIM_MAX = .1, .1, 1., 1.2
    TRIM_MARGIN = .01

    def __init__(self, brakes, pedal_per_mps2):
        if not math.isfinite(pedal_per_mps2) or pedal_per_mps2 <= 0:
            raise ValueError('Brake pedal per m/s^2 must be finite and positive')
        self.service_pedal = pedal_per_mps2*brakes.service_max_decel_mps2
        self.ebs_pedal = pedal_per_mps2*brakes.ebs_decel_mps2
        if self.ebs_pedal > 1 or self.service_pedal > 1:
            raise ValueError('The FMU brake torque limit cannot reach the required deceleration')
        self.floor = brakes.ebs_decel_mps2
        self.reaction_s = brakes.ebs_reaction_s
        self.triggered_at = None
        self.trim = 1.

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
            return 0., min(1., self.ebs_pedal*self.trim) if self.applied(time) else 0.
        return max(0., min(1., demand)), max(0., min(self.service_pedal, -demand))

    def settle(self, time, before, after, dt):
        """Raise the spring torque toward the floor on what a step from plant time did."""
        if not self.applied(time - self.TRIM_DELAY_S) or after < self.TRIM_MIN_SPEED_MPS:
            return
        target = self.floor*(1+self.TRIM_MARGIN)
        shortfall = (target - (before-after)/dt)/target
        self.trim = min(self.TRIM_MAX, max(1., self.trim*(1+shortfall*dt/self.TRIM_TIME_S)))


class ShutdownLoop:
    """
    Decide when the car's hardware safety loop would open, from what the stack publishes.

    On the car it opens when safety_node maps a latched fault onto it, in the
    mission's EMERGENCY state, and when the heartbeat it watchdogs stops,
    which covers a dead safety_node. It stays open until a reset re-arms it,
    which mission_manager reports by leaving EMERGENCY for OFF.
    """

    def __init__(self, heartbeat_timeout_s):
        if not math.isfinite(heartbeat_timeout_s) or heartbeat_timeout_s <= 0:
            raise ValueError('ebs_heartbeat_timeout_s must be finite and positive')
        self.heartbeat_timeout_s = heartbeat_timeout_s
        self.state = None
        self.last_heartbeat = None
        self.reason = None

    def heartbeat(self, time):
        """Record a heartbeat; only its arrival time matters."""
        self.last_heartbeat = time

    def emergency(self):
        """Open on safety_node's latch while the car can move."""
        if self.state in ARMED:
            self._open('safety_latch')

    def mission(self, state):
        """Follow the mission state; EMERGENCY opens, OFF after it re-arms."""
        self.state = state
        if state == 'EMERGENCY':
            self._open('mission_emergency')
        elif state == 'OFF':
            self.reason = None

    def poll(self, time):
        """Return why the loop is open at plant time, or None."""
        # The last state persists, so a dead mission_manager still counts as armed.
        if (self.state in ARMED and self.last_heartbeat is not None
                and time - self.last_heartbeat > self.heartbeat_timeout_s):
            self._open('heartbeat_lost')
        return self.reason

    def _open(self, reason):
        if self.reason is None:
            self.reason = reason
