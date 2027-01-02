import copy
from pathlib import Path
import shutil

import pytest
import yaml

from bobsim.build.modelica_generator import plan_modelica_stack

REPO = Path(__file__).resolve().parents[2]
BOBSIM = REPO/'simulation/bobsim'

# BobLib's differential and halfshaft models have no use for these. BobSim names
# them in the plan's `unbound` list. Do not add a number here to get a green run.
UNUSED = {
    'powertrain.pDriveline.diff_T_capacity_max',
    'powertrain.pDriveline.diff_c_viscous',
    'powertrain.pDriveline.diff_clutchEffectiveRadius',
    'powertrain.pDriveline.diff_w_transition',
    'powertrain.pDriveline.halfshaftLeftJEquivalent',
    'powertrain.pDriveline.halfshaftRightJEquivalent',
}


def numbers(value, path=()):
    """Yield the path of each number in a vehicle document."""
    if isinstance(value, dict | list):
        items = value.items() if isinstance(value, dict) else enumerate(value)
        for key, item in items:
            yield from numbers(item, (*path, key))
    elif isinstance(value, int | float) and not isinstance(value, bool):
        yield path


def generated(folder, vehicle):
    """Return the generated records and the brake bias that the FMU wrapper binds."""
    path = folder/'probe.yml'
    path.write_text(yaml.safe_dump(vehicle, sort_keys=False))
    plan = plan_modelica_stack(path, root=BOBSIM)
    return [content for _, content in plan.contents], plan.front_brake_bias


@pytest.fixture
def folder(tmp_path):
    shutil.copytree(REPO/'vehicle', tmp_path/'vehicle')
    return tmp_path/'vehicle'


def test_every_number_of_the_car_reaches_the_records(folder):
    vehicle = yaml.safe_load((folder/'vehicle.yml').read_text())
    reference = generated(folder, vehicle)
    ignored = set()
    for path in numbers(vehicle):
        changed = copy.deepcopy(vehicle)
        parent = changed
        for key in path[:-1]:
            parent = parent[key]
        parent[path[-1]] = parent[path[-1]]*1.01 or 1e-3
        try:
            if generated(folder, changed) == reference:
                ignored.add('.'.join(map(str, path)))
        except ValueError:
            pass  # A number that BobSim checks is a number that it uses.
    assert ignored == UNUSED
