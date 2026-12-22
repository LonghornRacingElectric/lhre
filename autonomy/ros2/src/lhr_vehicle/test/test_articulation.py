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
    about_point, angle_to_distance, BASE_FRAME, CORNERS, frame_poses, joint_values, JOINTS,
    load_parts, quat_axis_angle, quat_between, quat_rotate, SPRUNG, Transform)
import pytest

TOL = 1e-9


@pytest.fixture(scope='module')
def parts():
    return load_parts()


def _rest():
    return dict.fromkeys(JOINTS, 0.0)


def _poses(parts, travel_known=True, include_optional=False, **joints):
    return {child: (parent, tf) for parent, child, tf in frame_poses(
        parts, {**_rest(), **joints}, travel_known, include_optional)}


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


def _cad(parts, point):
    """Return a base_link rest point in CAD coordinates."""
    return (point[0] - parts.cad_to_base_link_x, point[1], point[2])


def test_every_joint_at_zero_draws_the_cad_assembly_unmoved(parts):
    """The rest pose is the CAD shifted one wheelbase back, nothing else."""
    poses = _poses(parts, include_optional=True)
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
    assert set(poses) == {p.frame for p in parts.parts if not p.optional}
    for corner in CORNERS:
        assert poses[f'orion_wheel_{corner}'][0] == f'orion_upright_{corner}'
        assert poses[f'orion_upright_{corner}'][0] == BASE_FRAME
    assert poses['orion_body'][0] == BASE_FRAME
    # The links hang from the chassis.
    for part in parts.parts:
        if part.kind in SPRUNG and not part.optional:
            assert poses[part.frame][0] == 'orion_body', part.name
    steer = {p.name for p in parts.parts if p.kind in ('tie_rod', 'toe_link')}
    assert steer == {'tie_rod_fl', 'tie_rod_fr', 'toe_link_rl', 'toe_link_rr'}


def test_the_driver_is_drawn_only_when_asked_for_and_rides_with_the_body(parts):
    """Whether the car runs with someone in the seat is open (#449)."""
    (driver,) = [p for p in parts.parts if p.optional]
    assert driver.kind == 'driver' and driver.frame not in _poses(parts)
    poses = _poses(parts, include_optional=True, body_roll=0.03, body_heave=-0.01)
    assert poses[driver.frame] == ('orion_body', Transform())
    head = (-0.9, 0.0, 1.1)
    assert _close(_cad_to_base(parts, 'driver', head, poses),
                  _cad_to_base(parts, 'body', head, poses))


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


# The suspension. Every check maps CAD points through the published frames,
# as the viewer does, so it covers the solve and the frames together.
GRID = [{'travel': t, 'steer': s, 'roll': r} for t in (-0.02, 0.0, 0.015)
        for s in (0.0, 0.3) for r in (0.0, 0.025)]


def _corner_poses(parts, corner, travel, steer, roll):
    joints = {f'travel_{c}': travel for c in CORNERS}
    if corner in ('fl', 'fr'):
        joints[f'steer_{corner}'] = steer
    return _poses(parts, body_roll=roll, body_pitch=-0.6 * roll, body_heave=-0.2 * roll,
                  **joints)


def _via(parts, poses, part, point):
    return _cad_to_base(parts, part, _cad(parts, point), poses)


def _steer_link(corner):
    return ('tie_rod_' if corner in ('fl', 'fr') else 'toe_link_') + corner


@pytest.mark.parametrize('corner', CORNERS)
@pytest.mark.parametrize('case', GRID)
def test_arm_ends_stay_on_the_upright_ball_joints(parts, corner, case):
    poses = _corner_poses(parts, corner, **case)
    j = parts.corners[corner].joints
    for arm in ('upper', 'lower'):
        assert _close(_via(parts, poses, f'{arm}_arm_{corner}', j[f'{arm}_outboard']),
                      _via(parts, poses, f'upright_{corner}', j[f'{arm}_outboard']))


