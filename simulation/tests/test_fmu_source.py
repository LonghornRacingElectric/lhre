import hashlib
import re
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from tools import build_fmu
from tools.build_fmu import BOBLIB_SHA, git_sha, model_text, require_matching_models


def test_exporter_pin_matches_current_boblib():
    sim = Path(__file__).resolve().parents[1]
    assert f'FMU_BOBLIB_SHA := {BOBLIB_SHA}' in (sim/'Makefile').read_text().splitlines()
    assert git_sha(sim/'bobsim/engines/boblib') == BOBLIB_SHA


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


BOBLIB = Path(__file__).resolve().parents[1]/'bobsim/engines/boblib'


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


def test_lite_changes_only_the_vehicle_behind_the_same_wrapper():
    """FmuPlant can then load either artifact."""
    reference = model_text('FixtureVehicle', .5)
    lite = model_text('FixtureVehicle', .5, 'lite')
    assert lite != reference
    assert lite == reference.replace('Standards.VehicleFMI(', 'Standards.VehicleFMICompact(')


def test_provenance_has_the_hash_of_the_wrapper_file_that_fmu_plant_reads(tmp_path, monkeypatch):
    """FmuPlant hashes ../tools/fmu_model.py from BobSim, so a renamed file or key would refuse every FMU."""
    monkeypatch.setattr(build_fmu, 'git_sha', lambda path: 'fixture')
    artifact = tmp_path/'OrionFMI.fmu'
    artifact.write_bytes(b'artifact')
    plan = SimpleNamespace(contents=[('record', 'text')])
    sim = Path(__file__).resolve().parents[1]
    manifest = build_fmu.provenance(artifact, 'text', plan, artifact, sim/'bobsim', 'lite')
    wrapper = sim/'tools/fmu_model.py'
    assert 'def model_text(' in wrapper.read_text()
    assert manifest['wrapper_sha256'] == hashlib.sha256(wrapper.read_bytes()).hexdigest()
    plant = sim.parent/'autonomy/ros2/src/lhr_sim_fmu/lhr_sim_fmu/plant.py'
    assert "'tools/fmu_model.py'" in plant.read_text() and "'wrapper_sha256'" in plant.read_text()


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
    repository(bobsim/'engines/boblib', 'same model')
    subprocess.run(['git', 'init', '-q', str(bobsim)], check=True)
    subprocess.run(['git', '-C', str(bobsim), 'add', 'engines/boblib'], check=True)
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
    repository(bobsim/'engines/boblib', 'same model')
    with pytest.raises(ValueError, match='local changes'):
        require_matching_models(source, bobsim)


def test_fmu_git_reads_allow_differently_owned_checkouts(tmp_path, monkeypatch):
    source, bobsim = tmp_path/'source', tmp_path/'bobsim'
    repository(source, 'same model')
    repository(bobsim/'engines/boblib', 'same model')
    subprocess.run(['git', 'init', '-q', str(bobsim)], check=True)
    subprocess.run(['git', '-C', str(bobsim), 'add', 'engines/boblib'], check=True)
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
    from app.modelica_generator import plan_modelica_stack
    from tools.build_fmu import stage_records
    sim = Path(__file__).resolve().parents[1]
    original = sim/'bobsim/engines/boblib/BobLib'
    plan = plan_modelica_stack(sim.parent/'vehicle/vehicle.yml', root=sim/'bobsim')
    assert plan.initialization_error is None
    stage = tmp_path/'BobLib'
    stage_records(plan, stage, original)
    stage_records(plan, stage, original)
    for path, name in plan.result.package_orders:
        assert (stage/path.relative_to(original)).read_text().splitlines().count(name) == 1
