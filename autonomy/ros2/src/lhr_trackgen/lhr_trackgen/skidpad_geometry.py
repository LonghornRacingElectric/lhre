"""
FSAE skidpad layout (D.10.1, DD.4.3) and its timed-lap count (D.10.1.3.c).

Everything here is in the layout frame: the origin is on the timing line,
midway between the two circle centers, +x points at the right circle's
center and +y is the way the car crosses the line on every lap. The car
stages on -y, drives the right circle clockwise twice, the left circle
counterclockwise twice, and exits along +y. The planner, the mission
manager and the metrics all read the layout from this one module, so the
course they agree on is the course the world was generated from.
"""

import math

from lhr_trackgen.cone_geometry import CONE_SPECS

CENTER_SEPARATION = 18.25           # D.10.1: circle centers 18.25 m apart
INNER_RADIUS = 15.25 / 2.0          # D.10.1: inner circles 15.25 m across
OUTER_RADIUS = 21.25 / 2.0          # D.10.1: outer circles 21.25 m across
MID_RADIUS = (INNER_RADIUS + OUTER_RADIUS) / 2.0
LANE_HALF_WIDTH = (OUTER_RADIUS - INNER_RADIUS) / 2.0  # the 3.0 m path and lanes
STAGING_M = 15.0                    # DD.4.3: foremost part 15 m before the line
STOP_ZONE_M = 25.0                  # DD.4.3: full stop within 25 m past the finish
INNER_CONES = 17                    # DD.4.3: 17 pylons inside each inner circle
OUTER_CONES = 13                    # D.10: 13 pylons outside each outer circle
LAP_SEQUENCE = ('right', 'right', 'left', 'left')

# Cones stand outside the 3.0 m path with their bases on the lines, so the
# path stays clear and a cone center is half a base off its line.
_HALF_BASE = CONE_SPECS['blue'].base_width_m / 2.0
INNER_CONE_RADIUS = INNER_RADIUS - _HALF_BASE
OUTER_CONE_RADIUS = OUTER_RADIUS + _HALF_BASE
LANE_CONE_X = LANE_HALF_WIDTH + _HALF_BASE
# The outer rings leave the quarter facing the crossing open. Their end
# cones stand at the mouths of the entry and exit lanes, where the outer
# line meets the lane edge, with the base touching both, so neither the
# path nor the lanes lose any of their 3.0 m; the rest share the arc evenly,
# about 22.4 degrees apart.
OUTER_MOUTH_ANGLE = math.acos((CENTER_SEPARATION / 2.0 - LANE_CONE_X) / OUTER_CONE_RADIUS)
OUTER_SPACING = 2.0 * (math.pi - OUTER_MOUTH_ANGLE) / (OUTER_CONES - 1)
# Lane cones start 1.92 m past those mouth cones (|y| = 7.68), so no two
# cones are closer than 1.9 m, clear of the LiDAR detector's 1.5 m
# association radius.
LANE_FIRST_M = 9.6
LANE_SPACING_M = 2.0
ENTRY_LANE_M = 21.6                 # behind the staged car
EXIT_LANE_M = 25.6                  # past the stop zone
# Large orange cones before and after the timing line, inside each inner
# circle, halfway between the crossing cone and its neighbor. The rules
# give no coordinates; this placement keeps them 1.95 m from every cone.
TIMING_CONE_RADIUS = 6.0
TIMING_CONE_ANGLE = math.pi / INNER_CONES


def circle_center(side):
    """Return the center of the 'left' or 'right' circle."""
    return (CENTER_SEPARATION / 2.0 if side == 'right' else -CENTER_SEPARATION / 2.0, 0.0)


def skidpad_cones():
    """
    Return the rules layout as {kind: [(x, y), ...]} with CONE_SPECS kinds.

    Blue is the left boundary and yellow the right in the driving direction:
    the right circle is driven clockwise, so its inner ring is yellow and its
    outer ring blue, and the left circle the other way round.
    """
    cones = {'blue': [], 'yellow': [], 'orange_small': [], 'orange_large': []}
    for side in ('left', 'right'):
        cx, _ = circle_center(side)
        # The inner ring's first cone stands beside the crossing.
        phase = 0.0 if side == 'left' else math.pi
        inner = [(cx + INNER_CONE_RADIUS * math.cos(phase + 2 * math.pi * i / INNER_CONES),
                  INNER_CONE_RADIUS * math.sin(phase + 2 * math.pi * i / INNER_CONES))
                 for i in range(INNER_CONES)]
        phase = OUTER_MOUTH_ANGLE if side == 'left' else OUTER_MOUTH_ANGLE - math.pi
        outer = [(cx + OUTER_CONE_RADIUS * math.cos(phase + OUTER_SPACING * i),
                  OUTER_CONE_RADIUS * math.sin(phase + OUTER_SPACING * i))
                 for i in range(OUTER_CONES)]
        cones['blue' if side == 'left' else 'yellow'].extend(inner)
        cones['yellow' if side == 'left' else 'blue'].extend(outer)
        for sign in (-1.0, 1.0):
            angle = (TIMING_CONE_ANGLE if side == 'left' else math.pi - TIMING_CONE_ANGLE)
            cones['orange_large'].append((cx + TIMING_CONE_RADIUS * math.cos(angle),
                                          sign * TIMING_CONE_RADIUS * math.sin(angle)))
    for x in (-LANE_CONE_X, LANE_CONE_X):
        y = LANE_FIRST_M
        while y <= EXIT_LANE_M + 1e-9:
            if y <= ENTRY_LANE_M + 1e-9:
                cones['orange_small'].append((x, -y))
            cones['orange_small'].append((x, y))
            y += LANE_SPACING_M
    return cones


