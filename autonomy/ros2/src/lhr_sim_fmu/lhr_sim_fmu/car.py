"""Read the car that the FMU was built from, and its steering curve, from BobSim."""

import os
from pathlib import Path
import sys
from typing import Callable, NamedTuple


class Car(NamedTuple):
    data: dict
    wheelbase_m: float
    tracks_m: tuple[float, float]
    wheel_radii_m: tuple[float, float]
    rack_from_steering: Callable[[float], float]


def dependency_paths():
    """Locate the BobSim checkout and the car's vehicle file."""
    return (Path(os.environ.get('BOBSIM_ROOT', '/opt/lhr/simulation/bobsim')),
            Path(os.environ.get('BOBSIM_VEHICLE', '/opt/lhr/vehicle/vehicle.yml')))


def read_car(bobsim_root, vehicle_file):
    """Return the vehicle file, its size and its road-wheel to rack function."""
    sys.path.insert(0, str(bobsim_root))
    from common.vehicle_io import load_yaml
    from engines.dynpy import Vehicle
    vehicle = Vehicle.from_yaml(vehicle_file)
    p = vehicle.parameters
    return Car(
        data=load_yaml(vehicle_file),
        wheelbase_m=p.corner_positions_m[0][0]-p.corner_positions_m[2][0],
        tracks_m=(p.track_front_m, p.track_rear_m),
        wheel_radii_m=(p.wheel_radius_m[0], p.wheel_radius_m[2]),
        rack_from_steering=vehicle.kinematics.rack_from_steering)
