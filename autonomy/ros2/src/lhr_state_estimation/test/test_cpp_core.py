"""Run the Python filter and wheel-speed tests again with the C++ binding."""

from pathlib import Path
import runpy
import sys

import lhr_state_estimation_core

HERE = Path(__file__).parent


def _cases_on_cpp(test_file, module):
    """Collect a test file with the C++ binding in place of its Python core."""
    saved = sys.modules.get(module)
    sys.modules[module] = lhr_state_estimation_core
    try:
        return {
            f'{name}_on_cpp': case
            for name, case in runpy.run_path(str(HERE / test_file)).items()
            if name.startswith('test_') and callable(case)
        }
    finally:
        if saved is None:
            sys.modules.pop(module, None)
        else:
            sys.modules[module] = saved


globals().update(_cases_on_cpp('test_ekf.py', 'lhr_state_estimation.ekf'))
globals().update(_cases_on_cpp('test_wheel_odometry.py', 'lhr_state_estimation.wheel_odometry'))


def test_copies_use_the_cpp_binding():
    """Verify that both sets of test cases call the compiled core."""
    filter_case = globals()['test_straight_line_dead_reckoning_on_cpp']
    wheel_case = globals()['test_reverse_keeps_its_sign_on_cpp']
    assert filter_case.__globals__['VehicleEkf'] is lhr_state_estimation_core.VehicleEkf
    assert wheel_case.__globals__['body_speed'] is lhr_state_estimation_core.body_speed
