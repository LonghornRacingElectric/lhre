"""
Where each of Orion's moving parts is, given the plant's joint values.

Pure Python, with no ROS or numpy, so the transforms are tested on any
machine and ``vehicle_scene`` is a thin shell around them.

The parts and their geometry come from ``meshes/parts/parts.json``, which
``meshes/build_parts.py`` writes from the CAD export. Every part has a TF
frame named ``orion_<part>``. At rest each frame sits at the part's origin
with base_link's axes, so the mesh only needs a translation into it:

- ``orion_body``: origin at the rear-axle reference point (rear axle centre
  at wheel-centre height). The plant's roll and pitch turn the body about
  that point and its heave lifts it, which is exactly how the FMU wrapper
  defines them.
- ``orion_upright_<corner>``: origin at the wheel centre, parented to
  base_link, not to the body, because the uprights and wheels are unsprung.
  A front upright turns about its steer axis (the line through the upper and
  lower ball joints).
- ``orion_wheel_<corner>``: origin at the wheel centre, parented to its
  upright. It spins about the wheel's own axle, which has the CAD's static
  camber.

Each kind of part has one function in ``_POSE`` that places it. Suspension
links come later as more parts with a new kind and a new function, not a
redesign; the ``travel_*`` joints are already published for them.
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
# body, positive to the left.
JOINTS = (
    'body_heave', 'body_roll', 'body_pitch',
    'steer_fl', 'steer_fr',
    'spin_fl', 'spin_fr', 'spin_rl', 'spin_rr',
    'travel_fl', 'travel_fr', 'travel_rl', 'travel_rr',
)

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


@dataclass(frozen=True)
class Corner:
    """One corner's geometry in base_link, read from the parts manifest."""

    name: str
    wheel_center: Vec3
    axle: Vec3
    steer_lower: Vec3
    steer_upper: Vec3

    @property
    def steer_axis(self) -> Vec3:
        """Return the unit vector up the steer axis, lower ball joint to upper."""
        d = _sub(self.steer_upper, self.steer_lower)
        n = math.sqrt(sum(c * c for c in d))
        return (d[0] / n, d[1] / n, d[2] / n)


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

    @property
    def frame(self) -> str:
        return FRAME_PREFIX + self.name

    @property
    def parent(self) -> str:
        return (FRAME_PREFIX + 'upright_' + self.corner if self.kind == 'wheel'
                else BASE_FRAME)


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
        corners[name] = Corner(
            name=name, wheel_center=to_base(c['wheel_center_m']),
            axle=tuple(float(v) for v in c['axle']),
            steer_lower=to_base(c['steer_axis_m']['lower']),
            steer_upper=to_base(c['steer_axis_m']['upper']))
    rear = corners['rl'].wheel_center[2]
    pivot = (0.0, 0.0, rear)
    parts = []
    for p in raw['parts']:
        kind, corner = p['kind'], p.get('corner')
        if kind not in _POSE:
            raise ValueError(f'{path}: part {p["name"]} has unknown kind {kind!r}')
        origin = pivot if kind == 'body' else corners[corner].wheel_center
        parts.append(Part(name=p['name'], kind=kind, corner=corner,
                          file=path.parent / p['file'], sha256=p['sha256'], origin=origin,
                          mesh_offset=(shift - origin[0], -origin[1], -origin[2])))
    return Parts(tuple(parts), corners, shift, pivot)


def steer_rotation(axis: Vec3, heading: float) -> float:
    """
    Return the angle about ``axis`` that points the wheel at ``heading``.

    The FMU's steer angle is the wheel's heading relative to the body. The
    steer axis leans back and in by several degrees, so turning about it by
    that same angle would point the wheel about 1% short. Newton's method on
    the heading converges in a few steps.
    """
    if heading == 0.0:
        return 0.0

    def wheel_heading(angle):
        forward = quat_rotate(quat_axis_angle(axis, angle), (1.0, 0.0, 0.0))
        return math.atan2(forward[1], forward[0])

    angle, step = heading, 1e-6
    for _ in range(8):
        error = wheel_heading(angle) - heading
        if abs(error) < 1e-12:
            break
        slope = (wheel_heading(angle + step) - wheel_heading(angle - step)) / (2.0 * step)
        angle -= error / slope
    return angle


def body_pose(parts: Parts, joints: Mapping[str, float]) -> Transform:
    """base_link to orion_body: roll and pitch about the pivot, then heave."""
    px, py, pz = parts.body_pivot
    return Transform((px, py, pz + joints['body_heave']),
                     quat_from_roll_pitch(joints['body_roll'], joints['body_pitch']))


def upright_pose(parts: Parts, corner: Corner, joints: Mapping[str, float]) -> Transform:
    """base_link to orion_upright_<corner>: steer about the ball-joint axis."""
    rest = Transform(corner.wheel_center)
    if corner.name not in STEERED:
        return rest
    angle = steer_rotation(corner.steer_axis, joints['steer_' + corner.name])
    return about_point(quat_axis_angle(corner.steer_axis, angle),
                       corner.steer_lower).then(rest)


def wheel_pose(corner: Corner, joints: Mapping[str, float]) -> Transform:
    """orion_upright_<corner> to orion_wheel_<corner>: spin about the axle."""
    return Transform((0.0, 0.0, 0.0),
                     quat_axis_angle(corner.axle, joints['spin_' + corner.name]))


_POSE = {
    'body': lambda parts, part, joints: body_pose(parts, joints),
    'upright': lambda parts, part, joints: upright_pose(
        parts, parts.corners[part.corner], joints),
    'wheel': lambda parts, part, joints: wheel_pose(parts.corners[part.corner], joints),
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


def frame_poses(parts: Parts, joints: Mapping[str, float]):
    """Return (parent, child, Transform) for every part frame."""
    return [(part.parent, part.frame, _POSE[part.kind](parts, part, joints))
            for part in parts.parts]
