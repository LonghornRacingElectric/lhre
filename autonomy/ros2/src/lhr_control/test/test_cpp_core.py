"""
The core's Python tests, run again on the C++ core through its binding.

test_mission_gate.py, test_non_finite.py, test_open_path.py,
test_path_end.py, test_pursuit_geometry.py and test_stop_steering.py stay
the one copy of the cases. Each is loaded a second time with
lhr_control.pursuit standing for the binding, lhr_control_core, which has
the same names (porting guide step 6). A case added to those files later
runs on both cores without a change here.
"""

from pathlib import Path
import runpy
import sys

import lhr_control_core

HERE = Path(__file__).parent
MODULE = 'lhr_control.pursuit'
FILES = ('test_mission_gate.py', 'test_non_finite.py', 'test_open_path.py',
         'test_path_end.py', 'test_pursuit_geometry.py', 'test_stop_steering.py')


def _cases_on_cpp(test_file):
    """Collect a test file with the C++ binding in place of the Python core."""
    saved = sys.modules.get(MODULE)
    sys.modules[MODULE] = lhr_control_core
    try:
        return {
            f'{name}_on_cpp': case
            for name, case in runpy.run_path(str(HERE / test_file)).items()
            if name.startswith('test_') and callable(case)
        }
    finally:
        if saved is None:
            sys.modules.pop(MODULE, None)
        else:
            sys.modules[MODULE] = saved


# The files build their cores with plain helpers, not fixtures: a fixture
# would have to be defined here too, and two files' helpers share a name.
for _file in FILES:
    globals().update(_cases_on_cpp(_file))


def test_every_case_also_runs_on_cpp():
    # A file left out of the loop above, or a load that found no tests,
    # would quietly test the C++ core on nothing.
    on_cpp = [name for name in globals() if name.endswith('_on_cpp')]
    assert len(on_cpp) >= 30
    case = globals()[
        'test_minimum_radius_turns_keep_the_footprint_inside_a_minimum_width_course_on_cpp']
    assert case.__globals__['PursuitCore'] is lhr_control_core.PursuitCore
    gate = globals()['test_waits_for_the_mission_manager_before_moving_on_cpp']
    assert gate.__globals__['PursuitConfig'] is lhr_control_core.PursuitConfig
