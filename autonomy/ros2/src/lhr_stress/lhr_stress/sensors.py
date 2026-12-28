"""
What the LiDAR and the camera see, with the faults of the case.

One point stands for each cone, because the point clouds of real cones are the
job of the Gazebo gate. The detector then builds its cone map from the points,
as on the car. Beams to the ground behind a place in the map show the detector
that nothing stands there, so its rule to remove a cone also runs.
"""

from collections import deque
import math

from lhr_stress.faults import NOMINAL
import numpy as np

CAMERA_HALF_VIEW = math.radians(55.0)
CAMERA_RANGE_M = 15.0
CAMERA_HIT_RATE = 0.9      # part of the images with a color for a cone in view
FULL_DETECTION_M = 12.0    # nearer than this, each scan sees each cone
POINT_HEIGHT_M = 0.25      # inside the band of the detector
POINT_NOISE_M = 0.02
BEAM_HEIGHT_M = 0.19       # where a ground beam passes over an empty place
BEAM_RANGE_M = 15.0        # the detector takes no longer beam as proof
# A Mid-360 frame has 20000 points in 360 by 59 degrees. So 46 / r^2 of them
# cross the window that the detector looks at, r meters away.
BEAMS_AT_1_M = 46.0
FLIP = {'blue': 'yellow', 'yellow': 'blue'}


def _pick(places, count):
    """Return the cone indices of the entries [part of the list, how many further]."""
    return sorted({(int(at * count) + further) % count for at, further in places})