@pytest.mark.parametrize('corner', CORNERS)
@pytest.mark.parametrize('case', GRID)
def test_links_keep_their_length_and_their_ends(parts, corner, case):
    """A two-point link's ends sit on what they join, at the CAD length."""
    poses = _corner_poses(parts, corner, **case)
    c = parts.corners[corner]
    j = c.joints
    rod = f'{c.rod_arm}_arm_{corner}'
    bottom = _via(parts, poses, f'pushrod_{corner}', j['pushrod_arm_end'])
    top = _via(parts, poses, f'pushrod_{corner}', j['pushrod_rocker_end'])
    assert _close(bottom, _via(parts, poses, rod, j['pushrod_arm_end']))
    assert _close(top, _via(parts, poses, f'rocker_{corner}', j['pushrod_rocker_end']))
    assert math.dist(bottom, top) == pytest.approx(
        math.dist(j['pushrod_arm_end'], j['pushrod_rocker_end']), abs=TOL)
    link = _steer_link(corner)
    inboard = _via(parts, poses, link, j['steer_link_inboard'])
    outboard = _via(parts, poses, link, j['steer_link_outboard'])
    assert _close(outboard, _via(parts, poses, f'upright_{corner}', j['steer_link_outboard']))
    assert math.dist(inboard, outboard) == pytest.approx(
        math.dist(j['steer_link_inboard'], j['steer_link_outboard']), abs=TOL)
    # In the body's frame the rack only slides across; a toe link's end stays put.
    parent, link_pose = poses[f'orion_{link}']
    assert parent == 'orion_body'
    rest = tuple(a - b for a, b in zip(j['steer_link_inboard'], parts.body_pivot))
    moved = link_pose.apply((0.0, 0.0, 0.0))
    assert moved[0] == pytest.approx(rest[0], abs=TOL)
    assert moved[2] == pytest.approx(rest[2], abs=TOL)
    if corner in ('rl', 'rr') or case['steer'] == 0.0 and case['travel'] == 0.0:
        assert moved[1] == pytest.approx(rest[1], abs=TOL)
    # The upright is rigid: the ball joints keep their spacing.
    assert math.dist(_via(parts, poses, f'upright_{corner}', j['upper_outboard']),
                     _via(parts, poses, f'upright_{corner}', j['lower_outboard'])) == \
        pytest.approx(math.dist(j['upper_outboard'], j['lower_outboard']), abs=TOL)


@pytest.mark.parametrize('corner', CORNERS)
@pytest.mark.parametrize('case', GRID)
def test_pivots_stay_on_the_chassis(parts, corner, case):
    """Arms turn about their inboard axes and the rocker about its bore."""
    poses = _corner_poses(parts, corner, **case)
    c = parts.corners[corner]
    j = c.joints
    pinned = [(f'{arm}_arm_{corner}', j[f'{arm}_inboard_{end}'])
              for arm in ('upper', 'lower') for end in ('fore', 'aft')]
    bore = tuple(p + 0.04 * a for p, a in zip(j['rocker_axis_point'], c.rocker_axis))
    pinned += [(f'rocker_{corner}', j['rocker_axis_point']), (f'rocker_{corner}', bore),
               (f'damper_{corner}', j['damper_chassis_end'])]
    for part, point in pinned:
        assert _close(_via(parts, poses, part, point), _via(parts, poses, 'body', point))


@pytest.mark.parametrize('corner', CORNERS)
@pytest.mark.parametrize('travel', (-0.02, 0.0, 0.01, 0.025))
def test_the_damper_telescopes_by_exactly_the_spring_travel(parts, corner, travel):
    """Travel is the spring's shortening: the drawn damper is that much shorter."""
    poses = _corner_poses(parts, corner, travel, 0.0, 0.0)
    c = parts.corners[corner]
    j = c.joints
    chassis = _via(parts, poses, f'damper_{corner}', j['damper_chassis_end'])
    eye = _via(parts, poses, f'damper_shaft_{corner}', j['damper_rocker_end'])
    assert _close(eye, _via(parts, poses, f'rocker_{corner}', j['damper_rocker_end']))
    assert math.dist(chassis, eye) == pytest.approx(c.damper_length - travel, abs=TOL)
    # Body and shaft stay on one axis.
    _, body = poses[f'orion_damper_{corner}']
    _, shaft = poses[f'orion_damper_shaft_{corner}']
    assert body.rotation == shaft.rotation


