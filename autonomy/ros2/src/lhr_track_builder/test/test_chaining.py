"""Behavior checks for cone pairing and midpoint chaining."""

import itertools
import math

from lhr_track_builder_core import (
    ConePair, LEFT, RIGHT, split_long_steps, TrackBuilderConfig, TrackBuilderCore, UNKNOWN,
)
import pytest


def make_builder(have_odom=True, x=0.0, y=0.0, yaw=0.0, **settings):
    """Return a core with default parameters, settings applied and the car at (x, y, yaw)."""
    config = TrackBuilderConfig()
    for name, value in settings.items():
        setattr(config, name, value)
    builder = TrackBuilderCore(config)
    if have_odom:
        builder.odom(x, y, yaw)
    return builder


def set_cones(builder, left=(), right=(), unknown=()):
    """Give the core cone maps keyed by ID, as the node's cone callback does."""
    observations = []
    for side, cones in ((LEFT, left), (RIGHT, right), (UNKNOWN, unknown)):
        observations.extend((side, cone_id, x, y) for cone_id, (x, y) in dict(cones).items())
    builder.cones(observations)


def test_forward_prefix_stops_at_gap():
    """Exclude points behind the car and stop before a distant continuation."""
    points = [(2.0, 0.0), (-1.0, 0.0), (0.0, 0.0), (4.0, 0.0), (9.0, 0.0)]
    assert make_builder().chain_path_from_vehicle(points) == [
        (0.0, 0.0), (2.0, 0.0), (4.0, 0.0),
    ]


def test_sector_rotates_around_bend():
    """Follow a bend even after its points leave the original forward sector."""
    builder = make_builder(max_step_m=1.5)
    points = [(0.0, 0.0), (1.0, 0.0), (2.0, 1.0), (2.0, 2.0), (1.0, 3.0)]
    assert builder.constrained_greedy(points, 0) == points


@pytest.mark.parametrize('weight, expected', [(0.0, 1), (1.0, 2)])
def test_heading_weight_changes_choice(weight, expected):
    """Heading cost can favor a straight continuation over a closer zigzag."""
    builder = make_builder(heading_weight=weight)
    points = [(0.0, 0.0), (0.5, 0.8), (1.5, 0.0)]
    assert builder.constrained_greedy(points, 0)[1] == points[expected]


def test_sector_rejects_sharp_turn():
    """A nearby point outside the sector cannot win even with no heading cost."""
    builder = make_builder(heading_weight=0.0)
    points = [(0.0, 0.0), (0.0, 1.0), (2.0, 0.0)]
    assert builder.constrained_greedy(points, 0) == [points[0], points[2]]


def test_heading_wrap_and_start_are_preserved():
    """Cross the angle wrap without reversing the completed path."""
    builder = make_builder(yaw=math.radians(179.0))
    points = [(0.0, 0.0), (-1.0, -0.02), (-2.0, -0.04)]
    assert builder.chain_path_from_vehicle(points) == points


def test_close_points_cannot_rejoin():
    """Suppress near duplicates permanently, even with a full-circle sector."""
    builder = make_builder(max_turn_deg=180.0, heading_weight=0.0)
    points = [(0.0, 0.0), (0.0, 0.0), (0.1, 0.0), (1.0, 0.0)]
    assert builder.constrained_greedy(points, 0) == [points[0], points[3]]


def test_no_odometry_uses_separated_neighbor():
    """Ignore coincident and sub-minimum points when initializing direction."""
    builder = make_builder(have_odom=False)
    points = [(0.0, 0.0), (0.0, 0.0), (0.1, 0.0), (0.0, 1.0), (0.0, 2.0)]
    assert builder.chain_path_without_vehicle(points) == [
        points[0], points[3], points[4],
    ]


def test_equal_scores_use_input_index():
    """Resolve symmetric candidates deterministically."""
    points = [(0.0, 0.0), (1.0, 1.0), (1.0, -1.0)]
    assert make_builder().constrained_greedy(points, 0)[1] == points[1]


@pytest.mark.parametrize('points', [[], [(0.0, 0.0)]])
def test_empty_and_single_point(points):
    """Return short inputs without attempting to infer a segment."""
    assert make_builder(have_odom=False).constrained_greedy(points, 0) == points


def test_zero_minimum_still_suppresses_duplicates():
    """An exact duplicate must not produce a zero-length segment."""
    builder = make_builder(min_step_m=0.0)
    points = [(0.0, 0.0), (0.0, 0.0), (1.0, 0.0)]
    assert builder.constrained_greedy(points, 0) == [points[0], points[2]]


@pytest.mark.parametrize('strategy', ['nearest', 'boundary', 'classified'])
@pytest.mark.parametrize('algorithm', ['constrained_greedy', 'fixed_width_beam_search'])
def test_pairing_filters_two_midpoints(strategy, algorithm):
    """Every pairing strategy enforces the sector on two-point inputs."""
    builder = make_builder(
        x=2.0, chaining_alg=algorithm, track_width_tolerance=0.1, pairing_strategy=strategy)
    set_cones(builder,
              left={0: (0.0, 1.75), 1: (2.0, 1.75)},
              right={0: (0.0, -1.75), 1: (2.0, -1.75)})
    assert builder.tick() == [(2.0, 0.0)]


@pytest.mark.parametrize('strategy, cone_count, vehicle_x, step', [
    ('boundary', 111, 200, 1), ('nearest', 221, 400, 2),
    ('classified', 221, 400, 2),
])
@pytest.mark.parametrize('algorithm', ['constrained_greedy', 'fixed_width_beam_search'])
@pytest.mark.parametrize('max_points', [200, 5])
def test_pairing_caps_path_after_vehicle_start(
    strategy, cone_count, vehicle_x, step, algorithm, max_points,
):
    """Keep forward candidates beyond the map cap, then limit the ordered path."""
    builder = make_builder(
        x=float(vehicle_x), chaining_alg=algorithm, max_points=max_points, beam_depth=40,
        pairing_strategy=strategy)
    set_cones(builder,
              left={i: (2.0 * i, 1.75) for i in range(cone_count)},
              right={i: (2.0 * i, -1.75) for i in range(cone_count)})
    expected = [
        (float(x), 0.0) for x in range(vehicle_x, 2 * cone_count - 1, step)
    ]
    assert builder.tick() == expected[:max_points]


