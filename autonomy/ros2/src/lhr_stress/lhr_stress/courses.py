"""
Random courses: the generators of lhr_trackgen, two real maps and acceleration.

A course is two boundary lines and the cones on them. The lines say where the
lane is. The cones of a generated autocross stand on the lines with their own
spacing on each side, because people do not put them out in exact pairs.
"""

import csv
from dataclasses import dataclass
import json
import math
from pathlib import Path
import random

from lhr_trackgen.extreme_autocross import generate_extreme_track, SCENARIOS
from lhr_trackgen.publish_cones import (
    ACCEL_EXIT_M, ACCEL_LENGTH_M, ACCEL_STAGING_M, acceleration_layout,
    generate_acceleration_track, generate_autocross_track, pairing_width_m)
from lhr_trackgen.rules_autocross import generate_rules_autocross_track
from lhr_vehicle import load_vehicle
import numpy as np

# The front wheels are staged 6 m behind the line, and the car must stop within 30 m
# after it (autocross_lap.hpp has the rules).
STAGING_M = 6.0
FINISH_ROOM_M = 30.0
# The car needs a straight start. The finish of the mission manager needs it too.
STRAIGHT_START_M = 12.0
STRAIGHT_START_RAD = math.radians(15.0)
# The step of the closed centerline.
CENTER_STEP_M = 0.5
# Below this radius the cones stand closer together, as on the real maps.
TIGHT_RADIUS_M = 12.0
TIGHT_SPACING_M = 3.0
MAPS = ('amz_fsg', 'amz_fsi')


@dataclass
class Course:
    """One course in the frame of the start pose: the car starts at 0, 0, 0."""

    name: str
    mission: str
    closed: bool
    left: np.ndarray      # (n, 2), the left boundary in the driving direction
    right: np.ndarray
    cones: np.ndarray     # (n, 2), the true cone centers
    kinds: list           # the kind of each cone, the large orange ones last
    center: np.ndarray    # (n, 2), the centerline
    yaw: np.ndarray       # the direction of the centerline at each point
    arc: np.ndarray       # the distance along the centerline to each point
    length_m: float
    width_m: float        # what the planner is told: the distance between the cone lines
    finish_m: float       # the distance to drive until the car is at the finish line
    room_m: float         # the car must stop this far past the finish line


def _resample(points, step):
    """Return a closed polyline with even steps of about ``step``."""
    points = np.asarray(points, dtype=float)
    closed = np.vstack([points, points[:1]])
    lengths = np.hypot(*np.diff(closed, axis=0).T)
    keep = lengths > 1e-9
    closed = np.vstack([closed[:-1][keep], closed[-1:]])
    lengths = lengths[keep]
    arc = np.concatenate([[0.0], np.cumsum(lengths)])
    count = max(8, round(arc[-1] / step))
    stations = np.arange(count) * (arc[-1] / count)
    return np.column_stack([np.interp(stations, arc, closed[:, k]) for k in (0, 1)])


def _radius(points):
    """Return the radius of the circle through each point and its neighbors 2 m away."""
    before, after = np.roll(points, 4, axis=0), np.roll(points, -4, axis=0)
    a, b, c = points - before, after - points, after - before
    cross = np.abs(a[:, 0] * b[:, 1] - a[:, 1] * b[:, 0])
    product = np.hypot(*a.T) * np.hypot(*b.T) * np.hypot(*c.T)
    return product / np.maximum(2.0 * cross, 1e-9)


def _place(line, spacing, phase):
    """Put cones on a closed line, ``spacing`` apart and closer in tight turns."""
    dense = _resample(line, CENTER_STEP_M)
    radius = _radius(dense)
    # Count each step as a part of the local spacing, and put a cone at each whole number.
    local = np.where(radius < TIGHT_RADIUS_M, min(spacing, TIGHT_SPACING_M), spacing)
    steps = np.hypot(*(np.roll(dense, -1, axis=0) - dense).T) / local
    parts = np.concatenate([[0.0], np.cumsum(steps)])
    count = math.ceil(parts[-1])
    wanted = (np.arange(count) + phase) * (parts[-1] / count)
    closed = np.vstack([dense, dense[:1]])
    return np.column_stack([np.interp(wanted, parts, closed[:, k]) for k in (0, 1)])


def _package(name):
    """Return the share folder of an installed package."""
    from ament_index_python.packages import get_package_share_directory
    return Path(get_package_share_directory(name))


