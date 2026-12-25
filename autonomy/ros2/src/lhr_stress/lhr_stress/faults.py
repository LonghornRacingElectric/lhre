"""
The random cases: one seed gives one course, one start and a few faults.

A case is plain JSON, so a failing one can be saved, reduced and run again.
Each fault has its own random numbers in the loop (loop.py). So a fault that
is removed or made smaller does not change what the other faults do.
"""

import copy
import math
import random

from lhr_stress.courses import MAPS
from lhr_trackgen.extreme_autocross import SCENARIOS

# What the car has without a fault. The delays come from the Gazebo runs of
# #617: the car has the speed of a falling command about 0.25 s later.
NOMINAL = {
    'range_m': 20.0,        # the max_range of the detector
    'fov_deg': 240.0,       # the main hoop and the bodywork hide the rest
    'map_delay_s': 0.10,    # from the scan to the cone map at the planner
    'steer_delay_s': 0.02,  # the steering of the simulators is almost immediate
    'speed_lag_s': 0.20,    # first order, after a delay of 0.05 s
}

# The largest size of each fault with one size. A draw is size * u**2, so small
# faults are common and the reduction has something to compare with.
LARGEST = {
    'position_noise': 0.35,   # m, one sigma, for each detection
    'miss_rate': 0.9,         # part of the detections that each scan loses
    'short_range': 14.0,      # m less than the range of the detector
    'narrow_view': 170.0,     # deg less than the field of view
    'mount_yaw': 0.07,        # rad that the LiDAR is turned on its mount
    'pose_age': 0.3,          # s that the pose for a scan is too old
    'map_delay': 0.6,         # s more
    'map_drop': 0.8,          # part of the scans that give no cone map
    'ghosts': 1.5,            # false detections for each scan
    'color_noise': 0.4,       # part of the color votes that are wrong
    'no_color': 1.0,          # part of the cones that never get a color
    'gyro_bias': 0.0175,      # rad/s, three sigma of vehicle/autonomy.yml
    'wheel_scale': 0.04,      # part of the speed
    'steer_offset': 0.06,     # rad between the measured and the real angle
    'steer_delay': 0.25,      # s more
    'speed_lag': 0.6,         # s more
    'width_setting': 0.8,     # m that the planner's track width is wrong
}
SIGNED = ('mount_yaw', 'gyro_bias', 'wheel_scale', 'steer_offset', 'width_setting')
# These need colors, so a case without a camera does not have them.
COLOR_FAULTS = ('color_noise', 'no_color', 'wrong_color')
LISTS = ('missing', 'wrong_color', 'spare_cones', 'map_gaps')
ALL = (*LARGEST, *LISTS, 'pose_jump')


def draw_course(rng):
    """Return the random parameters of one course."""
    family = rng.choices(
        ('rules', 'autocross', 'extreme', 'acceleration', *MAPS), (30, 22, 18, 12, 9, 9))[0]
    if family == 'extreme':
        family = rng.choice(list(SCENARIOS))
    spacing = [round(rng.uniform(2.0, 5.0), 2) for _ in range(2)]
    if family == 'acceleration':
        # The rules put the cones about 6 m apart (D.9.1.4). The worlds have 2 m.
        spacing = [float(rng.choice((3, 4, 5, 6)))] * 2
    return {
        'family': family,
        'seed': rng.randrange(1 << 30),
        'width_m': round(rng.uniform(3.0, 4.5), 2),
        'reverse': rng.random() < 0.5,
        'mirror': rng.random() < 0.5,
        'start': round(rng.random(), 4),
        'paired': rng.random() < 0.5,
        'spacing_m': spacing,
        'phase': [round(rng.random(), 3) for _ in range(2)],
        'placement_sigma_m': round(rng.uniform(0.0, 0.08), 3),
        'gate': rng.random() < 0.7,
        # The crew does not put the car down exactly in the middle.
        'offset': [round(rng.gauss(0.0, 0.1), 3), round(rng.gauss(0.0, 0.03), 4)],
    }


