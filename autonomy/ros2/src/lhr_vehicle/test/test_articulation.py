"""
The transforms that move Orion's parts in the viewer.

These are the numbers a reader trusts when they see the body roll or a
wheel steer, and nothing downstream checks them: a sign error draws a
plausible car leaning the wrong way. So each test pins one physical fact
(a point that must not move, a direction a wheel must face, a side that
must rise) rather than a matrix.
"""

import math

from lhr_vehicle import load_vehicle
from lhr_vehicle.articulation import (
    about_point, BASE_FRAME, CORNERS, frame_poses, joint_values, JOINTS, load_parts,
    quat_axis_angle, quat_rotate, steer_rotation, Transform)
import pytest

TOL = 1e-9


@pytest.fixture(scope='module')
def parts():
    return load_parts()


def _rest():
    return dict.fromkeys(JOINTS, 0.0)


def _poses(parts, **joints):
    return {child: (parent, tf) for parent, child, tf in frame_poses(parts, {**_rest(), **joints})}


def _to_base(poses, frame, point):
    """Map a point in ``frame`` into base_link through the parents."""
    while frame != BASE_FRAME:
        parent, tf = poses[frame]
        point = tf.apply(point)
        frame = parent
    return point


def _cad_to_base(parts, part_name, cad_point, poses):
    """Where a CAD-coordinate vertex of a part ends up, as the viewer draws it."""
    part = next(p for p in parts.parts if p.name == part_name)
    local = tuple(c + o for c, o in zip(cad_point, part.mesh_offset))
    return _to_base(poses, part.frame, local)


def _close(a, b, tol=TOL):
    return all(abs(x - y) <= tol for x, y in zip(a, b))


def test_every_joint_at_zero_draws_the_cad_assembly_unmoved(parts):
    """The rest pose is the CAD shifted one wheelbase back, nothing else."""
    poses = _poses(parts)
    for part in parts.parts:
        for cad in ((0.0, 0.0, 0.0), (0.3, -0.2, 0.5), (-1.5494, 0.6, 0.2)):
            moved = _cad_to_base(parts, part.name, cad, poses)
            assert _close(moved, (cad[0] + parts.cad_to_base_link_x, cad[1], cad[2]))


def test_cad_shift_puts_the_rear_axle_on_base_link(parts):
    veh = load_vehicle()
    assert parts.cad_to_base_link_x == pytest.approx(veh.wheelbase_m, abs=1e-3)
    for name in ('rl', 'rr'):
        assert parts.corners[name].wheel_center[0] == pytest.approx(0.0, abs=1e-9)
    for name in ('fl', 'fr'):
        assert parts.corners[name].wheel_center[0] == pytest.approx(veh.wheelbase_m, abs=1e-3)


def test_frames_form_one_tree_under_base_link(parts):
    poses = _poses(parts)
    assert set(poses) == {p.frame for p in parts.parts}
    for corner in CORNERS:
        assert poses[f'orion_wheel_{corner}'][0] == f'orion_upright_{corner}'
        assert poses[f'orion_upright_{corner}'][0] == BASE_FRAME
    assert poses['orion_body'][0] == BASE_FRAME


@pytest.mark.parametrize('corner', CORNERS)
def test_wheel_spins_about_its_own_centre(parts, corner):
    """T(centre) R T(-centre): the centre stays, a tread point turns about it."""
    c = parts.corners[corner]
    cad_centre = (c.wheel_center[0] - parts.cad_to_base_link_x, *c.wheel_center[1:])
    for spin in (0.3, -2.0, 7.0):
        poses = _poses(parts, **{f'spin_{corner}': spin})
        assert _close(_cad_to_base(parts, f'wheel_{corner}', cad_centre, poses), c.wheel_center)
        top = (cad_centre[0], cad_centre[1], cad_centre[2] + 0.2)
        moved = _cad_to_base(parts, f'wheel_{corner}', top, poses)
        radius = math.dist(moved, c.wheel_center)
        assert radius == pytest.approx(0.2, abs=1e-9)


@pytest.mark.parametrize('corner', CORNERS)
def test_positive_spin_rolls_the_wheel_forward(parts, corner):
    """The FMU's hub angle grows rolling forward, so the top must move to +x."""
    c = parts.corners[corner]
    cad_top = (c.wheel_center[0] - parts.cad_to_base_link_x, c.wheel_center[1],
               c.wheel_center[2] + 0.2)
    moved = _cad_to_base(parts, f'wheel_{corner}', cad_top,
                         _poses(parts, **{f'spin_{corner}': math.pi / 2}))
    assert moved[0] - c.wheel_center[0] == pytest.approx(0.2, abs=1e-3)
    assert moved[2] == pytest.approx(c.wheel_center[2], abs=1e-2)