def _map_course(name):
    worlds = _package('lhr_gazebo') / 'worlds'
    with open(worlds / 'competition' / f'{name}.csv', encoding='utf-8') as file:
        rows = [(float(r['x']), float(r['y']), r['color']) for r in csv.DictReader(file)]
    reference = json.loads((worlds / f'{name}.reference.json').read_text(encoding='utf-8'))
    left = [(x, y) for x, y, color in rows if color == 'blue']
    right = [(x, y) for x, y, color in rows if color == 'yellow']
    other = [(x, y) for x, y, color in rows if color not in ('blue', 'yellow')]
    return left, right, other, reference['centerline'], reference['nominal_width_m']


def _generated(spec):
    """Return the paired boundary lines of a generated course."""
    family, seed, width = spec['family'], spec['seed'], spec['width_m']
    if family == 'rules':
        return generate_rules_autocross_track(seed, width_m=width)
    if family == 'autocross':
        rng = random.Random(seed)
        for _ in range(200):
            try:
                left, right = generate_autocross_track(
                    seed=rng.randrange(1 << 30), num_waypoints=rng.randint(6, 14),
                    radius_m=rng.uniform(32.0, 60.0), jitter_m=rng.uniform(4.0, 18.0),
                    width_m=width, cone_spacing_m=1.0)
            except ValueError:
                continue
            center = (np.array(left) + np.array(right)) / 2.0
            length = np.hypot(*(np.roll(center, -1, axis=0) - center).T).sum()
            if 200.0 <= length <= 500.0:
                return left, right
        raise ValueError(f'no autocross course for seed {seed}')
    if family in SCENARIOS:
        return generate_extreme_track(family)
    raise ValueError(f'unknown course family {family!r}')


def _start(center, fraction):
    """Return the index of the first straight start from this part of the lap."""
    count = len(center)
    ahead = round(STRAIGHT_START_M / CENTER_STEP_M)
    step = np.roll(center, -1, axis=0) - center
    yaw = np.arctan2(step[:, 1], step[:, 0])
    first = int(fraction * count) % count
    best, straightest = first, math.inf
    for offset in range(count):
        i = (first + offset) % count
        turned = yaw[(i + np.arange(ahead)) % count] - yaw[i]
        worst = np.abs(np.arctan2(np.sin(turned), np.cos(turned))).max()
        if worst < STRAIGHT_START_RAD:
            return i
        if worst < straightest:
            best, straightest = i, worst
    return best


def _acceleration(spec):
    """Return the 75 m straight of D.9.1 with its exit lane, and the car behind the line."""
    spacing = spec['spacing_m'][0]
    kinds = [kind for _, kind in acceleration_layout(spacing)]
    names = [color if kind == 'side' else kind
             for color in ('blue', 'yellow') for kind in kinds]
    cones = np.vstack(generate_acceleration_track(cone_spacing_m=spacing))
    cones += np.random.default_rng([spec['seed'], 1]).normal(
        0.0, spec['placement_sigma_m'], cones.shape)
    order = sorted(range(len(names)), key=lambda i: names[i] == 'orange_large')
    beside, turned = spec['offset']
    c, s = math.cos(turned), math.sin(turned)
    turn = np.array([[c, -s], [s, c]])
    # The nose stands behind the start line, which is at x = 0.
    origin = np.array([-(ACCEL_STAGING_M + load_vehicle().body_front_x_m), beside])
    end = ACCEL_LENGTH_M + ACCEL_EXIT_M
    ahead = np.arange(origin[0], end, CENTER_STEP_M)
    width = pairing_width_m('acceleration')
    # The lane also goes on behind the car, where the entry cones stand.
    along = np.array([cones[:, 0].min() - 1.0, end + 1.0])
    left, right, center = ((points - origin) @ turn for points in (
        np.column_stack([along, np.full(2, width / 2.0)]),
        np.column_stack([along, np.full(2, -width / 2.0)]),
        np.column_stack([ahead, np.zeros(len(ahead))])))
    return Course(
        name='acceleration', mission='acceleration', closed=False, left=left, right=right,
        cones=(cones[order] - origin) @ turn, kinds=[names[i] for i in order],
        center=center, yaw=np.full(len(center), -turned), arc=ahead - origin[0],
        length_m=ACCEL_LENGTH_M, width_m=width,
        finish_m=ACCEL_STAGING_M + ACCEL_LENGTH_M, room_m=ACCEL_EXIT_M)


