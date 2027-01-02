"""Failures and transforms must preserve the FMI/ROS time and state contract."""

import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from types import SimpleNamespace
import zipfile

from lhr_sim_fmu.brakes import FmuBrakes
from lhr_sim_fmu.car import (
    boblib_commit, Car, current_build, dependency_paths, private_tire_sources, read_car)
from lhr_sim_fmu.plant import (
    ACCELERATION, ANGULAR_RATE, applies_input_derivatives, CVODE_SOURCE, default_artifact,
    FmiSession, FmuPlant, IMU_MOUNT, INPUT_RAMP_HOOK, INPUTS, interface_references,
    load_provenance, OUTPUTS, PEDALS, REFERENCE, SensorState, start_references, tires_at_start,
    WHEEL_SPEED)
from lhr_sim_fmu.sim_node import SimFmu
from lhr_vehicle import load_vehicle
from lhr_vehicle.articulation import JOINTS, TRAVEL
import numpy as np
import pytest
import rclpy


@pytest.mark.parametrize('status', [2, 3, 4])
def test_rejected_step_never_advances_time_and_releases_native_instance(tmp_path, status):
    released = []
    session = FmiSession.__new__(FmiSession)
    session.time, session.initialized, session.instantiated = 1., True, True
    session.inputs, session.outputs, session.sensor_outputs = [], [], []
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
    session.inputs = []
    session.outputs, session.sensor_outputs = list(range(6)), list(range(6, 16))
    session.slave = SimpleNamespace(
        setReal=lambda *_: None, doStep=lambda **_: 0,
        getReal=lambda _: [0.]*15 + [float('nan')],
        terminate=lambda: None, freeInstance=lambda: None)
    with pytest.raises(RuntimeError, match='nonfinite'):
        session.step(.02, (0., 0., 0.))
    assert session.time == 2.
    assert session.slave is None


def _recording_session(ramp, status=0):
    calls = []
    session = FmiSession.__new__(FmiSession)
    session.time, session.initialized, session.instantiated = 0., True, True
    session.directory, session.input_ramp = None, ramp
    session.inputs = [7, 8, 9]
    session.outputs, session.sensor_outputs = list(range(6)), list(range(6, 16))
    session.slave = SimpleNamespace(
        setReal=lambda refs, values: calls.append(('set', list(refs), list(values))),
        setRealInputDerivatives=lambda refs, order, values: calls.append(
            ('der', list(refs), list(order), list(values))),
        doStep=lambda **_: status, getReal=lambda refs: [0.]*len(refs),
        terminate=lambda: None, freeInstance=lambda: None)
    return session, calls


def test_input_ramp_starts_each_step_at_the_last_command():
    session, calls = _recording_session(True)
    session.step(.02, (.2, .5, 0.))
    session.step(.02, (.2, 0., .3))
    # From rest, then from the first step's commands, to each new one over 20 ms.
    assert calls == [
        ('set', [7, 8, 9], [0., 0., 0.]),
        ('der', [7, 8, 9], [1, 1, 1], pytest.approx([10., 25., 0.])),
        ('set', [7, 8, 9], [.2, .5, 0.]),
        ('der', [7, 8, 9], [1, 1, 1], pytest.approx([0., -25., 15.])),
    ]
    assert session.applied == (.2, 0., .3)


def test_without_input_ramp_each_command_holds_over_its_step():
    session, calls = _recording_session(False)
    session.step(.02, (.2, .5, 0.))
    session.step(.02, (.2, 0., .3))
    assert calls == [('set', [7, 8, 9], [.2, .5, 0.]), ('set', [7, 8, 9], [.2, 0., .3])]


def test_held_inputs_jump_to_their_command_while_the_others_ramp():
    session, calls = _recording_session(True)
    session.step(.02, (.2, .5, 0.))
    session.step(.02, (.4, 0., .3), hold=PEDALS)
    # Every derivative is set, the held ones to zero: the FMU keeps the last ones.
    assert calls[2:] == [
        ('set', [7, 8, 9], [.2, 0., .3]),
        ('der', [7, 8, 9], [1, 1, 1], pytest.approx([10., 0., 0.])),
    ]


def test_input_ramp_needs_the_runtime_that_applies_input_derivatives(tmp_path):
    assert not applies_input_derivatives(tmp_path)
    source = tmp_path/CVODE_SOURCE
    source.parent.mkdir(parents=True)
    source.write_text('int cvodeRightHandSideODEFunction(void) { return 0; }\n')
    assert not applies_input_derivatives(tmp_path)
    source.write_text(f'  if (cvodeData->{INPUT_RAMP_HOOK})\n')
    assert applies_input_derivatives(tmp_path)


def test_a_session_refuses_input_ramp_on_a_runtime_that_holds_inputs(tmp_path, monkeypatch):
    """An old FMU would apply a ramped command a whole step late, so it never starts."""
    import sys
    import types
    extracted = tmp_path/'extract'
    fmpy = types.ModuleType('fmpy')
    fmpy.read_model_description = lambda _: SimpleNamespace()
    fmpy.extract = lambda _: (extracted.mkdir(), str(extracted))[1]
    fmi2 = types.ModuleType('fmpy.fmi2')
    fmi2.FMU2Slave = lambda **_: pytest.fail('instantiated an FMU that holds its inputs')
    monkeypatch.setitem(sys.modules, 'fmpy', fmpy)
    monkeypatch.setitem(sys.modules, 'fmpy.fmi2', fmi2)
    monkeypatch.setattr('lhr_sim_fmu.plant.interface_references',
                        lambda _: dict.fromkeys((*INPUTS, *OUTPUTS, *ACCELERATION, *ANGULAR_RATE,
                                                 *WHEEL_SPEED, *IMU_MOUNT, *REFERENCE), 0))
    monkeypatch.setattr('lhr_sim_fmu.plant.brake_parameters', lambda _: (1., .5))
    monkeypatch.setattr('lhr_sim_fmu.plant.visual_references', lambda _: {})
    with pytest.raises(ValueError, match='holds its inputs over a step'):
        FmiSession(tmp_path/'OrionFMI.fmu', input_ramp=True)
    # The extracted copy is removed with the refused session.
    assert not extracted.exists()


