import dataclasses
import hashlib
import json
import math
import re
import subprocess
from pathlib import Path

import pytest
import yaml

from bobsim.build.modelica_generator import plan_modelica_stack
from tools import build_fmu
from tools.build_fmu import BOBLIB_SHA, git_sha, model_text, require_matching_models
from tools.fmu_model import OPENMODELICA, identity


def test_exporter_pin_matches_current_boblib():
    sim = Path(__file__).resolve().parents[1]
    assert f'FMU_BOBLIB_SHA := {BOBLIB_SHA}' in (sim/'Makefile').read_text().splitlines()
    assert git_sha(sim/'bobsim/external/BobLib') == BOBLIB_SHA


def test_the_fmu_check_names_the_compiler_in_bobsims_image():
    """FmuPlant refuses an FMU from another OpenModelica, so a new image must change OPENMODELICA."""
    dockerfile = Path(__file__).resolve().parents[1]/'bobsim/Dockerfile'
    version = re.search(r'^FROM openmodelica/openmodelica:v([\d.]+)', dockerfile.read_text(), re.MULTILINE)
    assert OPENMODELICA == f'OpenModelica {version[1]}'


def test_orion_exports_wheel_rates_from_the_public_hub_flanges():
    model = model_text('FixtureVehicle', .5)
    for hub, corner in enumerate(('FL', 'FR', 'RL', 'RR'), start=1):
        assert f'wheelSpeed{corner} = der(chassis.wheelHub_{hub}.flange.phi);' in model


def test_orion_exports_body_pitch_heave_wheel_spin_and_spring_lengths():
    model = model_text('FixtureVehicle', .5)
    assert '  output Real pitch(unit="rad");' in model
    assert '  output Real heave(unit="m");' in model
    assert 'pitch = -Modelica.Math.asin(forwardAxis[3]);' in model
    assert 'heave = rearPosition[3] - rearReferenceZ;' in model
    corners = zip(('FL', 'FR', 'RL', 'RR'),
                  ('frontLeft', 'frontRight', 'rearLeft', 'rearRight'), strict=True)
    for hub, (corner, side) in enumerate(corners, start=1):
        assert f'  output Real wheelSpinAngle{corner}(unit="rad");' in model
        assert f'wheelSpinAngle{corner} = chassis.wheelHub_{hub}.flange.phi;' in model
        assert f'  output Real springLength{corner}(unit="m");' in model
        assert f'springLength{corner} = controlBus.chassisBus.{side}SpringLength;' in model


BOBLIB = Path(__file__).resolve().parents[1]/'bobsim/external/BobLib'


def _class_text(name):
    """Return the source of a BobLib class and of every BobLib class it extends."""
    text = (BOBLIB/(name.replace('.', '/') + '.mo')).read_text()
    parents = re.findall(r'^\s*extends\s+(BobLib\.[\w.]+)', text, re.MULTILINE)
    return text + ''.join(_class_text(parent) for parent in parents)


def test_orion_reads_only_chassis_fields_that_any_vehicle_fmi_chassis_declares():
    """VehicleFMI's chassis is replaceable, so the wrapper may use only its constraining interface."""
    fmi = (BOBLIB/'BobLib/Experiments/Standards/VehicleFMI.mo').read_text()
    interface = _class_text(re.search(r'constrainedby\s+(BobLib\.[\w.]+)', fmi).group(1))
    model = model_text('FixtureVehicle', .5)
    used = set(re.findall(r'(?<![\w.])chassis\.(\w+)', model))
    assert used
    missing = {name for name in used if not re.search(rf'\b{name}\b', interface)}
    assert not missing, f'Not in the VehicleFMI chassis interface: {sorted(missing)}'
    bus = (BOBLIB/'BobLib/Chassis/Interfaces/ChassisBus.mo').read_text()
    for name in re.findall(r'controlBus\.chassisBus\.(\w+)', model):
        assert re.search(rf'\b{name}\b', bus), name


