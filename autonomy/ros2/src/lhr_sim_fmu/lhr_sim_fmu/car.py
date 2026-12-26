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
    from bobsim.vehicle.vehicle_io import load_yaml
    from bobsim.vehicle.wishbone import CornerGeometry
    data = load_yaml(vehicle_file)
    axles = data['front'], data['rear']
    front, rear = (axle['suspension']['wheel_center_m'] for axle in axles)
    return Car(
        data=data,
        wheelbase_m=front[0]-rear[0],
        tracks_m=(2*abs(front[1]), 2*abs(rear[1])),
        wheel_radii_m=tuple(axle['wheel']['radius_m'] for axle in axles),
        rack_from_steering=CornerGeometry.from_vehicle(data, 'front').rack_from_steering)
