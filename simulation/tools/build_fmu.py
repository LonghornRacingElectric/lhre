import argparse
import hashlib
import importlib.util
import json
from pathlib import Path
import shutil
import sys
import tempfile

from app.modelica_generator import plan_modelica_stack
from common.vehicle_io import load_yaml
from tools.invalidation import git, sha256_file


BOBLIB_SHA = '2feedc9f8ed83c06be7afc75b3b90d94001d8406'


def git_sha(path):
    return git(path, 'rev-parse', 'HEAD').strip()


def require_matching_models(source, bobsim_root):
    def tree(root):
        return git(root, 'rev-parse', 'HEAD:BobLib').strip()
    if tree(source) != tree(bobsim_root/'engines/boblib'):
        raise ValueError('FMU source and pinned BobLib model trees differ; review the dependency update')
    if git(bobsim_root, 'status', '--porcelain', '--ignore-submodules=none'):
        raise ValueError('BobSim has local changes; restore it before building the FMU')


VEHICLES = {'assembled': 'VehicleFMI', 'lite': 'VehicleFMICompact'}
FOLDERS = {'assembled': 'fmu', 'lite': 'fmu-lite'}


def model_text(record, front_brake_bias, vehicle='assembled'):
    return f'''model OrionFMI
  extends BobLib.Experiments.Standards.{VEHICLES[vehicle]}(
    redeclare record VehicleRecord = BobLib.Records.VehicleDefn.{record},
    pVehicle(brakes(frontBrakeBias = {front_brake_bias:.17g})),
    headless = true);
  output Real rearX(unit="m");
  output Real rearY(unit="m");
  output Real rearYaw(unit="rad");
  output Real rearU(unit="m/s");
  output Real rearV(unit="m/s");
  output Real rearYawRate(unit="rad/s");
  output Real rearReferenceX(unit="m");
  output Real rearReferenceY(unit="m");
  output Real rearReferenceZ(unit="m");
  parameter Real imuForwardOfRear(unit="m") = 0;
  parameter Real imuHeightAboveRear(unit="m") = 0;
  output Real imuAccelerationX(unit="m/s2");
  output Real imuAccelerationY(unit="m/s2");
  output Real imuAccelerationZ(unit="m/s2");
  output Real imuAngularRateX(unit="rad/s");
  output Real imuAngularRateY(unit="rad/s");
  output Real imuAngularRateZ(unit="rad/s");
  output Real wheelSpeedFL(unit="rad/s");
  output Real wheelSpeedFR(unit="rad/s");
  output Real wheelSpeedRL(unit="rad/s");
  output Real wheelSpeedRR(unit="rad/s");
  output Real pitch(unit="rad");
  output Real heave(unit="m");
  output Real wheelSpinAngleFL(unit="rad");
  output Real wheelSpinAngleFR(unit="rad");
  output Real wheelSpinAngleRL(unit="rad");
  output Real wheelSpinAngleRR(unit="rad");
  output Real springLengthFL(unit="m");
  output Real springLengthFR(unit="m");
  output Real springLengthRL(unit="m");
  output Real springLengthRR(unit="m");
protected
  Real rearPosition[3];
  Real forwardAxis[3];
  Real imuLeverArm[3](each unit="m");
  Real imuPosition[3](each unit="m");
  Real imuSpecificForce[3](each unit="m/s2");
equation
  rearReferenceX = pVehicle.chassis.rearAxle.geometry.wheelCenter[1];
  rearReferenceY = 0;
  rearReferenceZ = pVehicle.chassis.rearAxle.geometry.wheelCenter[3];
  rearPosition = chassis.chassisFrame.r_0 + Modelica.Mechanics.MultiBody.Frames.resolve1(
    chassis.chassisFrame.R,
    {{rearReferenceX, rearReferenceY, rearReferenceZ}} - pVehicle.chassis.frame.mass.rCM);
  forwardAxis = Modelica.Mechanics.MultiBody.Frames.resolve1(chassis.chassisFrame.R, {{1,0,0}});
  rearX = rearPosition[1];
  rearY = rearPosition[2];
  rearYaw = Modelica.Math.atan2(forwardAxis[2], forwardAxis[1]);
  rearU = cos(rearYaw)*der(rearX) + sin(rearYaw)*der(rearY);
  rearV = -sin(rearYaw)*der(rearX) + cos(rearYaw)*der(rearY);
  rearYawRate = yawVel;
  imuLeverArm = {{rearReferenceX + imuForwardOfRear, 0, rearReferenceZ + imuHeightAboveRear}}
    - pVehicle.chassis.frame.mass.rCM;
  imuPosition = chassis.chassisFrame.r_0 + Modelica.Mechanics.MultiBody.Frames.resolve1(
    chassis.chassisFrame.R, imuLeverArm);
  imuSpecificForce = chassis.bodyAcceleration
    + cross(der(chassis.bodyAngularVelocity), imuLeverArm)
    + cross(chassis.bodyAngularVelocity, cross(chassis.bodyAngularVelocity, imuLeverArm))
    - Modelica.Mechanics.MultiBody.Frames.resolve2(
        chassis.chassisFrame.R, world.gravityAcceleration(imuPosition));
  imuAccelerationX = imuSpecificForce[1];
  imuAccelerationY = imuSpecificForce[2];
  imuAccelerationZ = imuSpecificForce[3];
  imuAngularRateX = chassis.bodyAngularVelocity[1];
  imuAngularRateY = chassis.bodyAngularVelocity[2];
  imuAngularRateZ = chassis.bodyAngularVelocity[3];
  wheelSpeedFL = der(chassis.wheelHub_1.flange.phi);
  wheelSpeedFR = der(chassis.wheelHub_2.flange.phi);
  wheelSpeedRL = der(chassis.wheelHub_3.flange.phi);
  wheelSpeedRR = der(chassis.wheelHub_4.flange.phi);
  pitch = -Modelica.Math.asin(forwardAxis[3]);
  heave = rearPosition[3] - rearReferenceZ;
  wheelSpinAngleFL = chassis.wheelHub_1.flange.phi;
  wheelSpinAngleFR = chassis.wheelHub_2.flange.phi;
  wheelSpinAngleRL = chassis.wheelHub_3.flange.phi;
  wheelSpinAngleRR = chassis.wheelHub_4.flange.phi;
  springLengthFL = controlBus.chassisBus.frontLeftSpringLength;
  springLengthFR = controlBus.chassisBus.frontRightSpringLength;
  springLengthRL = controlBus.chassisBus.rearLeftSpringLength;
  springLengthRR = controlBus.chassisBus.rearRightSpringLength;
end OrionFMI;
'''


