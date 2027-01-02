"""Advance the exported BobLib vehicle with driver pedals and handwheel angle."""

import hashlib
import json
import math
from pathlib import Path
import shutil
from typing import NamedTuple
from xml.etree import ElementTree
import zipfile

from lhr_sim_fmu.brakes import brake_parameters, equivalent_mass_kg, FmuBrakes
from lhr_sim_fmu.car import (
    current_build, dependency_paths, private_tire_sources, rack_table, read_car)
from lhr_sim_fmu.sensors import imu_mount_m

INPUTS = ('steeringAngleCommand', 'acceleratorPedalCommand', 'brakePedalCommand')
PEDALS = (1, 2)  # their places in INPUTS
OUTPUTS = ('rearX', 'rearY', 'rearYaw', 'rearU', 'rearV', 'rearYawRate')
REFERENCE = ('rearReferenceX', 'rearReferenceY', 'rearReferenceZ')
IMU_MOUNT = ('imuForwardOfRear', 'imuHeightAboveRear')
ACCELERATION = ('imuAccelerationX', 'imuAccelerationY', 'imuAccelerationZ')
ANGULAR_RATE = ('imuAngularRateX', 'imuAngularRateY', 'imuAngularRateZ')
WHEEL_SPEED = ('wheelSpeedFL', 'wheelSpeedFR', 'wheelSpeedRL', 'wheelSpeedRR')
# What the viewer draws the body and wheels from (#454), with units. None is
# needed to drive, so an artifact may lack some: roll and the steer angles
# come from BobLib's VehicleFMI, the rest from the wrapper since the #454
# rebuild. lhr_sim_fmu.joints stands in for any that are missing.
VISUAL = {
    'roll': 'rad', 'pitch': 'rad', 'heave': 'm',
    'leftSteerAngle': 'rad', 'rightSteerAngle': 'rad',
    **{f'wheelSpinAngle{corner}': 'rad' for corner in ('FL', 'FR', 'RL', 'RR')},
    **{f'springLength{corner}': 'm' for corner in ('FL', 'FR', 'RL', 'RR')},
}
# What the FMU is built from: the names in provenance.json, and in an error.
BUILD_INPUTS = {
    'boblib_sha': 'BobLib commit',
    'model_sha256': 'wrapper (simulation/tools/fmu_model.py)',
    'record_sha256': 'car (vehicle.yml, tires, dampers or how BobSim reads them)',
}
# BobLib #125 puts this hook in the FMU's CVODE runtime source. Without it the
# runtime holds each input over the step, so a ramp would arrive a whole step
# late instead of half a step.
INPUT_RAMP_HOOK = 'boblibSetInputs'
CVODE_SOURCE = 'sources/simulation/solver/cvode_solver.c'


class SensorState(NamedTuple):
    acceleration: tuple[float, float, float]
    angular_rate: tuple[float, float, float]
    wheel_speed: tuple[float, float, float, float]


def default_artifact(bobsim_root):
    """
    Return the FMU that a run without fmu_path loads. It must be the Lite FMU.

    `make fmu` built the legacy FMU in this folder before it built the Lite FMU. Without
    this check, such a checkout would keep driving the legacy FMU and not say so.
    """
    path = Path(bobsim_root).parent/'out/fmu/OrionFMI.fmu'
    provenance = path.with_name('provenance.json')
    if provenance.is_file() and json.loads(
            provenance.read_text()).get('vehicle_model', 'assembled') != 'lite':
        raise ValueError(f'{path} is the legacy FMU. The default is now the Lite FMU: get it with '
                         'make -C simulation fmu. To drive the legacy FMU, run '
                         'make -C simulation fmu-legacy and set fmu_path to '
                         f'{path.parents[1]/"fmu-legacy/OrionFMI.fmu"}')
    return path


