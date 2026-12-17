"""Run the original detector, stacking, side, unclassified and ground tests on C++."""

import importlib.util
import inspect
from pathlib import Path
import sys

from lhr_lidar_cone_detector import ground_plane as cpp_ground_plane
from lhr_lidar_cone_detector.parity import CppMethods
from lhr_perception.lidar_cone_detector import LidarConeDetector


class CppDetector(CppMethods, LidarConeDetector):
    """Use the C++ algorithms with the original node's ROS test fixtures."""


HERE = Path(__file__).parents[2] / 'lhr_perception' / 'test'
CASES = ('test_detector', 'test_stacking', 'test_side_recovery', 'test_unclassified_mode',
         'test_ground_plane', 'test_ground_model')
# Each file's cases with its fixtures, so a count that drops shows which file.
COUNTS = {'test_detector': 13, 'test_stacking': 6, 'test_side_recovery': 5,
          'test_unclassified_mode': 1, 'test_ground_plane': 19, 'test_ground_model': 13}


def _load(name):
    spec = importlib.util.spec_from_file_location(f'{name}_on_cpp', HERE / f'{name}.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.LidarConeDetector = CppDetector
    return module


def _case(module, function):
    """
    Wrap one case, so its own file's fixtures feed it.

    Three files name their fixture ``detector``, so the copies cannot share
    this module's fixture lookup. pytest fills the other arguments: the
    parametrize marks, which the wrapper keeps, and ``monkeypatch``.
    """
    signature = inspect.signature(function)
    local = [name for name in signature.parameters
             if hasattr(vars(module).get(name), '__wrapped__')]

    def run(**arguments):
        opened = []
        try:
            for name in local:
                fixture = vars(module)[name].__wrapped__()
                arguments[name] = next(fixture)
                opened.append(fixture)
            function(**arguments)
        finally:
            for fixture in reversed(opened):
                try:
                    next(fixture)
                except StopIteration:
                    pass

    run.__signature__ = signature.replace(parameters=[
        parameter for name, parameter in signature.parameters.items() if name not in local])
    run.pytestmark = getattr(function, 'pytestmark', [])
    return run


_saved = {name: sys.modules.get(name)
          for name in ('test_detector', 'ground_scenes', 'lhr_perception.ground_plane')}
_modules = {}
try:
    _detector_tests = _load('test_detector')
    # The other files import these shared cloud, transform and scene helpers.
    sys.modules['test_detector'] = _detector_tests
    sys.modules['ground_scenes'] = _load('ground_scenes')
    # The ground cases then fit, check and measure planes on the C++ core.
    sys.modules['lhr_perception.ground_plane'] = cpp_ground_plane
    for _name in CASES:
        _module = _modules[_name] = (
            _detector_tests if _name == 'test_detector' else _load(_name))
        for _name_in_module, _function in vars(_module).items():
            if _name_in_module.startswith('test_') and callable(_function):
                globals()[f'{_name}_{_name_in_module}_on_cpp'] = _case(_module, _function)
finally:
    for _module_name, _original in _saved.items():
        if _original is None:
            sys.modules.pop(_module_name, None)
        else:
            sys.modules[_module_name] = _original


def test_original_cases_reach_cpp_methods():
    for name, count in COUNTS.items():
        cases = [case for case in globals()
                 if case.startswith(name + '_test_') and case.endswith('_on_cpp')]
        assert len(cases) == count, name
    assert CppDetector._process is CppMethods._process
    assert CppDetector._stack_scan is CppMethods._stack_scan
    assert CppDetector._update_side_classification is CppMethods._update_side_classification
    for name in ('test_ground_plane', 'test_ground_model'):
        assert _modules[name].GroundPlane is cpp_ground_plane.GroundPlane
