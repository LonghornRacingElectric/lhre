"""Failures and transforms must preserve the FMI/ROS time and state contract."""

import hashlib
import json
import math
from pathlib import Path
import subprocess
from types import SimpleNamespace

from lhr_sim_fmu.brakes import FmuBrakes
from lhr_sim_fmu.plant import (
    FmiSession, FmuPlant, INPUTS, interface_references, load_provenance, OUTPUTS, REFERENCE)
from lhr_sim_fmu.sim_node import SimFmu
from lhr_vehicle import load_vehicle
import pytest
import rclpy


@pytest.mark.parametrize('status', [2, 3, 4])
def test_rejected_step_never_advances_time_and_releases_native_instance(tmp_path, status):
    released = []
    session = FmiSession.__new__(FmiSession)
    session.time, session.initialized, session.instantiated = 1., True, True
    session.inputs, session.outputs = [], []
    session.directory = str(tmp_path/'extract')
    Path(session.directory).mkdir()
    session.slave = SimpleNamespace(
        setReal=lambda *_: None, doStep=lambda **_: status,
        terminate=lambda: released.append('terminate'),
        freeInstance=lambda: released.append('free'))
    with pytest.raises(RuntimeError, match='rejected step'):
        session.step(.02, (0., 0., 1.))
    assert session.time == 1.
    assert released == ['terminate', 'free']
    assert not (tmp_path/'extract').exists()
    session.close()
    assert released == ['terminate', 'free']


def test_nonfinite_outputs_do_not_commit_a_successful_native_step():
    session = FmiSession.__new__(FmiSession)
    session.time, session.initialized, session.directory = 2., True, None
    session.instantiated = True
    session.inputs, session.outputs = [], []
    session.slave = SimpleNamespace(
        setReal=lambda *_: None, doStep=lambda **_: 0,
        getReal=lambda _: [float('nan')]*6, terminate=lambda: None, freeInstance=lambda: None)
    with pytest.raises(RuntimeError, match='nonfinite'):
        session.step(.02, (0., 0., 0.))
    assert session.time == 2.
    assert session.slave is None


def test_fixed_pose_transform_preserves_measured_body_twist():
    plant = FmuPlant.__new__(FmuPlant)
    plant.origin, plant.pose = (1., 2., .5), (10., 5., 1.)
    plant.native = (1.+3*math.cos(.5), 2.+3*math.sin(.5), .7, 4., .2, .1)
    assert plant.rear_state() == pytest.approx(
        (10.+3*math.cos(1.), 5.+3*math.sin(1.), 1.2, 4., .2, .1))


@pytest.mark.parametrize('speed,accelerator,brake', [(100., 1., 0.), (-100., 0., .4)])
def test_driver_pedals_are_bounded_exclusive_and_do_not_set_vehicle_speed(
        speed, accelerator, brake):
    plant = FmuPlant.__new__(FmuPlant)
    plant.geometry, plant.pose = load_vehicle(), (0., 0., 0.)
    plant.origin, plant.native = (0., 0., 0.), (0., 0., 0., 4., 0., 0.)
    plant.steering, plant.time, plant.gain, plant.rack_travel = 0., 0., .1, .1
    plant.kinematics = SimpleNamespace(rack_from_steering=lambda steer: steer*.01)
    # A regen cap above this demand; test_brakes.py covers the cap itself.
    plant.brakes = FmuBrakes(plant.geometry.brakes, .15)
    requested = []
    plant.session = SimpleNamespace(
        time=.02, step=lambda dt, values: requested.append(values) or plant.native)
    state = plant.step(.02, speed, 100.)
    assert plant.controls[1:] == pytest.approx((accelerator, brake))
    assert plant.steering <= plant.geometry.max_steer_rate_rad_s*.02
    assert state[3] == 4.
    assert requested == [plant.controls]


def test_modified_artifact_and_vehicle_are_rejected_before_loading_native_code(tmp_path):
    artifact, vehicle = tmp_path/'OrionFMI.fmu', tmp_path/'vehicle.yml'
    artifact.write_bytes(b'compiled artifact')
    vehicle.write_bytes(b'canonical vehicle')

    def fingerprint(path):
        return hashlib.sha256(path.read_bytes()).hexdigest()
    metadata = {'schema': 'lhre.fmu.v1', 'fmu_sha256': fingerprint(artifact),
                'vehicle_sha256': fingerprint(vehicle), 'tires': {}, 'bobsim_sha': 'unused'}
    (tmp_path/'provenance.json').write_text(json.dumps(metadata))
    artifact.write_bytes(b'changed artifact')
    with pytest.raises(ValueError, match='Stale or modified'):
        load_provenance(artifact, vehicle, tmp_path)
    artifact.write_bytes(b'compiled artifact')
    vehicle.write_bytes(b'changed car')
    with pytest.raises(ValueError, match='Stale or modified'):
        load_provenance(artifact, vehicle, tmp_path)


