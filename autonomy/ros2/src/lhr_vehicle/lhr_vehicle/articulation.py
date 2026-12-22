"""
Where each of Orion's moving parts is, given the plant's joint values.

Pure Python, with no ROS or numpy, so the transforms are tested on any
machine and ``vehicle_scene`` is a thin shell around them.

The parts and their geometry come from ``meshes/parts/parts.json``, which
``meshes/build_parts.py`` writes from the CAD exports. Every part has a TF
frame named ``orion_<part>``. At rest each frame sits at the part's origin
with base_link's axes, so the mesh only needs a translation into it:

- ``orion_body``: origin at the rear-axle reference point (rear axle centre
  at wheel-centre height). The plant's roll and pitch turn the body about
  that point and its heave lifts it, which is exactly how the FMU wrapper
  defines them.
- the suspension links (``orion_upper_arm_<corner>`` and so on), parented to
  the body because they hang from the chassis. Each corner is solved as a
  linkage from its spring length, below.
- ``orion_upright_<corner>``: origin at the wheel centre, parented to
  base_link because the uprights and wheels are unsprung. Its pose is the
  body's pose composed with where the linkage puts the upright.
- ``orion_wheel_<corner>``: origin at the wheel centre, parented to its
  upright. It spins about the wheel's own axle, which has the CAD's static
  camber.
- ``orion_driver``: the seated driver, rigid with the body, drawn only when
  asked for.

The corner solve runs in the body's frame at rest, from the damper inwards,
as the FMU's own linkage does with the same hardpoints. The damper length is
the CAD length less the plant's spring travel. That sets the rocker angle
about its bore axis, the rocker sets the pushrod's far end, and the pushrod's
length sets the angle of the arm it rides on (the lower arm at the front,
the upper at the rear). The upright keeps its ball joints' spacing, which
sets the other arm. What is left is the upright's turn about the line
through its ball joints: at the front the FMU's steer angle sets it and the
rack slides to keep the tie rod's length, at the rear the toe link's length
sets it. Pushrods, tie rods and toe links are two-point links, drawn with no
twist about their own axis. The damper's body side stays on the chassis eye
and its shaft side on the rocker eye, so it telescopes; its spring is rigid.

Each kind of part has one function in ``_POSE`` that places it.
"""

from dataclasses import dataclass
import json
import math
from pathlib import Path
from typing import Dict, Mapping, Optional, Tuple

Vec3 = Tuple[float, float, float]
Quat = Tuple[float, float, float, float]

BASE_FRAME = 'base_link'
FRAME_PREFIX = 'orion_'
CORNERS = ('fl', 'fr', 'rl', 'rr')
STEERED = ('fl', 'fr')
PARTS_NAME = 'parts.json'
SCHEMA = 'lhr_vehicle.parts.v1'

# The joint names on /lhr/vehicle/joint_states, which lhr_sim_fmu publishes.
# Heave and travel are metres, the rest radians. Spin is unwrapped and grows
# as the wheel rolls forward; steer is the wheel's heading relative to the
# body, positive to the left. Travel is the spring's shortening since the
# car was at rest; a plant that cannot measure it leaves it out.
JOINTS = (
    'body_heave', 'body_roll', 'body_pitch',
    'steer_fl', 'steer_fr',
    'spin_fl', 'spin_fr', 'spin_rl', 'spin_rr',
    'travel_fl', 'travel_fr', 'travel_rl', 'travel_rr',
)
TRAVEL = tuple(f'travel_{corner}' for corner in CORNERS)

# Parts that hang from the chassis, parented to orion_body. tie_rod and
# toe_link are the steering link at the front and the rear.
LINKS = ('upper_arm', 'lower_arm', 'pushrod', 'rocker', 'damper', 'damper_shaft',
         'tie_rod', 'toe_link')