def load_provenance(path, vehicle_file, bobsim_root):
    """Refuse an artifact with other bytes, or one that this checkout would build differently."""
    path = Path(path)
    if not path.with_name('provenance.json').is_file():
        raise ValueError(f'There is no FMU at {path}. Build it with '
                         'make -C simulation fmu, or get the ready-made one with '
                         'make -C simulation fmu-download.')
    manifest = json.loads(path.with_name('provenance.json').read_text())
    if manifest.get('schema') != 'lhre.fmu.v1':
        raise ValueError('Unsupported FMU provenance schema; rebuild with make -C simulation fmu')
    if hashlib.sha256(path.read_bytes()).hexdigest() != manifest['fmu_sha256']:
        raise ValueError(f'{path} is not the FMU that provenance.json names; rebuild the FMU')
    inputs, openmodelica = current_build(
        bobsim_root, vehicle_file, manifest.get('vehicle_model', 'assembled'))
    changed = [BUILD_INPUTS[key] for key in inputs if manifest.get(key) != inputs[key]]
    if changed:
        raise ValueError(f'The FMU was built from another {" and another ".join(changed)}. '
                         'Rebuild it with make -C simulation fmu, '
                         'or fmu-legacy for the legacy FMU')
    with zipfile.ZipFile(path) as fmu:
        tool = ElementTree.fromstring(fmu.read('modelDescription.xml')).get('generationTool', '')
    if not tool.endswith(openmodelica):
        raise ValueError(f'The FMU is from {tool or "an unknown tool"}, not {openmodelica}. '
                         'Rebuild it with make -C simulation build fmu, or build fmu-legacy')
    return manifest


def tires_at_start(sources, folder, parse_tir):
    """
    Return the FMU's start values, and the hash of each tire file that they come from.

    A source is the file and the key of one tire number. A ready-made FMU needs them, because
    it holds placeholders (simulation/docs/fmu.md). So does a run on the private tire.
    """
    tires, hashes = {}, {}
    for name in sorted({name for name, _ in sources.values()}):
        if Path(name).name != name:
            raise ValueError(f'The tire {name} in provenance.json is not a file name')
        tires[name] = parse_tir(folder/name)
        hashes[name] = hashlib.sha256((folder/name).read_bytes()).hexdigest()
    values = {}
    for parameter, (name, key) in sources.items():
        value = tires[name].get(key)
        if not isinstance(value, float) or not math.isfinite(value):
            raise ValueError(f'{name} has no number for {key}')
        values[parameter] = value
    return values, hashes


def interface_references(description):
    """Require the FMI driver, odometry and sensor interfaces in SI units."""
    inputs = dict(zip(INPUTS, ('rad', '1', '1')))
    parameters = dict.fromkeys(IMU_MOUNT, 'm')
    outputs = {
        **dict(zip(OUTPUTS, ('m', 'm', 'rad', 'm/s', 'm/s', 'rad/s'))),
        **dict.fromkeys(REFERENCE, 'm'),
        **dict.fromkeys(ACCELERATION, 'm/s2'),
        **dict.fromkeys((*ANGULAR_RATE, *WHEEL_SPEED), 'rad/s'),
    }
    if description.fmiVersion != '2.0' or description.coSimulation is None:
        raise ValueError('The plant needs an FMI 2.0 co-simulation FMU')
    variables = {v.name: v for v in description.modelVariables}
    references = {}
    for causality, signals in (('input', inputs), ('parameter', parameters), ('output', outputs)):
        for name, unit in signals.items():
            variable = variables.get(name)
            if (variable is None or variable.type != 'Real' or variable.causality != causality
                    or variable.unit != unit):
                raise ValueError(f'FMU interface mismatch for {name}. '
                                 'Rebuild it with make -C simulation fmu or fmu-legacy.')
            references[name] = variable.valueReference
    return references


def start_references(description, names):
    """Return the references of the parameters to set before the FMU initializes."""
    variables = {v.name: v for v in description.modelVariables}
    for name in names:
        variable = variables.get(name)
        if variable is None or variable.type != 'Real' or variable.causality != 'parameter':
            raise ValueError(f'The FMU cannot take {name} at the start. '
                             'Build it with make -C simulation fmu.')
    return [variables[name].valueReference for name in names]


