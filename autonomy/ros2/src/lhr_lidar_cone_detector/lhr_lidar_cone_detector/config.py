"""Build the detector core's configuration as the node does, for tools and tests."""

import lhr_lidar_cone_detector_core as core
from lhr_vehicle import load_vehicle
import numpy as np

_FIT_PREFIX = 'ground_fit_'
# The car box comes from the vehicle files, not from parameters.
_CAR_BOX = ('car_x_min', 'car_x_max', 'car_half_width')
# Parameters of the node that the core does not have.
_NODE_ONLY = ('trace_replay_lineage', 'use_sim_time', 'start_type_description_service')


def car_box(vehicle):
    """
    Return the car's own box that the detector drops, in base_link, metres.

    The tuple is (x_min, x_max, half_width). Tools that score the detector
    read it from here.
    """
    return core.car_box(vehicle.wheel_radius_m, vehicle.body_front_x_m, vehicle.half_track_m,
                        vehicle.wheel_width_m)


def configured_mount(vehicle):
    """Return the LiDAR's 4x4 pose in base_link from the vehicle files."""
    cos_r, cos_p, cos_y = np.cos(vehicle.lidar_rpy_rad)
    sin_r, sin_p, sin_y = np.sin(vehicle.lidar_rpy_rad)
    mount = np.eye(4)
    # Rz(yaw) Ry(pitch) Rx(roll), as in URDF.
    mount[:3, :3] = [
        [cos_y * cos_p, cos_y * sin_p * sin_r - sin_y * cos_r,
         cos_y * sin_p * cos_r + sin_y * sin_r],
        [sin_y * cos_p, sin_y * sin_p * sin_r + cos_y * cos_r,
         sin_y * sin_p * cos_r - cos_y * sin_r],
        [-sin_p, cos_p * sin_r, cos_p * cos_r]]
    mount[:3, 3] = vehicle.lidar_position_m
    return mount


def detector_config(params=None, vehicle=None):
    """
    Return the DetectorConfig that the node has with these parameters.

    ``params`` maps the node's parameter names to values. The defaults fill
    the ones that are missing. Raises ValueError for a name that the node does
    not declare and for a value of another type, which ROS refuses too.
    ``core.DetectorCore`` checks the values.
    """
    config = core.DetectorConfig()
    config.car_x_min, config.car_x_max, config.car_half_width = car_box(
        vehicle or load_vehicle())
    for name, value in (params or {}).items():
        if name in _NODE_ONLY or name.startswith('qos_overrides.'):
            continue
        field = name.removeprefix(_FIT_PREFIX)
        owner = config if field == name else config.ground_fit
        if name in _CAR_BOX or not hasattr(owner, field):
            raise ValueError(f'The detector has no parameter {name}')
        kind = type(getattr(owner, field))
        if type(value) is not kind:
            raise ValueError(f'{name} must be a {kind.__name__}, not {value!r}')
        setattr(owner, field, value)
    return config