def test_orion_measures_the_rear_point_and_imu_from_the_sprung_cg():
    """The chassis frame sits at the sprung CG. chassisReferencePosition only places the start,
    below the design position by the static tire deflection."""
    frame = (BOBLIB/'BobLib/Chassis/Body/FrameBase.mo').read_text()
    assert re.search(r'connect\(midToCG\.frame_b, cgFrame\)', frame)
    assert 'r = pFrame.mass.rCM - (pFrame.frontReference + pFrame.rearReference)/2' in frame
    model = ' '.join(model_text('FixtureVehicle', .5).split())
    assert model.count('- pVehicle.chassis.frame.mass.rCM') == 2
    assert '- chassis.chassisReferencePosition' not in model


def test_orion_imu_reads_specific_force_at_its_mount_in_the_chassis_frame():
    """Gravity is subtracted, so a car at rest reads +9.81 m/s² up; the lever arm is rigid."""
    model = ' '.join(model_text('FixtureVehicle', .5).split())
    assert ('imuSpecificForce = chassis.bodyAcceleration'
            ' + cross(der(chassis.bodyAngularVelocity), imuLeverArm)'
            ' + cross(chassis.bodyAngularVelocity, cross(chassis.bodyAngularVelocity, imuLeverArm))'
            ' - Modelica.Mechanics.MultiBody.Frames.resolve2( chassis.chassisFrame.R,'
            ' world.gravityAcceleration(imuPosition));') in model
    assert ('imuLeverArm = {rearReferenceX + imuForwardOfRear, 0,'
            ' rearReferenceZ + imuHeightAboveRear} - pVehicle.chassis.frame.mass.rCM;') in model
    for index, axis in enumerate('XYZ', start=1):
        assert f'imuAcceleration{axis} = imuSpecificForce[{index}];' in model
        assert f'imuAngularRate{axis} = chassis.bodyAngularVelocity[{index}];' in model


def _rear_axle_state(position, yaw, velocity):
    """Solve the wrapper's rear axle equations for a car at this place, heading and world velocity."""
    model = ' '.join(model_text('FixtureVehicle', .5).split())
    values = {'atan2': math.atan2, 'sin': math.sin, 'cos': math.cos,
              'rearPosition': (None, *position), 'forwardAxis': (None, math.cos(yaw), math.sin(yaw), 0.),
              'velocity': dict(zip(('rearX', 'rearY'), velocity, strict=True))}
    for name in ('rearX', 'rearY', 'rearYaw', 'rearU', 'rearV'):
        text = re.search(rf'; {name} = (.+?);', model)[1].replace('Modelica.Math.', '')
        text = re.sub(r'der\((\w+)\)', r"velocity['\1']", text)
        values[name] = eval(text, {'__builtins__': {}}, values)  # noqa: S307 the text is this repo's own
    return tuple(values[name] for name in ('rearX', 'rearY', 'rearYaw', 'rearU', 'rearV'))


@pytest.mark.parametrize('heading_deg', [0, 90, -135])
def test_orion_reports_forward_and_left_speed_in_the_heading_of_the_car(heading_deg):
    """A car that drives at 10 m/s and slides 2 m/s to its left, at any heading."""
    yaw = math.radians(heading_deg)
    velocity = (10*math.cos(yaw) - 2*math.sin(yaw), 10*math.sin(yaw) + 2*math.cos(yaw))
    assert _rear_axle_state((3., 4., .2), yaw, velocity) == pytest.approx((3., 4., yaw, 10., 2.))


def test_lite_changes_only_the_vehicle_behind_the_same_wrapper():
    """FmuPlant can then load either artifact."""
    reference = model_text('FixtureVehicle', .5)
    lite = model_text('FixtureVehicle', .5, 'lite')
    assert lite != reference
    assert lite == reference.replace('Standards.VehicleFMI(', 'Standards.VehicleFMICompact(')


def test_lite_starts_at_the_design_position_of_our_car():
    """A start pose with numbers in it would belong to BobLib's default car."""
    entry = (BOBLIB/'BobLib/Experiments/Standards/VehicleFMICompact.mo').read_text()
    assert re.search(r'extends VehicleFMI\(redeclare model ChassisModel = BobLib\.Chassis\.Compact\);', entry)
    for chassis in ('Compact', 'DoubleWishbone'):
        text = (BOBLIB/f'BobLib/Chassis/{chassis}.mo').read_text()
        assert re.search(r'chassisReferencePosition = BobLib\.Chassis\.Internal\.startPosition\(\s*'
                         r'pChassis\.frame\.mass\.rCM', text), chassis