SPRUNG = LINKS + ('driver',)
# Which joint centre each linkage part's frame sits on at rest.
_LINK_ORIGIN = {
    'upper_arm': 'upper_inboard_fore', 'lower_arm': 'lower_inboard_fore',
    'pushrod': 'pushrod_arm_end', 'rocker': 'rocker_axis_point',
    'damper': 'damper_chassis_end', 'damper_shaft': 'damper_rocker_end',
    'tie_rod': 'steer_link_inboard', 'toe_link': 'steer_link_inboard',
}
# The rack slides across the car.
RACK_AXIS: Vec3 = (0.0, 1.0, 0.0)

IDENTITY: Quat = (0.0, 0.0, 0.0, 1.0)


def quat_axis_angle(axis: Vec3, angle: float) -> Quat:
    """Rotate by ``angle`` radians about ``axis`` (normalized here)."""
    norm = math.sqrt(sum(a * a for a in axis))
    half = angle / 2.0
    s = math.sin(half) / norm
    return (axis[0] * s, axis[1] * s, axis[2] * s, math.cos(half))


def quat_mul(a: Quat, b: Quat) -> Quat:
    """Multiply quaternions (Hamilton product): apply ``b`` first, then ``a``."""
    ax, ay, az, aw = a
    bx, by, bz, bw = b
    return (aw * bx + ax * bw + ay * bz - az * by,
            aw * by - ax * bz + ay * bw + az * bx,
            aw * bz + ax * by - ay * bx + az * bw,
            aw * bw - ax * bx - ay * by - az * bz)


def quat_rotate(q: Quat, v: Vec3) -> Vec3:
    """Rotate a vector by a unit quaternion."""
    x, y, z, w = q
    # v + 2w(q x v) + 2 q x (q x v), the usual expansion.
    cx = y * v[2] - z * v[1]
    cy = z * v[0] - x * v[2]
    cz = x * v[1] - y * v[0]
    return (v[0] + 2.0 * (w * cx + y * cz - z * cy),
            v[1] + 2.0 * (w * cy + z * cx - x * cz),
            v[2] + 2.0 * (w * cz + x * cy - y * cx))


def quat_from_roll_pitch(roll: float, pitch: float) -> Quat:
    """Compose REP-103 roll then pitch, with no yaw: Ry(pitch) Rx(roll)."""
    return quat_mul(quat_axis_angle((0.0, 1.0, 0.0), pitch),
                    quat_axis_angle((1.0, 0.0, 0.0), roll))


def _sub(a: Vec3, b: Vec3) -> Vec3:
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _add(a: Vec3, b: Vec3) -> Vec3:
    return (a[0] + b[0], a[1] + b[1], a[2] + b[2])


def _scale(a: Vec3, k: float) -> Vec3:
    return (a[0] * k, a[1] * k, a[2] * k)


def _dot(a: Vec3, b: Vec3) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _cross(a: Vec3, b: Vec3) -> Vec3:
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _norm(a: Vec3) -> float:
    return math.sqrt(_dot(a, a))


def _unit(a: Vec3) -> Vec3:
    return _scale(a, 1.0 / _norm(a))


def distance(a: Vec3, b: Vec3) -> float:
    """Return the distance between two points."""
    return _norm(_sub(a, b))


def quat_between(u: Vec3, v: Vec3) -> Quat:
    """Return the smallest rotation that turns direction ``u`` onto ``v``."""
    u, v = _unit(u), _unit(v)
    axis = _cross(u, v)
    w = 1.0 + _dot(u, v)
    norm = math.sqrt(_dot(axis, axis) + w * w)
    return (axis[0] / norm, axis[1] / norm, axis[2] / norm, w / norm)


@dataclass(frozen=True)
class Transform:
    """A child frame's pose in its parent: rotate, then translate."""

    translation: Vec3 = (0.0, 0.0, 0.0)
    rotation: Quat = IDENTITY

    def apply(self, point: Vec3) -> Vec3:
        """Map a point from the child frame into the parent frame."""
        return _add(quat_rotate(self.rotation, point), self.translation)

    def then(self, child: 'Transform') -> 'Transform':
        """Compose: ``child`` is a pose in this transform's child frame."""
        return Transform(self.apply(child.translation),
                         quat_mul(self.rotation, child.rotation))