def test_fmi_sample_keeps_odometry_and_four_modeled_wheel_rates_distinct():
    session = FmiSession.__new__(FmiSession)
    session.outputs, session.sensor_outputs = list(range(6)), list(range(6, 16))
    session.slave = SimpleNamespace(getReal=lambda references: [float(i) for i in references])
    assert session.state() == (0., 1., 2., 3., 4., 5.)
    assert session.sensors == SensorState((6., 7., 8.), (9., 10., 11.), (12., 13., 14., 15.))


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
    plant.rack_from_steering = lambda steer: steer*.01
    # A regen cap above this demand; test_brakes.py covers the cap itself.
    plant.brakes = FmuBrakes(plant.geometry.brakes, .15)
    requested = []
    plant.session = SimpleNamespace(
        time=.02,
        step=lambda dt, values, hold: requested.append((values, hold)) or plant.native)
    state = plant.step(.02, speed, 100.)
    assert plant.controls[1:] == pytest.approx((accelerator, brake))
    assert plant.steering <= plant.geometry.max_steer_rate_rad_s*.02
    assert state[3] == 4.
    # With the EBS armed, every command may ramp.
    assert requested == [(plant.controls, ())]


def test_the_pedals_jump_while_the_ebs_acts_and_on_the_step_that_rearms_it():
    """The open loop drops torque enable at once, so its pedals never ramp."""
    plant = FmuPlant.__new__(FmuPlant)
    plant.geometry, plant.pose = load_vehicle(), (0., 0., 0.)
    plant.origin, plant.native = (0., 0., 0.), (0., 0., 0., 4., 0., 0.)
    plant.steering, plant.time, plant.gain, plant.rack_travel = 0., 0., .1, .1
    plant.rack_from_steering = lambda steer: steer*.01
    plant.brakes = FmuBrakes(plant.geometry.brakes, .15)
    holds = []
    plant.session = SimpleNamespace(
        time=0., step=lambda dt, values, hold: holds.append(hold) or plant.native)
    plant.step(.02, 5., 0.)
    plant.engage_ebs()
    plant.step(.02, 5., 0.)
    plant.step(.02, 5., 0.)
    plant.release_ebs()
    plant.step(.02, 5., 0.)
    plant.step(.02, 5., 0.)
    assert holds == [(), PEDALS, PEDALS, PEDALS, ()]
    assert [INPUTS[i] for i in PEDALS] == ['acceleratorPedalCommand', 'brakePedalCommand']


def test_the_pedals_jump_on_a_switch_between_drive_and_brake():
    """A ramp there would press the accelerator and the brake together for a step."""
    plant = FmuPlant.__new__(FmuPlant)
    plant.geometry, plant.pose = load_vehicle(), (0., 0., 0.)
    plant.origin, plant.native = (0., 0., 0.), (0., 0., 0., 4., 0., 0.)
    plant.steering, plant.time, plant.gain, plant.rack_travel = 0., 0., .1, .1
    plant.rack_from_steering = lambda steer: steer*.01
    plant.brakes = FmuBrakes(plant.geometry.brakes, .15)
    plant.controls = (0., 0., 0.)
    holds, pedals = [], []

    def step(dt, values, hold):
        holds.append(hold)
        pedals.append(values[1:])
        return plant.native

    plant.session = SimpleNamespace(time=0., step=step)
    for target in (6., 6., 2., 2., 6.):  # drive, drive, brake, brake, drive
        plant.step(.02, target, 0.)
    assert [a > 0 for a, _ in pedals] == [True, True, False, False, True]
    assert [b > 0 for _, b in pedals] == [False, False, True, True, False]
    assert holds == [(), (), PEDALS, (), PEDALS]


@pytest.fixture
def built(tmp_path):
    """
    Return a car, its BobSim and an FMU that this checkout built from them.

    The FMU has the current inputs and no model. Its BobSim commit and the bytes of its
    vehicle.yml are old, as after a pin that changes nothing in the car.
    """
    bobsim, source = dependency_paths()
    (tmp_path/'tires').mkdir()
    for tire in (bobsim/'bobsim/vehicle/tires').glob('*.tir'):
        shutil.copy(tire, tmp_path/'tires')
    vehicle = tmp_path/'vehicle.yml'
    vehicle.write_text(source.read_text().replace(
        'tire_templates: bobsim/vehicle/tires', f'tire_templates: {tmp_path/"tires"}'))
    inputs, openmodelica = current_build(bobsim, source)
    artifact = tmp_path/'OrionFMI.fmu'
    write_fmu(artifact, f'OpenModelica Compiler {openmodelica}', bobsim_sha='d89184e',
              vehicle_sha256='before the pin', tires={}, **inputs)
    return SimpleNamespace(artifact=artifact, vehicle=vehicle, bobsim=bobsim, inputs=inputs)


def write_fmu(artifact, tool, **manifest):
    with zipfile.ZipFile(artifact, 'w') as fmu:
        fmu.writestr('modelDescription.xml', f'<fmiModelDescription generationTool="{tool}"/>')
    digest = hashlib.sha256(artifact.read_bytes()).hexdigest()
    artifact.with_name('provenance.json').write_text(json.dumps(
        {'schema': 'lhre.fmu.v1', 'fmu_sha256': digest, **manifest}))


def test_a_bobsim_commit_that_leaves_the_car_alone_needs_no_rebuild(built):
    manifest = load_provenance(built.artifact, built.vehicle, built.bobsim)
    assert manifest['bobsim_sha'] == 'd89184e'
    assert {key: manifest[key] for key in built.inputs} == built.inputs