@pytest.mark.parametrize('corner', CORNERS)
def test_spin_turns_about_the_cambered_axle_not_base_link_y(parts, corner):
    """The CAD wheels carry about 1 degree of static camber; spinning keeps it."""
    c = parts.corners[corner]
    assert math.degrees(math.acos(abs(c.axle[1]))) == pytest.approx(1.0, abs=0.05)
    poses = _poses(parts, **{f'spin_{corner}': 1.3})
    _, tf = poses[f'orion_wheel_{corner}']
    assert _close(quat_rotate(tf.rotation, c.axle), c.axle)


def test_a_full_turn_of_spin_draws_the_same_wheel(parts):
    once = _poses(parts, spin_fl=0.4)
    again = _poses(parts, spin_fl=0.4 + 2 * math.pi)
    point = (0.1, 0.6, 0.3)
    assert _close(_cad_to_base(parts, 'wheel_fl', point, once),
                  _cad_to_base(parts, 'wheel_fl', point, again), 1e-9)


@pytest.mark.parametrize('corner', ('fl', 'fr'))
@pytest.mark.parametrize('steer', (0.4, -0.25, 0.05))
def test_steered_wheel_faces_the_fmu_heading(parts, corner, steer):
    """The FMU reports the wheel's heading; the drawn wheel must point there."""
    poses = _poses(parts, **{f'steer_{corner}': steer})
    _, upright = poses[f'orion_upright_{corner}']
    forward = quat_rotate(upright.rotation, (1.0, 0.0, 0.0))
    assert math.atan2(forward[1], forward[0]) == pytest.approx(steer, abs=1e-9)


@pytest.mark.parametrize('corner', ('fl', 'fr'))
def test_steering_turns_about_the_ball_joint_axis(parts, corner):
    """Both ball joints stay put; the wheel centre swings about their line."""
    c = parts.corners[corner]
    poses = _poses(parts, **{f'steer_{corner}': 0.35})
    for joint in (c.steer_lower, c.steer_upper):
        cad = (joint[0] - parts.cad_to_base_link_x, joint[1], joint[2])
        assert _close(_cad_to_base(parts, f'upright_{corner}', cad, poses), joint)
        assert _close(_cad_to_base(parts, f'wheel_{corner}', cad, poses), joint)
    cad_centre = (c.wheel_center[0] - parts.cad_to_base_link_x, *c.wheel_center[1:])
    moved = _cad_to_base(parts, f'wheel_{corner}', cad_centre, poses)
    assert not _close(moved, c.wheel_center, 1e-3), 'scrub radius should move the centre'
    assert math.dist(moved, c.steer_lower) == pytest.approx(
        math.dist(c.wheel_center, c.steer_lower), abs=1e-9)


def test_positive_steer_points_the_front_wheels_left(parts):
    poses = _poses(parts, steer_fl=0.3, steer_fr=0.3)
    for corner in ('fl', 'fr'):
        _, upright = poses[f'orion_upright_{corner}']
        assert quat_rotate(upright.rotation, (1.0, 0.0, 0.0))[1] > 0.2


def test_steer_rotation_is_longer_than_the_heading_on_a_leaning_axis():
    """About a tilted axis, the same heading needs a slightly larger turn."""
    tilt = math.radians(9.0)
    axis = (-math.sin(tilt) * 0.5, -math.sin(tilt) * 0.866, math.cos(tilt))
    angle = steer_rotation(axis, 0.4)
    assert angle > 0.4
    assert angle < 0.4 / math.cos(tilt) + 1e-3
    assert steer_rotation(axis, 0.0) == 0.0
    assert steer_rotation((0.0, 0.0, 1.0), 0.4) == pytest.approx(0.4, abs=1e-12)


def test_rear_uprights_ignore_steering_and_body_motion(parts):
    rest = _poses(parts)
    moved = _poses(parts, steer_fl=0.4, steer_fr=0.4, body_roll=0.03,
                   body_pitch=0.02, body_heave=-0.01, travel_rl=0.02)
    for corner in ('rl', 'rr'):
        assert moved[f'orion_upright_{corner}'] == rest[f'orion_upright_{corner}']


def test_body_motion_moves_the_body_and_nothing_else(parts):
    """The uprights and wheels are unsprung, so they ignore roll, pitch and heave."""
    rest = _poses(parts)
    moved = _poses(parts, body_roll=0.032, body_pitch=0.025, body_heave=-0.013)
    for frame in rest:
        if frame == 'orion_body':
            assert moved[frame] != rest[frame]
        else:
            assert moved[frame] == rest[frame], frame


