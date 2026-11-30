"""Behavior checks for cone pairing and midpoint chaining."""

import math
from types import SimpleNamespace
from unittest.mock import Mock

from lhr_track_builder.track_builder_node import ConePair, TrackBuilder
import pytest
from visualization_msgs.msg import Marker


@pytest.fixture
def builder():
    """Provide algorithm state without starting a ROS node."""
    state = SimpleNamespace(
        _min_step_m=0.3, _max_step_m=4.0,
        _max_turn_rad=math.radians(70.0),
        _distance_weight=1.0, _heading_weight=1.0,
        _have_odom=True, _veh_x=0.0, _veh_y=0.0, _veh_yaw=0.0,
        _chaining_alg='constrained_greedy', _max_points=200,
        _track_width=3.5, _track_width_tol=1.0,
        _beam_width=3, _beam_depth=10,
        _boundary_use_color=True,
    )
    for name in (
        '_constrained_greedy', '_chain_path_from_vehicle',
        '_chain_path_without_vehicle', '_get_chaining_algorithm',
        '_fixed_width_beam_search', '_chain_midpoints', '_initial_heading',
        '_pair_nearest', '_pair_boundary', '_pair_classified', '_get_pairing_algorithm',
        '_sector_steps', '_end_before_loop',
    ):
        setattr(state, name, getattr(TrackBuilder, name).__get__(state))
    state._greedy_chain_path = TrackBuilder._greedy_chain_path
    state._pair_faces = TrackBuilder._pair_faces
    state._pair_follows = TrackBuilder._pair_follows
    state._split_long_steps = TrackBuilder._split_long_steps
    return state


def test_forward_prefix_stops_at_gap(builder):
    """Exclude points behind the car and stop before a distant continuation."""
    points = [(2.0, 0.0), (-1.0, 0.0), (0.0, 0.0), (4.0, 0.0), (9.0, 0.0)]
    assert builder._chain_path_from_vehicle(points) == [
        (0.0, 0.0), (2.0, 0.0), (4.0, 0.0),
    ]


def test_sector_rotates_around_bend(builder):
    """Follow a bend even after its points leave the original forward sector."""
    builder._max_step_m = 1.5
    points = [(0.0, 0.0), (1.0, 0.0), (2.0, 1.0), (2.0, 2.0), (1.0, 3.0)]
    assert builder._constrained_greedy(points, 0) == points


@pytest.mark.parametrize('weight, expected', [(0.0, 1), (1.0, 2)])
def test_heading_weight_changes_choice(builder, weight, expected):
    """Heading cost can favor a straight continuation over a closer zigzag."""
    builder._heading_weight = weight
    points = [(0.0, 0.0), (0.5, 0.8), (1.5, 0.0)]
    assert builder._constrained_greedy(points, 0)[1] == points[expected]


def test_sector_rejects_sharp_turn(builder):
    """A nearby point outside the sector cannot win even with no heading cost."""
    builder._heading_weight = 0.0
    points = [(0.0, 0.0), (0.0, 1.0), (2.0, 0.0)]
    assert builder._constrained_greedy(points, 0) == [points[0], points[2]]


def test_heading_wrap_and_start_are_preserved(builder):
    """Cross the angle wrap without reversing the completed path."""
    builder._veh_yaw = math.radians(179.0)
    points = [(0.0, 0.0), (-1.0, -0.02), (-2.0, -0.04)]
    assert builder._chain_path_from_vehicle(points) == points


def test_close_points_cannot_rejoin(builder):
    """Suppress near duplicates permanently, even with a full-circle sector."""
    builder._max_turn_rad = math.pi
    builder._heading_weight = 0.0
    points = [(0.0, 0.0), (0.0, 0.0), (0.1, 0.0), (1.0, 0.0)]
    assert builder._constrained_greedy(points, 0) == [points[0], points[3]]


def test_no_odometry_uses_separated_neighbor(builder):
    """Ignore coincident and sub-minimum points when initializing direction."""
    builder._have_odom = False
    points = [(0.0, 0.0), (0.0, 0.0), (0.1, 0.0), (0.0, 1.0), (0.0, 2.0)]
    assert builder._chain_path_without_vehicle(points) == [
        points[0], points[3], points[4],
    ]


