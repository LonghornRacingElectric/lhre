"""Cone courses from the files that the autonomy stack already runs. Each reader returns a Course in the file's own
frame: x and y in metres, yaw in rad from +x toward +y. The readers do not convert or rewrite the files."""
import math
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field, replace
from pathlib import Path

import yaml

KINDS = ("blue", "yellow", "orange_small", "orange_large")
# The Gazebo cone models, from lhr_gazebo/models. generate_world.py writes these names.
SDF_MODELS = {f"model://cone_{kind}": kind for kind in KINDS}
SDF_VEHICLE = "model://fsae_vehicle"
# The AMZ fssim keys. Left is blue and right is yellow in our driving direction, as in lhr_gazebo's importer.
FSSIM_KEYS = {"cones_left": "blue", "cones_right": "yellow", "cones_orange": "orange_small",
              "cones_orange_big": "orange_large"}
# Gazebo's base_link is the rear-axle centre on the ground. fssim gives the front wing.
REAR_AXLE = "rear_axle"
FRONT_WING = "front_wing"


# The cone map (apps/telemetry/analysis/cone_map) writes lhr_cones next to the fssim keys: every cone with its type,
# size, side and role. A pointer record is a standing cone and a second cone that lies on its side, with its tip at
# the standing cone's base. These sizes give the cone kinds of the course tool.
LHR_SIZES = {"small": "orange_small", "large": "orange_large"}
LHR_SIDES = {"left": "blue", "right": "yellow"}
# A low-confidence cone is likely a copy of a nearby cone from a bad pose. It stays out until the review page
# confirms it.
LHR_REVIEWED = ("confirmed", "fixed")
SIDE_OF_KIND = {"blue": "left", "yellow": "right"}


class CourseError(ValueError):
    pass


@dataclass(frozen=True)
class Cone:
    """A cone in the course frame. side is the side of the car when it passes the cone, and role is boundary,
    slalom, single or gate. size is the cone's own orange kind when its kind is a side colour. A lying cone lies on
    its side with its tip on the ground at x and y, and yaw (rad) is the direction from its base to its tip."""
    kind: str
    x: float
    y: float
    side: str = None
    role: str = None
    lying: bool = False
    yaw: float = None
    ident: int = None
    size: str = None


def cone_side(cone):
    """left, right or None. A cone with no side of its own takes it from its colour, as in the fssim files."""
    return cone.side or SIDE_OF_KIND.get(cone.kind)


def is_gate(cone):
    """A start gate cone. Without roles, the big orange cones are the gate, as in the fssim and Gazebo files."""
    return cone.role == "gate" if cone.role is not None else cone.kind == "orange_large"


@dataclass(frozen=True)
class Pose:
    x: float
    y: float
    yaw: float
    point: str


@dataclass
class Course:
    name: str
    source: str
    cones: list
    start: Pose
    note: str = ""
    # What a reader left out or could not place, for the summary.
    info: dict = field(default_factory=dict)

    def counts(self):
        return {kind: sum(c.kind == kind for c in self.cones) for kind in KINDS if any(c.kind == kind for c in self.cones)}


def _finite(values, where):
    try:
        out = [float(v) for v in values]
    except (TypeError, ValueError) as err:
        raise CourseError(f"{where}: a coordinate is not a number") from err
    if not all(math.isfinite(v) for v in out):
        raise CourseError(f"{where}: a coordinate is not finite")
    return out


def _dedupe(cones):
    """Drops a cone that repeats an earlier one at the same place. AMZ's closed sides repeat their first cone at the
    end, and two cones in one place push each other away in the game."""
    seen, out = set(), []
    for cone in cones:
        key = (round(cone.x, 6), round(cone.y, 6), cone.lying)
        if key not in seen:
            seen.add(key)
            out.append(cone)
    return out