def make_course(spec):
    """
    Build the course of one case.

    ``spec`` has the family and its seed, the driving direction, the mirror
    side, the start place and how the cones are put out (faults.draw_course).
    """
    family = spec['family']
    if family == 'acceleration':
        return _acceleration(spec)
    rng = np.random.default_rng([spec['seed'], 1])
    orange = np.empty((0, 2))
    if family in MAPS:
        left, right, other, center, width = _map_course(family)
        left, right, center = map(np.array, (left, right, center))
        orange = np.array(other).reshape(-1, 2)
        cones = {'blue': left, 'yellow': right}
    else:
        left, right = map(np.array, _generated(spec))
        center = (left + right) / 2.0
        width = float(np.median(np.hypot(*(left - right).T)))
        if spec['paired']:
            # The same place along the centerline for both cones of a pair.
            middle = _place(center, spec['spacing_m'][0], spec['phase'][0])
            nearest = sorted({int(np.argmin(np.hypot(*(center - p).T))) for p in middle})
            cones = {'blue': left[nearest], 'yellow': right[nearest]}
        else:
            cones = {'blue': _place(left, spec['spacing_m'][0], spec['phase'][0]),
                     'yellow': _place(right, spec['spacing_m'][1], spec['phase'][1])}
        for points in cones.values():
            points += rng.normal(0.0, spec['placement_sigma_m'], points.shape)
    center = _resample(center, CENTER_STEP_M)
    if spec['reverse']:
        left, right, center = right[::-1], left[::-1], center[::-1]
        cones = {'blue': cones['yellow'], 'yellow': cones['blue']}
    if spec['mirror']:
        flip = np.array([1.0, -1.0])
        left, right, center, orange = right * flip, left * flip, center * flip, orange * flip
        cones = {'blue': cones['yellow'] * flip, 'yellow': cones['blue'] * flip}

    # Put the start pose at the origin, as the car does.
    start = _start(center, spec['start'])
    center = np.roll(center, -start, axis=0)
    ahead = center[4] - center[0]
    beside, turned = spec['offset']
    angle = math.atan2(ahead[1], ahead[0])
    origin = center[0] + beside * np.array([-math.sin(angle), math.cos(angle)])
    c, s = math.cos(angle + turned), math.sin(angle + turned)
    turn = np.array([[c, -s], [s, c]])
    left, right, center, orange = ((p - origin) @ turn for p in (left, right, center, orange))
    cones = {kind: (p - origin) @ turn for kind, p in cones.items()}
    if spec['gate'] and family not in MAPS:
        # Two large orange cones on each side of the line, 1 m outside the lane.
        half = width / 2.0 + 1.0
        orange = np.array([(STAGING_M + along, side * half)
                           for along in (-1.0, 1.0) for side in (1, -1)])
    step = np.roll(center, -1, axis=0) - center
    lengths = np.hypot(*step.T)
    return Course(
        name=family, mission='autocross', closed=True, left=left, right=right,
        cones=np.vstack([cones['blue'], cones['yellow'], orange]),
        kinds=(['blue'] * len(cones['blue']) + ['yellow'] * len(cones['yellow'])
               + ['orange_large'] * len(orange)),
        center=center, yaw=np.arctan2(step[:, 1], step[:, 0]),
        arc=np.concatenate([[0.0], np.cumsum(lengths)[:-1]]),
        length_m=float(lengths.sum()), width_m=float(width),
        finish_m=float(lengths.sum()) + STAGING_M, room_m=FINISH_ROOM_M)


class Lane:
    """Whether points are between the two boundary lines."""

    def __init__(self, course):
        self._rings = []
        # The lane of a closed course is inside one line and outside the other. The lane of
        # an open course is inside the ring of both lines, and the second ring is empty.
        rings = (course.left, course.right) if course.closed else (
            np.vstack([course.left, course.right[::-1]]), np.zeros((3, 2)))
        for line in rings:
            after = np.roll(line, -1, axis=0)
            slope = (after[:, 0] - line[:, 0]) / np.where(
                after[:, 1] == line[:, 1], 1.0, after[:, 1] - line[:, 1])
            self._rings.append((line[:, 0], line[:, 1], after[:, 1], slope))

    def contains(self, points):
        """Return one bool for each (x, y)."""
        points = np.asarray(points, dtype=float).reshape(-1, 2)
        x, y = points[:, :1], points[:, 1:]
        inside = [
            (((ay > y) != (by > y)) & (x < ax + (y - ay) * slope)).sum(axis=1) % 2 == 1
            for ax, ay, by, slope in self._rings]
        return inside[0] != inside[1]
