"""
Skidpad scoring truth: the world's cones, the figure eight's area and route.

The paired-boundary scoring every other course uses does not fit a figure
eight: its blue and yellow rings are not pairs, and its route crosses
itself. A skidpad world is instead checked against the rules layout
(lhr_trackgen.skidpad_geometry) at the origin, and scored on that layout:
the drivable area is the two 3.0 m annuli plus the entry and exit lanes,
cross-track error is to the lane centerlines, and the run ends on the
mission's FINISHED, not on a lap.
"""

import hashlib
import json
import math
import xml.etree.ElementTree as ET

from lhr_metrics.course import (
    bounds, CourseEnvelope, FOOTPRINT_MODEL, overlap, rectangle, rectangles_touch, SWEEP_STEP_M)
from lhr_trackgen.cone_geometry import CONE_SPECS
from lhr_trackgen.skidpad_geometry import (
    circle_center, ENTRY_LANE_M, EXIT_LANE_M, INNER_RADIUS, LANE_HALF_WIDTH, OUTER_RADIUS,
    route_points, skidpad_cones)

# World coordinates are written to 4 decimals.
_TOLERANCE_M = 1e-3
KINDS = ('orange_large', 'orange_small', 'blue', 'yellow')


def skidpad_world(filename):
    """
    Return every cone of a skidpad world as (name, x, y, yaw, kind).

    Raises ValueError unless the cones are exactly the rules layout at the
    origin: scoring against a layout the world does not have would score a
    different course from the one the car drove.
    """
    cones = []
    for item in ET.parse(filename).getroot().findall('./world/include'):
        name = item.findtext('name', '')
        if not name.startswith('cone_'):
            continue
        pose = [float(value) for value in item.findtext('pose', '').split()]
        kind = next((kind for kind in KINDS if name.startswith(f'cone_{kind}_')), None)
        if (len(pose) != 6 or not all(map(math.isfinite, pose)) or kind is None
                or abs(pose[3]) > 1e-9 or abs(pose[4]) > 1e-9):
            raise ValueError(f'invalid skidpad world cone {name!r}')
        cones.append((name, pose[0], pose[1], pose[5], kind))
    expected = skidpad_cones()
    for kind in KINDS:
        got = [(x, y) for _, x, y, _, k in cones if k == kind]
        unmatched = list(expected[kind])
        for point in got:
            match = min(unmatched, key=lambda want: math.dist(point, want), default=None)
            if match is None or math.dist(point, match) > _TOLERANCE_M:
                break
            unmatched.remove(match)
        if unmatched or len(got) != len(expected[kind]):
            raise ValueError(f'skidpad world {kind} cones are not the rules layout at the origin')
    return cones


def skidpad_route(spacing=0.5):
    """Return the scoring centerline: entry lane, both circles twice, exit lane."""
    points, _ = route_points(-ENTRY_LANE_M, EXIT_LANE_M, spacing)
    return points


class SkidpadCourse(CourseEnvelope):
    """Score the car's padded swept box against the figure eight's drivable area."""

    def __init__(self, cones, vehicle):
        # The same conservative box as every other course.
        wheel_extent = math.hypot(vehicle.wheel_radius_m, vehicle.wheel_width_m/2)
        self.rear = min(vehicle.chassis_center_x_m - vehicle.body_length_m/2, -wheel_extent)
        self.front = max(vehicle.chassis_center_x_m + vehicle.body_length_m/2,
                         vehicle.wheelbase_m + wheel_extent)
        self.half_width = max(vehicle.body_width_m/2, vehicle.half_track_m + wheel_extent)
        self.radius = math.hypot(max(abs(self.rear), abs(self.front)), self.half_width)
        self.cones = []
        identities = set()
        for identity, x, y, yaw, kind in cones:
            if identity in identities or kind not in CONE_SPECS:
                raise ValueError('duplicate cone identity or unknown cone envelope')
            identities.add(identity)
            half = CONE_SPECS[kind].base_width_m/2
            polygon = rectangle(x, y, yaw, -half, half, half)
            self.cones.append((identity, polygon, bounds(polygon)))
        self.sha256 = hashlib.sha256(json.dumps(
            {'course': 'skidpad', 'radii': [INNER_RADIUS, OUTER_RADIUS],
             'lane': [LANE_HALF_WIDTH, -ENTRY_LANE_M, EXIT_LANE_M], 'cones': cones,
             'footprint': [self.rear, self.front, self.half_width],
             'cone_base_widths': {kind: spec.base_width_m for kind, spec in CONE_SPECS.items()},
             'model': FOOTPRINT_MODEL, 'sweep_step_m': SWEEP_STEP_M},
            separators=(',', ':')).encode()).hexdigest()
        self.hit_ids = set()
        self.previous = None

    def contains(self, x, y):
        """Test membership in either 3.0 m annulus or the entry/exit lane."""
        for side in ('left', 'right'):
            radius = math.hypot(x - circle_center(side)[0], y)
            if INNER_RADIUS <= radius <= OUTER_RADIUS:
                return True
        return abs(x) <= LANE_HALF_WIDTH and -ENTRY_LANE_M <= y <= EXIT_LANE_M

    def pose_check(self, x, y, yaw, padding=0.):
        """
        Return off-course status and touched nominal cone identities.

        The box is off course if any point of its outline leaves the area.
        The area's holes and outside are metres across, far bigger than the
        box, so no part of them can sit inside the box with its outline clear.
        """
        rear, front, half = self.rear-padding, self.front+padding, self.half_width+padding
        polygon = rectangle(x, y, yaw, rear, front, half)
        outside = False
        for (ax, ay), (bx, by) in zip(polygon, polygon[1:] + polygon[:1]):
            steps = max(1, math.ceil(math.hypot(bx-ax, by-ay) / SWEEP_STEP_M))
            if not all(self.contains(ax + (bx-ax)*i/steps, ay + (by-ay)*i/steps)
                       for i in range(steps)):
                outside = True
                break
        box = bounds(polygon)
        hits = {identity for identity, cone, cone_box in self.cones
                if overlap(box, cone_box) and rectangles_touch(polygon, cone)}
        return outside, hits


class SkidpadProgress:
    """
    Start the run's clock like a lap would, and never complete a lap.

    A skidpad run ends on the mission manager's FINISHED, which it reaches
    only after counting the rules' lap sequence. This keeps the stamps,
    continuity and distance checks a lap has.
    """

    def __init__(self, *, start_speed=.1, max_gap=1.0):
        self.start_speed, self.max_gap = start_speed, max_gap
        self.previous = self.gate = None
        self.started_at = self.completed_at = None
        self.progress = 0.0
        self.invalid_reason = ''

    def observe(self, x, y, now, speed, driving=True):
        """Observe a stamped pose; returns False, since no lap ends a skidpad run."""
        if not all(map(math.isfinite, (x, y, now, speed))):
            self.invalid_reason = 'nonfinite_odometry'
            return False
        if self.previous is not None and now <= self.previous[2]:
            if now < self.previous[2]:
                self.invalid_reason = 'backward_odometry_time'
            return False
        previous, self.previous = self.previous, (x, y, now)
        if self.started_at is None:
            if driving and speed >= self.start_speed:
                self.started_at = now
            return False
        if not driving:
            self.invalid_reason = 'left_driving_state'
        if self.invalid_reason or previous is None:
            return False
        if now - previous[2] > self.max_gap:
            self.invalid_reason = 'odometry_gap'
            return False
        self.progress += math.hypot(x - previous[0], y - previous[1])
        return False
