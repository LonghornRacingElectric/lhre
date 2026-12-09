"""Where the body frame the sensors ride on sits, from the FMU's planar pose and body motion."""

import math

from lhr_sim_fmu.body_pose import body_in_base, body_motion, body_pose
from lhr_vehicle.articulation import JOINTS, quat_rotate
import pytest

PIVOT = .2045  # vehicle.yaml wheel radius: the rear-axle reference height
LIDAR = (.609, 0., 1.06)  # vehicle.yaml's Mid-360 mount, in base_link
PITCH = math.radians(1.46)  # the 12/7 probe's braking pitch (#458)


def _point(pose, point):
    return pose.apply(point)


def _euler(q):
    """Decompose as lhr_lidar_sim's caster does: REP-103 yaw, then pitch, then roll."""
    x, y, z, w = q
    roll = math.atan2(2. * (w * x + y * z), 1. - 2. * (x * x + y * y))
    pitch = math.asin(max(-1., min(1., 2. * (w * y - z * x))))
    yaw = math.atan2(2. * (w * z + x * y), 1. - 2. * (y * y + z * z))
    return roll, pitch, yaw


def test_with_no_body_motion_the_pose_is_the_planar_odometry():
    pose = body_pose(3., -2., 1.2, 0., 0., 0., PIVOT)
    assert pose.translation == pytest.approx((3., -2., 0.))
    assert _euler(pose.rotation) == pytest.approx((0., 0., 1.2))
    assert _point(pose, LIDAR) == pytest.approx(
        (3. + .609 * math.cos(1.2), -2. + .609 * math.sin(1.2), 1.06))


def test_the_rear_axle_reference_point_stays_put_as_the_body_turns():
    body = body_in_base(.03, PITCH, 0., PIVOT)
    assert _point(body, (0., 0., PIVOT)) == pytest.approx((0., 0., PIVOT))


def test_braking_pitch_drops_the_nose_and_tips_the_sensor_down_by_the_same_angle():
    body = body_in_base(0., PITCH, 0., PIVOT)
    x, y, z = _point(body, LIDAR)
    # Nose down about the pivot: a point ahead drops, a point above moves forward.
    assert z == pytest.approx(PIVOT + (1.06 - PIVOT) * math.cos(PITCH) - .609 * math.sin(PITCH))
    assert x == pytest.approx(.609 * math.cos(PITCH) + (1.06 - PIVOT) * math.sin(PITCH))
    assert z < 1.06 and x > .609 and y == 0.
    forward = quat_rotate(body.rotation, (1., 0., 0.))
    assert math.atan2(-forward[2], forward[0]) == pytest.approx(PITCH)


def test_positive_roll_lifts_the_left_side():
    body = body_in_base(.02, 0., 0., PIVOT)
    assert _point(body, (0., .6, PIVOT))[2] > PIVOT
    assert _point(body, (0., -.6, PIVOT))[2] < PIVOT


def test_heave_lifts_the_whole_body_straight_up_whatever_the_heading():
    for yaw in (0., 1., -2.5):
        flat = body_pose(1., 2., yaw, 0., 0., 0., PIVOT)
        lifted = body_pose(1., 2., yaw, 0., 0., .024, PIVOT)
        assert _point(lifted, LIDAR) == pytest.approx(
            tuple(a + b for a, b in zip(_point(flat, LIDAR), (0., 0., .024))))


def test_roll_and_pitch_turn_the_body_in_its_own_heading_not_the_map():
    # Heading +y: braking pitch must tip the sensor's forward axis down along +y,
    # and roll must tilt about that same axis, not about map x.
    pose = body_pose(0., 0., math.pi / 2, .02, PITCH, 0., PIVOT)
    forward = quat_rotate(pose.rotation, (1., 0., 0.))
    assert forward[0] == pytest.approx(0., abs=1e-12)
    assert math.atan2(-forward[2], forward[1]) == pytest.approx(PITCH)
    left = quat_rotate(pose.rotation, (0., 1., 0.))
    assert left[2] == pytest.approx(math.sin(.02) * math.cos(PITCH))
    assert left[0] < 0.  # base_link's left is map -x at this heading


def test_the_caster_recovers_roll_pitch_and_yaw_from_the_published_rotation():
    pose = body_pose(5., 6., -2.1, -.03, PITCH, .01, PIVOT)
    assert _euler(pose.rotation) == pytest.approx((-.03, PITCH, -2.1))


FULL = {'roll': .01, 'pitch': .02, 'heave': .003}
JOINTS_NOW = dict.fromkeys(JOINTS, 0.) | {'body_roll': .011, 'body_pitch': .025,
                                          'body_heave': -.013}


def test_an_artifact_with_pitch_and_heave_moves_the_rig_with_the_viewer_joints():
    assert body_motion(JOINTS_NOW, FULL) == (.011, .025, -.013)


@pytest.mark.parametrize('outputs', [
    {'roll': .01},                     # the 11/29 artifact: roll alone
    {'roll': .01, 'pitch': .02},       # no heave
    {'roll': .01, 'heave': .003},      # no pitch
    {},
])
def test_an_older_artifact_keeps_todays_planar_rig(outputs):
    assert body_motion(JOINTS_NOW, outputs) == (0., 0., 0.)


def test_body_motion_off_keeps_the_rig_planar_on_a_full_artifact():
    assert body_motion(JOINTS_NOW, FULL, enabled=False) == (0., 0., 0.)