def stage_records(plan, stage, original):
    for path, content in plan.contents:
        target = stage/path.relative_to(original)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content)
    for path, name in plan.result.package_orders:
        target = stage/path.relative_to(original)
        entries = target.read_text().splitlines() if target.exists() else []
        if name not in entries:
            target.write_text('\n'.join([*entries, name])+'\n')


def build(source, output, vehicle_path, bobsim_root, fmu_vehicle='assembled'):
    if git_sha(source) != BOBLIB_SHA:
        raise ValueError('FMU source does not match the reviewed BobLib export pin')
    if git(source, 'status', '--porcelain'):
        raise ValueError('FMU source checkout has local changes')
    require_matching_models(source, bobsim_root)
    vehicle = load_yaml(vehicle_path)
    if any(vehicle['architecture'][side] != 'bellcrank_stabar' for side in ('front', 'rear')):
        raise ValueError('This VehicleFMI export supports Orion bellcrank/stabar axles only')
    plan = plan_modelica_stack(vehicle_path, root=bobsim_root)
    if plan.initialization_error:
        raise ValueError(plan.initialization_error)
    original = bobsim_root / 'engines/boblib/BobLib'
    output.mkdir(parents=True, exist_ok=True)
    spec = importlib.util.spec_from_file_location('boblib_fmu_export', source/'Tests/modelica_fmu_export.py')
    exporter = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = exporter
    spec.loader.exec_module(exporter)
    text = model_text(plan.result.record_name, plan.front_brake_bias, fmu_vehicle)
    with tempfile.TemporaryDirectory(prefix='orion-', dir=output) as raw:
        stage = Path(raw)/'BobLib'
        shutil.copytree(source/'BobLib', stage)
        stage_records(plan, stage, original)
        artifact = exporter.export_fmu(stage, output, timeout_s=3600, name='OrionFMI', model=text)
    manifest = {
        'schema': 'lhre.fmu.v1', 'fmu_sha256': sha256_file(artifact), 'vehicle_model': fmu_vehicle,
        'boblib_sha': BOBLIB_SHA, 'bobsim_sha': git_sha(bobsim_root),
        'vehicle_sha256': sha256_file(vehicle_path),
        'model_sha256': hashlib.sha256(text.encode()).hexdigest(),
        'record_sha256': hashlib.sha256(plan.contents[0][1].encode()).hexdigest(),
        'tires': {str(path.relative_to(vehicle_path.parent)): sha256_file(path)
                  for path in sorted((vehicle_path.parent/'tires').glob('*.tir'))},
    }
    (output/'provenance.json').write_text(json.dumps(manifest, indent=2)+'\n')
    print(f'Built {artifact}; provenance.json records the car and upstream commits', flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--source', type=Path, default=Path('out/fmu/boblib-source'))
    parser.add_argument('--vehicle', choices=VEHICLES, default='assembled')
    args = parser.parse_args()
    repo = Path(__file__).resolve().parents[2]
    build(args.source.resolve(), repo/'simulation/out'/FOLDERS[args.vehicle], repo/'vehicle/vehicle.yml',
          repo/'simulation/bobsim', args.vehicle)
