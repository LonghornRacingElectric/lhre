"""Run the Python route cases on the C++ binding."""

import importlib.util
from pathlib import Path

from lhr_mission_manager_core import SkidpadLaps
from lhr_skidpad_planner_core import SkidpadRoute


def _load_cases():
    """Load the Python test cases with the bound C++ route."""
    path = Path(__file__).resolve().parents[2] / 'lhr_track_builder/test/test_skidpad_route.py'
    spec = importlib.util.spec_from_file_location('test_skidpad_route_on_cpp', path)
    cases = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cases)
    cases.SkidpadRoute = SkidpadRoute
    return cases


for _name, _case in vars(_load_cases()).items():
    if _name.startswith('test_') and callable(_case):
        globals()[f'{_name}_on_cpp'] = _case


def test_binding_runs_all_route_cases():
    """Require every route case to use the C++ route and lap counter."""
    test_names = [name for name in vars(_load_cases()) if name.startswith('test_')]
    assert test_names
    for name in test_names:
        assert globals()[f'{name}_on_cpp'].__globals__['SkidpadRoute'] is SkidpadRoute
    assert isinstance(SkidpadRoute(-17.0, 15.0, max_cte=1.0).laps, SkidpadLaps)