def test_ros_step_failure_cannot_publish_new_time_or_odometry(monkeypatch):
    class FailingPlant:
        def __init__(self, *args, **kwargs):
            self.time, self.provenance, self.closed = 0., {}, False

        def step(self, *args):
            raise RuntimeError('native solver failed')

        def close(self):
            self.closed = True

    monkeypatch.setattr('lhr_sim_fmu.sim_node.FmuPlant', FailingPlant)
    rclpy.init(args=['--ros-args', '-p', 'publish_clock:=true'])
    node = SimFmu()
    messages = []
    node._odom_pub = node._clock_pub = node._timing_pub = SimpleNamespace(
        publish=messages.append)
    stamp = node._sim_ns
    try:
        with pytest.raises(RuntimeError, match='native solver failed'):
            node._step()
        assert node._sim_ns == stamp
        assert not messages
    finally:
        node.destroy_node()
        rclpy.shutdown()
    assert node._plant.closed


@pytest.mark.parametrize('defect', ['version', 'missing', 'unit', 'causality', 'type'])
def test_incompatible_fmi_interface_is_rejected_before_instantiation(defect):
    units = ('rad', '1', '1', 'm', 'm', 'rad', 'm/s', 'm/s', 'rad/s', 'm', 'm', 'm')
    variables = [SimpleNamespace(name=name, type='Real', valueReference=i, unit=unit,
                                 causality='input' if name in INPUTS else 'output')
                 for i, (name, unit) in enumerate(zip((*INPUTS, *OUTPUTS, *REFERENCE), units))]
    description = SimpleNamespace(
        fmiVersion='2.0', coSimulation=object(), modelVariables=variables)
    assert len(interface_references(description)) == 12
    if defect == 'version':
        description.fmiVersion = '3.0'
    elif defect == 'missing':
        variables.pop()
    elif defect == 'unit':
        variables[0].unit = 'deg'
    elif defect == 'causality':
        variables[0].causality = 'parameter'
    else:
        variables[0].type = 'Integer'
    with pytest.raises(ValueError):
        interface_references(description)


@pytest.mark.parametrize('error', [
    OSError('git unavailable'),
    subprocess.CalledProcessError(128, ['git'], stderr='fatal: fixture checkout unavailable'),
])
def test_missing_bobsim_checkout_has_an_actionable_error(tmp_path, monkeypatch, error):
    artifact, vehicle = tmp_path/'OrionFMI.fmu', tmp_path/'vehicle.yml'
    artifact.write_bytes(b'compiled artifact')
    vehicle.write_bytes(b'canonical vehicle')
    manifest = {'schema': 'lhre.fmu.v1',
                'fmu_sha256': hashlib.sha256(artifact.read_bytes()).hexdigest(),
                'vehicle_sha256': hashlib.sha256(vehicle.read_bytes()).hexdigest(),
                'tires': {}, 'bobsim_sha': 'unused'}
    (tmp_path/'provenance.json').write_text(json.dumps(manifest))

    def fail(*args, **kwargs):
        raise error
    monkeypatch.setattr('lhr_sim_fmu.plant.subprocess.check_output', fail)
    with pytest.raises(ValueError, match='initialized Git checkout.*BOBSIM_ROOT') as caught:
        load_provenance(artifact, vehicle, tmp_path)
    assert (getattr(error, 'stderr', None) or str(error)) in str(caught.value)