def test_the_lite_fmu_is_checked_as_the_lite_model(built):
    """Both FMUs come from one car, so only the model that they extend tells them apart."""
    inputs, openmodelica = current_build(built.bobsim, built.vehicle, 'lite')
    assert inputs['record_sha256'] == built.inputs['record_sha256']
    assert inputs['model_sha256'] != built.inputs['model_sha256']
    tool = f'OpenModelica Compiler {openmodelica}'
    write_fmu(built.artifact, tool, vehicle_model='lite', **inputs)
    assert load_provenance(built.artifact, built.vehicle, built.bobsim)['vehicle_model'] == 'lite'
    write_fmu(built.artifact, tool, vehicle_model='lite', **built.inputs)
    with pytest.raises(ValueError, match='another wrapper.*make -C simulation fmu,'):
        load_provenance(built.artifact, built.vehicle, built.bobsim)


@pytest.mark.parametrize('manifest', [{'vehicle_model': 'assembled'}, {}])
def test_the_default_path_refuses_the_legacy_fmu(tmp_path, manifest):
    """An old `make fmu` left the legacy FMU there. Its provenance can lack the model's name."""
    folder = tmp_path/'out/fmu'
    folder.mkdir(parents=True)
    (folder/'provenance.json').write_text(json.dumps({'schema': 'lhre.fmu.v1', **manifest}))
    with pytest.raises(ValueError, match='is the legacy FMU.*fmu-legacy/OrionFMI.fmu'):
        default_artifact(tmp_path/'bobsim')
    (folder/'provenance.json').write_text(json.dumps({'vehicle_model': 'lite'}))
    assert default_artifact(tmp_path/'bobsim') == folder/'OrionFMI.fmu'


def test_an_unknown_vehicle_model_names_the_ones_that_this_checkout_has(built):
    path = built.artifact.with_name('provenance.json')
    path.write_text(json.dumps({**json.loads(path.read_text()), 'vehicle_model': 'other'}))
    with pytest.raises(ValueError, match='no other vehicle model, only assembled and lite'):
        load_provenance(built.artifact, built.vehicle, built.bobsim)


def test_a_comment_in_the_vehicle_file_needs_no_rebuild(built):
    built.vehicle.write_text('# A note\n' + built.vehicle.read_text())
    load_provenance(built.artifact, built.vehicle, built.bobsim)


@pytest.mark.parametrize('file,old,new,name', [
    ('vehicle.yml', 'mass_kg: 160.64', 'mass_kg: 160.65', 'car'),
    ('vehicle.yml', 'front_bias: 0.84', 'front_bias: 0.85', 'wrapper'),
    ('vehicle.yml', 'low_speed_clicks_from_closed: 6', 'low_speed_clicks_from_closed: 7', 'car'),
    ('tires/16x7p5_10_12psi.tir', '= 650\n', '= 651\n', 'car'),
])
def test_a_changed_car_needs_a_rebuild(built, file, old, new, name):
    path = built.vehicle.parent/file
    text = path.read_text()
    assert old in text
    path.write_text(text.replace(old, new))
    with pytest.raises(ValueError, match=f'from another {name}.*make -C simulation fmu'):
        load_provenance(built.artifact, built.vehicle, built.bobsim)


@pytest.mark.parametrize('key,name', [
    ('boblib_sha', 'BobLib commit'), ('model_sha256', 'wrapper'), ('record_sha256', 'car')])
@pytest.mark.parametrize('value', ['0'*40, None])
def test_an_fmu_with_another_input_or_none_named_is_refused(built, key, name, value):
    path = built.artifact.with_name('provenance.json')
    path.write_text(json.dumps({**json.loads(path.read_text()), key: value}))
    with pytest.raises(ValueError, match=f'built from another {name}'):
        load_provenance(built.artifact, built.vehicle, built.bobsim)


@pytest.mark.parametrize('tool', ['OpenModelica Compiler OpenModelica 1.26.3', ''])
def test_an_fmu_from_another_compiler_is_refused(built, tool):
    write_fmu(built.artifact, tool, **built.inputs)
    with pytest.raises(ValueError, match='not OpenModelica.*build fmu'):
        load_provenance(built.artifact, built.vehicle, built.bobsim)


def test_a_modified_artifact_is_rejected_before_loading_native_code(built):
    built.artifact.write_bytes(built.artifact.read_bytes() + b'changed')
    with pytest.raises(ValueError, match='not the FMU that provenance.json names'):
        load_provenance(built.artifact, built.vehicle, built.bobsim)


def test_a_missing_checkout_has_an_actionable_error(built, tmp_path):
    with pytest.raises(ValueError, match='Initialize simulation/bobsim.*BOBSIM_ROOT'):
        load_provenance(built.artifact, built.vehicle, tmp_path/'simulation/bobsim')


def test_an_empty_bobsim_submodule_has_an_actionable_error(built, tmp_path):
    """Use a new process, because this one has imported BobSim."""
    root = tmp_path/'simulation/bobsim'
    root.mkdir(parents=True)
    shutil.copytree(built.bobsim.parent/'tools', tmp_path/'simulation/tools')
    code = f'from lhr_sim_fmu.car import current_build; current_build({str(root)!r}, "")'
    path = os.pathsep.join(p for p in sys.path if Path(p).resolve() != built.bobsim.resolve())
    run = subprocess.run([sys.executable, '-c', code], env={**os.environ, 'PYTHONPATH': path},
                         capture_output=True, text=True)
    assert "No module named 'bobsim'" in run.stderr
    assert 'Initialize simulation/bobsim with its submodules' in run.stderr


