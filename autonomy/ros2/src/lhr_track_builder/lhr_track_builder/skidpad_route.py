"""The ordered skidpad route and the car's place on it, in the layout frame."""

import math

from lhr_trackgen.skidpad_geometry import route_points, SkidpadLaps
import numpy as np

SEGMENTS = ('ENTRY', 'RIGHT_1', 'RIGHT_2', 'LEFT_1', 'LEFT_2', 'EXIT')
# How far past a segment's end the projection may look before the timing
# line has moved the car onto the next segment, and how far past it the car
# may get without that crossing before it counts as lost.
_LOOK_PAST_M = 1.5
_MISSED_LINE_M = 1.0


class SkidpadRoute:
    """
    Follow one finite traversal of the figure eight, whose circles repeat.

    The repeated circles share every coordinate, so a nearest-point search
    over the whole route cannot tell the first right lap from the second.
    Progress is searched only just ahead of where the car already is, and
    only the timing line (SkidpadLaps) moves it from one circle lap to the
    next.
    """

    def __init__(self, start_y, exit_y, max_cte, spacing=0.2):
        points, ends = route_points(start_y, exit_y, spacing)
        self.points = np.asarray(points)
        self.ends = np.asarray(ends)
        self.arc = np.r_[0.0, np.cumsum(np.linalg.norm(np.diff(self.points, axis=0), axis=1))]
        self.max_cte = max_cte
        self.laps = SkidpadLaps()
        self.segment = 0
        self.progress = 0.0
        self.cte = 0.0
        self.fault = ''

    @property
    def label(self):
        return SEGMENTS[self.segment]

    @property
    def done(self):
        """Return whether the car has reached the end of the exit lane."""
        return self.segment == len(SEGMENTS) - 1 and self.progress >= self.arc[-1] - 0.3

    def update(self, x, y, yaw):
        """Feed one layout-frame pose; sets fault if the car has left the route."""
        if self.fault:
            return
        if self.laps.update(x, y, yaw) is not None and self.segment < len(SEGMENTS) - 1:
            self.progress = max(self.progress, float(self.ends[self.segment]))
            self.segment += 1
        if self.laps.failed:
            self.fault = self.laps.failed
            return
        low = self.progress - 1.0
        high = min(self.progress + 3.0, self.ends[self.segment] + _LOOK_PAST_M)
        index = np.flatnonzero((self.arc[1:] >= low) & (self.arc[:-1] <= high))
        if not len(index):
            self.fault = 'no route segment near the car'
            return
        a = self.points[index]
        vector = self.points[index + 1] - a
        fraction = np.clip(np.sum((np.array([x, y]) - a) * vector, axis=1)
                           / np.sum(vector * vector, axis=1), 0.0, 1.0)
        distance = np.linalg.norm(a + fraction[:, None] * vector - [x, y], axis=1)
        # A segment pointing against the car is never where it is.
        distance[vector @ np.array([math.cos(yaw), math.sin(yaw)]) <= 0.0] = np.inf
        best = int(np.argmin(distance))
        self.cte = float(distance[best])
        if not math.isfinite(self.cte) or self.cte > self.max_cte:
            self.fault = f'{self.cte:.2f} m off the route on {self.label}'
            return
        i = index[best]
        self.progress = max(self.progress, float(
            self.arc[i] + fraction[best] * (self.arc[i + 1] - self.arc[i])))
        if (self.segment < len(SEGMENTS) - 1
                and self.progress > self.ends[self.segment] + _MISSED_LINE_M):
            self.fault = f'passed the timing line on {self.label} without a lap'

    def window(self, ahead, behind=0.5):
        """Return the route points from just behind the car to ahead metres on."""
        keep = (self.arc >= self.progress - behind) & (self.arc <= self.progress + ahead)
        return self.points[keep]