def _draw_fault(rng, name):
    if name in LARGEST:
        size = LARGEST[name] * rng.random() ** 2
        return {'size': round(size * (rng.choice((-1, 1)) if name in SIGNED else 1), 5)}
    if name == 'missing' or name == 'wrong_color':
        # Each entry is a place in the list of cones, from 0 to 1.
        count = 1 + int(6 * rng.random() ** 2)
        if name == 'missing' and count > 1 and rng.random() < 0.4:
            # Neighbors, as after another car or behind a person. next_to counts from a cone.
            first = round(rng.random(), 5)
            return {'cones': [[first, k] for k in range(count)]}
        return {'cones': [[round(rng.random(), 5), 0] for _ in range(count)]}
    if name == 'spare_cones':
        # Real cones that are not part of the lane: [part of the lap, m outside the line].
        return {'cones': [[round(rng.random(), 5),
                           round(rng.choice((-1, 1)) * rng.uniform(0.5, 6.0), 2)]
                          for _ in range(1 + int(8 * rng.random() ** 2))]}
    if name == 'map_gaps':
        # [part of the lap, s without any cone map].
        return {'gaps': sorted(
            [round(rng.random(), 5), round(0.2 + 1.3 * rng.random() ** 2, 2)]
            for _ in range(1 + int(3 * rng.random() ** 2)))}
    if name == 'pose_jump':
        size = 3.0 * rng.random() ** 2
        angle = rng.uniform(-math.pi, math.pi)
        return {'at': round(rng.random(), 5), 'x_m': round(size * math.cos(angle), 3),
                'y_m': round(size * math.sin(angle), 3),
                'yaw_rad': round(0.3 * rng.uniform(-1, 1) * rng.random(), 4)}
    raise ValueError(f'unknown fault {name!r}')


def draw_case(seed, only=None):
    """
    Return the case of one seed.

    ``only`` limits the faults to these names and always takes one of them. An
    empty list gives the course without a fault.
    """
    rng = random.Random(f'lhr_stress {seed}')
    course = draw_course(rng)
    camera = rng.random() < 0.7
    count = rng.choices((0, 1, 2, 3, 4), (5, 35, 30, 20, 10))[0]
    names = [name for name in (ALL if only is None else only)
             if camera or name not in COLOR_FAULTS]
    if only:
        count = max(1, count)
    faults = {}
    for name in rng.sample(names, min(count, len(names))):
        faults[name] = _draw_fault(rng, name)
    return {'seed': seed, 'course': course, 'camera': camera,
            'faults': dict(sorted(faults.items()))}


def size_of(name, fault):
    """Return one number for how large a fault is, to sort and to print."""
    if 'size' in fault:
        return fault['size']
    if name == 'pose_jump':
        return math.hypot(fault['x_m'], fault['y_m'])
    if name == 'map_gaps':
        return max(gap for _, gap in fault['gaps'])
    return float(len(fault['cones']))


def smaller(name, fault):
    """Yield smaller versions of a fault, the boldest first."""
    if 'size' in fault:
        for part in (0.5, 0.75, 0.9):
            yield {'size': round(fault['size'] * part, 5)}
        return
    if name == 'pose_jump':
        for part in (0.5, 0.75):
            yield {**fault, **{key: round(fault[key] * part, 4)
                               for key in ('x_m', 'y_m', 'yaw_rad')}}
        if fault['yaw_rad']:
            yield {**fault, 'yaw_rad': 0.0}
        return
    key = 'gaps' if name == 'map_gaps' else 'cones'
    items = fault[key]
    if len(items) > 1:
        half = len(items) // 2
        yield {key: items[:half]}
        yield {key: items[half:]}
        if len(items) > 2:
            for i in range(len(items)):
                yield {key: items[:i] + items[i + 1:]}
    if name == 'map_gaps':
        for part in (0.5, 0.75, 0.9):
            yield {key: [[at, round(gap * part, 2)] for at, gap in items]}


def without(case, name):
    """Return the case without one fault."""
    result = copy.deepcopy(case)
    del result['faults'][name]
    return result


def describe(faults):
    """Return one line about the faults of a case."""
    return ', '.join(f'{name} {size_of(name, fault):.3g}'
                     for name, fault in faults.items()) or 'no fault'