def test_a_moved_boblib_checkout_is_refused(built, monkeypatch):
    """A BobSim pin can bring another BobLib before the FMU pin moves."""
    monkeypatch.setattr('lhr_sim_fmu.car.boblib_commit', lambda _: 'f'*40)
    with pytest.raises(ValueError, match='BobSim has BobLib fffffff, but make fmu builds'):
        load_provenance(built.artifact, built.vehicle, built.bobsim)


@pytest.mark.parametrize('error', [
    OSError('git unavailable'),
    subprocess.CalledProcessError(128, ['git'], stderr='fatal: fixture checkout unavailable'),
])
def test_an_unreadable_boblib_commit_has_an_actionable_error(built, monkeypatch, error):
    def fail(*args, **kwargs):
        raise error
    monkeypatch.setattr('lhr_sim_fmu.car.subprocess.check_output', fail)
    with pytest.raises(ValueError, match='initialized Git checkout.*BOBSIM_ROOT') as caught:
        load_provenance(built.artifact, built.vehicle, built.bobsim)
    assert (getattr(error, 'stderr', None) or str(error)) in str(caught.value)


def test_the_boblib_commit_reads_from_a_differently_owned_checkout(tmp_path, monkeypatch):
    boblib = tmp_path/'external/BobLib'
    subprocess.run(['git', 'init', '-q', str(boblib)], check=True)
    subprocess.run(['git', '-C', str(boblib), '-c', 'user.name=Fixture',
                    '-c', 'user.email=fixture@example.invalid',
                    'commit', '--allow-empty', '-qm', 'fixture'], check=True)
    sha = subprocess.check_output(
        ['git', '-C', str(boblib), 'rev-parse', 'HEAD'], text=True).strip()
    monkeypatch.setenv('GIT_CONFIG_GLOBAL', '/dev/null')
    monkeypatch.setenv('GIT_CONFIG_SYSTEM', '/dev/null')
    monkeypatch.setenv('GIT_TEST_ASSUME_DIFFERENT_OWNER', '1')
    unsafe = subprocess.run(['git', '-C', str(boblib), 'rev-parse', 'HEAD'],
                            capture_output=True, text=True)
    assert unsafe.returncode != 0 and 'dubious ownership' in unsafe.stderr
    assert boblib_commit(tmp_path) == sha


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
    contract = [
        *((name, 'input', unit) for name, unit in zip(INPUTS, ('rad', '1', '1'))),
        *((name, 'output', unit) for name, unit in zip(
            OUTPUTS, ('m', 'm', 'rad', 'm/s', 'm/s', 'rad/s'))),
        *((name, 'output', 'm') for name in REFERENCE),
        *((name, 'parameter', 'm') for name in IMU_MOUNT),
        *((name, 'output', 'm/s2') for name in ACCELERATION),
        *((name, 'output', 'rad/s') for name in (*ANGULAR_RATE, *WHEEL_SPEED)),
    ]
    variables = [SimpleNamespace(name=name, type='Real', valueReference=i, unit=unit,
                                 causality=causality)
                 for i, (name, causality, unit) in enumerate(contract)]
    description = SimpleNamespace(
        fmiVersion='2.0', coSimulation=object(), modelVariables=variables)
    assert len(interface_references(description)) == 24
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


def test_a_missing_fmu_says_how_to_get_one(tmp_path):
    with pytest.raises(ValueError, match='Build it with make -C simulation fmu,.*fmu-download'):
        load_provenance(tmp_path/'OrionFMI.fmu', tmp_path/'vehicle.yml', tmp_path)


TIRE_SOURCES = {'front.PDY1': ['a.tir', 'PDY1'], 'rear.PDY1': ['b.tir', 'PDY1'],
                'rear.Vref': ['b.tir', 'LONGVL']}


def tire_folder(root):
    for name in 'ab':
        (root/f'{name}.tir').write_text(name)
    values = {'a.tir': {'PDY1': -2.4}, 'b.tir': {'PDY1': -2.1, 'LONGVL': 12.}}
    return lambda path: values[path.name]


def test_a_ready_made_fmu_takes_each_tire_number_from_the_local_file(tmp_path):
    parse_tir = tire_folder(tmp_path)
    values, hashes = tires_at_start(TIRE_SOURCES, tmp_path, parse_tir)
    assert values == {'front.PDY1': -2.4, 'rear.PDY1': -2.1, 'rear.Vref': 12.}
    assert hashes == {f'{name}.tir': hashlib.sha256(name.encode()).hexdigest()
                      for name in 'ab'}
    # A normal FMU has its tires inside.
    assert tires_at_start({}, tmp_path, parse_tir) == ({}, {})


@pytest.mark.parametrize('source, message', [
    (['a.tir', 'PDY9'], 'no number for PDY9'),
    (['a.tir', 'TEXT'], 'no number for TEXT'),
    (['a.tir', 'NAN'], 'no number for NAN'),
    (['../a.tir', 'PDY1'], 'not a file name'),
])
def test_a_bad_tire_number_never_reaches_the_fmu(tmp_path, source, message):
    tire_folder(tmp_path)
    with pytest.raises(ValueError, match=message):
        tires_at_start({'front.PDY1': source}, tmp_path,
                       lambda _: {'PDY1': 1., 'TEXT': 'none', 'NAN': math.nan})


def test_the_private_tire_gives_every_tire_number_of_both_axles(tmp_path):
    """One that stays public would mix two tires in one car."""
    bobsim, source = dependency_paths()
    car = read_car(bobsim, source)
    public, = car.tires.glob('*.tir')
    private = tmp_path/'private'
    private.mkdir()
    text, changed = re.subn(r'(?m)^(PDY1\s*=\s*)\S+', r'\g<1>-2.75', public.read_text())
    assert changed == 1
    (private/'Team Fit v2.tir').write_text(text)
    folder, sources = private_tire_sources(bobsim, tmp_path/'vehicle.yml', car.data)
    values, hashes = tires_at_start(sources, folder, car.parse_tir)
    assert list(hashes) == ['Team Fit v2.tir']
    assert {name.split('.')[2] for name in values} == {'frontAxle', 'rearAxle'}
    grip = [value for name, value in values.items() if name.endswith('.PDY1')]
    assert grip == [-2.75, -2.75]