def about_point(rotation: Quat, point: Vec3) -> Transform:
    """Rotate about ``point`` rather than the origin: T(p) R T(-p)."""
    return Transform(_sub(point, quat_rotate(rotation, point)), rotation)


def link_motion(rest_a: Vec3, rest_b: Vec3, a: Vec3, b: Vec3) -> Transform:
    """Move a two-point link from ``rest_a``-``rest_b`` to ``a``-``b``, with no twist."""
    rotation = quat_between(_sub(rest_b, rest_a), _sub(b, a))
    return Transform(_sub(a, quat_rotate(rotation, rest_a)), rotation)


def angle_to_distance(point: Vec3, axis_point: Vec3, axis: Vec3,
                      target: Vec3, length: float) -> float:
    """
    Turn ``point`` about an axis until it is ``length`` from ``target``.

    Return the angle in radians, the root nearer zero. The squared distance
    is a sinusoid in the angle, so this is closed form: from the rest pose,
    zero is a root at the rest length. An unreachable length clamps to the
    nearest reachable one rather than failing a frame.
    """
    a = _unit(axis)
    r = _sub(point, axis_point)
    along = _scale(a, _dot(r, a))
    across = _sub(r, along)
    w = _sub(target, axis_point)
    p = _dot(across, w)
    q = _dot(_cross(a, across), w)
    h = (_dot(r, r) + _dot(w, w) - 2.0 * _dot(along, w) - length * length) / 2.0
    amplitude = math.hypot(p, q)
    phase = math.atan2(q, p)
    spread = math.acos(max(-1.0, min(1.0, h / amplitude)))

    def wrap(angle):
        return math.atan2(math.sin(angle), math.cos(angle))

    return min((wrap(phase + spread), wrap(phase - spread)), key=abs)


def _turn(axis_point: Vec3, axis: Vec3, angle: float) -> Transform:
    return about_point(quat_axis_angle(axis, angle), axis_point)


@dataclass(frozen=True)
class Corner:
    """One corner's geometry in base_link with the body at rest, from the manifest."""

    name: str
    wheel_center: Vec3
    axle: Vec3
    steer_lower: Vec3
    steer_upper: Vec3
    joints: Mapping[str, Vec3]   # linkage joint centres, parts.json's names less _m
    rocker_axis: Vec3
    rod_arm: str                 # the arm the pushrod rides on: 'upper' or 'lower'

    @property
    def steer_axis(self) -> Vec3:
        """Return the unit vector up the steer axis, lower ball joint to upper."""
        return _unit(_sub(self.steer_upper, self.steer_lower))

    def arm_axis(self, arm: str) -> Tuple[Vec3, Vec3]:
        """Return the point and unit direction of an arm's inboard pivot axis."""
        fore = self.joints[f'{arm}_inboard_fore']
        return fore, _unit(_sub(self.joints[f'{arm}_inboard_aft'], fore))

    @property
    def damper_length(self) -> float:
        """Return the damper's eye-to-eye length at rest."""
        return distance(self.joints['damper_chassis_end'], self.joints['damper_rocker_end'])


@dataclass(frozen=True)
class Part:
    """One mesh, its frame and where its rest origin sits."""

    name: str
    kind: str
    corner: Optional[str]
    file: Path
    sha256: str
    origin: Vec3            # rest origin of the part's frame, in base_link
    mesh_offset: Vec3       # translation from the mesh's CAD coordinates into its frame
    optional: bool = False  # drawn only when asked for (the driver)

    @property
    def frame(self) -> str:
        return FRAME_PREFIX + self.name

    @property
    def parent(self) -> str:
        if self.kind == 'wheel':
            return FRAME_PREFIX + 'upright_' + self.corner
        if self.kind in SPRUNG:
            return FRAME_PREFIX + 'body'
        return BASE_FRAME


