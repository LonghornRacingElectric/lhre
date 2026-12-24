"""Tests for geometry-assisted cone side inference."""

import math
from pathlib import Path

from lhr_cpp import parity
from lhr_perception_common_core import (
    classify_cone_sides,
    LEFT,
    Pose2D,
    RIGHT,
    StableSideLabels,
    UNKNOWN,
    vehicle_relative_side_vote,
)
import numpy as np
import pytest

# What the Python core gave on these maps before its removal (#382).
GOLDEN = Path(__file__).with_name('parity_golden.json')


def test_votes_from_vehicle_relative_lateral_position():
    """Use cones ahead of the vehicle as direct left and right evidence."""
    pose = Pose2D(0, 0.0, 0.0, 0.0)

    assert vehicle_relative_side_vote(2.5, 2.0, pose) > 0.0
    assert vehicle_relative_side_vote(2.5, -2.0, pose) < 0.0
    assert vehicle_relative_side_vote(-2.0, 2.0, pose) == 0.0
    assert vehicle_relative_side_vote(2.5, 0.25, pose) == 0.0


def test_shares_votes_across_aligned_boundary_gap():
    """Correct a weak outlier across a slightly enlarged along-track gap."""
    positions = [
        (0.0, 1.75), (2.0, 1.75), (4.0, 1.75), (7.1, 1.75),
        (0.0, -1.75), (2.0, -1.75), (4.0, -1.75), (7.1, -1.75),
    ]
    votes = [1.0, 1.0, 1.0, -0.05, -1.0, -1.0, -1.0, -1.0]

    sides = classify_cone_sides(positions, votes)

    assert sides == [LEFT] * 4 + [RIGHT] * 4


def test_does_not_bridge_a_perpendicular_cross_track_gap():
    """Reject a short link that crosses between two track boundaries."""
    positions = [
        (0.0, 1.55), (2.0, 1.55), (4.0, 1.55),
        (0.0, -1.55), (2.0, -1.55), (4.0, -1.55),
    ]
    votes = [1.0, 1.0, 1.0, -1.0, -1.0, -1.0]

    sides = classify_cone_sides(positions, votes)

    assert sides == [LEFT] * 3 + [RIGHT] * 3


@pytest.mark.parametrize('width', [2.8, 3.0])
@pytest.mark.parametrize('partial', [False, True])
@pytest.mark.parametrize('reverse', [False, True])
def test_narrow_track_keeps_opposite_boundaries_separate(width, partial, reverse):
    """Short cross-track edges cannot spread one side through an unknown endpoint."""
    positions = [(2. * i, width / 2) for i in range(20)]
    positions += [(2. * i, -width / 2) for i in range(20)]
    votes = [1.] * 20 + [-.9] * 20
    if partial:
        votes = [0.] * 40
        votes[0], votes[-1] = 1., -.9
    expected = [LEFT] * 20 + [RIGHT] * 20
    if reverse:
        positions.reverse()
        votes.reverse()
        expected.reverse()
    assert classify_cone_sides(positions, votes) == expected


def test_aligned_gap_does_not_join_strong_opposing_components():
    """Alignment alone cannot override conflicting boundary observations."""
    positions = [(0., 0.), (2., 0.), (0., .2),
                 (5.1, 0.), (7.1, 0.), (7.1, .2)]
    assert classify_cone_sides(positions, [1.] * 3 + [-.9] * 3) == (
        [LEFT] * 3 + [RIGHT] * 3)


def test_fresh_evidence_supports_only_its_connected_boundary():
    """A fresh viewpoint supports neighbors, but cannot confirm another stale fragment."""
    positions = [(0., 1.5), (2., 1.5), (4., 1.5),
                 (20., -1.5), (22., -1.5), (24., -1.5)]
    assert classify_cone_sides(positions, [1.] * 3 + [-.9] * 3,
                               fresh_votes=[0., 0., 0., -.5, 0., 0.]) == (
        [UNKNOWN] * 3 + [RIGHT] * 3)


def test_fresh_evidence_length_must_match_the_map():
    """Reject a freshness vector that cannot identify the same mapped cones."""
    with pytest.raises(ValueError, match='fresh_votes'):
        classify_cone_sides([(0., 1.5)], [1.], fresh_votes=[])


def test_preserves_unknown_without_side_evidence():
    """Leave a boundary fragment unknown until the car observes its side."""
    positions = [(0.0, 0.0), (2.0, 0.0), (4.0, 0.0)]

    assert classify_cone_sides(positions, [0.0, 0.0, 0.0]) == [UNKNOWN] * 3


def test_rejects_mismatched_vote_count():
    """Reject state arrays that cannot correspond cone by cone."""
    with pytest.raises(ValueError):
        classify_cone_sides([(0.0, 0.0)], [])


def test_rotates_side_vote_with_vehicle_heading():
    """Interpret lateral position in the vehicle frame rather than the map."""
    pose = Pose2D(0, 0.0, 0.0, math.pi / 2.0)

    assert vehicle_relative_side_vote(-2.0, 2.5, pose) > 0.0
    assert vehicle_relative_side_vote(2.0, 2.5, pose) < 0.0


def test_stable_labels_require_independent_confirmations():
    """Ignore a one-observation proposal before locking a later side."""
    labels = StableSideLabels(confirmations=2)

    assert labels.update([LEFT, RIGHT]) == [UNKNOWN, UNKNOWN]
    assert labels.update([RIGHT, RIGHT]) == [UNKNOWN, RIGHT]
    assert labels.update([RIGHT, RIGHT]) == [RIGHT, RIGHT]