@pytest.mark.parametrize('names', [(), ('a.tir', 'b.tir')])
def test_a_private_run_needs_exactly_one_private_tire(tmp_path, names):
    bobsim, source = dependency_paths()
    (tmp_path/'private').mkdir()
    for name in names:
        (tmp_path/'private'/name).write_text('PDY1 = -2.75')
    with pytest.raises(ValueError, match='must hold one .tir file'):
        private_tire_sources(bobsim, tmp_path/'vehicle.yml', read_car(bobsim, source).data)


def test_only_a_real_parameter_can_be_set_at_the_start():
    description = SimpleNamespace(modelVariables=[
        SimpleNamespace(name='PDY1', type='Real', causality='parameter', valueReference=5),
        SimpleNamespace(name='speed', type='Real', causality='output', valueReference=6)])
    assert start_references(description, ['PDY1']) == [5]
    for name in ('speed', 'PDY2'):
        with pytest.raises(ValueError, match=f'cannot take {name}'):
            start_references(description, [name])


def test_a_session_sets_the_start_values_before_the_fmu_initializes(tmp_path, monkeypatch):
    """After initialization the FMU ignores them, so the car would drive on placeholders."""
    import sys
    import types
    calls = []

    class Slave:
        def __init__(self, **_):
            pass

        def __getattr__(self, name):
            return lambda *args, **_: calls.append((name, *args))

        def getReal(self, references):
            return [0.]*len(references)

    fmpy, fmi2 = types.ModuleType('fmpy'), types.ModuleType('fmpy.fmi2')
    fmpy.read_model_description = lambda _: SimpleNamespace(
        guid='g', coSimulation=SimpleNamespace(modelIdentifier='OrionFMI'), modelVariables=[
            SimpleNamespace(name='PDY1', type='Real', causality='parameter', valueReference=5)])
    fmpy.extract = lambda _: str(tmp_path/'extract')
    fmi2.FMU2Slave = Slave
    monkeypatch.setitem(sys.modules, 'fmpy', fmpy)
    monkeypatch.setitem(sys.modules, 'fmpy.fmi2', fmi2)
    monkeypatch.setattr('lhr_sim_fmu.plant.interface_references',
                        lambda _: dict.fromkeys((*INPUTS, *OUTPUTS, *ACCELERATION, *ANGULAR_RATE,
                                                 *WHEEL_SPEED, *IMU_MOUNT, *REFERENCE), 0))
    monkeypatch.setattr('lhr_sim_fmu.plant.brake_parameters', lambda _: (1., .5))
    monkeypatch.setattr('lhr_sim_fmu.plant.visual_references', lambda _: {})
    FmiSession(tmp_path/'OrionFMI.fmu', start={'PDY1': -2.4}).close()
    names = [call[0] for call in calls]
    assert names.index('setupExperiment') < calls.index(('setReal', [5], [-2.4]))
    assert calls.index(('setReal', [5], [-2.4])) < names.index('enterInitializationMode')


def test_external_clock_steps_only_accepted_intervals(monkeypatch):
    """Clock duplicates/pauses cannot advance the plant or invent newer truth."""
    from types import SimpleNamespace
    from rosgraph_msgs.msg import Clock
    from rclpy.time import Time

    class Plant:
        def __init__(self, *args, **kwargs):
            self.time, self.provenance = 0., {}
            self.steering = 0.
            self.brakes = SimpleNamespace(applied=lambda _: False)
            self.sensors = SensorState((1., 2., 3.), (4., 5., 6.), (7., 8., 9., 10.))
            # An artifact from before #454: VehicleFMI's roll, none of the wrapper's.
            self.visual = {'roll': .02}

        def step(self, dt, *args):
            self.time += dt
            self.steering += .01
            return (self.time, 0., 0., 1., 0., 0.)

        def close(self):
            pass

    monkeypatch.setattr('lhr_sim_fmu.sim_node.FmuPlant', Plant)
    rclpy.init(args=[
        '--ros-args', '-p', 'external_clock:=true', '-p', 'use_sim_time:=true',
        '-p', 'publish_sensors:=true', '-p', 'wheel_scale_error:=1.1',
        '-p', 'wheel_speed_noise_std:=0.0'])
    node = SimFmu()
    odom, steering, imu, wheels, joints = [], [], [], [], []
    node._odom_pub = SimpleNamespace(publish=odom.append)
    node._steering_pub = SimpleNamespace(publish=steering.append)
    node._imu_pub = SimpleNamespace(publish=imu.append)
    node._wheel_pub = SimpleNamespace(publish=wheels.append)
    node._joint_pub = SimpleNamespace(publish=joints.append)
    try:
        assert node._timer.is_canceled()
        for ns in (0, 1000000000, 1001000000, 1061000000, 1061000000):
            node._clock_cb(Clock(clock=Time(nanoseconds=ns).to_msg()))
        assert node._plant.time == pytest.approx(.06)
        expected = [1000000000, 1020000000, 1040000000, 1060000000]
        assert [Time.from_msg(m.header.stamp).nanoseconds for m in odom] == expected
        # The viewer's joints go out with every odometry stamp, the start included.
        assert [Time.from_msg(m.header.stamp).nanoseconds for m in joints] == expected
        # This plant has no spring lengths, so travel is left for the viewer.
        assert all(list(m.name) == [n for n in JOINTS if n not in TRAVEL] for m in joints)
        last = dict(zip(joints[-1].name, joints[-1].position))
        assert last['body_roll'] == .02
        assert last['steer_fl'] == last['steer_fr'] == pytest.approx(.03)
        # Spin integrates the raw hub speeds, before the published noise and scale.
        assert last['spin_fl'] == pytest.approx(7. * .06)
        assert last['body_pitch'] == last['body_heave'] == 0.
        for messages in (steering, imu, wheels):
            assert [Time.from_msg(m.header.stamp).nanoseconds for m in messages] == expected[1:]
        # The IMU reads at the chassis mount; the wheel speeds are body speeds.
        assert imu[0].header.frame_id == 'imu'
        assert wheels[0].header.frame_id == 'base_link'
        assert imu[0].orientation_covariance[0] == -1.
        assert imu[0].linear_acceleration.x == 1.
        assert imu[0].angular_velocity.z == 6.
        assert wheels[0].name == ['fl', 'fr', 'rl', 'rr']
        assert wheels[0].velocity == pytest.approx((7.7, 8.8, 9.9, 11.))
        assert all(m.name == ['steering'] and len(m.position) == 1 for m in steering)
        assert [m.position[0] for m in steering] == pytest.approx([.01, .02, .03])
        assert node._clock_pub is None
        with pytest.raises(RuntimeError, match='clock reset'):
            node._clock_cb(Clock(clock=Time(nanoseconds=500000000).to_msg()))
    finally:
        node.destroy_node()
        rclpy.shutdown()


