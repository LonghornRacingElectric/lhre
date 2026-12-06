"""
The node's Python tests, run again on the C++ core through its binding.

test_monitors.py, test_latch.py and test_safety_core.py stay the one copy of
the cases: each is loaded a second time with lhr_safety.monitors,
lhr_safety.latch and lhr_safety.safety_core standing for the binding,
lhr_safety_core, which has the same names. Every case then runs on both
cores (porting guide step 6), and a case added to those files later runs on
both without a change here.
"""

import importlib.util
from pathlib import Path
import sys
import types

import lhr_safety_core

HERE = Path(__file__).parent
MODULES = {
    'lhr_safety.monitors': ('Fault', 'SafetyConfig', 'SafetyMonitor'),
    'lhr_safety.latch': ('ARMED_STATES', 'Decision', 'SafetyLatch'),
    'lhr_safety.safety_core': ('SafetyCore', 'Tick', 'status_fields'),
}


def _on_cpp(name):
    """Import test/<name>.py with the binding in place of the Python modules."""
    saved = {module: sys.modules.get(module) for module in MODULES}
    try:
        for module, names in MODULES.items():
            stand_in = types.ModuleType(module)
            for attr in names:
                setattr(stand_in, attr, getattr(lhr_safety_core, attr))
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


for _name in ('test_monitors', 'test_latch', 'test_safety_core'):
    for _attr, _value in vars(_on_cpp(_name)).items():
        if _attr.startswith('test_') and callable(_value):
            globals()[f'{_attr}_on_cpp'] = _value


def test_every_case_also_runs_on_cpp():
    # A file left out of the loop above, or a load that found no tests,
    # would quietly test the C++ core on nothing.
    on_cpp = [name for name in globals() if name.endswith('_on_cpp')]
    assert len(on_cpp) > 60
    stable = globals()['test_fault_codes_are_stable_on_cpp']
    assert stable.__globals__['Fault'] is lhr_safety_core.Fault