def test_provenance_accepts_a_differently_owned_checkout(tmp_path, monkeypatch):
    subprocess.run(['git', 'init', '-q', str(tmp_path)], check=True)
    subprocess.run(['git', '-C', str(tmp_path), '-c', 'user.name=Fixture',
                    '-c', 'user.email=fixture@example.invalid',
                    'commit', '--allow-empty', '-qm', 'fixture'], check=True)
    sha = subprocess.check_output(
        ['git', '-C', str(tmp_path), 'rev-parse', 'HEAD'], text=True).strip()
    artifact, vehicle = tmp_path/'OrionFMI.fmu', tmp_path/'vehicle.yml'
    artifact.write_bytes(b'compiled artifact')
    vehicle.write_bytes(b'canonical vehicle')
    manifest = {'schema': 'lhre.fmu.v1',
                'fmu_sha256': hashlib.sha256(artifact.read_bytes()).hexdigest(),
                'vehicle_sha256': hashlib.sha256(vehicle.read_bytes()).hexdigest(),
                'tires': {}, 'bobsim_sha': sha}
    (tmp_path/'provenance.json').write_text(json.dumps(manifest))
    monkeypatch.setenv('GIT_CONFIG_GLOBAL', '/dev/null')
    monkeypatch.setenv('GIT_CONFIG_SYSTEM', '/dev/null')
    monkeypatch.setenv('GIT_TEST_ASSUME_DIFFERENT_OWNER', '1')
    unsafe = subprocess.run(['git', '-C', str(tmp_path), 'rev-parse', 'HEAD'],
                            capture_output=True, text=True)
    assert unsafe.returncode != 0 and 'dubious ownership' in unsafe.stderr
    assert load_provenance(artifact, vehicle, tmp_path) == manifest


def test_external_clock_steps_only_accepted_intervals(monkeypatch):
    """Clock duplicates/pauses cannot advance the plant or invent newer truth."""
    from types import SimpleNamespace
    from rosgraph_msgs.msg import Clock
    from rclpy.time import Time

    class Plant:
        def __init__(self, *args, **kwargs):
            self.time, self.provenance = 0., {}
            self.steering = 0.

        def step(self, dt, *args):
            self.time += dt
            self.steering += .01
            return (self.time, 0., 0., 1., 0., 0.)

        def close(self):
            pass

    monkeypatch.setattr('lhr_sim_fmu.sim_node.FmuPlant', Plant)
    rclpy.init(args=['--ros-args', '-p', 'external_clock:=true', '-p', 'use_sim_time:=true'])
    node = SimFmu()
    published = []
    steering = []
    node._steering_pub = SimpleNamespace(publish=steering.append)
    node._publish_state = lambda stamp: published.append(Time.from_msg(stamp).nanoseconds)
    try:
        assert node._timer.is_canceled()
        for ns in (0, 1000000000, 1001000000, 1061000000, 1061000000):
            node._clock_cb(Clock(clock=Time(nanoseconds=ns).to_msg()))
        assert node._plant.time == pytest.approx(.06)
        assert published == [1000000000, 1020000000, 1040000000, 1060000000]
        assert [Time.from_msg(m.header.stamp).nanoseconds for m in steering] == published[1:]
        assert all(m.name == ['steering'] and len(m.position) == 1 for m in steering)
        assert [m.position[0] for m in steering] == pytest.approx([.01, .02, .03])
        assert node._clock_pub is None
        with pytest.raises(RuntimeError, match='clock reset'):
            node._clock_cb(Clock(clock=Time(nanoseconds=500000000).to_msg()))
    finally:
        node.destroy_node()
        rclpy.shutdown()


def test_failed_external_clock_step_cannot_publish_a_new_stamp(monkeypatch):
    from types import SimpleNamespace
    from rosgraph_msgs.msg import Clock
    from rclpy.time import Time

    class Plant:
        def __init__(self, *args, **kwargs):
            self.time, self.provenance = 0., {}
            self.steering = 0.

        def step(self, *args):
            raise RuntimeError('rejected native step')

        def close(self):
            pass

    monkeypatch.setattr('lhr_sim_fmu.sim_node.FmuPlant', Plant)
    rclpy.init(args=['--ros-args', '-p', 'external_clock:=true'])
    node = SimFmu()
    stamps = []
    steering = []
    node._steering_pub = SimpleNamespace(publish=steering.append)
    node._publish_state = lambda stamp: stamps.append(Time.from_msg(stamp).nanoseconds)
    try:
        node._clock_cb(Clock(clock=Time(seconds=1.).to_msg()))
        with pytest.raises(RuntimeError, match='rejected native step'):
            node._clock_cb(Clock(clock=Time(seconds=1.02).to_msg()))
        assert node._sim_ns == 1_000_000_000
        assert stamps == [1_000_000_000]
        assert steering == []
    finally:
        node.destroy_node()
        rclpy.shutdown()


def test_external_clock_cannot_also_publish_clock(monkeypatch):
    monkeypatch.setattr('lhr_sim_fmu.sim_node.FmuPlant', lambda *a, **k: pytest.fail(
        'Invalid clock configuration must fail before loading the native FMU'))
    rclpy.init(args=['--ros-args', '-p', 'external_clock:=true', '-p', 'publish_clock:=true'])
    try:
        with pytest.raises(ValueError, match='mutually exclusive'):
            SimFmu()
    finally:
        rclpy.shutdown()