@pytest.mark.parametrize('visual, enabled, moves', [
    ({'roll': .02, 'pitch': .03, 'heave': .004}, True, True),   # rebuilt for #458
    ({'roll': .02, 'pitch': .03, 'heave': .004}, False, False),  # body_motion:=false
    ({'roll': .02}, True, False),                                # the 11/29 artifact
])
def test_the_body_pose_goes_out_with_every_odometry_stamp(monkeypatch, visual, enabled, moves):
    """Gazebo's rig and the caster ride the body, or stay planar on an older FMU (#460)."""
    from rosgraph_msgs.msg import Clock
    from rclpy.time import Time

    class Plant:
        def __init__(self, *args, **kwargs):
            self.time, self.provenance, self.steering = 0., {}, 0.
            self.brakes = SimpleNamespace(applied=lambda _: False)
            self.sensors = SensorState((0., 0., 0.), (0., 0., 0.), (0., 0., 0., 0.))
            self.visual = dict(visual)

        def step(self, dt, *args):
            self.time += dt
            if 'heave' in self.visual:
                self.visual['heave'] += .001  # rises a millimetre a step
            return (2. + self.time, -1., .5, 1., 0., 0.)

        def close(self):
            pass

    monkeypatch.setattr('lhr_sim_fmu.sim_node.FmuPlant', Plant)
    rclpy.init(args=['--ros-args', '-p', 'external_clock:=true', '-p', 'use_sim_time:=true',
                     '-p', f'body_motion:={str(enabled).lower()}'])
    node = SimFmu()
    odom, body = [], []
    node._odom_pub = SimpleNamespace(publish=odom.append)
    node._body_pub = SimpleNamespace(publish=body.append)
    try:
        for ns in (1000000000, 1020000000, 1040000000):
            node._clock_cb(Clock(clock=Time(nanoseconds=ns).to_msg()))
        assert [m.header.stamp for m in body] == [m.header.stamp for m in odom]
        assert all(m.header.frame_id == 'map' and m.child_frame_id == 'body' for m in body)
        last, planar = body[-1].pose.pose, odom[-1].pose.pose
        assert (last.position.x, last.position.y) != pytest.approx((0., 0.))
        if not moves:
            assert last == planar
            return
        # Roll and pitch as the FMU gives them; heave from the car at rest.
        from lhr_sim_fmu.body_pose import body_pose
        expected = body_pose(planar.position.x, planar.position.y, .5, .02, .03, .002,
                             load_vehicle().wheel_radius_m)
        q = last.orientation
        assert (last.position.x, last.position.y, last.position.z) == pytest.approx(
            expected.translation)
        assert (q.x, q.y, q.z, q.w) == pytest.approx(expected.rotation)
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


def test_modeled_imu_noise_is_seeded_and_uses_the_actual_sample_rate(monkeypatch):
    from rclpy.time import Time

    zero = SensorState((0., 0., 0.), (0., 0., 0.), (0., 0., 0., 0.))
    monkeypatch.setattr('lhr_sim_fmu.sim_node.FmuPlant', lambda *a, **k: SimpleNamespace(
        time=.02, provenance={}, sensors=zero, steering=0., visual={}, close=lambda: None))

    def sample(seed, noise, count):
        args = ['--ros-args', '-p', 'publish_sensors:=true', '-p', 'update_hz:=50.0',
                '-p', f'imu_seed:={seed}', '-p', f'imu_noise:={str(noise).lower()}',
                '-p', 'gyro_bias:=-0.03']
        rclpy.init(args=args)
        node = SimFmu()
        messages = []
        node._imu_pub = SimpleNamespace(publish=messages.append)
        node._wheel_pub = node._odom_pub = SimpleNamespace(publish=lambda _: None)
        try:
            for index in range(count):
                node._publish_state(Time(nanoseconds=(index+1)*20_000_000).to_msg())
            return messages
        finally:
            node.destroy_node()
            rclpy.shutdown()

    clean = sample(7, False, 2)
    assert [m.angular_velocity.z for m in clean] == [-.03, -.03]
    assert all(m.linear_acceleration.z == 0. for m in clean)
    assert all(m.angular_velocity_covariance[8] == 0. for m in clean)
    noisy = sample(7, True, 1000)
    assert noisy[:3] == sample(7, True, 3)
    assert noisy[:3] != sample(8, True, 3)
    imu = load_vehicle().imu
    bandwidth = min(imu.noise_bandwidth_hz, 25.)
    for signal, attr, density in (
            ('linear_acceleration', 'linear_acceleration_covariance',
             imu.accel_noise_density_m_s2_sqrt_hz),
            ('angular_velocity', 'angular_velocity_covariance',
             imu.gyro_noise_density_rad_s_sqrt_hz)):
        stddev = density*math.sqrt(bandwidth)
        vectors = [getattr(message, signal) for message in noisy]
        values = np.array([[getattr(vector, axis) for axis in 'xyz'] for vector in vectors])
        assert np.std(values, axis=0) == pytest.approx([stddev]*3, rel=.1)
        assert np.mean(values, axis=0) == pytest.approx(
            np.mean(values[:500], axis=0), abs=.15*stddev)
        assert [getattr(noisy[0], attr)[i] for i in (0, 4, 8)] == pytest.approx([stddev**2]*3)


