"""Run the Python fit cases on the C++ binding."""

import importlib.util
from pathlib import Path

import lhr_skidpad_planner_core
import numpy as np


def _points(points):
    """Convert the Python fit input to the binding's point buffer."""
    return np.ascontiguousarray(np.asarray(points, dtype=np.float64).reshape(-1, 2))


def _fit_layout(points, prior, limits, start=None):
    """Call the C++ fit with the Python function's signature."""
    return lhr_skidpad_planner_core.fit_layout(
        _points(points), list(prior), limits, None if start is None else list(start))


def _layout_residuals(pose, points, assignment):
    """Call the C++ residual function for each assigned cone."""
    results = [lhr_skidpad_planner_core.layout_residual(list(pose), list(point), int(ring))
               for point, ring in zip(points, assignment, strict=True)]
    residuals, jacobian = zip(*results, strict=True)
    return np.asarray(residuals), np.asarray(jacobian)


def _color_check(pose, points, colors, inlier_distance):
    """Return the C++ color counts as a Python tuple."""
    return tuple(lhr_skidpad_planner_core.color_check(
        list(pose), _points(points), np.asarray(colors, dtype=int).reshape(-1).tolist(),
        inlier_distance))


def _load_cases():
    """Load the Python test cases with the C++ fit functions."""
    path = Path(__file__).resolve().parents[2] / 'lhr_track_builder/test/test_skidpad_fit.py'
    spec = importlib.util.spec_from_file_location('test_skidpad_fit_on_cpp', path)
    cases = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cases)
    cases.fit_layout = _fit_layout
    cases.layout_residuals = _layout_residuals
    cases.color_check = _color_check
    return cases


for _name, _case in vars(_load_cases()).items():
    if _name.startswith('test_') and callable(_case):
        globals()[f'{_name}_on_cpp'] = _case


def test_binding_runs_all_fit_cases():
    """Require every fit case to run with the C++ functions."""
    cases = vars(_load_cases())
    test_names = [name for name in cases if name.startswith('test_')]
    assert test_names
    for name in test_names:
        case = globals()[f'{name}_on_cpp']
        assert case.__globals__['fit_layout'] is _fit_layout
        assert case.__globals__['layout_residuals'] is _layout_residuals
        assert case.__globals__['color_check'] is _color_check