@dataclass(frozen=True)
class Parts:
    """Everything the scene needs: parts, corners and the CAD-to-base_link shift."""

    parts: Tuple[Part, ...]
    corners: Dict[str, Corner]
    cad_to_base_link_x: float   # add to a CAD x to get base_link x
    body_pivot: Vec3            # rear-axle reference point, base_link


def _source_tree_parts() -> Path:
    return Path(__file__).resolve().parents[1] / 'meshes' / 'parts' / PARTS_NAME


def parts_path() -> Path:
    """Locate parts.json: the installed copy, else the source tree's."""
    candidates = []
    try:
        from ament_index_python.packages import (
            PackageNotFoundError, get_package_share_directory)
    except ImportError:
        pass
    else:
        try:
            candidates.append(Path(get_package_share_directory('lhr_vehicle'))
                              / 'meshes' / 'parts' / PARTS_NAME)
        except PackageNotFoundError:
            pass
    candidates.append(_source_tree_parts())
    for candidate in candidates:
        if candidate.exists():
            return candidate
    raise FileNotFoundError(f'{PARTS_NAME} not found; looked in: '
                            + ', '.join(str(c) for c in candidates))


def load_parts(path: Optional[Path] = None) -> Parts:
    """Read the parts manifest and move its CAD coordinates into base_link."""
    path = Path(path) if path is not None else parts_path()
    raw = json.loads(path.read_text())
    if raw.get('schema') != SCHEMA:
        raise ValueError(f'{path}: schema {raw.get("schema")!r}, expected {SCHEMA!r}')
    # base_link is the rear axle on the ground; the CAD origin is the front axle.
    shift = -float(raw['rear_axle_x_m'])

    def to_base(p) -> Vec3:
        return (float(p[0]) + shift, float(p[1]), float(p[2]))

    corners = {}
    for name in CORNERS:
        c = raw['corners'][name]
        link = c['linkage']
        corners[name] = Corner(
            name=name, wheel_center=to_base(c['wheel_center_m']),
            axle=tuple(float(v) for v in c['axle']),
            steer_lower=to_base(c['steer_axis_m']['lower']),
            steer_upper=to_base(c['steer_axis_m']['upper']),
            joints={key[:-2]: to_base(value) for key, value in link.items()
                    if key.endswith('_m')},
            rocker_axis=_unit(tuple(float(v) for v in link['rocker_axis'])),
            rod_arm=link['rod_arm'])
    rear = corners['rl'].wheel_center[2]
    pivot = (0.0, 0.0, rear)
    parts = []
    for p in raw['parts']:
        kind, corner = p['kind'], p.get('corner')
        if kind not in _POSE:
            raise ValueError(f'{path}: part {p["name"]} has unknown kind {kind!r}')
        if kind in ('body', 'driver'):
            origin = pivot
        elif kind in _LINK_ORIGIN:
            origin = corners[corner].joints[_LINK_ORIGIN[kind]]
        else:
            origin = corners[corner].wheel_center
        parts.append(Part(name=p['name'], kind=kind, corner=corner,
                          file=path.parent / p['file'], sha256=p['sha256'], origin=origin,
                          mesh_offset=(shift - origin[0], -origin[1], -origin[2]),
                          optional=bool(p.get('optional', False))))
    return Parts(tuple(parts), corners, shift, pivot)


def _heading(rotation: Quat) -> float:
    forward = quat_rotate(rotation, (1.0, 0.0, 0.0))
    return math.atan2(forward[1], forward[0])