class Sensors:
    """The cones as the LiDAR and the camera see them."""

    def __init__(self, case, course, vehicle, streams):
        faults = case['faults']
        self._streams = streams
        self._sizes = {name: fault.get('size', 0.0) for name, fault in faults.items()}
        lane_cones = sum(kind != 'orange_large' for kind in course.kinds)
        self.missing = _pick(faults.get('missing', {}).get('cones', []), lane_cones)
        self.wrong = _pick(faults.get('wrong_color', {}).get('cones', []), lane_cones)
        spare = []
        for at, beside in faults.get('spare_cones', {}).get('cones', []):
            i = int(at * len(course.center)) % len(course.center)
            across = math.copysign(course.width_m / 2.0, beside) + beside
            spare.append(course.center[i] + across * np.array(
                [-math.sin(course.yaw[i]), math.cos(course.yaw[i])]))
        self.spare = np.array(spare).reshape(-1, 2)
        self.cones = np.vstack([course.cones, self.spare])
        self._visible = np.ones(len(self.cones), dtype=bool)
        self._visible[self.missing] = False
        # An orange cone with a wrong color looks blue.
        self._colors = [FLIP.get(kind, 'blue') if i in self.wrong else kind.split('_')[0]
                        for i, kind in enumerate(course.kinds)] + ['orange'] * len(self.spare)
        self._has_color = streams['fixed'].random(len(self.cones)) >= self._size('no_color')
        self._range = NOMINAL['range_m'] - self._size('short_range')
        self._half_view = math.radians(NOMINAL['fov_deg'] - self._size('narrow_view')) / 2.0
        turn = self._size('mount_yaw')
        self._turn = np.array([[math.cos(turn), math.sin(turn)],
                               [-math.sin(turn), math.cos(turn)]])
        self._mount = vehicle.lidar_position_m
        self._camera_x = vehicle.stereo_camera.position_m[0]
        # Places of recent false detections, in the car's map. Beams empty them again.
        self._ghosts = deque(maxlen=60)

    def _size(self, name):
        return self._sizes.get(name, 0.0)

    def scan(self, truth, estimate, places):
        """
        Return one scan as points around the LiDAR, in the axes of the car.

        ``places`` are the cones of the detector's map.
        """
        x, y, yaw = truth
        c, s = math.cos(yaw), math.sin(yaw)
        delta = self.cones - (x, y)
        ahead = delta[:, 0] * c + delta[:, 1] * s - self._mount[0]
        beside = -delta[:, 0] * s + delta[:, 1] * c
        distance = np.maximum(np.hypot(ahead, beside), 1e-3)
        count = len(self.cones)
        # Each stream gives the same count of numbers in each scan, whatever is in view.
        # So a change of one fault does not move the numbers of the others.
        detected = self._streams['detect'].random(count)
        missed = self._streams['miss'].random(count)
        noise = self._streams['position'].standard_normal((count, 2))
        in_view = (distance < self._range) & (distance > 0.5) & (
            np.abs(np.arctan2(beside, ahead)) < self._half_view)
        seen = in_view & self._visible & (missed >= self._size('miss_rate')) & (
            detected < (FULL_DETECTION_M / distance) ** 2)
        sigma = math.hypot(POINT_NOISE_M, self._size('position_noise'))
        flat = np.column_stack([ahead, beside])
        height = POINT_HEIGHT_M - self._mount[2]
        rows = [np.column_stack([
            flat[seen] @ self._turn + sigma * noise[seen], np.full(int(seen.sum()), height)])]
        rows += self._false_points(estimate, height)
        rows += self._ground_beams(estimate, places, flat[in_view])
        return np.vstack(rows).astype(np.float32)

    def _false_points(self, estimate, height):
        """Return the false detections of one scan: up to four, at random places."""
        ex, ey, eyaw = estimate
        ec, es = math.cos(eyaw), math.sin(eyaw)
        rows = []
        for k, (happens, far, side) in enumerate(self._streams['ghost'].random((4, 3))):
            if happens >= min(1.0, self._size('ghosts') - k):
                continue
            r, angle = 2.0 + 13.0 * far, (2.0 * side - 1.0) * self._half_view
            gx, gy = r * math.cos(angle), r * math.sin(angle)
            rows.append(np.array([[gx, gy, height]]))
            base = gx + self._mount[0]
            self._ghosts.append((ex + ec * base - es * gy, ey + es * base + ec * gy))
        return rows

    def _ground_beams(self, estimate, places, cones):
        """Return ground points behind each place of the map where no cone blocks the beam."""
        draws = self._streams['beam'].random(512)
        empty = [(px, py) for px, py, _ in places] + list(self._ghosts)
        if not empty:
            return []
        ex, ey, eyaw = estimate
        ec, es = math.cos(eyaw), math.sin(eyaw)
        place = np.array(empty) - (ex, ey)
        px = place[:, 0] * ec + place[:, 1] * es - self._mount[0]
        py = -place[:, 0] * es + place[:, 1] * ec
        pr = np.hypot(px, py)
        crossing = 1.0 - np.exp(-BEAMS_AT_1_M / np.maximum(pr, 0.5) ** 2)
        use = (pr > 1.5) & (pr < min(BEAM_RANGE_M, self._range)) & (
            draws[np.arange(len(pr)) % len(draws)] < crossing) & (
            np.abs(np.arctan2(py, px)) < self._half_view)
        ends = np.column_stack([px, py])[use]
        ends = ends * (self._mount[2] / (self._mount[2] - BEAM_HEIGHT_M))
        if len(ends) and len(cones):
            reach = np.hypot(*ends.T)[:, None]
            along = ends / reach
            forward = along @ cones.T
            side = np.abs(along[:, :1] * cones[:, 1] - along[:, 1:] * cones[:, 0])
            # The first part of the beam passes over the cones, which are 0.3 m tall.
            blocked = (side < 0.12) & (forward > 0.65 * reach) & (forward < reach + 0.1)
            ends = ends[~blocked.any(axis=1)]
        return [np.column_stack([ends, np.full(len(ends), -self._mount[2])])]

    def colors(self, truth, estimate, ids, places):
        """Return {cone id: color} for the cones of the map that the camera sees."""
        draws = self._streams['color'].random((256, 2))
        if not len(places):
            return {}
        ex, ey, eyaw = estimate
        c, s = math.cos(eyaw), math.sin(eyaw)
        place = np.array([(px, py) for px, py, _ in places]) - (ex, ey)
        ahead = place[:, 0] * c + place[:, 1] * s
        beside = -place[:, 0] * s + place[:, 1] * c
        far = np.hypot(ahead - self._camera_x, beside)
        in_view = (far < CAMERA_RANGE_M) & (far > 1.0) & (
            np.abs(np.arctan2(beside, ahead - self._camera_x)) < CAMERA_HALF_VIEW)
        tx, ty, tyaw = truth
        tc, ts = math.cos(tyaw), math.sin(tyaw)
        observed = {}
        for i in np.flatnonzero(in_view):
            # The camera sees the real cone in this direction, if one stands there.
            x = tx + tc * ahead[i] - ts * beside[i]
            y = ty + ts * ahead[i] + tc * beside[i]
            gap = np.hypot(self.cones[:, 0] - x, self.cones[:, 1] - y)
            nearest = int(gap.argmin())
            seen, wrong = draws[ids[i] % len(draws)]
            if gap[nearest] > 0.6 or not self._has_color[nearest] or seen > CAMERA_HIT_RATE:
                continue
            color = self._colors[nearest]
            if wrong < self._size('color_noise'):
                color = FLIP.get(color, 'blue')
            observed[ids[i]] = color
        return observed