def test_external_clock_cannot_also_publish_clock(monkeypatch):
    monkeypatch.setattr('lhr_sim_fmu.sim_node.FmuPlant', lambda *a, **k: pytest.fail(
        'Invalid clock configuration must fail before loading the native FMU'))
    rclpy.init(args=['--ros-args', '-p', 'external_clock:=true', '-p', 'publish_clock:=true'])
    try:
        with pytest.raises(ValueError, match='mutually exclusive'):
            SimFmu()
    finally:
        rclpy.shutdown()


@pytest.mark.parametrize('publish', ['true', 'false'])
@pytest.mark.parametrize('setting, message', [
    ('imu_seed:=-1', 'imu_seed'), ('imu_seed:=4294967296', 'imu_seed'),
    ('gyro_bias:=.nan', 'gyro_bias'), ('wheel_scale_error:=.inf', 'wheel_scale_error'),
    ('wheel_speed_noise_std:=-0.01', 'wheel_speed_noise_std'),
    ('wheel_speed_noise_std:=.nan', 'wheel_speed_noise_std'),
])
def test_invalid_sensor_settings_fail_before_the_fmu(monkeypatch, publish, setting, message):
    monkeypatch.setattr('lhr_sim_fmu.sim_node.FmuPlant', lambda *a, **k: pytest.fail(
        'An invalid sensor setting must fail before loading the native FMU'))
    rclpy.init(args=['--ros-args', '-p', f'publish_sensors:={publish}', '-p', setting])
    try:
        with pytest.raises(ValueError, match=message):
            SimFmu()
    finally:
        rclpy.shutdown()


def test_imu_frame_is_published_at_the_chassis_mount(monkeypatch):
    sent = []
    monkeypatch.setattr('lhr_sim_fmu.sim_node.StaticTransformBroadcaster',
                        lambda node: SimpleNamespace(sendTransform=sent.append))
    monkeypatch.setattr('lhr_sim_fmu.sim_node.FmuPlant', lambda *a, **k: SimpleNamespace(
        time=0., provenance={}, close=lambda: None))
    for publish in (False, True):
        rclpy.init(args=['--ros-args', '-p', f'publish_sensors:={str(publish).lower()}'])
        node = SimFmu()
        node.destroy_node()
        rclpy.shutdown()
        assert len(sent) == publish
    (mount,) = sent
    assert (mount.header.frame_id, mount.child_frame_id) == ('base_link', 'imu')
    vehicle = load_vehicle()
    translation, rotation = mount.transform.translation, mount.transform.rotation
    assert (translation.x, translation.y, translation.z) == pytest.approx(
        (vehicle.wheelbase_m/2, 0., vehicle.chassis_z_m))
    assert (rotation.x, rotation.y, rotation.z, rotation.w) == (0., 0., 0., 1.)


def test_wheel_noise_reaches_the_published_speeds_from_imu_seed(monkeypatch):
    from rclpy.time import Time

    turning = SensorState((0., 0., 9.81), (0., 0., .5), (24., 26., 23.9, 25.9))
    monkeypatch.setattr('lhr_sim_fmu.sim_node.FmuPlant', lambda *a, **k: SimpleNamespace(
        time=.02, provenance={}, sensors=turning, steering=0., visual={},
        close=lambda: None))

    def speeds(*settings):
        args = ['--ros-args', '-p', 'publish_sensors:=true']
        for setting in settings:
            args += ['-p', setting]
        rclpy.init(args=args)
        node = SimFmu()
        wheels = []
        node._wheel_pub = SimpleNamespace(publish=wheels.append)
        node._imu_pub = node._odom_pub = SimpleNamespace(publish=lambda _: None)
        try:
            for index in range(500):
                node._publish_state(Time(nanoseconds=(index+1)*20_000_000).to_msg())
            return np.array([m.velocity for m in wheels])
        finally:
            node.destroy_node()
            rclpy.shutdown()

    default = speeds('imu_seed:=5')
    error = default - np.array(turning.wheel_speed)
    # The node's default is inertial_sim's 0.05 rad/s.
    assert np.std(error, axis=0) == pytest.approx([.05]*4, rel=.2)
    assert np.array_equal(default, speeds('imu_seed:=5'))
    assert not np.array_equal(default, speeds('imu_seed:=6'))
    assert np.array_equal(speeds('wheel_speed_noise_std:=0.0'),
                          np.tile(turning.wheel_speed, (500, 1)))


