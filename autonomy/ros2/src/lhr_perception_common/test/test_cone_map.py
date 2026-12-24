"""Tests for persistent cone-map data association."""

import math
from pathlib import Path

from lhr_cpp import parity
from lhr_perception_common_core import update_cone_map
import numpy as np

# What the Python core gave on these scans before its removal (#382).
GOLDEN = Path(__file__).with_name('parity_golden.json')


def test_updates_nearest_cone_instead_of_first_candidate():
    """Select the nearest candidate regardless of insertion order."""
    cone_map = [[0.0, 0.0, 1.0], [1.0, 0.0, 1.0]]

    added = update_cone_map([(0.9, 0.0)], cone_map, 1.5)

    assert added == 0
    assert cone_map[0] == [0.0, 0.0, 1.0]
    assert math.isclose(cone_map[1][0], 0.95)
    assert cone_map[1][2] == 2.0


def test_each_existing_cone_is_used_once_per_scan():
    """Prevent two detections from updating one landmark in a single scan."""
    cone_map = [[0.0, 0.0, 3.0]]

    added = update_cone_map([(-0.1, 0.0), (0.4, 0.0)], cone_map, 1.0)

    assert added == 1
    assert len(cone_map) == 2
    assert math.isclose(cone_map[0][0], -0.025)
    assert cone_map[1] == [0.4, 0.0, 1.0]


def test_detection_outside_gate_creates_new_cone():
    """Keep separated landmarks distinct when no association is plausible."""
    cone_map = [[0.0, 0.0, 2.0]]

    added = update_cone_map([(2.0, 0.0)], cone_map, 1.5)

    assert added == 1
    assert cone_map[-1] == [2.0, 0.0, 1.0]


def test_empty_scan_leaves_map_unchanged():
    """Do not modify the persistent map when a scan has no cones."""
    cone_map = [[0.0, 0.0, 2.0]]

    added = update_cone_map([], cone_map, 1.5)

    assert added == 0
    assert cone_map == [[0.0, 0.0, 2.0]]


def test_map_preserves_existing_entry_identity():
    """Keep references to mapped entries valid after an update."""
    entry = [0., 0., 1.]
    cones = [entry]
    assert update_cone_map([(0.2, 0.)], cones, 1.) == 0
    assert cones[0] is entry
    assert entry == [0.1, 0., 2.]


def test_repeated_map_updates_give_the_recorded_map():
    """Preserve association counts and weighted coordinates across seeded scans."""
    rng = np.random.default_rng(374)
    cone_map = []
    scans = []
    for _ in range(30):
        detections = rng.uniform(-5., 5., (20, 2)).tolist()
        added = update_cone_map(detections, cone_map, 1.)
        assert all(count == int(count) for _, _, count in cone_map)
        scans.append({'added': added, 'counts': [int(count) for _, _, count in cone_map],
                      'positions': [[x, y] for x, y, _ in cone_map]})
    assert not parity.check_golden(GOLDEN, 'repeated_map_updates', scans)