def test_equal_scores_use_input_index(builder):
    """Resolve symmetric candidates deterministically."""
    points = [(0.0, 0.0), (1.0, 1.0), (1.0, -1.0)]
    assert builder._constrained_greedy(points, 0)[1] == points[1]


@pytest.mark.parametrize('points', [[], [(0.0, 0.0)]])
def test_empty_and_single_point(builder, points):
    """Return short inputs without attempting to infer a segment."""
    builder._have_odom = False
    assert builder._constrained_greedy(points, 0) == points


def test_zero_minimum_still_suppresses_duplicates(builder):
    """An exact duplicate must not produce a zero-length segment."""
    builder._min_step_m = 0.0
    points = [(0.0, 0.0), (0.0, 0.0), (1.0, 0.0)]
    assert builder._constrained_greedy(points, 0) == [points[0], points[2]]


@pytest.mark.parametrize('strategy', ['nearest', 'boundary', 'classified'])
@pytest.mark.parametrize('algorithm', ['constrained_greedy', 'fixed_width_beam_search'])
def test_pairing_filters_two_midpoints(builder, strategy, algorithm):
    """Every pairing strategy enforces the sector on two-point inputs."""
    builder._veh_x = 2.0
    builder._chaining_alg = algorithm
    builder._left_cones = {0: (0.0, 1.75), 1: (2.0, 1.75)}
    builder._right_cones = {0: (0.0, -1.75), 1: (2.0, -1.75)}
    builder._unknown_cones = {}
    builder._track_width_tol = 0.1
    builder._pairing_strategy = strategy
    builder._pairing_algorithm = builder._get_pairing_algorithm()
    result = TrackBuilder._compute_midpoints(builder)
    assert result == [(2.0, 0.0)]


@pytest.mark.parametrize('strategy, cone_count, vehicle_x, step', [
    ('boundary', 111, 200, 1), ('nearest', 221, 400, 2),
    ('classified', 221, 400, 2),
])
@pytest.mark.parametrize('algorithm', ['constrained_greedy', 'fixed_width_beam_search'])
@pytest.mark.parametrize('max_points', [200, 5])
def test_pairing_caps_path_after_vehicle_start(
    builder, strategy, cone_count, vehicle_x, step, algorithm, max_points,
):
    """Keep forward candidates beyond the map cap, then limit the ordered path."""
    builder._veh_x = float(vehicle_x)
    builder._chaining_alg = algorithm
    builder._max_points = max_points
    builder._beam_depth = 40
    builder._left_cones = {i: (2.0 * i, 1.75) for i in range(cone_count)}
    builder._right_cones = {i: (2.0 * i, -1.75) for i in range(cone_count)}
    builder._unknown_cones = {}
    expected = [
        (float(x), 0.0) for x in range(vehicle_x, 2 * cone_count - 1, step)
    ]
    result = getattr(TrackBuilder, '_pair_' + strategy)(builder)
    assert result == expected[:max_points]