def solve_corner(corner: Corner, travel: float,
                 heading: Optional[float] = None) -> Dict[str, Transform]:
    """
    Solve one corner's linkage, with the body at rest.

    ``travel`` is the spring's shortening since rest, so the damper is that
    much shorter than in the CAD. ``heading`` is the FMU's steer angle for a
    steered corner. Return a rigid motion per part kind that maps a point's
    rest position (base_link, body at rest) to where the linkage puts it;
    the steering link is under ``'steer_link'``.
    """
    j = corner.joints
    # Damper length sets the rocker angle about its bore.
    rocker = _turn(j['rocker_axis_point'], corner.rocker_axis,
                   angle_to_distance(j['damper_rocker_end'], j['rocker_axis_point'],
                                     corner.rocker_axis, j['damper_chassis_end'],
                                     corner.damper_length - travel))
    rod_top = rocker.apply(j['pushrod_rocker_end'])
    # The pushrod's length sets the arm it rides on.
    driven = corner.rod_arm
    other = 'lower' if driven == 'upper' else 'upper'
    point, axis = corner.arm_axis(driven)
    arms = {driven: _turn(point, axis, angle_to_distance(
        j['pushrod_arm_end'], point, axis, rod_top,
        distance(j['pushrod_arm_end'], j['pushrod_rocker_end'])))}
    joint = arms[driven].apply(j[f'{driven}_outboard'])
    # The upright keeps its ball joints' spacing, which sets the other arm.
    point, axis = corner.arm_axis(other)
    arms[other] = _turn(point, axis, angle_to_distance(
        j[f'{other}_outboard'], point, axis, joint,
        distance(j['upper_outboard'], j['lower_outboard'])))
    lower = arms['lower'].apply(j['lower_outboard'])
    upper = arms['upper'].apply(j['upper_outboard'])
    # Carry the upright onto its ball joints, then turn it about them.
    swing = quat_between(_sub(j['upper_outboard'], j['lower_outboard']), _sub(upper, lower))
    carried = Transform(_sub(lower, quat_rotate(swing, j['lower_outboard'])), swing)
    kingpin = _sub(upper, lower)
    inboard = j['steer_link_inboard']
    link_length = distance(inboard, j['steer_link_outboard'])
    if heading is None:
        turn = angle_to_distance(carried.apply(j['steer_link_outboard']), lower, kingpin,
                                 inboard, link_length)
    else:
        # Newton on the wheel's heading, the FMU's steer angle.
        turn, step = heading - _heading(swing), 1e-6

        def error(angle):
            return _heading(quat_mul(quat_axis_angle(kingpin, angle), swing)) - heading

        for _ in range(10):
            miss = error(turn)
            if abs(miss) < 1e-12:
                break
            turn -= miss * 2.0 * step / (error(turn + step) - error(turn - step))
    upright = _turn(lower, kingpin, turn).then(carried)
    outboard = upright.apply(j['steer_link_outboard'])
    if heading is not None:
        # The rack slides to keep the tie rod's length: the root nearer rest.
        reach = _sub(outboard, inboard)
        b = _dot(reach, RACK_AXIS)
        disc = math.sqrt(max(0.0, b * b - (_dot(reach, reach) - link_length ** 2)))
        inboard = _add(inboard, _scale(RACK_AXIS, min((b - disc, b + disc), key=abs)))
    rod_bottom = arms[driven].apply(j['pushrod_arm_end'])
    eye = rocker.apply(j['damper_rocker_end'])
    damper = link_motion(j['damper_chassis_end'], j['damper_rocker_end'],
                         j['damper_chassis_end'], eye)
    return {
        'upright': upright,
        'upper_arm': arms['upper'],
        'lower_arm': arms['lower'],
        'rocker': rocker,
        'pushrod': link_motion(j['pushrod_arm_end'], j['pushrod_rocker_end'],
                               rod_bottom, rod_top),
        'steer_link': link_motion(j['steer_link_inboard'], j['steer_link_outboard'],
                                  inboard, outboard),
        'damper': damper,
        # The shaft rides the same axis, on the rocker eye.
        'damper_shaft': Transform(_sub(eye, quat_rotate(damper.rotation,
                                                        j['damper_rocker_end'])),
                                  damper.rotation),
    }


def body_pose(parts: Parts, joints: Mapping[str, float]) -> Transform:
    """base_link to orion_body: roll and pitch about the pivot, then heave."""
    px, py, pz = parts.body_pivot
    return Transform((px, py, pz + joints['body_heave']),
                     quat_from_roll_pitch(joints['body_roll'], joints['body_pitch']))