def applies_input_derivatives(directory):
    """Return whether the extracted FMU's CVODE runtime ramps its inputs."""
    source = Path(directory)/CVODE_SOURCE
    return source.is_file() and INPUT_RAMP_HOOK in source.read_text(errors='replace')


def visual_references(description):
    """Return the viewer outputs this artifact has; one with the wrong unit is an error."""
    variables = {v.name: v for v in description.modelVariables}
    references = {}
    for name, unit in VISUAL.items():
        variable = variables.get(name)
        if variable is None:
            continue
        if variable.type != 'Real' or variable.causality != 'output' or variable.unit != unit:
            raise ValueError(f'FMU interface mismatch for {name}. '
                             'Rebuild it with make -C simulation fmu or fmu-legacy.')
        references[name] = variable.valueReference
    return references


class FmiSession:
    """Own an FMI 2.0 instance and fail rather than advance after a rejected step."""

    # Defaults, so a session without viewer outputs reads as it did before #454.
    visual_names, visual_outputs, visual = (), (), {}
    # Defaults: a session holds each command over its step, from rest.
    input_ramp, applied = False, (0., 0., 0.)

    def __init__(self, path, *, imu_mount=(0., 0.), input_ramp=False, start=None):
        from fmpy import extract, read_model_description
        from fmpy.fmi2 import FMU2Slave
        description = read_model_description(str(path))
        references = interface_references(description)
        start = start or {}
        start_values = start_references(description, start) if start else []
        self.brake_torque_limit, self.front_brake_bias = brake_parameters(description)
        self.inputs = [references[name] for name in INPUTS]
        self.outputs = [references[name] for name in OUTPUTS]
        self.sensor_outputs = [
            references[name] for name in (*ACCELERATION, *ANGULAR_RATE, *WHEEL_SPEED)]
        visual = visual_references(description)
        self.visual_names, self.visual_outputs = tuple(visual), tuple(visual.values())
        self.directory, self.slave, self.initialized = None, None, False
        self.time, self.instantiated = 0., False
        self.input_ramp, self.applied = bool(input_ramp), (0., 0., 0.)
        try:
            self.directory = extract(str(path))
            if self.input_ramp and not applies_input_derivatives(self.directory):
                raise ValueError('This FMU holds its inputs over a step, so input_ramp would '
                                 'delay the commands by a whole step. Rebuild it with '
                                 'make -C simulation fmu, or turn input_ramp off.')
            self.slave = FMU2Slave(
                guid=description.guid, unzipDirectory=self.directory,
                modelIdentifier=description.coSimulation.modelIdentifier, instanceName='orion')
            self.slave.instantiate()
            self.instantiated = True
            self.slave.setupExperiment(startTime=0., tolerance=1e-6)
            self.slave.setReal([references[name] for name in IMU_MOUNT], imu_mount)
            if start:
                self.slave.setReal(start_values, list(start.values()))
            self.slave.enterInitializationMode()
            self.slave.setReal(self.inputs, [0., 0., 0.])
            self.slave.exitInitializationMode()
            self.initialized = True
            self.initial = self.state()
            self.reference = self.slave.getReal([references[name] for name in REFERENCE])
            if not all(map(math.isfinite, self.reference)) or abs(self.reference[1]) > 1e-9:
                raise ValueError(
                    'FMU reference must be the rear axle midpoint, not a wheel center')
        except BaseException:
            self.close()
            raise

    def state(self):
        """Read odometry and sensors at the same model time."""
        readings = self.slave.getReal(
            [*self.outputs, *self.sensor_outputs, *self.visual_outputs])
        if not all(map(math.isfinite, readings)):
            raise RuntimeError('FMU returned nonfinite vehicle state')
        self.sensors = SensorState(tuple(readings[6:9]), tuple(readings[9:12]),
                                   tuple(readings[12:16]))
        self.visual = dict(zip(self.visual_names, readings[16:]))
        return tuple(readings[:6])

    def step(self, dt, controls, hold=()):
        """
        Commit time only after the FMU accepts the step and returns finite outputs.

        With input_ramp, each input starts the step at the last step's command
        and moves linearly to the new one, through FMI input derivatives. The
        solver then never sees a jump, which makes the step about twice as
        cheap, but a command takes full effect half a step later on average.
        The inputs at the places in hold jump to their new commands instead.
        """
        try:
            if self.input_ramp:
                start = [new if i in hold else old
                         for i, (new, old) in enumerate(zip(controls, self.applied))]
                self.slave.setReal(self.inputs, start)
                # Set every derivative, also zero: the FMU keeps the last ones.
                self.slave.setRealInputDerivatives(
                    self.inputs, [1]*len(self.inputs),
                    [(new-old)/dt for new, old in zip(controls, start)])
            else:
                self.slave.setReal(self.inputs, controls)
            status = self.slave.doStep(
                currentCommunicationPoint=self.time, communicationStepSize=dt)
            if status not in (None, 0, 1):
                raise RuntimeError(f'FMU rejected step with status {status}')
            state = self.state()
            self.time += dt
            self.applied = tuple(controls)
            return state
        except Exception as error:
            try:
                self.close()
            except Exception as cleanup:  # noqa: BLE001 - raised with the first error
                raise RuntimeError(f'FMU failed at {self.time:.6f} s: {error}; '
                                   f'cleanup also failed: {cleanup}') from error
            raise RuntimeError(f'FMU integration failed at {self.time:.6f} s: {error}') from error

    def close(self):
        """Release native resources even when initialization or stepping failed."""
        slave, self.slave = self.slave, None
        try:
            if slave is not None and self.instantiated:
                try:
                    if self.initialized:
                        slave.terminate()
                finally:
                    slave.freeInstance()
        finally:
            if self.directory is not None:
                shutil.rmtree(self.directory, ignore_errors=True)
                self.directory = None


