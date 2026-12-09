"""
Where Orion's sprung body is, as a full pose, free of ROS.

The plant's odometry and ``base_link`` stay planar: x, y and yaw on the
ground, which is what the estimator, planner and controller work in. The
sensors are bolted to the sprung body, which rolls and pitches about the
rear-axle reference point and heaves (the FMU outputs in #458). The body
frame here is ``base_link`` carried by the body: at rest the two
coincide, so every mount in ``vehicle.yaml``, which is given in
``base_link`` at design ride height, is also the mount in the body frame.
Gazebo's sensor rig and the Mid-360 caster are placed with this pose.
"""

from lhr_vehicle.articulation import (
    about_point, quat_axis_angle, quat_from_roll_pitch, Transform)

# The outputs #458 added. roll is in every artifact; a rig that rolled but
# never pitched or heaved would be half a body, so the rig moves only when
# the artifact has both of these and stays planar otherwise.
BODY_OUTPUTS = ('pitch', 'heave')


def body_in_base(roll: float, pitch: float, heave: float, pivot_z: float) -> Transform:
    """
    Return the body frame in ``base_link``.

    Roll and pitch turn the body about the rear-axle reference point,
    ``pivot_z`` above the rear-axle centre on the ground, and heave lifts
    it, the way the FMU wrapper defines them. Positive pitch is nose down
    (REP-103).
    """
    rotation = quat_from_roll_pitch(roll, pitch)
    x, y, z = about_point(rotation, (0.0, 0.0, pivot_z)).translation
    return Transform((x, y, z + heave), rotation)


def body_pose(x: float, y: float, yaw: float, roll: float, pitch: float,
              heave: float, pivot_z: float) -> Transform:
    """Return the body frame in ``map``: the planar pose, then the body's motion."""
    planar = Transform((x, y, 0.0), quat_axis_angle((0.0, 0.0, 1.0), yaw))
    return planar.then(body_in_base(roll, pitch, heave, pivot_z))


def body_motion(joints, outputs, enabled=True):
    """
    Return the (roll, pitch, heave) to move the body frame by.

    ``joints`` maps the viewer's joint names to this step's values, the
    same ones Foxglove draws: heave is measured from the car at rest.
    ``outputs`` names the artifact's viewer outputs. Without #458's pitch
    and heave, or with the motion turned off, the rig stays planar.
    """
    if not enabled or not all(name in outputs for name in BODY_OUTPUTS):
        return 0.0, 0.0, 0.0
    return joints['body_roll'], joints['body_pitch'], joints['body_heave']