def repository(path, content):
    path.mkdir(parents=True)
    subprocess.run(['git', 'init', '-q', str(path)], check=True)
    (path/'BobLib').mkdir()
    (path/'BobLib/model.mo').write_text(content)
    subprocess.run(['git', '-C', str(path), 'add', '.'], check=True)
    subprocess.run(['git', '-C', str(path), '-c', 'user.name=Fixture',
                    '-c', 'user.email=fixture@example.invalid', 'commit', '-qm', 'fixture'], check=True)


def test_matching_model_trees_are_allowed_without_shared_history(tmp_path):
    source, bobsim = tmp_path/'source', tmp_path/'bobsim'
    repository(source, 'same model')
    repository(bobsim/'external/BobLib', 'same model')
    subprocess.run(['git', 'init', '-q', str(bobsim)], check=True)
    subprocess.run(['git', '-C', str(bobsim), 'add', 'external/BobLib'], check=True)
    subprocess.run(['git', '-C', str(bobsim), '-c', 'user.name=Fixture',
                    '-c', 'user.email=fixture@example.invalid', 'commit', '-qm', 'pin'], check=True)
    require_matching_models(source, bobsim)
    (source/'BobLib/model.mo').write_text('different model')
    subprocess.run(['git', '-C', str(source), '-c', 'user.name=Fixture',
                    '-c', 'user.email=fixture@example.invalid', 'commit', '-qam', 'changed'], check=True)
    with pytest.raises(ValueError, match='model trees differ'):
        require_matching_models(source, bobsim)


def test_uncommitted_dependency_changes_cannot_hide_behind_a_matching_tree(tmp_path):
    source, bobsim = tmp_path/'source', tmp_path/'bobsim'
    repository(source, 'same model')
    repository(bobsim, 'same model')
    repository(bobsim/'external/BobLib', 'same model')
    with pytest.raises(ValueError, match='local changes'):
        require_matching_models(source, bobsim)


def test_fmu_git_reads_allow_differently_owned_checkouts(tmp_path, monkeypatch):
    source, bobsim = tmp_path/'source', tmp_path/'bobsim'
    repository(source, 'same model')
    repository(bobsim/'external/BobLib', 'same model')
    subprocess.run(['git', 'init', '-q', str(bobsim)], check=True)
    subprocess.run(['git', '-C', str(bobsim), 'add', 'external/BobLib'], check=True)
    subprocess.run(['git', '-C', str(bobsim), '-c', 'user.name=Fixture',
                    '-c', 'user.email=fixture@example.invalid', 'commit', '-qm', 'pin'], check=True)
    expected = git_sha(bobsim)
    monkeypatch.setenv('GIT_CONFIG_GLOBAL', '/dev/null')
    monkeypatch.setenv('GIT_CONFIG_SYSTEM', '/dev/null')
    monkeypatch.setenv('GIT_TEST_ASSUME_DIFFERENT_OWNER', '1')
    unsafe = subprocess.run(['git', '-C', str(bobsim), 'rev-parse', 'HEAD'],  # noqa: PLW1510 pre-existing when the lint gate went on
                            capture_output=True, text=True)
    assert unsafe.returncode != 0 and 'dubious ownership' in unsafe.stderr
    assert git_sha(bobsim) == expected
    require_matching_models(source, bobsim)


def test_current_generation_plan_stages_all_package_orders(tmp_path):
    sim = Path(__file__).resolve().parents[1]
    original = sim/'bobsim/external/BobLib/BobLib'
    plan = plan_modelica_stack(sim.parent/'vehicle/vehicle.yml', root=sim/'bobsim')
    assert plan.initialization_error is None
    stage = tmp_path/'BobLib'
    build_fmu.stage_records(plan, stage, original)
    build_fmu.stage_records(plan, stage, original)
    for path, name in plan.result.package_orders:
        assert (stage/path.relative_to(original)).read_text().splitlines().count(name) == 1


