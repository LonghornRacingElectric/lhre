"""
Track builder logic without ROS: cone pairing and centerline chaining.

The node in ``track_builder_node`` is a shell over ``TrackBuilderCore``. The
C++ core in ``lhr_track_builder_core`` has the same API, so the tests and the
parity adapter run on both.
"""

from dataclasses import dataclass, fields
import math
from typing import List, NamedTuple, Protocol, Sequence, Tuple

from lhr_track_builder.centerline import pair_classified_cones
import numpy as np
from scipy.spatial import Delaunay, QhullError


PathPoint = Tuple[float, float]
ConeColor = str | None
Edge = Tuple[int, int]

# The width filter also accepts consecutive cones on one boundary, which lean further than this.
MAX_PAIR_LEAN_RAD = math.radians(30.0)
# A boundary pair beside the current gate runs across it, so it turns further than this.
MAX_PAIR_TURN_RAD = math.radians(45.0)
# Lets the chain bridge sparse or wide sections past the normal step and width limits.
FALLBACK_FACTOR = 2.0
# Keeps pure_pursuit's curvature window at the resolution it was tuned for.
MAX_PUBLISHED_SPACING_M = 1.5
# Ends a whole-lap chain, because pure_pursuit takes an open path.
LOOP_ARC_FACTOR = 4.0
# Blue cones mark the left of travel and yellow the right.
COLOR_SIDE = {'blue': 1, 'yellow': -1}
# The chaining algorithms that pick each step's direction inside a sector.
SECTOR_CHAINING = ('constrained_greedy', 'fixed_width_beam_search')


class ConePair(NamedTuple):
    """Geometry of the cone pair behind one centerline candidate."""

    axis: Tuple[float, float]  # unit vector from one cone to the other
    wide: bool  # wider than track_width + track_width_tolerance
    confirmed: bool  # known blue/yellow colors make it a cross-track pair
    # Unit travel direction across the pair that puts blue on the left and
    # yellow on the right, from any one known color; None without colors.
    forward: Tuple[float, float] | None = None


class PairingAlgorithm(Protocol):
    """Pair cones to produce candidate centerline points."""

    def __call__(self) -> List[PathPoint]:
        """Return candidate centerline points."""
        ...


class ChainingAlgorithm(Protocol):
    """Order points into a path beginning at a specified point."""

    def __call__(
        self, points: List[PathPoint], start: int,
        pairs: List[ConePair | None] | None = None,
    ) -> List[PathPoint]:
        """Return the points in path order."""
        ...


def split_long_steps(points: List[PathPoint]) -> List[PathPoint]:
    """Insert evenly spaced points so no step exceeds MAX_PUBLISHED_SPACING_M."""
    result = points[:1]
    for start, end in zip(points, points[1:]):
        count = math.ceil(math.dist(start, end) / MAX_PUBLISHED_SPACING_M)
        result.extend(
            (start[0] + (end[0] - start[0]) * k / count,
             start[1] + (end[1] - start[1]) * k / count)
            for k in range(1, count))
        result.append(end)
    return result


# Cone sides in ``TrackBuilderCore.cones`` observations.
LEFT = 0
RIGHT = 1
UNKNOWN = 2


@dataclass
class TrackBuilderConfig:
    """The node's parameters, with their defaults."""

    frame_id: str = 'map'
    publish_hz: float = 5.0
    max_points: int = 200
    pairing_strategy: str = 'boundary'
    cone_topic: str = '/lhr/sensor/cones_detected'
    track_width: float = 3.5
    track_width_tolerance: float = 1.0
    planning_horizon_m: float = 30.0
    max_path_gap_m: float = 4.0
    max_path_turn_deg: float = 60.0
    boundary_use_color: bool = True
    chaining_alg: str = 'constrained_greedy'
    min_step_m: float = 0.3
    max_step_m: float = 4.0
    max_turn_deg: float = 70.0
    distance_weight: float = 1.0
    heading_weight: float = 1.0
    beam_width: int = 3
    beam_depth: int = 10


FLOAT_PARAMETERS = tuple(f.name for f in fields(TrackBuilderConfig) if f.type is float)


