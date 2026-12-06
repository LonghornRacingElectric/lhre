"""Run the existing map and side tests against the C++ binding."""

import importlib.util
from pathlib import Path
import sys

import lhr_perception_common_core as cpp
import numpy as np
import pytest


def _on_cpp(name):
    """Load one Python test file with its helpers replaced by the binding."""
    modules = ('lhr_perception.cone_map', 'lhr_perception.cone_side_classifier',
               'lhr_perception.pose_history')
    saved = {module: sys.modules.get(module) for module in modules}
    try:
        for module in modules:
            sys.modules[module] = cpp
        path = Path(__file__).parents[2] / 'lhr_perception' / 'test' / f'{name}.py'
        spec = importlib.util.spec_from_file_location(f'{name}_on_cpp', path)
        tests = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(tests)
    finally:
        for module, original in saved.items():
            if original is None:
                sys.modules.pop(module, None)
            else:
                sys.modules[module] = original
    return tests


for _name in ('test_cone_map', 'test_cone_side_classifier'):
    for _attr, _value in vars(_on_cpp(_name)).items():
        if _attr.startswith('test_') and callable(_value):
            globals()[f'{_attr}_on_cpp'] = _value


def test_shared_cases_use_cpp():
    """Require both source files to exercise the C++ functions."""
    cases = [name for name in globals() if name.startswith('test_') and name.endswith('_on_cpp')]
    assert len(cases) == 18
    assert globals()['test_empty_scan_leaves_map_unchanged_on_cpp'].__globals__[
        'update_cone_map'] is cpp.update_cone_map


def test_map_preserves_existing_entry_identity():
    """Keep references to mapped entries valid after an update."""
    entry = [0., 0., 1.]
    cones = [entry]
    assert cpp.update_cone_map([(0.2, 0.)], cones, 1.) == 0
    assert cones[0] is entry
    assert entry == [0.1, 0., 2.]


@pytest.mark.parametrize('points', [[], [(0., 0.)], [(0., 0.), (1., 0.)],
                                    [(0., 0.), (1., 0.), (2., 0.)],
                                    [(0., 0.), (0., 0.), (1., 0.)]])
def test_degenerate_geometry_preserves_direct_votes(points):
    """Use direct observations when a triangulation cannot exist."""
    votes = [1., -1., 0.][:len(points)]
    assert cpp.classify_cone_sides(points, votes) == [1, -1, 0][:len(points)]


def test_buffer_validation():
    """Reject malformed array views before reading their memory."""
    points = np.zeros((4, 2), dtype=np.float64)
    assert cpp.classify_cone_sides(points, [0.] * 4) == [0] * 4
    for invalid in (points.astype(np.float32), points[:, :1], points[::2]):
        with pytest.raises(ValueError):
            cpp.classify_cone_sides(invalid, [0.] * len(invalid))


def test_random_geometry_matches_python():
    """Compare Delaunay and tangent decisions on seeded maps."""
    from lhr_perception.cone_side_classifier import classify_cone_sides

    rng = np.random.default_rng(372)
    for _ in range(50):
        points = rng.uniform(-6., 6., (30, 2)).tolist()
        votes = rng.choice([-1., -.05, 0., .05, 1.], 30).tolist()
        fresh = rng.choice([0., 1.], 30).tolist()
        assert cpp.classify_cone_sides(points, votes, fresh_votes=fresh) == (
            classify_cone_sides(points, votes, fresh_votes=fresh))