SIM = Path(__file__).resolve().parents[1]


@pytest.fixture(scope='module')
def plan():
    return plan_modelica_stack(SIM.parent/'vehicle/vehicle.yml', root=SIM/'bobsim')


def with_text(plan, index, text):
    contents = list(plan.contents)
    contents[index] = (contents[index][0], text)
    return dataclasses.replace(plan, contents=tuple(contents))


def test_the_identity_follows_the_record_and_the_wrapper_and_no_other_generated_file(plan):
    """FmuPlant asks for a rebuild when the identity changes, so it must hold what the FMU holds."""
    now = identity(plan)
    record, bias = with_text(plan, 0, 'another record'), dataclasses.replace(plan, front_brake_bias=.5)
    assert {key for key in now if identity(record)[key] != now[key]} == {'record_sha256'}
    assert {key for key in now if identity(bias)[key] != now[key]} == {'model_sha256'}
    for index in range(1, len(plan.contents)):
        assert identity(with_text(plan, index, 'another template')) == now


def test_vehicle_fmi_uses_only_the_record_of_the_generated_files(plan):
    """If this fails after a BobSim pin, the identity must also hold the file that VehicleFMI now uses."""
    (record, _), *others = plan.contents
    assert record == plan.result.files[0].path and plan.result.files[0].kind == 'vehicle_record'
    car = plan.result.vehicle_name
    assert {str(path.relative_to(BOBLIB/'BobLib/Experiments/Standards')) for path, _ in others} == {
        'BobSimTemplates/package.mo', f'BobSimTemplates/VehicleSim_{car}.mo',
        f'BobSimTemplates/FourPostSim_{car}.mo', 'VehicleSim.mo', 'FourPostSim.mo'}
    text = ''.join(_class_text(f'BobLib.Experiments.Standards.{name}')
                   for name in ('VehicleFMI', 'BaseClasses.PartialVehicleFMI'))
    assert not re.search(r'VehicleSim|FourPostSim|BobSimTemplates', text)


def test_the_manifest_names_the_record_and_the_wrapper_that_the_exporter_got(plan, tmp_path, monkeypatch):
    source, output = tmp_path/'source', tmp_path/'out'
    (source/'BobLib').mkdir(parents=True)
    (source/'Tests').mkdir()
    (source/'Tests/modelica_fmu_export.py').write_text('''
def export_fmu(stage, output, *, timeout_s, name, model):
    record, = (stage/'Records/VehicleDefn').glob('*.mo')
    (output/'record.mo').write_text(record.read_text())
    (output/'model.mo').write_text(model)
    (output/f'{name}.fmu').write_bytes(b'an FMU')
    return output/f'{name}.fmu'
''')
    monkeypatch.setattr(build_fmu, 'git', lambda *_: '')
    monkeypatch.setattr(build_fmu, 'git_sha', lambda _: BOBLIB_SHA)
    monkeypatch.setattr(build_fmu, 'require_matching_models', lambda *_: None)
    build_fmu.build(source, output, SIM.parent/'vehicle/vehicle.yml', SIM/'bobsim')
    manifest = json.loads((output/'provenance.json').read_text())
    for key, name in (('record_sha256', 'record.mo'), ('model_sha256', 'model.mo'), ('fmu_sha256', 'OrionFMI.fmu')):
        assert manifest[key] == hashlib.sha256((output/name).read_bytes()).hexdigest()
    assert manifest['vehicle_model'] == 'lite'
    assert {key: manifest[key] for key in identity(plan)} == identity(plan, 'lite')
    tire = SIM/'bobsim/bobsim/vehicle/tires/16x7p5_10_12psi.tir'
    assert manifest['tires'] == {tire.name: hashlib.sha256(tire.read_bytes()).hexdigest()}
    front_bias = yaml.safe_load((SIM.parent/'vehicle/vehicle.yml').read_text())['brake']['front_bias']
    assert f'frontBrakeBias = {front_bias:.17g})' in (output/'model.mo').read_text()