class FmuPlant:
    """Convert speed/road-wheel requests to the public driver interface."""

    # Defaults: at rest, with the EBS armed.
    controls, ebs_was_engaged = (0., 0., 0.), False

    def __init__(self, geometry, pose, path, *, pedal_gain=.1, input_ramp=False,
                 private_tire=False):
        root, vehicle_file = dependency_paths()
        self.provenance = load_provenance(path, vehicle_file, root)
        car = read_car(root, vehicle_file)
        if not math.isclose(car.wheelbase_m, geometry.wheelbase_m, abs_tol=.001):
            raise ValueError('FMU and autonomy wheelbases differ')
        if not all(math.isclose(r, geometry.wheel_radius_m, abs_tol=.001)
                   for r in car.wheel_radii_m):
            raise ValueError('FMU and autonomy wheel radii differ')
        if not all(math.isclose(track, geometry.track_m, abs_tol=.001)
                   for track in car.tracks_m):
            raise ValueError('FMU and autonomy tracks differ')
        if not math.isfinite(pedal_gain) or pedal_gain <= 0:
            raise ValueError('pedal_gain must be finite and positive')
        self.rack_from_steering = rack_table(car.rack_from_steering, geometry.max_steer_rad)
        folder, sources = car.tires, self.provenance.get('tires_at_start') or {}
        if private_tire:
            # Every tire number is an FMU parameter, also in an FMU with the public tire inside.
            folder, sources = private_tire_sources(root, vehicle_file, car.data)
        start, tires = tires_at_start(sources, folder, car.parse_tir)
        if start:
            # Each run records this, so give the tire files and not the 276 sources.
            self.provenance = {**self.provenance, 'tires': tires, 'tires_at_start': True}
        self.provenance = {**self.provenance, 'private_tire': bool(private_tire)}
        data = car.data
        self.rack_travel = data['front']['steering']['rack_travel_per_rev_m']
        self.geometry, self.pose, self.gain = geometry, pose, pedal_gain
        self.steering, self.time = 0., 0.
        # The wrapper measures the mount from the rear wheel center, and
        # base_link is the rear axle on the ground.
        forward, up = imu_mount_m(geometry)
        self.session = FmiSession(path, imu_mount=(forward, up - geometry.wheel_radius_m),
                                  input_ramp=input_ramp, start=start)
        rear = data['rear']['suspension']['wheel_center_m']
        expected = (rear[0], 0., rear[2])
        if not all(math.isclose(a, b, abs_tol=1e-8)
                   for a, b in zip(self.session.reference, expected)):
            self.session.close()
            raise ValueError('FMU rear-axle reference differs from the canonical vehicle')
        try:
            if not math.isclose(self.session.front_brake_bias, data['brake']['front_bias'],
                                abs_tol=1e-9):
                raise ValueError('FMU front brake bias differs from the canonical vehicle')
            mass = equivalent_mass_kg(data, geometry.wheel_radius_m)
            per_mps2 = mass*geometry.wheel_radius_m/self.session.brake_torque_limit
            self.brakes = FmuBrakes(geometry.brakes, per_mps2)
        except Exception:
            self.session.close()
            raise
        self.provenance = {**self.provenance, 'brakes': {
            **vars(geometry.brakes), 'equivalent_mass_kg': mass,
            'brake_torque_limit_nm': self.session.brake_torque_limit,
            'front_bias': self.session.front_brake_bias,
            'ebs_sizing_margin': self.brakes.EBS_SIZING_MARGIN,
            'service_pedal': self.brakes.service_pedal, 'ebs_pedal': self.brakes.ebs_pedal},
            'input_ramp': self.session.input_ramp}
        self.native = self.session.initial
        self.origin = self.native[:3]
        self.controls = (0., 0., 0.)

    def engage_ebs(self):
        """Fire the spring brake now; the controller loses the pedals until a reset."""
        self.brakes.engage(self.session.time)

    def release_ebs(self):
        """Re-arm the spring brake after a reset."""
        self.brakes.release()

    def step(self, dt, target_speed, target_steer):
        """Step with pedals, preserving the model's own rest and brake dynamics."""
        if not all(math.isfinite(v) for v in (dt, target_speed, target_steer)) or dt <= 0:
            raise ValueError('Step and commands must be finite, with positive dt')
        target_speed = max(0., min(self.geometry.max_speed_mps, target_speed))
        target_steer = max(-self.geometry.max_steer_rad,
                           min(self.geometry.max_steer_rad, target_steer))
        delta = self.geometry.max_steer_rate_rad_s*dt
        self.steering += max(-delta, min(delta, target_steer-self.steering))
        rack = self.rack_from_steering(self.steering)
        handwheel = 2*math.pi*rack/self.rack_travel
        error = self.gain*(target_speed-self.native[3])
        _, accelerator, brake = self.controls
        self.controls = (handwheel, *self.brakes.pedals(self.session.time, error))
        # The EBS removes torque enable at once and its spring torque arrives
        # as a step, so the pedals jump while it is engaged and on the step
        # that re-arms it. A ramp there would add half a step of drive and
        # stop distance. The pedals also jump on a switch between drive and
        # brake, which the held commands never press together.
        engaged = self.brakes.engaged
        switch = (accelerator > 0 and self.controls[2] > 0
                  or brake > 0 and self.controls[1] > 0)
        hold = PEDALS if engaged or self.ebs_was_engaged or switch else ()
        self.native = self.session.step(dt, self.controls, hold=hold)
        self.ebs_was_engaged = engaged
        self.time = self.session.time
        return self.rear_state()

    def rear_state(self):
        """Apply one fixed map transform to the FMU's native rear-axle pose."""
        x, y, yaw, u, v, rate = self.native
        ox, oy, heading = self.origin
        px, py, initial_yaw = self.pose
        angle = initial_yaw-heading
        c, s = math.cos(angle), math.sin(angle)
        return px+c*(x-ox)-s*(y-oy), py+s*(x-ox)+c*(y-oy), yaw+angle, u, v, rate

    @property
    def sensors(self):
        return self.session.sensors

    @property
    def visual(self):
        """Return the viewer outputs at the last accepted step, by FMU name."""
        return self.session.visual

    @property
    def missing_visual(self):
        """List the viewer outputs this artifact lacks, in VISUAL's order."""
        return [name for name in VISUAL if name not in self.session.visual_names]

    def close(self):
        """Release the native FMU instance."""
        self.session.close()