def read_gazebo_world(path):
    """A Gazebo world SDF from lhr_gazebo: the imported FSG and FSI worlds and every world that lhr_trackgen's
    generate_world.py writes. Cones are the cone_* includes. The start is the fsae_vehicle include, at the rear
    axle."""
    path = Path(path)
    try:
        root = ET.parse(path).getroot()
    except ET.ParseError as err:
        raise CourseError(f"{path}: not an SDF file: {err}") from err
    cones, start = [], None
    for include in root.iter("include"):
        uri = (include.findtext("uri") or "").strip()
        pose = (include.findtext("pose") or "0 0 0 0 0 0").split()
        if len(pose) != 6:
            raise CourseError(f"{path}: {uri} has a pose with {len(pose)} numbers, not 6")
        x, y, _, _, _, yaw = _finite(pose, f"{path}: {uri}")
        if uri in SDF_MODELS:
            cones.append(Cone(SDF_MODELS[uri], x, y))
        elif uri == SDF_VEHICLE:
            start = Pose(x, y, yaw, REAR_AXLE)
    if not cones:
        raise CourseError(f"{path}: no cone_* includes")
    if start is None:
        raise CourseError(f"{path}: no {SDF_VEHICLE} include, so no start pose")
    return Course(path.stem, str(path), _dedupe(cones), start)


def _text_fields(r, keys, where):
    for key in keys:
        if r.get(key) is not None and not isinstance(r[key], str):
            raise CourseError(f"{where}: {key} is not a text value")


def read_lhr_cones(records, where, sessions=None):
    """The cones of a cone map's lhr_cones list, in its order, which is the order along the lap. Returns the cones and
    what was left out.

    - A low-confidence cone stays out unless the review page confirmed or fixed it.
    - With sessions, a cone stays only if one of those sessions saw it. The course changed during the day, so a
      replay of one session takes the cones of that session.
    - A pointer gives its standing cone and a lying cone, with the lying cone's tip at the standing cone's base along
      yaw_deg. A pointer with no yaw_deg gives only its standing cone.
    - A tipped record is a cone that lay on its side with no standing cone next to it, most likely a knocked cone. It
      stays out, as in the cone map's fssim keys."""
    from beamng.course.geometry import cone_radii

    if not isinstance(records, list):
        raise CourseError(f"{where}: lhr_cones is not a list of cone records")
    wanted = None if sessions is None else set(sessions)
    cones, info = [], {"lhr_cones": len(records), "low": [], "other_sessions": [], "tipped": [], "no_yaw": [],
                       "lying": 0}
    for i, r in enumerate(records):
        if not isinstance(r, dict) or "x" not in r or "y" not in r:
            raise CourseError(f"{where}: lhr_cones item {i} needs x and y")
        x, y = _finite((r["x"], r["y"]), f"{where}: lhr_cones item {i}")
        _text_fields(r, ("confidence", "review", "type", "side", "size", "role"), f"{where}: lhr_cones item {i}")
        seen = [] if r.get("sessions") is None else r["sessions"]
        if not isinstance(seen, list) or not all(isinstance(s, str) for s in seen):
            raise CourseError(f"{where}: lhr_cones item {i}: sessions is not a list of session names")
        ident = r.get("id", i)
        if r.get("confidence") == "low" and r.get("review") not in LHR_REVIEWED:
            info["low"].append(ident)
            continue
        if wanted is not None and not wanted & set(seen):
            info["other_sessions"].append(ident)
            continue
        if r.get("type") == "tipped" or r.get("tipped"):
            info["tipped"].append(ident)
            continue
        side = r.get("side") if r.get("side") in LHR_SIDES else None
        size = LHR_SIZES.get(r.get("size"), "orange_small")
        kind = LHR_SIDES.get(side, size)
        role = r.get("role")
        cones.append(Cone(kind, x, y, side, role, ident=ident, size=size))
        if r.get("type") == "pointer":
            if r.get("yaw_deg") is None:
                info["no_yaw"].append(ident)
                continue
            yaw = math.radians(_finite((r["yaw_deg"],), f"{where}: lhr_cones item {i} yaw_deg")[0])
            # The tip touches the edge of the standing cone's base, on the side that it comes from.
            back = cone_radii()[size]
            cones.append(Cone(kind, x - back * math.cos(yaw), y - back * math.sin(yaw), side, role, lying=True,
                              yaw=yaw, ident=ident, size=size))
            info["lying"] += 1
    return cones, info