def test_beam_keeps_alternative_to_greedy_dead_end():
    """Retain a costlier first step whose branch can continue around a corner."""
    builder = make_builder(beam_width=2, beam_depth=3, max_step_m=1.5)
    points = [(0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (1.0, 2.0), (1.0, 3.0)]
    assert builder.constrained_greedy(points, 0) == points[:2]
    assert builder.fixed_width_beam_search(points, 0) == [
        points[0], points[2], points[3], points[4],
    ]


def test_beam_prunes_globally_and_can_keep_two_siblings():
    """Two cheap siblings displace another parent; a wider beam preserves it."""
    points = [
        (0.0, 0.0), (1.0, 0.0), (1.0, 1.0),
        (2.0, -0.2), (2.0, 0.2), (1.0, 2.0), (1.0, 3.0),
    ]
    # At depth two, both retained paths begin with point 1. Neither can extend.
    builder = make_builder(beam_width=2, beam_depth=3, max_step_m=1.5)
    assert builder.fixed_width_beam_search(points, 0) == [
        points[0], points[1], points[3],
    ]
    builder = make_builder(beam_width=3, beam_depth=3, max_step_m=1.5)
    assert builder.fixed_width_beam_search(points, 0) == [
        points[0], points[2], points[5], points[6],
    ]


def test_beam_uses_accumulated_cost():
    """Choose the cheaper complete prefix even when another final step is shorter."""
    builder = make_builder(beam_width=4, beam_depth=2, heading_weight=0.0)
    points = [(0.0, 0.0), (1.0, 0.0), (2.0, 0.0), (2.0, 1.0), (2.0, 1.4)]
    assert builder.fixed_width_beam_search(points, 0) == points[:3]


@pytest.mark.parametrize('depth', [1, 2, 10])
def test_beam_depth_counts_added_points(depth):
    """Return a bounded prefix and stop naturally when every point is visited."""
    builder = make_builder(beam_depth=depth, max_step_m=1.1)
    points = [(float(x), 0.0) for x in range(5)]
    assert builder.fixed_width_beam_search(points, 0) == points[:depth + 1]


@pytest.mark.parametrize('have_odom', [False, True])
@pytest.mark.parametrize('points', [
    [], [(0.0, 0.0)],
    [(0.0, 0.0), (0.0, 0.0)],
    [(0.0, 0.0), (0.1, 0.0), (1.0, 0.0), (2.0, 0.0), (7.0, 0.0)],
    [(0.0, 0.0), (1.0, 0.0), (2.0, 1.0), (2.0, 2.0), (1.0, 3.0)],
])
def test_width_one_matches_constrained_greedy(have_odom, points):
    """Preserve sector, duplicate, heading, and stopping rules with one branch."""
    builder = make_builder(have_odom=have_odom, beam_width=1, max_step_m=1.5)
    original = list(points)
    assert builder.fixed_width_beam_search(points, 0) == (
        builder.constrained_greedy(points, 0)
    )
    assert points == original


def test_beam_keeps_start_even_with_wide_sector():
    """The vehicle wrapper must not reverse a path already chosen by the beam."""
    builder = make_builder(
        chaining_alg='fixed_width_beam_search', beam_width=1, max_turn_deg=180.0,
        heading_weight=0.0)
    points = [(0.0, 0.0), (-1.0, 0.0), (-2.0, 0.0)]
    assert builder.chain_path_from_vehicle(points) == points


def test_beam_equal_costs_use_path_indices():
    """Resolve equal-cost paths consistently at the search horizon."""
    points = [(0.0, 0.0), (1.0, 1.0), (1.0, -1.0)]
    assert make_builder(beam_depth=1).fixed_width_beam_search(points, 0) == points[:2]


@pytest.mark.parametrize('use_color, expected', [
    (True, []), (False, [(0.0, 0.0), (2.0, 0.0)]),
])
def test_geometry_only_boundary_retains_same_color_pairs(use_color, expected):
    """The legacy width-only filter can retain edges rejected by color."""
    builder = make_builder(
        boundary_use_color=use_color, track_width_tolerance=0.1, chaining_alg='greedy')
    set_cones(builder, left={
        0: (0.0, 1.75), 1: (0.0, -1.75),
        2: (2.0, 1.75), 3: (2.0, -1.75),
    })
    assert builder.tick() == expected


@pytest.mark.parametrize('use_color', [False, True])
@pytest.mark.parametrize('known_color', [False, True])
def test_boundary_accepts_unknown_color_edges(use_color, known_color):
    """Unclassified and mixed inputs both retain plausible cross-track edges."""
    builder = make_builder(
        boundary_use_color=use_color, track_width_tolerance=0.1, chaining_alg='greedy')
    left = {0: (0.0, 1.75), 1: (2.0, 1.75)} if known_color else {}
    unknown = {0: (0.0, -1.75), 1: (2.0, -1.75)}
    if not known_color:
        unknown.update({2: (0.0, 1.75), 3: (2.0, 1.75)})
    set_cones(builder, left=left, unknown=unknown)
    assert set(builder.tick()) == {(0.0, 0.0), (2.0, 0.0)}


@pytest.mark.parametrize('points', [
    [], [(0.0, 0.0), (1.0, 0.0)], [(0.0, 0.0), (1.0, 0.0), (2.0, 0.0)],
])
def test_geometry_only_boundary_handles_degenerate_inputs(points):
    """Missing or collinear cones produce no new path."""
    builder = make_builder(boundary_use_color=False)
    set_cones(builder, unknown=dict(enumerate(points)))
    assert builder.tick() == []


def test_cones_keep_the_first_position_of_a_repeated_id():
    """A repeated marker ID moves its cone but keeps the cone's place in the map."""
    builder = make_builder()
    builder.cones([(LEFT, 4, 0.0, 0.0), (UNKNOWN, 4, 9.0, 9.0), (LEFT, 1, 1.0, 0.0),
                   (LEFT, 4, 2.0, 0.0), (RIGHT, 4, 3.0, 0.0)])
    assert list(builder.left_cones.items()) == [(4, (2.0, 0.0)), (1, (1.0, 0.0))]
    assert builder.right_cones == {4: (3.0, 0.0)}
    assert builder.unknown_cones == {4: (9.0, 9.0)}
    builder.cones([])
    assert (builder.left_cones, builder.right_cones, builder.unknown_cones) == ({}, {}, {})


# Each kind of bad cone: NaN, NaN in x only, +inf in y, and -inf in x.
NON_FINITE_CONES = [
    (LEFT, 90, math.nan, math.nan), (RIGHT, 91, math.nan, -1.75),
    (UNKNOWN, 92, 3.0, math.inf), (LEFT, 93, -math.inf, 1.75),
]


@pytest.mark.parametrize('strategy', ['boundary', 'boundary_graph', 'nearest', 'classified'])
def test_non_finite_cones_are_dropped_and_the_others_give_the_track(strategy):
    """A NaN or infinite cone is dropped (#555). It made Delaunay raise on every tick."""
    left = {i: (3.0 * i, 1.75) for i in range(6)}
    right = {i: (3.0 * i, -1.75) for i in range(6)}
    clean = make_builder(pairing_strategy=strategy)
    set_cones(clean, left, right)
    want = clean.tick()
    assert len(want) > 3
    good = ([(LEFT, i, x, y) for i, (x, y) in left.items()]
            + [(RIGHT, i, x, y) for i, (x, y) in right.items()])
    builder = make_builder(pairing_strategy=strategy)
    builder.cones(good[:4] + NON_FINITE_CONES + good[4:])
    assert builder.tick() == want
    assert builder.tick() == want
    assert builder.dropped_cones == len(NON_FINITE_CONES)
    assert (builder.left_cones, builder.right_cones, builder.unknown_cones) == (left, right, {})
    builder.cones(good)
    assert builder.dropped_cones == 0
    assert builder.tick() == want


def test_a_non_finite_repeat_of_a_cone_id_keeps_its_finite_position():
    """The dropped observation does not move the cone, whatever its place in the list."""
    builder = make_builder()
    builder.cones([(LEFT, 4, 2.0, 0.0), (LEFT, 4, math.nan, 0.0),
                   (RIGHT, 5, math.inf, 1.0), (RIGHT, 5, 3.0, 0.0)])
    assert builder.left_cones == {4: (2.0, 0.0)}
    assert builder.right_cones == {5: (3.0, 0.0)}
    assert builder.dropped_cones == 2


# Sparse and wide gates (#225). Real layouts such as AMZ FSG space cones on
# one boundary about one track width apart, so the width filter also accepts
# pairs of consecutive cones on one boundary.
SPARSE_SPACING_M = 4.4  # inside the 2.5 to 4.5 m width filter, above max_step_m
SPARSE_WIDTH_M = 3.9


def sparse_corridor(builder, count=6, width=SPARSE_WIDTH_M, spacing=SPARSE_SPACING_M):
    """Place uncolored cones on both boundaries of a straight along +x."""
    set_cones(builder, unknown=dict(enumerate(
        (spacing * i, side * width / 2.0)
        for i in range(count) for side in (1.0, -1.0))))
    return [spacing * i for i in range(count)]


def assert_on_centerline(path, gates):
    """Check a published path runs along y=0 through every gate, split to 1.5 m."""
    xs = [x for x, _ in path]
    assert all(y == 0.0 for _, y in path)
    assert xs[0] == gates[0] and xs[-1] == gates[-1]
    assert set(gates) <= set(xs)
    assert all(0.0 < b - a <= 1.5 for a, b in zip(xs, xs[1:]))


@pytest.mark.parametrize('algorithm', ['constrained_greedy', 'fixed_width_beam_search'])
def test_sparse_uncolored_gates_follow_the_centerline(algorithm):
    """Bridge gates spaced beyond max_step_m and never stop on a boundary."""
    builder = make_builder(chaining_alg=algorithm)
    gates = sparse_corridor(builder)
    assert_on_centerline(builder.tick(), gates)


def test_boundary_pair_near_the_car_is_not_the_start():
    """Start from the gate that the car passed last, not from a boundary pair."""
    builder = make_builder(x=SPARSE_SPACING_M / 2.0 + 0.3, y=-1.0)
    gates = sparse_corridor(builder)
    assert_on_centerline(builder.tick(), gates)


@pytest.mark.parametrize('algorithm', ['constrained_greedy', 'fixed_width_beam_search'])
@pytest.mark.parametrize('x, yaw, start', [
    # The gates are at 0, 4.4 and 8.8 m. The car is nearer to the gate behind it here.
    (1.0, 0.0, 0),
    # The car is nearer to the gate ahead. The gate behind it is 3.9 m and then 4.1 m away.
    (3.9, 0.0, 0),
    (4.1, 0.0, 1),
    # On the line of a gate, and just before it.
    (4.4, 0.0, 1),
    (4.3, 0.0, 1),
    # The car goes the other way.
    (5.5, math.pi, 2),
    # The car does not face the gates.
    (3.9, math.radians(31.0), 1),
])
def test_the_path_starts_at_the_last_gate_within_one_step(algorithm, x, yaw, start):
    """The controller needs the bend behind the car, so the path does not start ahead of it."""
    points = [(SPARSE_SPACING_M * i, 0.0) for i in range(3)]
    gate = ConePair((0.0, 1.0), SPARSE_WIDTH_M)
    builder = make_builder(x=x, yaw=yaw, chaining_alg=algorithm)
    path = builder.chain_path_from_vehicle(points, [gate] * 3)
    assert path == (points[start::-1] if yaw == math.pi else points[start:])


@pytest.mark.parametrize('use_color', [False, True])
def test_gates_wider_than_the_filter_are_a_fallback(use_color):
    """Use pairs up to two tolerances wide only when no normal pair qualifies."""

    def corridor(builder, width):
        gates = sparse_corridor(builder, width=width, spacing=2.0)
        if use_color:
            set_cones(builder,
                      left={i: (x, width / 2.0) for i, x in enumerate(gates)},
                      right={i: (x, -width / 2.0) for i, x in enumerate(gates)})
        return gates

    def builder(tolerance):
        return make_builder(
            boundary_use_color=use_color, chaining_alg='constrained_greedy',
            track_width_tolerance=tolerance)

    wide = builder(1.0)
    gates = corridor(wide, 5.2)
    assert_on_centerline(wide.tick(), gates)
    narrow = builder(0.5)
    corridor(narrow, 5.2)
    assert narrow.tick() == []
    # The bound is track_width + 2 * track_width_tolerance (5.5 m), not wider.
    corridor(wide, 5.7)
    assert wide.tick() == []


def test_fallback_waits_for_normal_candidates():
    """A normal step wins over a nearer wide pair; fallbacks need pair geometry."""
    builder = make_builder()
    normal = ConePair((0.0, 1.0), 3.5)
    wide = ConePair((0.0, 1.0), 5.0)
    points = [(0.0, 0.0), (2.0, 0.0), (3.5, 0.0), (7.6, 0.0)]
    pairs = [normal, wide, normal, normal]
    assert builder.constrained_greedy(points, 0, pairs) == [points[0], points[2], points[3]]
    # Without a normal step the wide pair and then a 5.6 m bridge are used.
    del points[2], pairs[2]
    assert builder.constrained_greedy(points, 0, pairs) == points
    # Raw points never bridge, and no step exceeds twice max_step_m.
    points = [(0.0, 0.0), (2.0, 0.0), (3.5, 0.0), (7.6, 0.0)]
    assert builder.constrained_greedy(points, 0) == points[:3]
    assert builder.constrained_greedy([(0.0, 0.0), (8.1, 0.0)], 0, [normal, normal]) == [
        (0.0, 0.0)]


def sparse_arc(builder, labels, radius=5.0, spacing=3.5, width=3.5, count=5, gone=()):
    """Place a counterclockwise arc of gates, car on gate 0; return the gates."""
    step = spacing / radius
    left, right, unknown = {}, {}, {}
    gates = []
    for i in range(count):
        angle = -math.pi / 2.0 + i * step
        gates.append((radius * math.cos(angle), radius * math.sin(angle)))
        for k, (side, offset) in enumerate(((left, -width / 2.0), (right, width / 2.0))):
            cone = ((radius + offset) * math.cos(angle), (radius + offset) * math.sin(angle))
            if 2 * i + k not in gone:
                (side if labels(i, k) else unknown)[2 * i + k] = cone
    set_cones(builder, left=left, right=right, unknown=unknown)
    builder.odom(gates[0][0], gates[0][1], 0.0)
    return gates


ARC_LABELS = {
    'none': lambda gate, side: False,
    'alternate_gates': lambda gate, side: gate % 2 == 1,
    'inner_boundary': lambda gate, side: side == 0,
    'seeded_half': lambda gate, side: (7 * gate + 3 * side) % 4 < 2,
    'all': lambda gate, side: True,
}


@pytest.mark.parametrize('algorithm', ['constrained_greedy', 'fixed_width_beam_search'])
def test_sparse_arc_follows_the_centerline_whatever_the_labels(algorithm):
    """Gates 40 degrees apart around a 5 m radius face the steps that reach them."""
    builder = make_builder(chaining_alg=algorithm)
    paths = {}
    for name, labels in ARC_LABELS.items():
        gates = sparse_arc(builder, labels)
        path = builder.tick()
        # Every gate in order; split points sit on the chords between them.
        reached = [p for p in path if min(math.dist(p, g) for g in gates) < 1e-6]
        assert len(reached) == len(gates), name
        assert all(math.dist(p, g) < 1e-6 for p, g in zip(reached, gates)), name
        assert all(abs(math.hypot(x, y) - 5.0) < 0.3 for x, y in path), name
        paths[name] = path
    # The path cannot jump as labels arrive.
    assert all(path == paths['none'] for path in paths.values())


@pytest.mark.parametrize('algorithm', ['constrained_greedy', 'fixed_width_beam_search'])
def test_a_tight_hairpin_does_not_end_the_path_whatever_the_labels(algorithm):
    """On a 4 m radius with a gate each 4 m, each gate turns 57 degrees (#669)."""
    builder = make_builder(chaining_alg=algorithm)
    for name, labels in ARC_LABELS.items():
        gates = sparse_arc(builder, labels, radius=4.0, spacing=4.0)
        path = builder.tick()
        assert min(math.dist(p, gates[1]) for p in path) < 1e-6, name
        # The path stays between the boundaries, 2.25 m and 5.75 m from the center.
        assert all(2.9 < math.hypot(x, y) < 5.1 for x, y in path), name
        if name in ('none', 'inner_boundary', 'all'):
            assert max(math.dist(p, gates[0]) for p in path) > 6.0, name


@pytest.mark.parametrize('turn, step', [(90.0, 65.2), (55.0, -40.0)])
def test_boundary_pair_beside_the_current_gate_is_not_a_step(turn, step):
    """A sideways step can face a boundary pair that runs across the current gate."""
    # As on FSG at 110 m and FSI at 40 m: the next gate is wide, so only a
    # fallback, and the pair of boundary cones beside the current one is not.
    # Each pair faces its step within 30 degrees but turns `turn` from the gate.
    gate = ConePair((0.0, 1.0), 5.0)
    rail = ConePair((math.sin(math.radians(turn)), math.cos(math.radians(turn))), 3.5)
    beside = (2.5 * math.cos(math.radians(step)), 2.5 * math.sin(math.radians(step)))
    points = [(0.0, 0.0), beside, (4.0, 0.0)]
    assert make_builder().constrained_greedy(points, 0, [gate, rail, gate]) == [
        points[0], points[2]]


def test_parallel_gate_offset_sideways_is_a_step_not_a_fallback():
    """The heading-based test keeps a gate the step meets at over 30 degrees."""
    builder = make_builder()
    gate = ConePair((0.0, 1.0), 3.5)
    # The step leans 31 degrees; the path direction between it and the
    # heading leans 15.5. A fallback must meet its pair squarely.
    for x, expected in ((3.0, 2), (5.0, 1)):
        points = [(0.0, 0.0), (x, 0.6 * x)]
        assert len(builder.constrained_greedy(points, 0, [gate, gate])) == expected


def test_start_ignores_pairs_beyond_one_bridged_step():
    """The first point faces the car within 2 * max_step_m, else it is the nearest."""
    builder = make_builder()
    along = ConePair((1.0, 0.0), 3.5)
    across = ConePair((0.0, 1.0), 3.5)
    for far, expected in ((7.5, 1), (8.5, 0)):
        points = [(0.5, 1.0), (far, 0.0)]
        assert builder.chain_path_from_vehicle(points, [along, across])[0] == points[expected]


@pytest.mark.parametrize('far_pair', [False, True])
def test_yawed_car_without_a_facing_pair_starts_nearest(far_pair):
    """A car yawed 35 degrees faces no gate; a colored pair 25 m away is not the start."""
    builder = make_builder(x=SPARSE_SPACING_M, yaw=math.radians(35.0))
    gates = sparse_corridor(builder)
    if far_pair:
        set_cones(builder, left={0: (gates[2], 26.75)}, right={0: (gates[2], 23.25)},
                  unknown=builder.unknown_cones)
    assert_on_centerline(builder.tick(), gates[1:])


def test_beam_takes_a_normal_path_over_a_bridged_one():
    """A branch that needs a fallback never beats one that steps normally."""
    builder = make_builder(beam_depth=2)
    points = [(0.0, 0.0), (2.0, 0.0), (1.0, 1.4), (2.0, 3.5), (6.5, 0.0)]
    # Each pair faces the path through points 0, 2 and 3, which turns left.
    pairs = [ConePair((-math.sin(turn), math.cos(turn)), 3.5)
             for turn in map(math.radians, (0.0, 0.0, 30.0, 60.0, 0.0))]
    expected = [points[0], points[2], points[3]]
    assert builder.fixed_width_beam_search(points, 0) == expected
    assert builder.fixed_width_beam_search(points, 0, pairs) == expected
    # With no normal step anywhere in the beam, the bridge is taken.
    del points[2:4], pairs[2:4]
    assert builder.fixed_width_beam_search(points, 0, pairs) == points


@pytest.mark.parametrize('algorithm', ['constrained_greedy', 'fixed_width_beam_search'])
@pytest.mark.parametrize('separation, spacing, colored', [
    (5.0, 2.0, True), (5.0, 3.5, True), (6.0, 2.0, True), (6.0, 3.5, True),
    # Uncolored, the far leg's diagonals can face the step when the legs
    # are closer (README, sparse and wide gates); at 5 m main pairs across
    # the gap too.
    (7.0, 2.0, False),
])
def test_fallback_does_not_bridge_to_the_far_leg_of_a_hairpin(
    algorithm, separation, spacing, colored,
):
    """At the end of the mapped leg, stop rather than jump onto the leg coming back."""
    builder = make_builder(chaining_alg=algorithm, yaw=math.pi / 2.0)
    ends = [spacing * i for i in range(int(10.0 / spacing) + 1)]
    back = [spacing * i for i in range(int(20.0 / spacing) + 1)]
    # Northbound leg at x = 0, southbound leg at x = separation: blue is on
    # the left of travel, so on the far leg it is on the east.
    left = dict(enumerate(
        [(-1.75, y) for y in ends] + [(separation + 1.75, y) for y in back]))
    right = dict(enumerate(
        [(1.75, y) for y in ends] + [(separation - 1.75, y) for y in back]))
    if colored:
        set_cones(builder, left=left, right=right)
    else:
        set_cones(builder, unknown=dict(enumerate(
            list(left.values()) + list(right.values()))))
    path = builder.tick()
    assert path[-1] == (0.0, ends[-1])
    assert all(x == 0.0 for x, _ in path)


def test_fallback_steps_take_the_facing_and_color_tests():
    """No step takes a pair that leans; a fallback may not cross a pair against its colors."""
    builder = make_builder()
    lean = math.radians(40.0)
    leaning = ConePair((math.sin(lean), math.cos(lean)), 3.5, (1.0, 0.0))
    for x in (2.0, 6.0):
        points = [(0.0, 0.0), (x, 0.0)]
        assert builder.constrained_greedy(points, 0, [None, leaning]) == points[:1]
    for x, forward, expected in (
            (6.0, (1.0, 0.0), 2), (6.0, (-1.0, 0.0), 1), (6.0, None, 2),
            (2.0, (-1.0, 0.0), 2)):
        # A normal step keeps main's behavior even against the colors.
        across = ConePair((0.0, -1.0), 3.5, forward)
        points = [(0.0, 0.0), (x, 0.0)]
        assert len(builder.constrained_greedy(points, 0, [None, across])) == expected


@pytest.mark.parametrize('north, south, forward', [
    ('blue', 'yellow', 1.0), ('yellow', 'blue', -1.0),
    ('blue', None, 1.0), (None, 'yellow', 1.0),
    ('yellow', None, -1.0), (None, 'blue', -1.0), (None, None, None),
])
def test_pair_colors_give_the_travel_direction(north, south, forward):
    """Blue on the left of travel and yellow on the right; no colors, no direction."""
    cones = {'blue': {}, 'yellow': {}, None: {}}
    cones[north][0] = (0.0, 1.75)
    cones[south][1] = (0.0, -1.75)
    # A far cone keeps the triangulation valid without adding a pair.
    cones[None][2] = (30.0, 0.0)
    for use_color in (True, False):
        builder = make_builder(boundary_use_color=use_color)
        set_cones(builder, left=cones['blue'], right=cones['yellow'], unknown=cones[None])
        _, (pair,) = builder.boundary_candidates()
        if forward is None or not use_color:
            assert pair.forward is None
        else:
            assert pair.forward == pytest.approx((forward, 0.0))


@pytest.mark.parametrize('forward', [None, (1.0, 0.0)])
def test_leaning_pair_is_not_a_step_whatever_its_colors(forward):
    """A pair that leans past 30 degrees from the path is not a gate, also with two colors."""
    builder = make_builder()
    lean = math.radians(35.0)
    axis = (math.sin(lean), math.cos(lean))
    points = [(0.0, 0.0), (2.0, 0.0)]
    pairs = [None, ConePair(axis, 3.5, forward)]
    assert len(builder.constrained_greedy(points, 0, pairs)) == 1
    upright = ConePair((math.sin(math.radians(25.0)), math.cos(math.radians(25.0))), 3.5)
    assert len(builder.constrained_greedy(points, 0, [None, upright])) == 2


ALGORITHMS = ['constrained_greedy', 'fixed_width_beam_search']


def colored_corridor(builder, spacing, count=7, flipped=None, gone=(), colored=True):
    """Give a straight corridor along +x. A cone is (side, gate), and side 0 is the left."""
    maps = ({}, {}, {})
    for i in range(count):
        for side, y in enumerate((1.75, -1.75)):
            if (side, i) not in gone:
                color = 2 if not colored else 1 - side if (side, i) == flipped else side
                maps[color][2 * i + side] = (spacing * i, y)
    set_cones(builder, *maps)


@pytest.mark.parametrize('algorithm', ALGORITHMS)
@pytest.mark.parametrize('spacing', [2.0, 3.0, 3.5, 4.0, 5.0])
def test_one_wrong_color_does_not_move_the_path_to_a_boundary(algorithm, spacing):
    """Two cones on one boundary look like a blue-yellow gate when one color is wrong (#616)."""
    for flipped in [(side, gate) for side in (0, 1) for gate in range(1, 6)]:
        builder = make_builder(chaining_alg=algorithm, beam_depth=20)
        colored_corridor(builder, spacing, flipped=flipped)
        path = builder.tick()
        assert path[-1] == (6 * spacing, 0.0), flipped
        assert max(abs(y) for _, y in path) < 0.5, flipped


@pytest.mark.parametrize('algorithm', ALGORITHMS)
@pytest.mark.parametrize('colored', [False, True])
@pytest.mark.parametrize('spacing', [3.5, 4.4, 4.9])
def test_one_missing_cone_does_not_end_the_path(algorithm, colored, spacing):
    """The path passes the cone that is left, half a lane from it (#617)."""
    for gone in [(side, gate) for side in (0, 1) for gate in range(1, 6)]:
        builder = make_builder(chaining_alg=algorithm)
        colored_corridor(builder, spacing, gone=[gone], colored=colored)
        path = builder.tick()
        assert path[-1] == (6 * spacing, 0.0), gone
        assert max(abs(y) for _, y in path) < 0.3, gone


@pytest.mark.parametrize('algorithm', ALGORITHMS)
@pytest.mark.parametrize('colored', [False, True])
def test_one_missing_cone_in_a_corner_does_not_end_the_path(algorithm, colored):
    """The path stays in the lane past a missing cone on a 9 m radius."""
    for gone in range(2, 10):
        builder = make_builder(chaining_alg=algorithm)
        gates = sparse_arc(
            builder, lambda gate, side: colored, radius=9.0, spacing=4.5, count=6, gone=[gone])
        path = builder.tick()
        assert path[-1] == pytest.approx(gates[-1]), gone
        assert all(abs(math.hypot(x, y) - 9.0) < 0.6 for x, y in path), gone


@pytest.mark.parametrize('algorithm', ALGORITHMS)
@pytest.mark.parametrize('colored', [False, True])
def test_the_path_ends_where_both_cones_of_a_gate_are_missing(algorithm, colored):
    """No cone shows the lane there, so the path does not cross the gap."""
    builder = make_builder(chaining_alg=algorithm)
    colored_corridor(builder, 4.4, gone=[(0, 3), (1, 3)], colored=colored)
    assert_on_centerline(builder.tick(), [0.0, 4.4, 8.8])


@pytest.mark.parametrize('algorithm', ALGORITHMS)
@pytest.mark.parametrize('colored', [False, True])
@pytest.mark.parametrize('spacing', [2.0, 3.5, 4.4, 5.0])
@pytest.mark.parametrize('size', [2, 3, 4])
def test_a_hole_in_one_side_does_not_end_the_path(algorithm, colored, spacing, size):
    """The path goes on beside the cones of the other side to the next gate (#681)."""
    for side, first in itertools.product((0, 1), range(1, 5)):
        builder = make_builder(chaining_alg=algorithm, beam_depth=20)
        gone = [(side, first + i) for i in range(size)]
        colored_corridor(builder, spacing, count=11, gone=gone, colored=colored)
        path = builder.tick()
        assert path[-1] == (10 * spacing, 0.0), gone
        assert max(abs(y) for _, y in path) < 0.6, gone


@pytest.mark.parametrize('algorithm', ALGORITHMS)
@pytest.mark.parametrize('colored', [False, True])
@pytest.mark.parametrize('size', [2, 3, 4])
@pytest.mark.parametrize('radius, spacing', [(9.0, 3.5), (9.0, 4.4), (15.0, 5.0)])
def test_a_hole_in_one_side_of_a_turn_does_not_end_the_path(
    algorithm, colored, size, radius, spacing,
):
    """The path keeps to the middle of the lane beside the inner or the outer side (#681)."""
    for side, first in itertools.product((0, 1), (1, 2)):
        builder = make_builder(chaining_alg=algorithm)
        gone = [2 * (first + i) + side for i in range(size)]
        gates = sparse_arc(
            builder, lambda gate, k: colored, radius=radius, spacing=spacing, count=9, gone=gone)
        path = builder.tick()
        assert path[-1] == pytest.approx(gates[-1]), gone
        assert all(abs(math.hypot(x, y) - radius) < 0.8 for x, y in path), gone


@pytest.mark.parametrize('algorithm', ALGORITHMS)
@pytest.mark.parametrize('colored', [False, True])
@pytest.mark.parametrize('side', [0, 1])
def test_a_car_in_a_hole_starts_beside_the_other_side(algorithm, colored, side):
    """The path starts at the last cone that the car passed, and it goes to the next gate."""
    gone = [(side, 3 + i) for i in range(4)]
    for x, start in ((13.3, 13.2), (17.5, 13.2), (19.0, 17.6), (24.0, 22.0)):
        for y in (-0.8, 0.0, 0.8):
            builder = make_builder(x=x, y=y, yaw=0.1, chaining_alg=algorithm)
            colored_corridor(builder, 4.4, count=11, gone=gone, colored=colored)
            path = builder.tick()
            assert path[0] == pytest.approx((start, 0.0)), (x, y)
            assert path[-1] == pytest.approx((44.0, 0.0)), (x, y)
            assert max(abs(y) for _, y in path) < 1e-9, (x, y)


@pytest.mark.parametrize('algorithm', ALGORITHMS)
@pytest.mark.parametrize('y, yaw', [(-1.8, 0.0), (1.8, 0.0), (0.0, 0.6), (0.0, -0.6)])
def test_a_car_beside_the_lane_or_across_it_does_not_start_beside_a_side(algorithm, y, yaw):
    """No cone shows that this car is in the lane, so the path starts at the nearest gate."""
    builder = make_builder(x=17.6, y=y, yaw=yaw, chaining_alg=algorithm)
    colored_corridor(builder, 4.4, count=11, gone=[(0, 3 + i) for i in range(4)])
    assert builder.tick()[0] == (8.8, 0.0)


@pytest.mark.parametrize('colored', [False, True])
@pytest.mark.parametrize('side', [0, 1])
def test_the_path_goes_on_in_a_hole_with_its_far_end_out_of_sight(colored, side):
    """It goes beside the cones of the other side, up to 15 m but not beside the last cone."""
    for last, end in ((3, 8.8), (4, 13.2), (5, 17.6), (6, 17.6), (7, 17.6)):
        builder = make_builder()
        gone = [(side, i) for i in range(3, 8)] + [(1 - side, i) for i in range(last + 1, 8)]
        colored_corridor(builder, 4.4, count=8, gone=gone, colored=colored)
        path = builder.tick()
        assert path[-1] == pytest.approx((end, 0.0)), last
        assert max(abs(y) for _, y in path) < 1e-9, last


def test_a_hole_with_no_gate_behind_it_and_no_gate_ahead_ends_the_path():
    """One gate does not prove that a line of cones is a side of the lane."""
    builder = make_builder()
    colored_corridor(builder, 4.4, count=6, gone=[(0, i) for i in range(1, 6)])
    assert builder.tick() == [(0.0, 0.0)]


@pytest.mark.parametrize('algorithm', ALGORITHMS)
@pytest.mark.parametrize('separation, colored, same_way, spacings', [
    (6.0, True, False, (2.0, 3.0, 3.5, 4.0, 4.4, 5.0)),
    (6.0, True, True, (4.4, 5.0)),
    (7.5, True, False, (2.0, 3.0, 3.5, 4.0, 4.4, 5.0)),
    # Without colors, the cones of two lanes that are closer can make gates between the lanes.
    (9.0, False, False, (2.0, 3.0, 3.5, 4.0, 4.4, 5.0)),
])
def test_no_hole_and_no_lane_end_leads_to_the_next_lane(
    algorithm, separation, colored, same_way, spacings,
):
    """The cones of the next lane are not a side of this lane (#681)."""
    for spacing, phase, side, size, ends in itertools.product(
            spacings, (0.0, 0.5), (0, 1), range(5), (False, True)):
        # The lane ends after the gate at 2, or it has a hole there. A lane end can have more
        # cones on one side.
        last = 2 if ends else 11
        cones = [[(spacing * i, y) for i in range(-2, last + 1)] for y in (1.75, -1.75)]
        if ends:
            cones[side].extend((spacing * i, (1.75, -1.75)[side]) for i in range(3, 3 + size))
        else:
            del cones[side][5:5 + size]
        for i in range(-3, 14):
            x = spacing * (i + phase)
            cones[1 if same_way else 0].append((x, separation - 1.75))
            cones[0 if same_way else 1].append((x, separation + 1.75))
        builder = make_builder(chaining_alg=algorithm, beam_depth=40)
        if colored:
            set_cones(builder, *(dict(enumerate(line)) for line in cones))
        else:
            set_cones(builder, unknown=dict(enumerate(cones[0] + cones[1])))
        path = builder.tick()
        case = (spacing, phase, side, size, ends)
        assert max(abs(y) for _, y in path) < 1.2, case
        if ends:
            assert path[-1][0] <= spacing * (2 + size) + 1e-6, case
        else:
            assert path[-1] == (11 * spacing, 0.0), case


@pytest.mark.parametrize('algorithm', ALGORITHMS)
@pytest.mark.parametrize('spacing', [5.5, 6.0])
def test_one_wrong_color_between_gates_far_apart_does_not_end_the_path(algorithm, spacing):
    """The gates before and after the cone are more than 10 m apart, too far for one step."""
    for flipped in [(side, gate) for side in (0, 1) for gate in range(1, 7)]:
        builder = make_builder(chaining_alg=algorithm, beam_depth=20)
        colored_corridor(builder, spacing, count=9, flipped=flipped)
        path = builder.tick()
        assert path[-1] == (8 * spacing, 0.0), flipped
        assert max(abs(y) for _, y in path) < 0.5, flipped


@pytest.mark.parametrize('algorithm', ALGORITHMS)
@pytest.mark.parametrize('separation, spacing, colored', [
    (5.0, 3.5, True), (5.0, 4.4, True), (6.0, 3.5, True), (6.0, 4.4, True),
    (7.0, 3.5, False), (8.0, 4.4, False),
])
@pytest.mark.parametrize('side', [0, 1])
def test_a_missing_cone_does_not_lead_to_the_far_leg_of_a_hairpin(
    algorithm, separation, spacing, colored, side,
):
    """The path ends in its own leg when the last gate has one cone."""
    builder = make_builder(chaining_alg=algorithm, yaw=math.pi / 2.0)
    maps = ({}, {})
    for i in range(4):
        maps[0][i] = (-1.75, spacing * i)
        maps[1][i] = (1.75, spacing * i)
    del maps[side][3]
    for i in range(7):
        maps[0][10 + i] = (separation + 1.75, spacing * i)
        maps[1][10 + i] = (separation - 1.75, spacing * i)
    if colored:
        set_cones(builder, *maps)
    else:
        set_cones(builder, unknown=dict(enumerate([*maps[0].values(), *maps[1].values()])))
    path = builder.tick()
    assert max(abs(x) for x, _ in path) < 1.0
    assert path[-1][1] <= 3 * spacing


GATE_COLORS = ['none', 'lane', 'all', 'gate_wrong']


def start_gate(builder, left, right, gate, colors):
    """Set the lane cones and the orange cones, which can have no color or a wrong one."""
    orange_left = [cone for cone in gate if cone[1] > 0.0]
    orange_right = [cone for cone in gate if cone[1] < 0.0]
    if colors == 'gate_wrong':
        orange_left, orange_right = orange_right, orange_left
    known = colors != 'none'
    orange = colors in ('all', 'gate_wrong')
    maps = ({}, {}, {})
    for side, lane, large in ((0, left, orange_left), (1, right, orange_right)):
        for cones, color in ((lane, side if known else 2), (large, side if orange else 2)):
            for cone in cones:
                maps[color][sum(map(len, maps))] = cone
    set_cones(builder, *maps)


@pytest.mark.parametrize('colors', GATE_COLORS)
def test_a_start_gate_does_not_pull_the_path_out_of_the_lane(colors):
    """Case 1 of #669, seed 101: the cones at x = 5 m and 7 m stand 1 m outside the lane."""
    builder = make_builder(x=0.67, track_width=3.34)
    start_gate(
        builder,
        left=[(1.7, 1.6), (5.6, 1.7), (9.6, 1.9), (13.5, 2.3), (17.3, 2.9)],
        right=[(0.3, -1.8), (3.8, -1.7), (7.2, -1.5), (10.8, -1.3), (14.3, -0.9)],
        gate=[(5.0, 2.7), (5.0, -2.7), (7.0, 2.7), (7.0, -2.7)], colors=colors)
    path = builder.tick()
    # Before, the path ended at (8.3, 2.3), between an orange cone and a cone of the lane.
    assert path[-1] == pytest.approx((15.8, 1.0))
    assert all(abs(y - 0.004 * x * x) < 0.7 for x, y in path)


@pytest.mark.parametrize('colors', GATE_COLORS)
def test_no_start_gate_cone_makes_a_pair_with_the_lane(colors):
    """The cones of the two boundaries have each spacing and each offset from the gate (#669)."""
    spacings = (3.0, 3.5, 4.0, 4.5, 5.0)
    offsets = (0.0, 1.0 / 3.0, 2.0 / 3.0)
    lanes = [(spacing, offset) for spacing in spacings for offset in offsets]
    gate = [(x, y) for x in (5.0, 7.0) for y in (2.75, -2.75)]
    for lane in itertools.product(lanes, lanes):
        left, right = (
            [((i + offset) * spacing, y) for i in range(-1, int(24.0 / spacing))]
            for (spacing, offset), y in zip(lane, (1.75, -1.75)))
        builder = make_builder()
        start_gate(builder, left, right, gate, colors)
        path = builder.tick()
        # The center of an orange cone and a cone of the same side is 2.25 m from the centerline.
        assert max(abs(y) for _, y in path) < 1.25, lane
        assert path[-1][0] >= 15.0, lane


@pytest.mark.parametrize('algorithm', ALGORITHMS)
@pytest.mark.parametrize('colored', [False, True])
def test_staggered_cones_on_a_straight_do_not_end_the_path(algorithm, colored):
    """Case 2 of #669, seed 865: the pair of the next cones leans 34 degrees."""
    builder = make_builder(
        x=74.08, y=-0.9, yaw=0.02, chaining_alg=algorithm, track_width=3.56)
    left = [(59.3, 1.0), (64.1, 0.9), (68.9, 0.8), (73.9, 0.8), (78.7, 0.8), (83.6, 0.6),
            (88.4, 0.6)]
    right = [(60.2, -2.7), (64.2, -2.7), (68.3, -2.7), (72.3, -2.7), (76.5, -2.8), (80.6, -2.9),
             (84.7, -3.0), (88.8, -3.0)]
    # The other lane of the course.
    far = [(66.2, -14.2), (70.3, -14.3), (74.3, -14.4), (78.4, -14.4), (82.6, -14.5)]
    if colored:
        set_cones(builder, dict(enumerate(left)), dict(enumerate(right)), dict(enumerate(far)))
    else:
        set_cones(builder, unknown=dict(enumerate(left + right + far)))
    path = builder.tick()
    # Before, the path was only its first point.
    assert path[-1] == pytest.approx((88.6, -1.2))
    assert all(abs(y + 1.05) < 0.3 for _, y in path)


@pytest.mark.parametrize('algorithm', ALGORITHMS)
def test_a_hairpin_of_uncolored_cones_does_not_end_the_path(algorithm):
    """Case 3 of #669, seed 451: the next pairs lean 40 to 50 degrees on a 4 m radius."""
    builder = make_builder(x=30.77, y=4.46, yaw=1.4, chaining_alg=algorithm, track_width=3.37)
    cones = [
        (14.9, 1.6), (18.7, 1.8), (14.6, 7.3), (18.4, 7.3), (18.7, -1.6), (18.3, 10.6),
        (22.4, 1.8), (22.3, -1.7), (22.1, 7.4), (24.0, 7.3), (25.8, -1.6), (22.2, 10.6),
        (25.9, 1.8), (26.8, 7.2), (27.5, 2.2), (24.0, 10.8), (28.1, 6.2), (29.6, -0.6),
        (28.5, 3.6), (27.7, 10.2), (30.9, 8.2), (31.9, 2.6)]
    set_cones(builder, unknown=dict(enumerate(cones)))
    path = builder.tick()
    # Before, the path was only its first point. Now it follows the bend and the straight after it.
    assert path[0] == pytest.approx((30.2, 3.1))
    assert path[-1] == pytest.approx((16.45, 8.95))
    assert min(math.dist(point, cone) for point in path for cone in cones) > 1.2


def past_a_lone_cone(algorithm, cones, end=(9.0, 0.0), turn_deg=0.0, widths=(3.5, 3.5)):
    """Chain a gate at the origin to one at end, which turns by turn_deg, past the cones."""
    turn = math.radians(turn_deg)
    points = [(0.0, 0.0), end]
    axes = [(0.0, 1.0), (-math.sin(turn), math.cos(turn))]
    gates = [(x + side * width / 2.0 * ax, y + side * width / 2.0 * ay)
             for (x, y), (ax, ay), width in zip(points, axes, widths) for side in (1.0, -1.0)]
    builder = make_builder()
    set_cones(builder, unknown=dict(enumerate([*gates, *cones])))
    pairs = [ConePair(axis, width) for axis, width in zip(axes, widths)]
    path = getattr(builder, algorithm)(points, 0, pairs)
    assert path[0] == points[0]
    assert len(path) in (1, 3) and (len(path) == 1 or path[2] == end)
    return path[1] if len(path) == 3 else None


@pytest.mark.parametrize('algorithm', ALGORITHMS)
@pytest.mark.parametrize('cones, end, via', [
    ([(4.5, 1.75)], (9.0, 0.0), (4.5, 0.0)),
    ([(4.5, -1.75)], (9.0, 0.0), (4.5, 0.0)),
    # With no cone on a side of the lane, there is nothing to follow.
    ([], (9.0, 0.0), None),
    # Up to 10 m.
    ([(5.0, 1.75)], (9.9, 0.0), (5.0, 0.0)),
    ([(5.0, 1.75)], (10.1, 0.0), None),
    # Up to half a lane outside the line between the gate cones, and 1 m inside.
    ([(4.5, 3.4)], (9.0, 0.0), (4.5, 1.65)),
    ([(4.5, 3.6)], (9.0, 0.0), None),
    ([(4.5, 0.8)], (9.0, 0.0), (4.5, -0.95)),
    ([(4.5, 0.7)], (9.0, 0.0), None),
    # The best of two cones, in either order.
    ([(4.5, 2.5), (4.5, -1.75)], (9.0, 0.0), (4.5, 0.0)),
    ([(4.5, -1.75), (4.5, 2.5)], (9.0, 0.0), (4.5, 0.0)),
    # No step goes over a cone in the lane.
    ([(3.0, 1.75), (6.0, 0.0)], (9.0, 0.0), None),
    # Each half of the step keeps 1.25 m from every cone.
    ([(4.5, 1.75), (0.2, 1.3)], (9.0, 0.0), (4.5, 0.0)),
    ([(4.5, 1.75), (0.2, 1.2)], (9.0, 0.0), None),
    ([(4.5, 1.75), (8.8, -1.2)], (9.0, 0.0), None),
    # Each half is at most 8 m.
    ([(8.2, 1.75)], (9.9, 0.0), None),
    ([(1.7, 1.75)], (9.9, 0.0), None),
])
def test_step_past_a_lone_cone(algorithm, cones, end, via):
    """The step goes half a lane beside the cone, inside the limits of the README."""
    result = past_a_lone_cone(algorithm, cones, end)
    assert result is None if via is None else result == pytest.approx(via)


@pytest.mark.parametrize('algorithm', ALGORITHMS)
@pytest.mark.parametrize('direction', [1.0, -1.0])
def test_step_past_a_lone_cone_turns_at_most_60_degrees(algorithm, direction):
    """Take an outer or an inner cone halfway around a corner of 8 m radius."""
    def corner(angle, radius):
        return radius * math.sin(angle), direction * (8.0 - radius * math.cos(angle))

    for turn_deg, reached in ((59.0, True), (61.0, False)):
        turn = math.radians(turn_deg)
        for radius in (6.25, 9.75):
            via = past_a_lone_cone(
                algorithm, [corner(turn / 2.0, radius)], corner(turn, 8.0), direction * turn_deg)
            assert via == (pytest.approx(corner(turn / 2.0, 8.0)) if reached else None)


@pytest.mark.parametrize('algorithm', ALGORITHMS)
def test_a_lone_cone_is_on_its_side_of_the_middle_straight_ahead_of_both_gates(algorithm):
    """An outer cone that a gate faces is not beside the lane of this step."""
    def corner(angle_deg, radius):
        angle = math.radians(angle_deg)
        return radius * math.sin(angle), 8.0 - radius * math.cos(angle)

    # The middle line of a gate at 0 degrees meets the outer boundary at acos(8 / 9.75).
    limit = math.degrees(math.acos(8.0 / 9.75))
    for angle, reached in ((limit - 0.5, True), (limit + 0.5, False)):
        for cone in (angle, 59.0 - angle):
            via = past_a_lone_cone(algorithm, [corner(cone, 9.75)], corner(59.0, 8.0), 59.0)
            assert (via is not None) == reached


def test_step_past_a_lone_cone_uses_the_mean_width_of_the_gates():
    """The lane between a 3 m gate and a 4 m gate is 3.5 m wide."""
    via = past_a_lone_cone('constrained_greedy', [(4.5, 2.0)], widths=(3.0, 4.0))
    assert via == pytest.approx((4.5, 0.25))


@pytest.mark.parametrize('algorithm', ALGORITHMS)
def test_a_bridge_wins_over_a_step_past_a_lone_cone(algorithm):
    """The chain looks for a lone cone only when no other step is possible."""
    points = [(0.0, 0.0), (7.9, 0.0), (9.0, 0.0)]
    builder = make_builder(beam_depth=1)
    set_cones(builder, unknown=dict(enumerate([(4.5, 1.75), (40.0, 0.0), (40.0, 9.0)])))
    path = getattr(builder, algorithm)(points, 0, [ConePair((0.0, 1.0), 3.5)] * 3)
    assert path[:2] == points[:2]


def test_colored_sparse_boundaries_match_uncolored():
    """Known colors reject boundary pairs directly; the path is the same."""
    builder = make_builder()
    gates = [SPARSE_SPACING_M * i for i in range(6)]
    set_cones(builder,
              left={i: (x, SPARSE_WIDTH_M / 2.0) for i, x in enumerate(gates)},
              right={i: (x, -SPARSE_WIDTH_M / 2.0) for i, x in enumerate(gates)})
    assert_on_centerline(builder.tick(), gates)


@pytest.mark.parametrize('points, expected', [
    ([], []), ([(1.0, 2.0)], [(1.0, 2.0)]),
    ([(0.0, 0.0), (1.5, 0.0), (4.5, 0.0)], [(0.0, 0.0), (1.5, 0.0), (3.0, 0.0), (4.5, 0.0)]),
    ([(0.0, 0.0), (0.0, -3.2)], [(0.0, 0.0), (0.0, -3.2 / 3), (0.0, -6.4 / 3), (0.0, -3.2)]),
])
def test_long_steps_are_split_evenly(points, expected):
    """Published steps keep the about 1 m resolution pure_pursuit is tuned on."""
    result = split_long_steps(points)
    assert len(result) == len(expected)
    assert [v for point in result for v in point] == pytest.approx(
        [v for point in expected for v in point])


@pytest.mark.parametrize('algorithm', ['constrained_greedy', 'fixed_width_beam_search'])
@pytest.mark.parametrize('radius', [10.0, 4.5])
def test_lap_long_path_ends_before_returning_to_the_car(algorithm, radius):
    """A fully mapped loop must not end beside the car, where pure_pursuit would stop."""
    builder = make_builder(chaining_alg=algorithm, beam_depth=200,
                           x=radius, yaw=math.pi / 2)
    angles = [2.0 * math.pi * i / 32 for i in range(32)]
    set_cones(builder,
              left=dict(enumerate(
                  ((radius - 1.75) * math.cos(a), (radius - 1.75) * math.sin(a)) for a in angles)),
              right=dict(enumerate(
                  ((radius + 1.75) * math.cos(a), (radius + 1.75) * math.sin(a)) for a in angles)))
    path = builder.tick()
    travelled = [0.0]
    for a, b in zip(path, path[1:]):
        travelled.append(travelled[-1] + math.dist(a, b))
    # The 4.5 m ring (28 m around) is cut after 4 * max_step_m, not 8.
    assert travelled[-1] > 0.75 * 2.0 * math.pi * radius
    max_step_m = TrackBuilderConfig().max_step_m
    assert all(math.dist(point, path[0]) >= max_step_m
               for point, arc in zip(path, travelled) if arc > 4.0 * max_step_m)
    # It is cut at the first gate inside max_step_m of the start, no earlier
    # (gates are at most 1.96 m apart).
    assert math.dist(path[-1], path[0]) < 1.5 * max_step_m


def test_end_before_loop_cuts_where_the_path_returns():
    """Cut at the first point back within max_step_m after 4 * max_step_m of travel."""
    builder = make_builder()
    square = [(0.0, 0.0), (5.0, 0.0), (5.0, 5.0), (0.0, 5.0), (0.0, 3.5), (0.0, 1.0)]
    assert builder.end_before_loop(square) == square[:4]
    assert builder.end_before_loop(square[:4]) == square[:4]


@pytest.mark.parametrize('settings, message', [
    ({'min_step_m': math.nan}, 'finite'),
    ({'min_step_m': 4.0}, 'min_step_m < max_step_m'),
    ({'min_step_m': -0.1}, 'min_step_m < max_step_m'),
    ({'max_turn_deg': 0.0}, 'max_turn_deg'),
    ({'max_turn_deg': 180.5}, 'max_turn_deg'),
    ({'distance_weight': -1.0}, 'weights'),
    ({'distance_weight': 0.0, 'heading_weight': 0.0}, 'weights'),
    ({'beam_width': 0}, 'beam_width'),
    ({'beam_depth': -2}, 'beam_depth'),
    ({'pairing_strategy': 'closest'}, 'pairing_strategy'),
    ({'chaining_alg': 'spiral'}, "chaining_alg 'spiral'"),
])
def test_invalid_settings_are_refused(settings, message):
    """Refuse chaining settings outside their limits and unknown algorithm names."""
    with pytest.raises(ValueError, match=message):
        make_builder(**settings)


FLOATS = ('publish_hz', 'track_width', 'track_width_tolerance', 'planning_horizon_m',
          'max_path_gap_m', 'max_path_turn_deg', 'min_step_m', 'max_step_m', 'max_turn_deg',
          'distance_weight', 'heading_weight')


@pytest.mark.parametrize('value', [math.nan, math.inf, -math.inf])
@pytest.mark.parametrize('name', FLOATS)
def test_every_non_finite_parameter_is_refused_by_name(name, value):
    """A NaN fails every comparison, so it only showed as a wrong path (#565)."""
    with pytest.raises(ValueError, match=f'^Set {name} to a finite value.$'):
        make_builder(**{name: value})


def test_the_float_parameters_are_all_in_the_non_finite_test():
    config = TrackBuilderConfig()
    floats = {name for name in dir(config)
              if not name.startswith('_') and type(getattr(config, name)) is float}
    assert floats == set(FLOATS)


NON_FINITE_POSES = [
    (math.nan, math.nan, math.nan), (math.nan, 0.0, 0.0), (0.0, math.nan, 0.0),
    (0.0, 0.0, math.nan), (math.inf, 0.0, 0.0), (0.0, -math.inf, 0.0)]


@pytest.mark.parametrize('strategy', ['boundary', 'boundary_graph', 'nearest', 'classified'])
def test_non_finite_odometry_gives_no_path_until_a_finite_pose(strategy):
    """
    Every strategy does the same (#565).

    With a bad position, boundary, nearest and classified started the path at
    the first cones in the map. With a bad yaw, it could run backwards.
    boundary_graph gave an empty path.
    """
    builder = make_builder(x=9.0, pairing_strategy=strategy)
    assert builder.odom_finite
    set_cones(builder, {i: (3.0 * i, 1.75) for i in range(9)},
              {i: (3.0 * i, -1.75) for i in range(9)})
    want = builder.tick()
    assert len(want) > 3
    for pose in NON_FINITE_POSES:
        builder.odom(*pose)
        assert builder.tick() == []
        assert not builder.odom_finite
    builder.odom(9.0, 0.0, 0.0)
    assert builder.odom_finite
    assert builder.tick() == want