def _in_body(parts: Parts, motion: Transform, origin: Vec3) -> Transform:
    """Return a part frame's pose in orion_body from its linkage motion."""
    return Transform(_sub(motion.apply(origin), parts.body_pivot), motion.rotation)


def travel_for_rest_height(parts: Parts, corner: Corner, body: Transform,
                           heading: Optional[float] = None) -> float:
    """
    Return the spring travel that keeps the wheel centre at its design height.

    For a plant that does not report travel: the body's roll, pitch and heave
    then move the suspension instead of lifting the wheel off the road, as if
    the tyre did not deflect. Secant steps on the wheel centre's height.
    """
    def miss(travel):
        motion = solve_corner(corner, travel, heading)['upright']
        return (body.apply(_sub(motion.apply(corner.wheel_center), parts.body_pivot))[2]
                - corner.wheel_center[2])

    t0, t1 = 0.0, 0.01
    f0, f1 = miss(t0), miss(t1)
    for _ in range(12):
        if abs(f1) < 1e-9 or f1 == f0:
            break
        t0, t1, f0 = t1, t1 - f1 * (t1 - t0) / (f1 - f0), f1
        f1 = miss(t1)
    return t1


def solve_corners(parts: Parts, joints: Mapping[str, float], travel_known: bool = True):
    """Return each corner's linkage motions for one joint sample."""
    body = body_pose(parts, joints)
    solved = {}
    for name, corner in parts.corners.items():
        heading = joints['steer_' + name] if name in STEERED else None
        travel = (joints['travel_' + name] if travel_known
                  else travel_for_rest_height(parts, corner, body, heading))
        solved[name] = solve_corner(corner, travel, heading)
    return body, solved


def upright_pose(parts: Parts, part: Part, body: Transform, solved) -> Transform:
    """base_link to orion_upright_<corner>: the body's pose, then the linkage's."""
    return body.then(_in_body(parts, solved[part.corner]['upright'], part.origin))


def wheel_pose(corner: Corner, joints: Mapping[str, float]) -> Transform:
    """orion_upright_<corner> to orion_wheel_<corner>: spin about the axle."""
    return Transform((0.0, 0.0, 0.0),
                     quat_axis_angle(corner.axle, joints['spin_' + corner.name]))


def _link_pose(parts, part, joints, body, solved):
    key = 'steer_link' if part.kind in ('tie_rod', 'toe_link') else part.kind
    return _in_body(parts, solved[part.corner][key], part.origin)


_POSE = {
    'body': lambda parts, part, joints, body, solved: body,
    'upright': lambda parts, part, joints, body, solved: upright_pose(
        parts, part, body, solved),
    'wheel': lambda parts, part, joints, body, solved: wheel_pose(
        parts.corners[part.corner], joints),
    'driver': lambda parts, part, joints, body, solved: Transform(),
    **{kind: _link_pose for kind in LINKS},
}


def joint_values(names, positions) -> Dict[str, float]:
    """
    Read a JointState's names and positions into every joint, zero if absent.

    An older plant that publishes fewer joints still moves what it has. A
    value that is not finite raises, so one bad sample is dropped rather than
    drawn.
    """
    joints = dict.fromkeys(JOINTS, 0.0)
    for name, value in zip(names, positions):
        if name in joints:
            if not math.isfinite(value):
                raise ValueError(f'joint {name} is {value}')
            joints[name] = float(value)
    return joints


def frame_poses(parts: Parts, joints: Mapping[str, float], travel_known: bool = True,
                include_optional: bool = False):
    """
    Return (parent, child, Transform) for every part frame.

    Without ``travel_known`` the spring travel is derived from the body's
    motion (``travel_for_rest_height``). Optional parts (the driver) are left
    out unless ``include_optional``.
    """
    body, solved = solve_corners(parts, joints, travel_known)
    return [(part.parent, part.frame, _POSE[part.kind](parts, part, joints, body, solved))
            for part in parts.parts if include_optional or not part.optional]