def read_fssim(path, sessions=None):
    """An AMZ fssim track YAML, as kept in lhr_gazebo/worlds/competition: cone lists by side and the front wing start
    pose. When the file also has a cone map's lhr_cones list, the cones come from that list (read_lhr_cones)."""
    path = Path(path)
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (yaml.YAMLError, OSError, UnicodeDecodeError) as err:
        raise CourseError(f"{path}: cannot read the track: {err}") from err
    if not isinstance(data, dict) or "starting_pose_front_wing" not in data:
        raise CourseError(f"{path}: not an fssim track (no starting_pose_front_wing)")
    cones, info = [], {}
    records = data.get("lhr_cones")
    if records not in (None, []):
        cones, info = read_lhr_cones(records, path, sessions)
    elif sessions is not None:
        raise CourseError(f"{path}: a session filter needs a cone map file with lhr_cones")
    else:
        for key, kind in FSSIM_KEYS.items():
            points = data.get(key) or []
            if not isinstance(points, list):
                raise CourseError(f"{path}: {key} is not a list of points")
            for point in points:
                if not isinstance(point, (list, tuple)) or len(point) < 2:
                    raise CourseError(f"{path}: {key} has a point with fewer than 2 numbers")
                x, y = _finite(point[:2], f"{path}: {key}")
                cones.append(Cone(kind, x, y))
    if not cones:
        raise CourseError(f"{path}: no cones")
    pose = data["starting_pose_front_wing"]
    if not isinstance(pose, (list, tuple)) or len(pose) != 3:
        raise CourseError(f"{path}: starting_pose_front_wing needs x, y and yaw")
    x, y, yaw = _finite(pose, f"{path}: starting_pose_front_wing")
    note = data.get("note", "") if isinstance(data.get("note", ""), str) else ""
    # A session filter gives another course, so its outputs (lines, BobSim laps) get their own folder.
    name = path.stem if sessions is None else "_".join([path.stem, *sorted(sessions)])
    return Course(name, str(path), _dedupe(cones), Pose(x, y, yaw, FRONT_WING), note, info)


def all_orange(course):
    """The course with every cone orange in its own size, as on a drive day with traffic cones. A cone keeps its side
    and role, so the line and the gate do not change. Blue and yellow cones are small."""
    def recolour(cone):
        size = cone.size or (cone.kind if cone.kind in ("orange_small", "orange_large") else "orange_small")
        return replace(cone, kind=size, side=cone_side(cone), role="gate" if is_gate(cone) else cone.role)

    return replace(course, cones=[recolour(c) for c in course.cones])


# One reader for each file type. lhr_trackgen writes Gazebo worlds today. When its rebuild writes another file type,
# add its reader here.
READERS = {".sdf": read_gazebo_world, ".world": read_gazebo_world, ".yaml": read_fssim, ".yml": read_fssim}


def load_course(path, sessions=None):
    """The course in a file. sessions keeps only the cones that those drive sessions saw (cone map files only)."""
    path = Path(path)
    reader = READERS.get(path.suffix.lower())
    if reader is None:
        raise CourseError(f"{path}: no reader for {path.suffix or 'a file with no suffix'}. "
                          f"Known: {', '.join(sorted(READERS))}")
    if not path.is_file():
        raise CourseError(f"{path} does not exist")
    if sessions is not None:
        if reader is not read_fssim:
            raise CourseError(f"{path}: a session filter needs a cone map file with lhr_cones")
        return reader(path, sessions)
    return reader(path)