@pytest.mark.parametrize('corner', CORNERS)
def test_bump_lifts_the_wheel_against_the_body(parts, corner):
    """Positive travel is bump; the wheel rises about as far as the spring shortens."""
    c = parts.corners[corner]
    centre = _cad(parts, c.wheel_center)
    rise = []
    for travel in (0.01, -0.01):
        poses = _corner_poses(parts, corner, travel, 0.0, 0.0)
        rise.append(_cad_to_base(parts, f'wheel_{corner}', centre, poses)[2]
                    - c.wheel_center[2])
    # Front about 1 to 1, rear about 1.3 to 1 at the wheel, from the CAD's rockers.
    for r, sign in zip(rise, (1, -1)):
        assert 0.8 * 0.01 < sign * r < 1.5 * 0.01, rise


def test_rear_uprights_ignore_steering(parts):
    rest = _poses(parts, body_roll=0.02, travel_rl=0.01)
    moved = _poses(parts, body_roll=0.02, travel_rl=0.01, steer_fl=0.4, steer_fr=0.4)
    for corner in ('rl', 'rr'):
        assert moved[f'orion_upright_{corner}'] == rest[f'orion_upright_{corner}']


def test_with_the_springs_still_the_corners_ride_with_the_body(parts):
    """No travel means no suspension motion: the whole car moves as one."""
    rest = _poses(parts)
    moved = _poses(parts, body_roll=0.032, body_pitch=0.025, body_heave=-0.013)
    for frame, (parent, pose) in rest.items():
        if parent == 'orion_body':
            assert _close(moved[frame][1].translation, pose.translation)
            assert _close(moved[frame][1].rotation, pose.rotation)
    for corner in CORNERS:
        centre = _cad(parts, parts.corners[corner].wheel_center)
        assert _close(_cad_to_base(parts, f'wheel_{corner}', centre, moved),
                      _cad_to_base(parts, 'body', centre, moved))


def test_without_travel_the_wheels_hold_their_design_height(parts):
    """An FMU with no spring lengths: the suspension takes the body's motion."""
    poses = _poses(parts, travel_known=False, body_roll=0.03, body_pitch=0.02,
                   body_heave=-0.01)
    for corner in CORNERS:
        c = parts.corners[corner]
        centre = _cad_to_base(parts, f'wheel_{corner}', _cad(parts, c.wheel_center), poses)
        assert centre[2] == pytest.approx(c.wheel_center[2], abs=1e-7)
        for arm in ('upper', 'lower'):
            assert _close(_via(parts, poses, f'{arm}_arm_{corner}', c.joints[f'{arm}_outboard']),
                          _via(parts, poses, f'upright_{corner}', c.joints[f'{arm}_outboard']))
    # The left side rose, so its springs extended, and the right compressed.
    left = _poses(parts, travel_known=False, body_roll=0.03)
    corner = parts.corners['fl']
    eye = _via(parts, left, 'damper_shaft_fl', corner.joints['damper_rocker_end'])
    chassis = _via(parts, left, 'damper_fl', corner.joints['damper_chassis_end'])
    assert math.dist(eye, chassis) > corner.damper_length


def test_angle_to_distance_finds_the_root_nearer_rest():
    axis_point, axis = (0.0, 0.0, 0.0), (0.0, 0.0, 1.0)
    point, target = (1.0, 0.0, 0.0), (2.0, 0.0, 0.0)
    assert angle_to_distance(point, axis_point, axis, target, 1.0) == pytest.approx(0.0, abs=1e-7)
    angle = angle_to_distance(point, axis_point, axis, target, 1.2)
    moved = quat_rotate(quat_axis_angle(axis, angle), point)
    assert math.dist(moved, target) == pytest.approx(1.2, abs=1e-12)
    # Two angles reach 1.2; the smaller turn wins.
    assert abs(angle) < math.pi / 2
    # Out of reach clamps to the nearest reachable pose rather than failing.
    assert angle_to_distance(point, axis_point, axis, target, 0.5) == pytest.approx(0.0, abs=1e-7)


def test_quat_between_turns_one_direction_onto_another():
    for u, v in (((1.0, 0.0, 0.0), (0.0, 1.0, 0.0)), ((0.2, -0.3, 0.9), (0.5, 0.5, 0.1))):
        moved = quat_rotate(quat_between(u, v), u)
        norm = math.sqrt(sum(c * c for c in v)) / math.sqrt(sum(c * c for c in u))
        assert _close(moved, tuple(c / norm for c in v), 1e-12)