def staging_y(nose_m):
    """Return base_link's y when the car's foremost part is STAGING_M before the line."""
    return -(STAGING_M + nose_m)


def route_points(start_y, end_y, spacing=0.2, radius=MID_RADIUS):
    """
    Return the ordered route as (points, segment_end_arcs) in the layout frame.

    Segments: entry up the lane to the line, the right circle twice
    clockwise, the left circle twice counterclockwise, then the exit lane to
    end_y. Every circle starts and ends at the crossing, heading +y.
    """
    if not start_y < 0.0 < end_y or not 0 < spacing <= 1.0:
        raise ValueError('route needs start_y < 0 < end_y and a spacing in (0, 1] m')
    points = []

    def straight(y0, y1):
        n = max(1, math.ceil((y1 - y0) / spacing))
        return [(0.0, y0 + (y1 - y0) * i / n) for i in range(n + 1)]

    def circle(side):
        cx, _ = circle_center(side)
        n = max(8, math.ceil(2 * math.pi * radius / spacing))
        # Right: clockwise from angle pi; left: counterclockwise from angle 0.
        start, step = ((math.pi, -2 * math.pi / n) if side == 'right'
                       else (0.0, 2 * math.pi / n))
        return [(cx + radius * math.cos(start + step * i), radius * math.sin(start + step * i))
                for i in range(n + 1)]

    ends = []
    for piece in (straight(start_y, 0.0), *(circle(side) for side in LAP_SEQUENCE),
                  straight(0.0, end_y)):
        points.extend(piece if not points else piece[1:])
        ends.append(len(points) - 1)
    arcs = [0.0]
    for a, b in zip(points, points[1:]):
        arcs.append(arcs[-1] + math.dist(a, b))
    return points, [arcs[i] for i in ends]


def to_layout(x, y, yaw, layout):
    """Express a map pose (x, y, yaw) in the frame of the layout pose (x0, y0, yaw0)."""
    x0, y0, yaw0 = layout
    c, s = math.cos(yaw0), math.sin(yaw0)
    dx, dy = x - x0, y - y0
    return c * dx + s * dy, -s * dx + c * dy, _wrap(yaw - yaw0)


def from_layout(x, y, layout):
    """Express a layout-frame point in the map frame."""
    x0, y0, yaw0 = layout
    c, s = math.cos(yaw0), math.sin(yaw0)
    return x0 + c * x - s * y, y0 + s * x + c * y


def layout_from_staging(x, y, yaw, nose_m):
    """Return the layout pose implied by a car staged per DD.4.3, from its pose."""
    ahead = STAGING_M + nose_m
    return (x + ahead * math.cos(yaw), y + ahead * math.sin(yaw), _wrap(yaw - math.pi / 2.0))


def _wrap(angle):
    return math.atan2(math.sin(angle), math.cos(angle))


class SkidpadLaps:
    """
    Count timed laps from layout-frame poses, as D.10.1.3.c defines them.

    A lap is one forward crossing of the timing line to the next. Which
    circle it went round comes from the heading the car turned through in
    between, not from where the planner says it is: clockwise is a right
    lap, counterclockwise a left one. The first crossing starts the clock.
    A crossing after less than three quarters of a turn is jitter on the
    line, not a lap, so it neither counts nor resets the turn. A pose with a
    NaN or an infinity is skipped (#406): one NaN yaw made the turn NaN, and
    the next crossing then counted as a left lap.
    """

    def __init__(self, gate_half_width=LANE_HALF_WIDTH, max_heading_error=math.pi / 3.0):
        self.gate_half_width = gate_half_width
        self.max_heading_error = max_heading_error
        self.started = False
        self.laps = []
        self.failed = ''
        self._turn = 0.0
        self._last = None

    @property
    def complete(self):
        """Return whether the full sequence is done, in order."""
        return not self.failed and tuple(self.laps) == LAP_SEQUENCE

    def update(self, x, y, yaw):
        """Feed one layout-frame pose; return 'start', 'right', 'left' or None."""
        if not (math.isfinite(x) and math.isfinite(y) and math.isfinite(yaw)):
            return None
        event = None
        if self._last is not None:
            lx, ly, lyaw = self._last
            self._turn += _wrap(yaw - lyaw)
            if ly < 0.0 <= y:
                cx = lx + (x - lx) * -ly / (y - ly)
                if (abs(cx) <= self.gate_half_width
                        and abs(_wrap(yaw - math.pi / 2.0)) <= self.max_heading_error):
                    event = self._cross()
        self._last = (x, y, yaw)
        return event

    def _cross(self):
        if not self.started:
            self.started, self._turn = True, 0.0
            return 'start'
        if abs(self._turn) < 1.5 * math.pi or self.failed or self.complete:
            return None
        lap = 'right' if self._turn < 0.0 else 'left'
        self._turn = 0.0
        expected = LAP_SEQUENCE[len(self.laps)]
        self.laps.append(lap)
        if lap != expected:
            self.failed = f'lap {len(self.laps)} went {lap}, the sequence needs {expected}'
        return lap
