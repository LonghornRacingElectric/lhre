"""
The node's Python tests, run again on the C++ core through its binding.

test_state_machine.py, test_mission_complete.py, test_safety_settle.py,
test_drive_guards.py and test_skidpad_completion.py stay the one copy of the
cases: each is loaded a second time with lhr_mission_manager.mission_core
standing for the binding, lhr_mission_manager_core, which has the same names.
Every case then runs on both cores (porting guide step 6), and a case added
to those files later runs on both without a change here.
"""

import importlib.util
from pathlib import Path
import sys
import types

import lhr_mission_manager_core

HERE = Path(__file__).parent
MODULE = 'lhr_mission_manager.mission_core'
NAMES = ('ACCEL_FINISH_M', 'HEARTBEAT_GAP_S', 'MissionConfig', 'MissionCore',
         'STATE_DRIVING', 'STATE_EMERGENCY', 'STATE_FINISHED', 'STATE_OFF')
FILES = ('test_state_machine', 'test_mission_complete', 'test_safety_settle',
         'test_drive_guards', 'test_skidpad_completion')


def _on_cpp(name):
    """Import test/<name>.py with the binding in place of the Python module."""
    saved = sys.modules.get(MODULE)
    try:
        stand_in = types.ModuleType(MODULE)
        for attr in NAMES:
            setattr(stand_in, attr, getattr(lhr_mission_manager_core, attr))
        sys.modules[MODULE] = stand_in
        spec = importlib.util.spec_from_file_location(f'{name}_on_cpp', HERE / f'{name}.py')
        tests = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(tests)
    finally:
        if saved is None:
            sys.modules.pop(MODULE, None)
        else:
            sys.modules[MODULE] = saved
    return tests


# The files use plain helpers, not fixtures: a fixture would have to be
# defined here too, and two files' helpers share a name.
for _name in FILES:
    for _attr, _value in vars(_on_cpp(_name)).items():
        if _attr.startswith('test_') and callable(_value):
            globals()[f'{_attr}_on_cpp'] = _value


def test_every_case_also_runs_on_cpp():
    # A file left out of the loop above, or a load that found no tests,
    # would quietly test the C++ core on nothing.
    on_cpp = [name for name in globals() if name.endswith('_on_cpp')]
    assert len(on_cpp) > 40
    case = globals()['test_emergency_in_driving_on_cpp']
    assert case.__globals__['MissionCore'] is lhr_mission_manager_core.MissionCore
