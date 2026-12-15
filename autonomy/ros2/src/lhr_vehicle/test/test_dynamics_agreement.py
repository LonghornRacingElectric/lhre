"""The BobSim-tagged numbers in vehicle.yaml match the repo's vehicle/vehicle.yml."""

import math
from pathlib import Path

from lhr_vehicle import config_path
import pytest
import yaml

DYNAMICS = Path(__file__).resolve().parents[5] / 'vehicle' / 'vehicle.yml'


@pytest.fixture(scope='module')
def dynamics():
    return yaml.safe_load(DYNAMICS.read_text(encoding='utf-8'))


@pytest.fixture(scope='module')
def autonomy():
    return yaml.safe_load(config_path().read_text(encoding='utf-8'))


def test_geometry_matches(dynamics, autonomy):
    geometry = autonomy['geometry']
    front, rear = (dynamics[axle] for axle in ('front', 'rear'))
    wheelbase = front['suspension']['wheel_center_m'][0] - rear['suspension']['wheel_center_m'][0]
    assert math.isclose(geometry['wheelbase_m'], wheelbase, abs_tol=1e-3)
    for axle in (front, rear):
        assert math.isclose(geometry['track_m'], 2 * axle['suspension']['wheel_center_m'][1],
                            abs_tol=1e-3)
        assert math.isclose(geometry['wheel_radius_m'], axle['wheel']['radius_m'], abs_tol=1e-3)


def test_masses_match(dynamics, autonomy):
    mass = autonomy['mass']
    sprung = dynamics['sprung_mass']
    assert math.isclose(mass['chassis_kg'], sprung['mass_kg'], abs_tol=0.05)
    principal = [sprung['inertia_kg_m2'][i][i] for i in range(3)]
    assert mass['chassis_inertia_kg_m2'] == pytest.approx(principal, abs=0.01)
    corners = [sum(part['mass_kg'] for part in dynamics[axle]['masses'].values())
               for axle in ('front', 'rear')]
    assert math.isclose(mass['wheel_kg'], sum(corners) / 2, abs_tol=0.25)