def test_stable_labels_recover_only_after_sustained_correction():
    """Repeated opposing evidence corrects an accepted side without flicker."""
    labels = StableSideLabels(confirmations=2)

    assert labels.update([LEFT, RIGHT]) == [UNKNOWN, UNKNOWN]
    assert labels.update([LEFT, RIGHT]) == [LEFT, RIGHT]
    for _ in range(3):
        assert labels.update([RIGHT, LEFT]) == [LEFT, RIGHT]
    assert labels.update([RIGHT, LEFT]) == [RIGHT, LEFT]
    assert labels.update([LEFT, RIGHT]) == [RIGHT, LEFT]
    assert labels.labels(3) == [RIGHT, LEFT, UNKNOWN]


def test_missing_or_matching_evidence_interrupts_a_pending_flip():
    """Separated contradictory glimpses cannot add up to sustained correction."""
    labels = StableSideLabels(confirmations=1)
    assert labels.update([LEFT]) == [LEFT]
    for interruption in (UNKNOWN, LEFT):
        assert labels.update([RIGHT]) == [LEFT]
        assert labels.update([interruption]) == [LEFT]
    assert labels.update([RIGHT]) == [LEFT]
    assert labels.update([RIGHT]) == [RIGHT]


def test_new_map_entries_need_their_own_confirmations():
    """Map growth preserves accepted sides without seeding new IDs."""
    labels = StableSideLabels(confirmations=2)
    labels.update([LEFT, RIGHT])
    labels.update([LEFT, RIGHT])
    assert labels.labels(3) == [LEFT, RIGHT, UNKNOWN]
    assert labels.update([LEFT, RIGHT, LEFT]) == [LEFT, RIGHT, UNKNOWN]
    assert labels.update([LEFT, RIGHT, LEFT]) == [LEFT, RIGHT, LEFT]


@pytest.mark.parametrize('points', [[], [(0., 0.)], [(0., 0.), (1., 0.)],
                                    [(0., 0.), (1., 0.), (2., 0.)],
                                    [(0., 0.), (0., 0.), (1., 0.)]])
def test_degenerate_geometry_preserves_direct_votes(points):
    """Use direct observations when a triangulation cannot exist."""
    votes = [1., -1., 0.][:len(points)]
    assert classify_cone_sides(points, votes) == [1, -1, 0][:len(points)]


def test_buffer_validation():
    """Reject malformed array views before reading their memory."""
    points = np.zeros((4, 2), dtype=np.float64)
    assert classify_cone_sides(points, [0.] * 4) == [0] * 4
    for invalid in (points.astype(np.float32), points[:, :1], points[::2]):
        with pytest.raises(ValueError):
            classify_cone_sides(invalid, [0.] * len(invalid))


def test_random_geometry_gives_the_recorded_sides():
    """Keep the Delaunay and tangent decisions on seeded maps."""
    rng = np.random.default_rng(372)
    maps = []
    for _ in range(50):
        points = rng.uniform(-6., 6., (30, 2)).tolist()
        votes = rng.choice([-1., -.05, 0., .05, 1.], 30).tolist()
        fresh = rng.choice([0., 1.], 30).tolist()
        maps.append({'sides': classify_cone_sides(points, votes, fresh_votes=fresh)})
    assert not parity.check_golden(GOLDEN, 'random_geometry', maps)


# No regular grid: its cocircular squares have no unique Delaunay diagonal.
# SciPy's bundled Qhull, which made the golden, and Ubuntu's libqhull then
# pick different ones.
@pytest.mark.parametrize('name, points', [
    ('cocircular', [(0., 0.), (2., 0.), (2., 2.), (0., 2.)]),
    ('duplicate', [(0., 0.), (2., 0.), (0., 2.), (2., 2.), (0., 0.)]),
    ('near_collinear', [(0., 0.), (2., 0.), (4., 1.e-15), (6., 0.)]),
])
def test_cocircular_duplicate_and_near_collinear_maps_give_the_recorded_sides(name, points):
    """Keep the decisions when triangulation has ambiguous or degenerate edges."""
    rng = np.random.default_rng(373)
    maps = []
    for _ in range(20):
        reordered = [points[index] for index in rng.permutation(len(points))]
        votes = rng.choice([-1., -.05, 0., .05, 1.], len(points)).tolist()
        fresh = rng.choice([0., 1.], len(points)).tolist()
        maps.append({'sides': classify_cone_sides(reordered, votes, fresh_votes=fresh)})
    assert not parity.check_golden(GOLDEN, f'{name}_maps', maps)


@pytest.mark.parametrize('size', [1, 2, 3])
def test_nan_coordinate_needs_a_triangulation_to_be_rejected(size):
    """Reject NaN only when the classifier attempts triangulation."""
    positions = [(float('nan'), 0.)] + [(float(index), 1.) for index in range(size - 1)]
    votes = [1.] * size
    if size < 3:
        assert classify_cone_sides(positions, votes) == [LEFT] * size
    else:
        with pytest.raises(ValueError, match='NaN'):
            classify_cone_sides(positions, votes)


@pytest.mark.parametrize('votes', [np.zeros(4, dtype=np.float32), np.zeros((4, 1)),
                                   np.zeros(8)[::2]])
def test_vote_buffer_validation(votes):
    """Reject vote buffers with the wrong type, shape or stride."""
    positions = [(0., 0.), (2., 0.), (0., 2.), (2., 2.)]
    with pytest.raises(ValueError, match='Votes'):
        classify_cone_sides(positions, votes)
    with pytest.raises(ValueError, match='Votes'):
        classify_cone_sides(positions, [1.] * 4, fresh_votes=votes)


def test_empty_buffers():
    """Accept correctly typed empty geometry and observation buffers."""
    assert classify_cone_sides(np.empty((0, 2)), np.empty(0), fresh_votes=np.empty(0)) == []