class TrackBuilderCore:
    """Pair cones and chain the midpoints into a centerline."""

    def __init__(self, config: TrackBuilderConfig):
        """Validate the configuration and start with no cones and no odometry."""
        # A NaN fails every comparison, so without this a bad value would only
        # show as a wrong path (#565).
        for name in FLOAT_PARAMETERS:
            if not math.isfinite(getattr(config, name)):
                raise ValueError(f'Set {name} to a finite value.')
        self._max_points = config.max_points
        self._pairing_strategy = config.pairing_strategy
        self._track_width = config.track_width
        self._track_width_tol = config.track_width_tolerance
        self._boundary_use_color = config.boundary_use_color
        self._chaining_alg = config.chaining_alg
        self._min_step_m = config.min_step_m
        self._max_step_m = config.max_step_m
        max_turn_deg = config.max_turn_deg
        self._distance_weight = config.distance_weight
        self._heading_weight = config.heading_weight
        if not 0.0 <= self._min_step_m < self._max_step_m:
            raise ValueError('Require 0 <= min_step_m < max_step_m')
        if not 0.0 < max_turn_deg <= 180.0:
            raise ValueError('Require 0 < max_turn_deg <= 180')
        if (self._distance_weight < 0.0 or self._heading_weight < 0.0
                or max(self._distance_weight, self._heading_weight) == 0.0):
            raise ValueError(
                'Chaining weights must be nonnegative with at least one positive')
        self._max_turn_rad = math.radians(max_turn_deg)
        self._beam_width = config.beam_width
        self._beam_depth = config.beam_depth
        for name, value in (
            ('beam_width', self._beam_width), ('beam_depth', self._beam_depth),
        ):
            if type(value) is not int or value <= 0:
                raise ValueError(f'{name} must be a positive integer')

        self._planning_horizon = float(config.planning_horizon_m)
        self._max_path_gap = float(config.max_path_gap_m)
        self._min_turn_cos = math.cos(math.radians(float(config.max_path_turn_deg)))

        # Stored cone positions grouped by known color, keyed by marker ID.
        self._left_cones: dict = {}
        self._right_cones: dict = {}
        self._unknown_cones: dict = {}
        self._dropped_cones = 0
        self._pairing_algorithm = self._get_pairing_algorithm()
        self._chaining_algorithm = self._get_chaining_algorithm()

        self._veh_x = 0.0
        self._veh_y = 0.0
        self._veh_yaw = 0.0
        self._have_odom = False
        self._odom_finite = True

    def cones(self, observations: Sequence[Tuple[int, int, float, float]]) -> None:
        """
        Replace the cone map with (side, id, x, y) observations. A repeated ID moves.

        A cone with a NaN or an infinite coordinate is dropped and counted in
        ``dropped_cones`` (#555). Delaunay raises on a NaN, and the node would
        then fail on every tick until the next cone map.
        """
        sides: Tuple[dict, dict, dict] = ({}, {}, {})
        dropped = 0
        for side, cone_id, x, y in observations:
            cones = sides[side]
            if math.isfinite(x) and math.isfinite(y):
                cones[cone_id] = (x, y)
            else:
                dropped += 1
        self._left_cones, self._right_cones, self._unknown_cones = sides
        self._dropped_cones = dropped

    def odom(self, x: float, y: float, yaw: float) -> None:
        """Store the vehicle pose."""
        self._veh_x = x
        self._veh_y = y
        self._veh_yaw = yaw
        self._have_odom = True
        self._odom_finite = all(math.isfinite(value) for value in (x, y, yaw))

    def tick(self) -> List[PathPoint]:
        """
        Return the centerline to publish; empty when there is none.

        With ``odom_finite`` false, it is empty and the node publishes
        nothing. The path starts at the car, so no path is right.
        """
        if not self._odom_finite:
            return []
        return self._pairing_algorithm()

    @property
    def odom_finite(self) -> bool:
        """Return False while the last pose has a NaN or an infinity (#565)."""
        return self._odom_finite

    @property
    def left_cones(self) -> dict:
        """Return the blue cones by ID."""
        return dict(self._left_cones)

    @property
    def right_cones(self) -> dict:
        """Return the yellow cones by ID."""
        return dict(self._right_cones)

    @property
    def unknown_cones(self) -> dict:
        """Return the cones of unknown color by ID."""
        return dict(self._unknown_cones)

    @property
    def dropped_cones(self) -> int:
        """Return how many non-finite cones the last cones() call dropped."""
        return self._dropped_cones

    def _compute_midpoints(self) -> List[PathPoint]:
        """Pair cones and return candidate centerline points."""
        return self._pairing_algorithm()

    def _get_pairing_algorithm(self) -> PairingAlgorithm:
        if self._pairing_strategy == 'boundary_graph':
            return self._pair_boundary_graph
        algorithms: dict[str, PairingAlgorithm] = {
            'nearest': self._pair_nearest,
            'boundary': self._pair_boundary,
            'classified': self._pair_classified,
        }

        try:
            return algorithms[self._pairing_strategy]
        except KeyError as error:
            choices = ', '.join(algorithms)
            message = (
                f'Unknown pairing_strategy {self._pairing_strategy!r}; '
                f'choose {choices}'
            )
            raise ValueError(message) from error

    def _pair_classified(self) -> List[PathPoint]:
        """Pair inferred left/right cones once within the track-width gate."""
        left = [position for _, position in sorted(self._left_cones.items())]
        right = [position for _, position in sorted(self._right_cones.items())]
        midpoints = pair_classified_cones(
            left,
            right,
            self._track_width,
            self._track_width_tol,
        )

        return self.chain_midpoints(midpoints)

    def _pair_nearest(self) -> List[PathPoint]:
        """
        Pair each left cone with the nearest unpaired right cone.

        After pairing, the configured chaining algorithm orders the
        midpoints, starting nearest the vehicle when odometry is available.

        This is a method to benchmark.
        """
        if not self._left_cones or not self._right_cones:
            return []

        right_items = list(self._right_cones.items())
        used_right: set = set()
        midpoints: List[PathPoint] = []

        for lid in sorted(self._left_cones.keys()):
            lx, ly = self._left_cones[lid]
            best_dist = float('inf')
            best_idx = -1

            for j, (_rid, (rx, ry)) in enumerate(right_items):
                if j in used_right:
                    continue
                d = (lx - rx) ** 2 + (ly - ry) ** 2
                if d < best_dist:
                    best_dist = d
                    best_idx = j

            if best_idx >= 0:
                used_right.add(best_idx)
                rx, ry = right_items[best_idx][1]
                midpoints.append(((lx + rx) / 2.0, (ly + ry) / 2.0))

        return self.chain_midpoints(midpoints)

    def _pair_boundary(self) -> List[PathPoint]:
        """Filter Delaunay edges by track width and optionally by cone color."""
        return self.chain_midpoints(*self.boundary_candidates())

    def boundary_candidates(self) -> Tuple[List[PathPoint], List[ConePair | None]]:
        """Return the midpoints of Delaunay edges in the width filter, and their pairs."""
        blue_points = list(self._left_cones.values())
        yellow_points = list(self._right_cones.values())
        unknown_points = list(self._unknown_cones.values())
        points = blue_points + yellow_points + unknown_points
        if len(points) < 3:
            return [], []

        colors: List[ConeColor] = (
            ['blue'] * len(blue_points)
            + ['yellow'] * len(yellow_points)
            + [None] * len(unknown_points)
        )
        positions = np.array(points)

        # 1. Triangulate every cone position without using color.
        try:
            triangulation = Delaunay(positions)
        except QhullError:
            return [], []

        # 2. Extract each triangle edge once.
        edges: set[Edge] = set()
        for simplex in triangulation.simplices:
            for index in range(3):
                first = int(simplex[index])
                second = int(simplex[(index + 1) % 3])
                edges.add((min(first, second), max(first, second)))

        minimum_width = self._track_width - self._track_width_tol
        maximum_width = self._track_width + self._track_width_tol
        # Wider pairs are kept for the chain's fallback only (see ConePair).
        fallback_width = self._track_width + FALLBACK_FACTOR * self._track_width_tol

        # Disabling the color filter preserves the original geometry-only pairing.
        accepted_edges: List[Edge] = []
        for first, second in sorted(edges):
            first_color = colors[first]
            second_color = colors[second]
            if (self._boundary_use_color and first_color is not None
                    and first_color == second_color):
                continue

            distance = math.dist(positions[first], positions[second])
            # Delaunay never joins coincident cones, so every pair has a direction.
            if 0.0 < distance and minimum_width <= distance <= fallback_width:
                accepted_edges.append((first, second))

        # 4. Compute the midpoint of every accepted edge, and the pair's
        # geometry so the chain can reject pairs that run along the path.
        midpoints = []
        pairs: List[ConePair | None] = []
        for first, second in accepted_edges:
            delta = positions[second] - positions[first]
            length = float(np.hypot(delta[0], delta[1]))
            ux, uy = float(delta[0] / length), float(delta[1] / length)
            midpoints.append((
                float((positions[first][0] + positions[second][0]) / 2.0),
                float((positions[first][1] + positions[second][1]) / 2.0),
            ))
            side = 0
            if self._boundary_use_color:
                side = (COLOR_SIDE.get(colors[first], 0)
                        - COLOR_SIDE.get(colors[second], 0))
            forward = None
            if side:
                sign = 1.0 if side > 0 else -1.0
                forward = (-sign * uy, sign * ux)
            pairs.append(ConePair(
                (ux, uy),
                length > maximum_width,
                self._boundary_use_color and None not in (
                    colors[first], colors[second]),
                forward,
            ))
        return midpoints, pairs

    def _pair_boundary_graph(self) -> List[Tuple[float, float]]:
        """
        Pair cones across track boundaries using Delaunay triangulation.

        Connect midpoint candidates through shared triangles, then select
        a bounded forward corridor. Width alone cannot distinguish a
        cross-track pair from an edge along one boundary.
        """
        if len(self._left_cones) + len(self._right_cones) + len(self._unknown_cones) < 4:
            return []

        pts = np.array(list(self._left_cones.values()) + list(self._right_cones.values())
                       + list(self._unknown_cones.values()))

        try:
            tri = Delaunay(pts)
        except QhullError:
            return []

        # Connect cross-track edge midpoints only through shared triangles.
        # A global nearest-neighbour tour can join separate track sections or
        # run back down a boundary as previously unseen cones enter the map.
        edges = set()
        triangles = []
        for simplex in tri.simplices:
            triangle = [tuple(sorted((int(simplex[i]), int(simplex[(i + 1) % 3]))))
                        for i in range(3)]
            triangles.append(triangle)
            edges.update(triangle)

        lo = self._track_width - self._track_width_tol
        hi = self._track_width + self._track_width_tol
        # Short nearest-neighbour edges estimate each observed boundary's
        # tangent without colour labels. Long edges along that tangent are
        # skipped boundary cones, not cross-track pairs.
        tangents = {}
        for i, point in enumerate(pts):
            delta = pts - point
            distances = np.linalg.norm(delta, axis=1)
            distances[i] = np.inf
            neighbour = int(np.argmin(distances))
            if 0.5 < distances[neighbour] < lo:
                tangents[i] = delta[neighbour] / distances[neighbour]

        candidates = {}
        normals = {}
        widths = {}
        diagonal_limit = math.hypot(hi, self._max_path_gap)
        for edge in sorted(edges):
            a, b = edge
            delta = pts[b] - pts[a]
            width = float(np.linalg.norm(delta))
            if not lo <= width <= diagonal_limit:
                continue
            if any(abs(float(tangents[i] @ delta)) / width > 0.85
                   for i in (a, b) if i in tangents):
                continue
            midpoint = (pts[a] + pts[b]) / 2.0
            # A same-boundary edge that skips an observed cone is not a
            # cross-track pair. Preserve diagonals through curved corridors:
            # their midpoints connect the triangles into a continuous path.
            projection = (pts - pts[a]) @ delta / (width * width)
            closest = pts[a] + projection[:, None] * delta
            clearance = np.linalg.norm(pts - closest, axis=1)
            if np.any((projection > 1e-6) & (projection < 1.0 - 1e-6)
                      & (clearance < 0.25)):
                continue
            widths[edge] = width
            candidates[edge] = midpoint
            normals[edge] = np.array([-delta[1], delta[0]]) / width

        if not candidates or not self._have_odom:
            return []
        graph = {edge: set() for edge in candidates}
        for triangle in triangles:
            valid = [edge for edge in triangle if edge in candidates]
            for edge in valid:
                graph[edge].update(other for other in valid if other != edge)

        vehicle = np.array([self._veh_x, self._veh_y])
        heading = np.array([math.cos(self._veh_yaw), math.sin(self._veh_yaw)])
        starts = [edge for edge, midpoint in candidates.items()
                  if np.linalg.norm(midpoint - vehicle) <= self._max_path_gap * 2.5
                  and abs(float(normals[edge] @ heading)) >= self._min_turn_cos]
        # Prefer a seed with a forward graph continuation. The nearest
        # candidate may be the end of a partially observed corridor.

        def has_forward_link(edge):
            for other in graph[edge]:
                delta = candidates[other] - candidates[edge]
                gap = float(np.linalg.norm(delta))
                if gap > 1e-6 and gap <= self._max_path_gap:
                    direction = delta / gap
                    if (float(direction @ heading) >= self._min_turn_cos
                            and abs(float(normals[other] @ direction)) >= self._min_turn_cos):
                        return True
            return False

        starts = [edge for edge in starts if has_forward_link(edge)]
        if not starts:
            return []
        paths = []
        for start in starts:
            current = start
            ordered = [candidates[current]]
            visited = {current}
            direction_now = heading.copy()
            length = 0.0
            turn_cost = 0.0
            while len(ordered) < self._max_points:
                choices = []
                for edge in sorted(graph[current] - visited):
                    delta = candidates[edge] - candidates[current]
                    gap = float(np.linalg.norm(delta))
                    if gap < 1e-6 or gap > self._max_path_gap:
                        continue
                    direction = delta / gap
                    forward = float(direction @ direction_now)
                    alignment = abs(float(normals[edge] @ direction))
                    cross_width = widths[edge] * alignment
                    if (forward < self._min_turn_cos or alignment < self._min_turn_cos
                            or not lo <= cross_width <= hi):
                        continue
                    cost = (2.0 - forward - alignment
                            + abs(cross_width - self._track_width) / self._track_width)
                    choices.append((cost, gap, edge, direction))
                if not choices:
                    break
                cost, gap, edge, direction_now = min(choices, key=lambda choice: choice[:3])
                if length + gap > self._planning_horizon:
                    break
                ordered.append(candidates[edge])
                visited.add(edge)
                current = edge
                length += gap
                turn_cost += cost
            if len(ordered) < 2:
                continue
            # Do not select a nearby dead end when a continuous observed
            # corridor exists. Require some of the route ahead of the car.
            if max(float((point - vehicle) @ heading) for point in ordered) <= 0.1:
                continue
            score = (float(np.linalg.norm(candidates[start] - vehicle))
                     + self._track_width * (1.0 - abs(float(normals[start] @ heading)))
                     + 0.4 * turn_cost - 0.4 * length)
            paths.append((score, start, ordered))
        if not paths:
            return []
        ordered = min(paths, key=lambda path: path[:2])[2]
        return [tuple(point) for point in ordered]

    def chain_midpoints(
        self, midpoints: List[PathPoint],
        pairs: List[ConePair | None] | None = None,
    ) -> List[PathPoint]:
        """Order paired candidates before applying the published path cap."""
        if len(midpoints) > 2 or (midpoints and self._chaining_alg in SECTOR_CHAINING):
            if self._have_odom:
                midpoints = self.chain_path_from_vehicle(midpoints, pairs)
            else:
                midpoints = self.chain_path_without_vehicle(midpoints, pairs)
            if pairs is not None and self._chaining_alg in SECTOR_CHAINING:
                midpoints = split_long_steps(self.end_before_loop(midpoints))

        return midpoints[:self._max_points]

    def end_before_loop(self, points: List[PathPoint]) -> List[PathPoint]:
        """Cut a path where it comes back around to its own first point."""
        travelled = 0.0
        for index in range(1, len(points)):
            travelled += math.dist(points[index - 1], points[index])
            if (travelled > LOOP_ARC_FACTOR * self._max_step_m
                    and math.dist(points[index], points[0]) < self._max_step_m):
                return points[:index]
        return points

    def chain_path_from_vehicle(
        self, points: List[PathPoint],
        pairs: List[ConePair | None] | None = None,
    ) -> List[PathPoint]:
        """Chain from the vehicle and orient the result with its heading."""
        vx, vy = self._veh_x, self._veh_y
        candidates = range(len(points))
        if pairs is not None:
            # The car is between the boundaries, so it faces its first pair.
            # A pair beyond one bridged step is another part of the course,
            # and colors would let it pass the test from anywhere.
            reach = FALLBACK_FACTOR * self._max_step_m
            facing = [i for i in candidates
                      if math.dist(points[i], (vx, vy)) <= reach
                      and self._pair_faces(pairs[i], self._veh_yaw)]
            candidates = facing or candidates
        start_idx = min(
            candidates,
            key=lambda i: (points[i][0] - vx) ** 2 + (points[i][1] - vy) ** 2)

        ordered = self._chaining_algorithm(points, start_idx, pairs)

        # Sector-based algorithms choose direction before extending the path.
        if self._chaining_alg in SECTOR_CHAINING:
            return ordered

        if len(ordered) >= 2:
            dx = ordered[1][0] - ordered[0][0]
            dy = ordered[1][1] - ordered[0][1]
            path_angle = math.atan2(dy, dx)
            angle_diff = math.atan2(
                math.sin(path_angle - self._veh_yaw),
                math.cos(path_angle - self._veh_yaw))
            if abs(angle_diff) > math.pi / 2:
                ordered.reverse()

        return ordered

    def chain_path_without_vehicle(
        self, points: List[PathPoint],
        pairs: List[ConePair | None] | None = None,
    ) -> List[PathPoint]:
        """Chain from point zero when vehicle odometry is unavailable."""
        return self._chaining_algorithm(points, 0, pairs)

    def _get_chaining_algorithm(self) -> ChainingAlgorithm:
        algorithms: dict[str, ChainingAlgorithm] = {
            'greedy': self._greedy_chain_path,
            'constrained_greedy': self._constrained_greedy,
            'fixed_width_beam_search': self._fixed_width_beam_search,
        }
        try:
            return algorithms[self._chaining_alg]
        except KeyError as error:
            raise ValueError(
                f'Unknown chaining_alg {self._chaining_alg!r}; '
                f'choose {", ".join(algorithms)}') from error

    @staticmethod
    def _greedy_chain_path(
        points: List[PathPoint], start: int,
        pairs: List[ConePair | None] | None = None,
    ) -> List[PathPoint]:
        """Order points using the existing greedy nearest-neighbor walk."""
        ordered = [points[start]]
        remaining = set(range(len(points)))
        remaining.discard(start)

        while remaining:
            lx, ly = ordered[-1]
            best_j = min(
                remaining,
                key=lambda j: (
                    (points[j][0] - lx) ** 2
                    + (points[j][1] - ly) ** 2
                ),
            )
            ordered.append(points[best_j])
            remaining.remove(best_j)

        return ordered

    def _initial_heading(self, points: List[PathPoint], start: int) -> float | None:
        """Use vehicle yaw or infer a tangent from a separated neighbor."""
        if self._have_odom:
            return self._veh_yaw

        neighbors = [
            j for j in range(len(points))
            if j != start
            and math.dist(points[start], points[j]) > 0.0
            and math.dist(points[start], points[j]) >= self._min_step_m
        ]
        if not neighbors:
            return None
        nearest = min(
            neighbors,
            key=lambda j: (math.dist(points[start], points[j]), j),
        )
        return math.atan2(
            points[nearest][1] - points[start][1],
            points[nearest][0] - points[start][0],
        )

    @staticmethod
    def _pair_faces(
        pair: ConePair | None, direction: float, use_colors: bool = True,
    ) -> bool:
        """Return whether a cone pair crosses a path running along direction."""
        if pair is None or (use_colors and pair.confirmed):
            return True
        along = abs(pair.axis[0] * math.cos(direction)
                    + pair.axis[1] * math.sin(direction))
        return along <= math.sin(MAX_PAIR_LEAN_RAD)

    @staticmethod
    def _pair_follows(
        pair: ConePair | None, previous: ConePair | None, use_colors: bool = True,
    ) -> bool:
        """Return whether a cone pair turns at most MAX_PAIR_TURN_RAD from the previous one."""
        if pair is None or previous is None or (use_colors and pair.confirmed):
            return True
        across = abs(pair.axis[0] * previous.axis[0] + pair.axis[1] * previous.axis[1])
        return across >= math.cos(MAX_PAIR_TURN_RAD)

    def _sector_steps(
        self, points: List[PathPoint], pairs: List[ConePair | None] | None,
        remaining: set, current: int, heading: float,
    ) -> Tuple[List[Tuple[float, int, float]], List[Tuple[float, int, float]], set]:
        """
        Return (score, index, heading) steps and fallbacks in the sector, and duplicates.

        Candidates closer than min_step_m are duplicates. A pair that runs
        along the step, or turns too far from the current pair, is never a
        step. A step longer than max_step_m, or to a wide pair, is a
        fallback, used only when no normal step qualifies, and only for
        candidates with known pair geometry.
        """
        x, y = points[current]
        previous = pairs[current] if pairs is not None else None
        steps = []
        fallbacks = []
        redundant = set()
        for j in remaining:
            dx, dy = points[j][0] - x, points[j][1] - y
            distance = math.hypot(dx, dy)
            if distance == 0.0 or distance < self._min_step_m:
                redundant.add(j)
                continue
            pair = pairs[j] if pairs is not None else None
            fallback = distance > self._max_step_m or (pair is not None and pair.wide)
            if fallback and (pair is None
                             or distance > FALLBACK_FACTOR * self._max_step_m):
                continue
            candidate_heading = math.atan2(dy, dx)
            heading_error = math.atan2(
                math.sin(candidate_heading - heading),
                math.cos(candidate_heading - heading),
            )
            if abs(heading_error) > self._max_turn_rad:
                continue
            # Colors exempt only a normal step: a fallback may reach another part of the course.
            use_colors = not fallback
            squarely = (self._pair_faces(pair, candidate_heading, use_colors)
                        and self._pair_follows(pair, previous, use_colors))
            if not (squarely or (not fallback and self._pair_faces(
                    pair, heading + heading_error / 2.0))):
                continue
            if fallback and pair.forward is not None and (
                    pair.forward[0] * dx + pair.forward[1] * dy <= 0.0):
                continue
            score = (
                self._distance_weight * distance / self._max_step_m
                + self._heading_weight
                * (heading_error / self._max_turn_rad) ** 2
            )
            (fallbacks if fallback else steps).append((score, j, candidate_heading))
        return steps, fallbacks, redundant

    def _constrained_greedy(
        self, points: List[PathPoint], start: int,
        pairs: List[ConePair | None] | None = None,
    ) -> List[PathPoint]:
        """Choose low-cost steps inside a sector following the path heading."""
        if not points:
            return []
        ordered = [points[start]]
        remaining = set(range(len(points)))
        remaining.discard(start)
        heading = self._initial_heading(points, start)
        if heading is None:
            return ordered

        current = start
        while remaining:
            steps, fallbacks, redundant = self._sector_steps(
                points, pairs, remaining, current, heading)
            # Suppress close duplicates so they cannot rejoin later.
            remaining.difference_update(redundant)
            steps = steps or fallbacks
            if not steps:
                break
            # Exact score ties use the input index.
            _, current, heading = min(steps)
            ordered.append(points[current])
            remaining.remove(current)

        return ordered

    def _fixed_width_beam_search(
        self, points: List[PathPoint], start: int,
        pairs: List[ConePair | None] | None = None,
    ) -> List[PathPoint]:
        """Keep the lowest-cost partial paths across each expansion depth."""
        if not points:
            return []
        remaining = set(range(len(points)))
        remaining.discard(start)
        heading = self._initial_heading(points, start)
        if heading is None:
            return [points[start]]

        beam = [{
            'path': [start], 'remaining': remaining,
            'heading': heading, 'cost': 0.0,
        }]
        for _ in range(self._beam_depth):
            normal = []
            bridged = []
            for state in beam:
                steps, fallbacks, redundant = self._sector_steps(
                    points, pairs, state['remaining'], state['path'][-1],
                    state['heading'])
                # Remove duplicates before copying the candidate set to children.
                remaining = state['remaining'] - redundant
                for extensions, options in ((normal, steps), (bridged, fallbacks)):
                    for step_cost, j, candidate_heading in options:
                        extensions.append({
                            'path': state['path'] + [j],
                            'remaining': remaining - {j},
                            'heading': candidate_heading,
                            'cost': state['cost'] + step_cost,
                        })

            # A path that needs a fallback never beats one that does not:
            # bridge only at a depth where no retained path takes a normal
            # step, so every survivor has bridged the same number of times.
            extensions = normal or bridged
            if not extensions:
                break
            # All extensions have equal depth; dead ends cannot win on low cost.
            extensions.sort(key=lambda state: (state['cost'], state['path']))
            beam = extensions[:self._beam_width]

        return [points[j] for j in beam[0]['path']]

    # lhr_gazebo's tests read the private names, and the C++ core has the public ones.
    constrained_greedy = _constrained_greedy
    fixed_width_beam_search = _fixed_width_beam_search
