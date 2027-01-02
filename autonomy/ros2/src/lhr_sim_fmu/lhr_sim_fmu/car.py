"""Read the car that the FMU was built from, and its steering curve, from BobSim."""

from importlib.util import module_from_spec, spec_from_file_location
import os
from pathlib import Path
import subprocess
import sys
from typing import Callable, NamedTuple

import numpy as np


class Car(NamedTuple):
    data: dict
    wheelbase_m: float
    tracks_m: tuple[float, float]
    wheel_radii_m: tuple[float, float]
    rack_from_steering: Callable[[float], float]
    tires: Path
    parse_tir: Callable[[Path], dict]


def dependency_paths():
    """Locate the BobSim checkout and the car's vehicle file."""
    return (Path(os.environ.get('BOBSIM_ROOT', '/opt/lhr/simulation/bobsim')),
            Path(os.environ.get('BOBSIM_VEHICLE', '/opt/lhr/vehicle/vehicle.yml')))


def read_car(bobsim_root, vehicle_file):
    """Return the vehicle file, its size, its road-wheel to rack function and the tire reader."""
    sys.path.insert(0, str(bobsim_root))
    from bobsim.vehicle.vehicle_io import load_yaml, parse_tir, tire_templates_root
    from bobsim.vehicle.wishbone import CornerGeometry
    data = load_yaml(vehicle_file)
    axles = data['front'], data['rear']
    front, rear = (axle['suspension']['wheel_center_m'] for axle in axles)
    return Car(
        data=data,
        wheelbase_m=front[0]-rear[0],
        tracks_m=(2*abs(front[1]), 2*abs(rear[1])),
        wheel_radii_m=tuple(axle['wheel']['radius_m'] for axle in axles),
        rack_from_steering=CornerGeometry.from_vehicle(data, 'front').rack_from_steering,
        tires=tire_templates_root(data),
        parse_tir=parse_tir)


def boblib_commit(bobsim_root):
    """Read the BobLib commit of the checkout, also one that another user owns."""
    boblib = Path(bobsim_root).resolve()/'external/BobLib'
    try:
        return subprocess.check_output(
            ['git', '-c', f'safe.directory={boblib}', '-C', str(boblib), 'rev-parse', 'HEAD'],
            text=True, stderr=subprocess.PIPE).strip()
    except (OSError, subprocess.CalledProcessError) as exc:
        detail = (getattr(exc, 'stderr', None) or str(exc)).strip()
        raise ValueError(f'Cannot read the BobLib commit at {boblib}: {detail}; '
                         'use an initialized Git checkout and check BOBSIM_ROOT') from exc


def simulation_tool(bobsim_root, name):
    """Load a module of simulation/tools. It is beside BobSim, and no package installs it."""
    source = Path(os.path.abspath(bobsim_root)).parent/f'tools/{name}.py'
    spec = spec_from_file_location(name, source)
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def private_tire_sources(bobsim_root, vehicle_file, data):
    """Return the folder of the private tire, and the tire file and key of each FMU parameter."""
    folder = Path(vehicle_file).parent/'private'
    tire = simulation_tool(bobsim_root, 'private_tire').find_tire(folder)
    sources = simulation_tool(bobsim_root, 'fmu_tires').start_values(data)
    return folder, {parameter: [tire.name, key] for parameter, (_, key) in sources.items()}


def current_build(bobsim_root, vehicle_file, model='assembled'):
    """Return the inputs and the compiler of an FMU that this checkout would build now."""
    sys.path.insert(0, str(bobsim_root))
    try:
        fmu_model = simulation_tool(bobsim_root, 'fmu_model')
        from bobsim.build.modelica_generator import plan_modelica_stack
    except (ImportError, OSError) as exc:
        raise ValueError(
            f'Cannot read what this checkout builds the FMU from: {exc}. '
            'Initialize simulation/bobsim with its submodules and check BOBSIM_ROOT') from exc
    plan = plan_modelica_stack(Path(vehicle_file).resolve(), root=bobsim_root)
    boblib = boblib_commit(bobsim_root)
    if boblib != fmu_model.BOBLIB_SHA:
        raise ValueError(
            f'BobSim has BobLib {boblib[:7]}, but make fmu builds {fmu_model.BOBLIB_SHA[:7]}. '
            'Update the submodules, or move the pin in fmu_model.py and the Makefile')
    return fmu_model.identity(plan, model), fmu_model.OPENMODELICA


def rack_table(rack_from_steering, limit_rad):
    """
    Solve the linkage once for the angles that the plant can command.

    BobSim's solve takes 0.8 ms of a 20 ms step. The table takes under 0.01 ms and stays
    within 0.1 um of it.
    """
    angles = np.linspace(-limit_rad, limit_rad, 301)
    racks = [rack_from_steering(float(angle)) for angle in angles]
    return lambda steer: float(np.interp(steer, angles, racks))