def test_beam_keeps_alternative_to_greedy_dead_end(builder):
    """Retain a costlier first step whose branch can continue around a corner."""
    builder._beam_width = 2
    builder._beam_depth = 3
    builder._max_step_m = 1.5
    points = [(0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (1.0, 2.0), (1.0, 3.0)]
    assert builder._constrained_greedy(points, 0) == points[:2]
    assert builder._fixed_width_beam_search(points, 0) == [
        points[0], points[2], points[3], points[4],
    ]


def test_beam_prunes_globally_and_can_keep_two_siblings(builder):
    """Two cheap siblings displace another parent; a wider beam preserves it."""
    builder._beam_width = 2
    builder._beam_depth = 3
    builder._max_step_m = 1.5
    points = [
        (0.0, 0.0), (1.0, 0.0), (1.0, 1.0),
        (2.0, -0.2), (2.0, 0.2), (1.0, 2.0), (1.0, 3.0),
    ]
    # At depth two, both retained paths begin with point 1. Neither can extend.
    assert builder._fixed_width_beam_search(points, 0) == [
        points[0], points[1], points[3],
    ]
    builder._beam_width = 3
    assert builder._fixed_width_beam_search(points, 0) == [
        points[0], points[2], points[5], points[6],
    ]


def test_beam_uses_accumulated_cost(builder):
    """Choose the cheaper complete prefix even when another final step is shorter."""
    builder._beam_width = 4
    builder._beam_depth = 2
    builder._heading_weight = 0.0
    points = [(0.0, 0.0), (1.0, 0.0), (2.0, 0.0), (2.0, 1.0), (2.0, 1.4)]
    assert builder._fixed_width_beam_search(points, 0) == points[:3]


@pytest.mark.parametrize('depth', [1, 2, 10])
def test_beam_depth_counts_added_points(builder, depth):
    """Return a bounded prefix and stop naturally when every point is visited."""
    builder._beam_depth = depth
    builder._max_step_m = 1.1
    points = [(float(x), 0.0) for x in range(5)]
    assert builder._fixed_width_beam_search(points, 0) == points[:depth + 1]


@pytest.mark.parametrize('have_odom', [False, True])
@pytest.mark.parametrize('points', [
    [], [(0.0, 0.0)],
    [(0.0, 0.0), (0.0, 0.0)],
    [(0.0, 0.0), (0.1, 0.0), (1.0, 0.0), (2.0, 0.0), (7.0, 0.0)],
    [(0.0, 0.0), (1.0, 0.0), (2.0, 1.0), (2.0, 2.0), (1.0, 3.0)],
])
def test_width_one_matches_constrained_greedy(builder, have_odom, points):
    """Preserve sector, duplicate, heading, and stopping rules with one branch."""
    builder._beam_width = 1
    builder._have_odom = have_odom
    builder._max_step_m = 1.5
    original = list(points)
    assert builder._fixed_width_beam_search(points, 0) == (
        builder._constrained_greedy(points, 0)
    )
    assert points == original


def test_beam_keeps_start_even_with_wide_sector(builder):
    """The vehicle wrapper must not reverse a path already chosen by the beam."""
    builder._chaining_alg = 'fixed_width_beam_search'
    builder._beam_width = 1
    builder._max_turn_rad = math.pi
    builder._heading_weight = 0.0
    points = [(0.0, 0.0), (-1.0, 0.0), (-2.0, 0.0)]
    assert builder._chain_path_from_vehicle(points) == points


def test_beam_equal_costs_use_path_indices(builder):
    """Resolve equal-cost paths consistently at the search horizon."""
    builder._beam_depth = 1
    points = [(0.0, 0.0), (1.0, 1.0), (1.0, -1.0)]
    assert builder._fixed_width_beam_search(points, 0) == points[:2]


@pytest.mark.parametrize('use_color, expected', [
    (True, []), (False, [(0.0, 0.0), (2.0, 0.0)]),
])
def test_geometry_only_boundary_retains_same_color_pairs(builder, use_color, expected):
    """The legacy width-only filter can retain edges rejected by color."""
    builder._boundary_use_color = use_color
    builder._track_width_tol = 0.1
    builder._chaining_alg = 'greedy'
    builder._left_cones = {
        0: (0.0, 1.75), 1: (0.0, -1.75),
        2: (2.0, 1.75), 3: (2.0, -1.75),
    }
    builder._right_cones = {}
    builder._unknown_cones = {}
    assert TrackBuilder._pair_boundary(builder) == expected


@pytest.mark.parametrize('use_color', [False, True])
@pytest.mark.parametrize('known_color', [False, True])
def test_boundary_accepts_unknown_color_edges(builder, use_color, known_color):
    """Unclassified and mixed inputs both retain plausible cross-track edges."""
    builder._boundary_use_color = use_color
    builder._track_width_tol = 0.1
    builder._chaining_alg = 'greedy'
    builder._left_cones = {0: (0.0, 1.75), 1: (2.0, 1.75)} if known_color else {}
    builder._right_cones = {}
    builder._unknown_cones = {0: (0.0, -1.75), 1: (2.0, -1.75)}
    if not known_color:
        builder._unknown_cones.update({2: (0.0, 1.75), 3: (2.0, 1.75)})
    assert set(TrackBuilder._pair_boundary(builder)) == {(0.0, 0.0), (2.0, 0.0)}


@pytest.mark.parametrize('points', [
    [], [(0.0, 0.0), (1.0, 0.0)], [(0.0, 0.0), (1.0, 0.0), (2.0, 0.0)],
])
def test_geometry_only_boundary_handles_degenerate_inputs(builder, points):
    """Missing or collinear cones produce no new path."""
    builder._boundary_use_color = False
    builder._left_cones = {}
    builder._right_cones = {}
    builder._unknown_cones = dict(enumerate(points))
    assert TrackBuilder._pair_boundary(builder) == []


@pytest.mark.parametrize('strategy', ['nearest', 'boundary', 'classified'])
@pytest.mark.parametrize('uncolored', [False, True])
def test_uncolored_cone_warning_preserves_detections(builder, strategy, uncolored):
    """Warn with a throttle and strategy guidance only for unclassified inputs."""
    builder._pairing_strategy = strategy
    logger = Mock()
    builder.get_logger = Mock(return_value=logger)
    namespaces = ['left_cones', 'right_cones']
    if uncolored:
        namespaces.append('cones')
    markers = [
        SimpleNamespace(
            ns=namespace, id=0, action=Marker.ADD,
            pose=SimpleNamespace(position=SimpleNamespace(x=float(i), y=0.0)),
        )
        for i, namespace in enumerate(namespaces)
    ]
    TrackBuilder._cones_cb(builder, SimpleNamespace(markers=markers))
    assert builder._left_cones == {0: (0.0, 0.0)}
    assert builder._right_cones == {0: (1.0, 0.0)}
    assert builder._unknown_cones == ({0: (2.0, 0.0)} if uncolored else {})
    if uncolored:
        logger.warning.assert_called_once()
        message = logger.warning.call_args.args[0]
        assert '1 uncolored cones' in message
        assert ('uses geometry' if strategy == 'boundary' else 'ignores') in message
        assert logger.warning.call_args.kwargs == {'throttle_duration_sec': 5.0}
    else:
        logger.warning.assert_not_called()


@pytest.mark.parametrize('namespace, field', [
    ('left_cones', '_left_cones'), ('right_cones', '_right_cones'),
    ('cones', '_unknown_cones'),
])
@pytest.mark.parametrize('action', [Marker.DELETE, Marker.DELETEALL])
def test_cone_callback_ignores_deletion_markers(builder, namespace, field, action):
    """Namespace cleanup markers must not replace current cone positions."""
    builder._pairing_strategy = 'classified'
    builder.get_logger = Mock()
    added = Marker()
    added.ns = namespace
    added.id = 1
    added.pose.position.x = 2.0
    deleted = Marker()
    deleted.ns = namespace
    deleted.id = 1
    deleted.action = action
    TrackBuilder._cones_cb(builder, SimpleNamespace(markers=[added, deleted]))
    assert getattr(builder, field) == {1: (2.0, 0.0)}


# Sparse and wide gates (#225). Real layouts such as AMZ FSG space cones on
# one boundary about one track width apart, so the width filter also accepts
# pairs of consecutive cones on one boundary.
SPARSE_SPACING_M = 4.4  # inside the 2.5 to 4.5 m width filter, above max_step_m
SPARSE_WIDTH_M = 3.9


def sparse_corridor(builder, count=6, width=SPARSE_WIDTH_M, spacing=SPARSE_SPACING_M):
    """Place uncolored cones on both boundaries of a straight along +x."""
    builder._left_cones = {}
    builder._right_cones = {}
    builder._unknown_cones = dict(enumerate(
        (spacing * i, side * width / 2.0)
        for i in range(count) for side in (1.0, -1.0)))
    return [spacing * i for i in range(count)]


def assert_on_centerline(path, gates):
    """Check a published path runs along y=0 through every gate, split to 1.5 m."""
    xs = [x for x, _ in path]
    assert all(y == 0.0 for _, y in path)
    assert xs[0] == gates[0] and xs[-1] == gates[-1]
    assert set(gates) <= set(xs)
    assert all(0.0 < b - a <= 1.5 for a, b in zip(xs, xs[1:]))


@pytest.mark.parametrize('algorithm', ['constrained_greedy', 'fixed_width_beam_search'])
def test_sparse_uncolored_gates_follow_the_centerline(builder, algorithm):
    """Bridge gates spaced beyond max_step_m and never stop on a boundary."""
    builder._chaining_alg = algorithm
    gates = sparse_corridor(builder)
    assert_on_centerline(TrackBuilder._pair_boundary(builder), gates)


def test_boundary_pair_near_the_car_is_not_the_start(builder):
    """Start from the nearest pair the car crosses, not a boundary pair."""
    gates = sparse_corridor(builder)
    builder._veh_x, builder._veh_y = gates[1] / 2.0 + 0.3, -1.0
    assert_on_centerline(TrackBuilder._pair_boundary(builder), gates[1:])


@pytest.mark.parametrize('use_color', [False, True])
def test_gates_wider_than_the_filter_are_a_fallback(builder, use_color):
    """Use pairs up to two tolerances wide only when no normal pair qualifies."""
    builder._boundary_use_color = use_color
    builder._chaining_alg = 'constrained_greedy'

    def corridor(width):
        gates = sparse_corridor(builder, width=width, spacing=2.0)
        if use_color:
            builder._left_cones = {i: (x, width / 2.0) for i, x in enumerate(gates)}
            builder._right_cones = {i: (x, -width / 2.0) for i, x in enumerate(gates)}
            builder._unknown_cones = {}
        return gates

    gates = corridor(5.2)
    assert_on_centerline(TrackBuilder._pair_boundary(builder), gates)
    builder._track_width_tol = 0.5
    assert TrackBuilder._pair_boundary(builder) == []
    # The bound is track_width + 2 * track_width_tolerance (5.5 m), not wider.
    builder._track_width_tol = 1.0
    corridor(5.7)
    assert TrackBuilder._pair_boundary(builder) == []


def test_fallback_waits_for_normal_candidates(builder):
    """A normal step wins over a nearer wide pair; fallbacks need pair geometry."""
    normal = ConePair((0.0, 1.0), False, False)
    wide = ConePair((0.0, 1.0), True, False)
    points = [(0.0, 0.0), (2.0, 0.0), (3.5, 0.0), (7.6, 0.0)]
    pairs = [normal, wide, normal, normal]
    assert builder._constrained_greedy(points, 0, pairs) == [points[0], points[2], points[3]]
    # Without a normal step the wide pair and then a 5.6 m bridge are used.
    del points[2], pairs[2]
    assert builder._constrained_greedy(points, 0, pairs) == points
    # Raw points never bridge, and no step exceeds twice max_step_m.
    points = [(0.0, 0.0), (2.0, 0.0), (3.5, 0.0), (7.6, 0.0)]
    assert builder._constrained_greedy(points, 0) == points[:3]
    assert builder._constrained_greedy([(0.0, 0.0), (8.1, 0.0)], 0, [normal, normal]) == [
        (0.0, 0.0)]


def sparse_arc(builder, labels, radius=5.0, spacing=3.5, width=3.5, count=5):
    """Place a counterclockwise arc of gates, car on gate 0; return the gates."""
    step = spacing / radius
    builder._left_cones, builder._right_cones, builder._unknown_cones = {}, {}, {}
    gates = []
    for i in range(count):
        angle = -math.pi / 2.0 + i * step
        gates.append((radius * math.cos(angle), radius * math.sin(angle)))
        for k, (side, offset) in enumerate((
                (builder._left_cones, -width / 2.0), (builder._right_cones, width / 2.0))):
            cone = ((radius + offset) * math.cos(angle), (radius + offset) * math.sin(angle))
            (side if labels(i, k) else builder._unknown_cones)[2 * i + k] = cone
    builder._veh_x, builder._veh_y, builder._veh_yaw = gates[0][0], gates[0][1], 0.0
    return gates


ARC_LABELS = {
    'none': lambda gate, side: False,
    'alternate_gates': lambda gate, side: gate % 2 == 1,
    'inner_boundary': lambda gate, side: side == 0,
    'seeded_half': lambda gate, side: (7 * gate + 3 * side) % 4 < 2,
    'all': lambda gate, side: True,
}


@pytest.mark.parametrize('algorithm', ['constrained_greedy', 'fixed_width_beam_search'])
def test_sparse_arc_follows_the_centerline_whatever_the_labels(builder, algorithm):
    """Gates 40 degrees apart around a 5 m radius face the steps that reach them."""
    builder._chaining_alg = algorithm
    paths = {}
    for name, labels in ARC_LABELS.items():
        gates = sparse_arc(builder, labels)
        path = TrackBuilder._pair_boundary(builder)
        # Every gate in order; split points sit on the chords between them.
        reached = [p for p in path if min(math.dist(p, g) for g in gates) < 1e-6]
        assert len(reached) == len(gates), name
        assert all(math.dist(p, g) < 1e-6 for p, g in zip(reached, gates)), name
        assert all(abs(math.hypot(x, y) - 5.0) < 0.3 for x, y in path), name
        paths[name] = path
    # The path cannot jump as labels arrive.
    assert all(path == paths['none'] for path in paths.values())


@pytest.mark.parametrize('turn, step', [(90.0, 65.2), (55.0, -40.0)])
def test_boundary_pair_beside_the_current_gate_is_not_a_step(builder, turn, step):
    """A sideways step can face a boundary pair that runs across the current gate."""
    # As on FSG at 110 m and FSI at 40 m: the next gate is wide, so only a
    # fallback, and the pair of boundary cones beside the current one is not.
    # Each pair faces its step within 30 degrees but turns `turn` from the gate.
    gate = ConePair((0.0, 1.0), True, False)
    rail = ConePair((math.sin(math.radians(turn)), math.cos(math.radians(turn))), False, False)
    beside = (2.5 * math.cos(math.radians(step)), 2.5 * math.sin(math.radians(step)))
    points = [(0.0, 0.0), beside, (4.0, 0.0)]
    assert builder._constrained_greedy(points, 0, [gate, rail, gate]) == [points[0], points[2]]


def test_parallel_gate_offset_sideways_is_a_step_not_a_fallback(builder):
    """The heading-based test keeps a gate the step meets at over 30 degrees."""
    gate = ConePair((0.0, 1.0), False, False)
    # The step leans 31 degrees; the path direction between it and the
    # heading leans 15.5. A fallback must meet its pair squarely.
    for x, expected in ((3.0, 2), (5.0, 1)):
        points = [(0.0, 0.0), (x, 0.6 * x)]
        assert len(builder._constrained_greedy(points, 0, [gate, gate])) == expected


def test_start_ignores_pairs_beyond_one_bridged_step(builder):
    """The first point faces the car within 2 * max_step_m, else it is the nearest."""
    along = ConePair((1.0, 0.0), False, False)
    across = ConePair((0.0, 1.0), False, False)
    for far, expected in ((7.5, 1), (8.5, 0)):
        points = [(0.5, 1.0), (far, 0.0)]
        assert builder._chain_path_from_vehicle(points, [along, across])[0] == points[expected]


@pytest.mark.parametrize('far_pair', [False, True])
def test_yawed_car_without_a_facing_pair_starts_nearest(builder, far_pair):
    """A car yawed 35 degrees faces no gate; a colored pair 25 m away is not the start."""
    gates = sparse_corridor(builder)
    if far_pair:
        builder._left_cones = {0: (gates[2], 26.75)}
        builder._right_cones = {0: (gates[2], 23.25)}
    builder._veh_x, builder._veh_yaw = gates[1], math.radians(35.0)
    assert_on_centerline(TrackBuilder._pair_boundary(builder), gates[1:])


def test_beam_takes_a_normal_path_over_a_bridged_one(builder):
    """A branch that needs a fallback never beats one that steps normally."""
    builder._beam_depth = 2
    points = [(0.0, 0.0), (2.0, 0.0), (1.0, 1.4), (2.0, 3.5), (6.5, 0.0)]
    pairs = [ConePair((0.0, 1.0), False, True)] * len(points)
    expected = [points[0], points[2], points[3]]
    assert builder._fixed_width_beam_search(points, 0) == expected
    assert builder._fixed_width_beam_search(points, 0, pairs) == expected
    # With no normal step anywhere in the beam, the bridge is taken.
    del points[2:4], pairs[2:4]
    assert builder._fixed_width_beam_search(points, 0, pairs) == points


@pytest.mark.parametrize('algorithm', ['constrained_greedy', 'fixed_width_beam_search'])
@pytest.mark.parametrize('separation, spacing, colored', [
    (5.0, 2.0, True), (5.0, 3.5, True), (6.0, 2.0, True), (6.0, 3.5, True),
    # Uncolored, the far leg's diagonals can face the step when the legs
    # are closer (README, sparse and wide gates); at 5 m main pairs across
    # the gap too.
    (7.0, 2.0, False),
])
def test_fallback_does_not_bridge_to_the_far_leg_of_a_hairpin(
    builder, algorithm, separation, spacing, colored,
):
    """At the end of the mapped leg, stop rather than jump onto the leg coming back."""
    builder._chaining_alg = algorithm
    builder._veh_yaw = math.pi / 2.0
    ends = [spacing * i for i in range(int(10.0 / spacing) + 1)]
    back = [spacing * i for i in range(int(20.0 / spacing) + 1)]
    # Northbound leg at x = 0, southbound leg at x = separation: blue is on
    # the left of travel, so on the far leg it is on the east.
    builder._left_cones = dict(enumerate(
        [(-1.75, y) for y in ends] + [(separation + 1.75, y) for y in back]))
    builder._right_cones = dict(enumerate(
        [(1.75, y) for y in ends] + [(separation - 1.75, y) for y in back]))
    builder._unknown_cones = {}
    if not colored:
        builder._unknown_cones = dict(enumerate(
            list(builder._left_cones.values()) + list(builder._right_cones.values())))
        builder._left_cones, builder._right_cones = {}, {}
    path = TrackBuilder._pair_boundary(builder)
    assert path[-1] == (0.0, ends[-1])
    assert all(x == 0.0 for x, _ in path)


def test_fallback_steps_take_the_facing_and_color_tests(builder):
    """Colors exempt a normal step only; a fallback may not cross a pair against them."""
    lean = math.radians(40.0)
    leaning = ConePair((math.sin(lean), math.cos(lean)), False, True)
    for x, expected in ((2.0, 2), (6.0, 1)):
        points = [(0.0, 0.0), (x, 0.0)]
        assert len(builder._constrained_greedy(points, 0, [None, leaning])) == expected
    for x, forward, expected in (
            (6.0, (1.0, 0.0), 2), (6.0, (-1.0, 0.0), 1), (6.0, None, 2),
            (2.0, (-1.0, 0.0), 2)):
        # A normal step keeps main's behavior even against the colors.
        across = ConePair((0.0, -1.0), False, True, forward)
        points = [(0.0, 0.0), (x, 0.0)]
        assert len(builder._constrained_greedy(points, 0, [None, across])) == expected


@pytest.mark.parametrize('north, south, forward', [
    ('blue', 'yellow', 1.0), ('yellow', 'blue', -1.0),
    ('blue', None, 1.0), (None, 'yellow', 1.0),
    ('yellow', None, -1.0), (None, 'blue', -1.0), (None, None, None),
])
def test_pair_colors_give_the_travel_direction(builder, north, south, forward):
    """Blue on the left of travel and yellow on the right; no colors, no direction."""
    cones = {'blue': {}, 'yellow': {}, None: {}}
    cones[north][0] = (0.0, 1.75)
    cones[south][1] = (0.0, -1.75)
    # A far cone keeps the triangulation valid without adding a pair.
    cones[None][2] = (30.0, 0.0)
    builder._left_cones, builder._right_cones = cones['blue'], cones['yellow']
    builder._unknown_cones = cones[None]
    captured = []
    builder._chain_midpoints = lambda midpoints, pairs: captured.extend(pairs)
    for use_color in (True, False):
        builder._boundary_use_color = use_color
        captured.clear()
        TrackBuilder._pair_boundary(builder)
        (pair,) = captured
        if forward is None or not use_color:
            assert pair.forward is None
        else:
            assert pair.forward == pytest.approx((forward, 0.0))


@pytest.mark.parametrize('confirmed, expected', [(False, 1), (True, 2)])
def test_leaning_pair_needs_confirmed_colors(builder, confirmed, expected):
    """A pair leaning past 30 degrees from the path counts only if colors confirm it."""
    lean = math.radians(35.0)
    axis = (math.sin(lean), math.cos(lean))
    points = [(0.0, 0.0), (2.0, 0.0)]
    pairs = [None, ConePair(axis, False, confirmed)]
    assert len(builder._constrained_greedy(points, 0, pairs)) == expected
    upright = ConePair((math.sin(math.radians(25.0)), math.cos(math.radians(25.0))),
                       False, False)
    assert len(builder._constrained_greedy(points, 0, [None, upright])) == 2


def test_colored_sparse_boundaries_match_uncolored(builder):
    """Known colors reject boundary pairs directly; the path is the same."""
    gates = sparse_corridor(builder)
    builder._left_cones = {i: (x, SPARSE_WIDTH_M / 2.0) for i, x in enumerate(gates)}
    builder._right_cones = {i: (x, -SPARSE_WIDTH_M / 2.0) for i, x in enumerate(gates)}
    builder._unknown_cones = {}
    assert_on_centerline(TrackBuilder._pair_boundary(builder), gates)


@pytest.mark.parametrize('points, expected', [
    ([], []), ([(1.0, 2.0)], [(1.0, 2.0)]),
    ([(0.0, 0.0), (1.5, 0.0), (4.5, 0.0)], [(0.0, 0.0), (1.5, 0.0), (3.0, 0.0), (4.5, 0.0)]),
    ([(0.0, 0.0), (0.0, -3.2)], [(0.0, 0.0), (0.0, -3.2 / 3), (0.0, -6.4 / 3), (0.0, -3.2)]),
])
def test_long_steps_are_split_evenly(points, expected):
    """Published steps keep the about 1 m resolution pure_pursuit is tuned on."""
    result = TrackBuilder._split_long_steps(points)
    assert len(result) == len(expected)
    assert [v for point in result for v in point] == pytest.approx(
        [v for point in expected for v in point])


@pytest.mark.parametrize('algorithm', ['constrained_greedy', 'fixed_width_beam_search'])
@pytest.mark.parametrize('radius', [10.0, 4.5])
def test_lap_long_path_ends_before_returning_to_the_car(builder, algorithm, radius):
    """A fully mapped loop must not end beside the car, where pure_pursuit would stop."""
    builder._chaining_alg = algorithm
    builder._beam_depth = 200
    angles = [2.0 * math.pi * i / 32 for i in range(32)]
    builder._left_cones = dict(enumerate(
        ((radius - 1.75) * math.cos(a), (radius - 1.75) * math.sin(a)) for a in angles))
    builder._right_cones = dict(enumerate(
        ((radius + 1.75) * math.cos(a), (radius + 1.75) * math.sin(a)) for a in angles))
    builder._unknown_cones = {}
    builder._veh_x, builder._veh_y, builder._veh_yaw = radius, 0.0, math.pi / 2
    path = TrackBuilder._pair_boundary(builder)
    travelled = [0.0]
    for a, b in zip(path, path[1:]):
        travelled.append(travelled[-1] + math.dist(a, b))
    # The 4.5 m ring (28 m around) is cut after 4 * max_step_m, not 8.
    assert travelled[-1] > 0.75 * 2.0 * math.pi * radius
    assert all(math.dist(point, path[0]) >= builder._max_step_m
               for point, arc in zip(path, travelled) if arc > 4.0 * builder._max_step_m)
    # It is cut at the first gate inside max_step_m of the start, no earlier
    # (gates are at most 1.96 m apart).
    assert math.dist(path[-1], path[0]) < 1.5 * builder._max_step_m
