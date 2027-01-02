"""What the FMU is made of: BobLib, OpenModelica, a wrapper and the car's record.

`FmuPlant` in `lhr_sim_fmu` loads this file when it starts, so import only the
standard library here.
"""

import hashlib


BOBLIB_SHA = '9568ab8b695d087307cc00e3fdf9fe345ef9d5fe'
OPENMODELICA = 'OpenModelica 1.27.1'  # in BobSim's image, and the name that it writes in the FMU
VEHICLES = {'assembled': 'VehicleFMI', 'lite': 'VehicleFMICompact'}


def identity(plan, vehicle='assembled'):
    """Name what a build of this plan puts in the FMU. FMUs with the same names are the same model.

    The record holds every number that the FMU takes from vehicle.yml, the tires and the dampers. The
    other files that BobSim generates are for VehicleSim and FourPostSim, and VehicleFMI does not use them.
    """
    (_, record), *_ = plan.contents
    text = model_text(plan.result.record_name, plan.front_brake_bias, vehicle)
    return {'boblib_sha': BOBLIB_SHA,
            'model_sha256': hashlib.sha256(text.encode()).hexdigest(),
            'record_sha256': hashlib.sha256(record.encode()).hexdigest()}


def model_text(record, front_brake_bias, vehicle='assembled'):
    if vehicle not in VEHICLES:
        raise ValueError(f'This checkout has no {vehicle} vehicle model, only {" and ".join(VEHICLES)}. '
                         'Rebuild the FMU with make -C simulation fmu or fmu-legacy')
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