def test_body_turns_about_the_rear_axle_reference_point(parts):
    """The wrapper's roll and pitch keep that point fixed; heave lifts it."""
    pivot_cad = (parts.body_pivot[0] - parts.cad_to_base_link_x, 0.0, parts.body_pivot[2])
    poses = _poses(parts, body_roll=0.03, body_pitch=-0.02)
    assert _close(_cad_to_base(parts, 'body', pivot_cad, poses), parts.body_pivot)
    poses = _poses(parts, body_roll=0.03, body_pitch=-0.02, body_heave=0.013)
    expected = (parts.body_pivot[0], parts.body_pivot[1], parts.body_pivot[2] + 0.013)
    assert _close(_cad_to_base(parts, 'body', pivot_cad, poses), expected)


def test_body_motion_is_drawn_at_true_scale(parts):
    """1.85 degrees of roll draws as 1.85 degrees: no factor on body motion."""
    roll, pitch = math.radians(1.85), math.radians(1.5)
    _, body = _poses(parts, body_roll=roll, body_pitch=pitch)['orion_body']
    # The wrapper's own definitions: roll = atan2(R32, R33), pitch = -asin(R31).
    forward = quat_rotate(body.rotation, (1.0, 0.0, 0.0))
    left = quat_rotate(body.rotation, (0.0, 1.0, 0.0))
    up = quat_rotate(body.rotation, (0.0, 0.0, 1.0))
    assert math.atan2(left[2], up[2]) == pytest.approx(roll, abs=1e-12)
    assert -math.asin(forward[2]) == pytest.approx(pitch, abs=1e-12)
    _, body = _poses(parts, body_heave=0.013)['orion_body']
    assert body.translation[2] - parts.body_pivot[2] == pytest.approx(0.013, abs=1e-12)


def test_positive_roll_lifts_the_left_side_and_positive_pitch_drops_the_nose(parts):
    """REP-103 signs, which are the FMU's: roll about +x, pitch about +y."""
    poses = _poses(parts, body_roll=0.05)
    left = _cad_to_base(parts, 'body', (-0.7, 0.4, 0.5), poses)
    right = _cad_to_base(parts, 'body', (-0.7, -0.4, 0.5), poses)
    assert left[2] > 0.5 + 0.01 > right[2] + 0.02
    poses = _poses(parts, body_pitch=0.05)
    nose = _cad_to_base(parts, 'body', (0.9, 0.0, 0.3), poses)
    assert nose[2] < 0.3 - 0.05


def test_travel_joints_do_not_move_anything_yet(parts):
    """Published for the suspension links to come; no part uses them today."""
    assert _poses(parts, travel_fl=0.02, travel_rr=-0.01) == _poses(parts)


def test_joint_values_fill_missing_joints_with_zero_and_refuse_nonfinite():
    joints = joint_values(['body_roll', 'spin_fl', 'unrelated'], [0.1, 3.0, 9.0])
    assert joints == {**_rest(), 'body_roll': 0.1, 'spin_fl': 3.0}
    with pytest.raises(ValueError, match='spin_fl'):
        joint_values(['spin_fl'], [float('nan')])
    with pytest.raises(ValueError, match='steer_fr'):
        joint_values(['steer_fr'], [float('inf')])


def test_about_point_keeps_the_point_and_composes_in_order():
    q = quat_axis_angle((0.0, 0.0, 1.0), math.pi / 2)
    tf = about_point(q, (1.0, 0.0, 0.0))
    assert _close(tf.apply((1.0, 0.0, 0.0)), (1.0, 0.0, 0.0))
    assert _close(tf.apply((2.0, 0.0, 0.0)), (1.0, 1.0, 0.0))
    shift = Transform((0.0, 0.0, 1.0))
    assert _close(shift.then(tf).apply((2.0, 0.0, 0.0)), (1.0, 1.0, 1.0))


def test_unknown_part_kind_is_refused(tmp_path, parts):
    import json
    from lhr_vehicle.articulation import parts_path
    raw = json.loads(parts_path().read_text())
    raw['parts'][0]['kind'] = 'aero'
    path = tmp_path / 'parts.json'
    path.write_text(json.dumps(raw))
    with pytest.raises(ValueError, match='unknown kind'):
        load_parts(path)
    raw['schema'] = 'other'
    path.write_text(json.dumps(raw))
    with pytest.raises(ValueError, match='schema'):
        load_parts(path)
