"""
The track builder's Python tests, run again on the C++ core through its binding.

test_chaining.py, test_boundary.py and test_centerline.py stay the one copy of
the cases. Each is loaded a second time with the Python core module standing
for the binding, lhr_track_builder_core, which has the same names.
"""

import importlib.util
import math
from pathlib import Path
import sys
import types

import lhr_track_builder_core
import numpy as np
import pytest
from scipy.spatial import Delaunay, QhullError

HERE = Path(__file__).parent
CORE_NAMES = ('ConePair', 'LEFT', 'RIGHT', 'UNKNOWN', 'TrackBuilderConfig', 'TrackBuilderCore',
              'split_long_steps')
STAND_INS = {
    'lhr_track_builder.track_builder_core': CORE_NAMES,
    'lhr_track_builder.centerline': ('pair_classified_cones',),
}
FILES = ('test_chaining', 'test_boundary', 'test_centerline')


def _on_cpp(name):
    """Import test/<name>.py with the binding in place of the Python modules."""
    saved = {module: sys.modules.get(module) for module in STAND_INS}
    try:
        for module, names in STAND_INS.items():
            stand_in = types.ModuleType(module)
            for attr in names:
                setattr(stand_in, attr, getattr(lhr_track_builder_core, attr))
            sys.modules[module] = stand_in
        spec = importlib.util.spec_from_file_location(f'{name}_on_cpp', HERE / f'{name}.py')
        tests = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(tests)
    finally:
        for module, original in saved.items():
            if original is None:
                sys.modules.pop(module, None)
            else:
                sys.modules[module] = original
    return tests


for _name in FILES:
    for _attr, _value in vars(_on_cpp(_name)).items():
        if _attr.startswith('test_') and callable(_value):
            globals()[f'{_attr}_on_cpp'] = _value


def test_every_case_also_runs_on_cpp():
    on_cpp = [name for name in globals() if name.endswith('_on_cpp')]
    assert len(on_cpp) > 40
    case = globals()['test_sector_rotates_around_bend_on_cpp']
    assert case.__globals__['TrackBuilderCore'] is lhr_track_builder_core.TrackBuilderCore
    case = globals()['test_pairs_each_cone_at_most_once_on_cpp']
    pair_classified_cones = lhr_track_builder_core.pair_classified_cones
    assert case.__globals__['pair_classified_cones'] is pair_classified_cones


def _values(rng, count):
    """Return doubles over many magnitudes, with exact zeros and repeats."""
    values = rng.normal(0.0, 1.0, count) * 10.0 ** rng.integers(-8, 8, count)
    values[::97] = 0.0
    values[1::89] = values[2::89][:len(values[1::89])]
    return values.tolist()


def test_math_helpers_match_python_to_the_last_bit():
    """math.hypot, math.dist and x ** 2 differ from the plain formulas in the last bit."""
    rng = np.random.default_rng(376)
    xs, ys, us, vs = (_values(rng, 20000) for _ in range(4))
    for x, y, u, v in zip(xs, ys, us, vs):
        assert lhr_track_builder_core.python_hypot(x, y) == math.hypot(x, y)
        assert lhr_track_builder_core.python_dist((x, y), (u, v)) == math.dist((x, y), (u, v))
        assert lhr_track_builder_core.python_square(x) == x ** 2


def _point_sets():
    rng = np.random.default_rng(2)
    for count in (3, 4, 8, 30, 120):
        for _ in range(40):
            yield rng.uniform(-30.0, 30.0, (count, 2))
    for nx in range(1, 9):
        for ny in range(1, 4):
            for sx, sy in ((2.0, 3.5), (4.4, 3.9), (1.0, 1.0)):
                grid = np.array([(i * sx, j * sy) for i in range(nx) for j in range(ny)], float)
                if len(grid) >= 3:
                    yield grid
                    yield grid + rng.normal(0.0, 1e-12, grid.shape)
    for count in (16, 32):
        angles = 2.0 * math.pi * np.arange(count) / count
        ring = np.column_stack([np.cos(angles), np.sin(angles)])
        yield np.vstack([2.75 * ring, 6.25 * ring])
    yield np.array([[0.0, 0.0], [0.0, 0.0], [1.0, 1.0], [2.0, 0.0]])


def test_triangulation_matches_scipy():
    """Grids and rings are cocircular; their triangles must split as SciPy splits them."""
    for points in _point_sets():
        try:
            expected = sorted(tuple(sorted(map(int, s))) for s in Delaunay(points).simplices)
        except QhullError:
            expected = None
        triangles = lhr_track_builder_core.delaunay_triangles(points.tolist())
        actual = None if triangles is None else sorted(tuple(sorted(t)) for t in triangles)
        assert actual == expected, points.tolist()


@pytest.mark.parametrize('side', [-1, 3])
def test_binding_refuses_an_unknown_cone_side(side):
    core = lhr_track_builder_core.TrackBuilderCore(lhr_track_builder_core.TrackBuilderConfig())
    left = lhr_track_builder_core.LEFT
    core.cones([(left, 1, 2.0, 3.0)])
    with pytest.raises(ValueError, match='side'):
        core.cones([(left, 5, 0.0, 0.0), (side, 0, 0.0, 0.0)])
    assert core.left_cones == {1: (2.0, 3.0)}