def test_plant_sets_the_fmu_imu_mount_from_the_rear_wheel_center(monkeypatch, tmp_path):
    """The wrapper's mount parameters are measured from the rear wheel center."""
    vehicle = load_vehicle()
    data = {'front': {'steering': {'rack_travel_per_rev_m': .1}},
            'rear': {'suspension': {'wheel_center_m': [0., .6, .2045]}},
            'brake': {'front_bias': .6}}
    car = Car(data, vehicle.wheelbase_m, (vehicle.track_m,)*2, (vehicle.wheel_radius_m,)*2,
              float, tmp_path, tire_folder(tmp_path))
    monkeypatch.setattr('lhr_sim_fmu.plant.read_car', lambda *_: car)
    monkeypatch.setattr('lhr_sim_fmu.plant.dependency_paths',
                        lambda: (tmp_path, tmp_path/'vehicle.yml'))
    manifest = {}
    monkeypatch.setattr('lhr_sim_fmu.plant.load_provenance', lambda *a: manifest)
    monkeypatch.setattr('lhr_sim_fmu.plant.equivalent_mass_kg', lambda *a: 300.)
    monkeypatch.setattr('lhr_sim_fmu.plant.FmuBrakes', lambda *a: SimpleNamespace(
        EBS_SIZING_MARGIN=1., service_pedal=1., ebs_pedal=1.))
    mounts, starts = [], []

    def session(path, *, imu_mount, input_ramp, start):
        mounts.append(imu_mount)
        starts.append(start)
        return SimpleNamespace(reference=(0., 0., .2045), front_brake_bias=.6,
                               brake_torque_limit=1000., input_ramp=input_ramp,
                               initial=(0.,)*6, close=lambda: None)

    monkeypatch.setattr('lhr_sim_fmu.plant.FmiSession', session)
    held = FmuPlant(vehicle, (0., 0., 0.), tmp_path/'OrionFMI.fmu')
    # 0.7747 m forward and 0.35 m up in base_link; the wheel center is 0.2045 m up.
    assert mounts == [pytest.approx((.7747, .35-.2045))]
    # The plant holds its commands unless asked to ramp them, and its
    # provenance says which, so a recorded run shows how it was fed.
    assert held.provenance['input_ramp'] is False
    ramped = FmuPlant(vehicle, (0., 0., 0.), tmp_path/'OrionFMI.fmu', input_ramp=True)
    assert ramped.provenance['input_ramp'] is True
    # A ready-made FMU gets the local tires, and the run records which ones.
    manifest.update(tires={}, tires_at_start=TIRE_SOURCES)
    ready = FmuPlant(vehicle, (0., 0., 0.), tmp_path/'OrionFMI.fmu')
    assert starts == [{}, {}, {'front.PDY1': -2.4, 'rear.PDY1': -2.1, 'rear.Vref': 12.}]
    assert set(ready.provenance['tires']) == {'a.tir', 'b.tir'}
    assert ready.provenance['tires_at_start'] is True
    # The private tire replaces the tires of each FMU, and the run records that it is private.
    private = tmp_path/'private'
    private.mkdir()
    (private/'team.tir').write_text('team')
    monkeypatch.setattr('lhr_sim_fmu.plant.private_tire_sources', lambda root, file, data: (
        private, {'front.PDY1': ['team.tir', 'PDY1'], 'rear.PDY1': ['team.tir', 'PDY1']}))
    car = car._replace(parse_tir=lambda path: {'PDY1': -2.75} if path.parent == private else {})
    for sources in (TIRE_SOURCES, None):
        manifest['tires_at_start'] = sources
        team = FmuPlant(vehicle, (0., 0., 0.), tmp_path/'OrionFMI.fmu', private_tire=True)
        assert starts[-1] == {'front.PDY1': -2.75, 'rear.PDY1': -2.75}
        assert set(team.provenance['tires']) == {'team.tir'}
        assert team.provenance['private_tire'] is True
    assert [plant.provenance['private_tire'] for plant in (held, ramped, ready)] == [False]*3


@pytest.mark.parametrize('pitch, speed, warned', [
    (-.012, 0., True),     # 0.69 deg held at rest: the 12/8 stuck state
    (-.012, 4.8, False),   # the same tilt while driving
    (-.0008, 0., False),   # a healthy car at rest
])
def test_a_tilt_held_at_standstill_is_warned_once_and_counted_but_kept(
        monkeypatch, pitch, speed, warned):
    """The watch flags a stuck FMU for the gate; perception still sees the tilt."""
    from rosgraph_msgs.msg import Clock
    from rclpy.time import Time

    class Plant:
        def __init__(self, *args, **kwargs):
            self.time, self.provenance, self.steering = 0., {}, 0.
            self.brakes = SimpleNamespace(applied=lambda _: False)
            self.sensors = SensorState((0., 0., 0.), (0., 0., 0.), (0., 0., 0., 0.))
            self.visual = {'roll': 0., 'pitch': pitch, 'heave': 0.}

        def step(self, dt, *args):
            self.time += dt
            return (self.time * speed, 0., 0., speed, 0., 0.)

        def close(self):
            pass

    monkeypatch.setattr('lhr_sim_fmu.sim_node.FmuPlant', Plant)
    rclpy.init(args=['--ros-args', '-p', 'external_clock:=true', '-p', 'use_sim_time:=true'])
    node = SimFmu()
    records, body, warnings = [], [], []
    node._stuck_tilt_pub = SimpleNamespace(publish=records.append)
    node._body_pub = SimpleNamespace(publish=body.append)
    logger = node.get_logger()
    monkeypatch.setattr(type(logger), 'warning', lambda self, message, **k: warnings.append(
        message))
    try:
        # Six seconds of 20 ms steps, three times the hold.
        for k in range(301):
            node._clock_cb(Clock(clock=Time(nanoseconds=1_000_000_000 + k * 20_000_000).to_msg()))
        stuck = [m for m in warnings if 'Body tilt held' in m]
        assert len(stuck) == int(warned)
        last = json.loads(records[-1].data) if records else {'episodes': 0}
        assert last['episodes'] == int(warned)
        if warned:
            assert last['worst_deg'] == pytest.approx(math.degrees(.012), abs=1e-3)
            assert 'pitch -0.69 deg' in stuck[0]
        # Never corrected: the body pose the sensors ride keeps the FMU's pitch.
        q = body[-1].pose.pose.orientation
        assert 2. * math.asin(q.y) == pytest.approx(pitch, abs=1e-9)
    finally:
        node.destroy_node()
        rclpy.shutdown()
