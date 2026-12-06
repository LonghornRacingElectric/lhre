"""Run the original detector, stacking, side recovery and unclassified tests on C++."""

import importlib.util
import inspect
from pathlib import Path
import sys

from lhr_lidar_cone_detector.parity import CppMethods
from lhr_perception.lidar_cone_detector import LidarConeDetector


class CppDetector(CppMethods, LidarConeDetector):
    """Use the C++ algorithms with the original node's ROS test fixtures."""


HERE = Path(__file__).parents[2] / 'lhr_perception' / 'test'
CASES = ('test_detector', 'test_stacking', 'test_side_recovery', 'test_unclassified_mode')


def _load(name):
    spec = importlib.util.spec_from_file_location(f'{name}_on_cpp', HERE / f'{name}.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.LidarConeDetector = CppDetector
    return module


def _case(module, function):
    parameters = list(inspect.signature(function).parameters)
    assert parameters in ([], ['detector']), f'Add fixture support for {function.__name__}'

    def run():
        if not parameters:
            function()
            return
        fixture = module.detector.__wrapped__()
        node = next(fixture)
        try:
            function(node)
        finally:
            try:
                next(fixture)
            except StopIteration:
                pass

    return run


_saved = sys.modules.get('test_detector')
try:
    _detector_tests = _load('test_detector')
    # The stacking cases import these shared cloud and transform helpers.
    sys.modules['test_detector'] = _detector_tests
    for _name in CASES:
        _module = _detector_tests if _name == 'test_detector' else _load(_name)
        for _name_in_module, _function in vars(_module).items():
            if _name_in_module.startswith('test_') and callable(_function):
                globals()[f'{_name}_{_name_in_module}_on_cpp'] = _case(_module, _function)
finally:
    if _saved is None:
        sys.modules.pop('test_detector', None)
    else:
        sys.modules['test_detector'] = _saved


def test_original_cases_reach_cpp_methods():
    cases = [name for name in globals() if name.endswith('_on_cpp')]
    assert len(cases) == 22
    assert CppDetector._process is CppMethods._process
    assert CppDetector._stack_scan is CppMethods._stack_scan
    assert CppDetector._update_side_classification is CppMethods._update_side_classification
