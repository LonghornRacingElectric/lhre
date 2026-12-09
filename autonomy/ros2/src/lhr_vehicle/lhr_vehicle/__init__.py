"""
Orion's physical parameters, loaded from one YAML file.

Every node that needs vehicle geometry calls ``load_vehicle()`` instead of
carrying its own constant, so the controller, the simulators and the
generated Gazebo model cannot drift apart. ``config/vehicle.yaml`` records
where each number came from.
"""

from dataclasses import dataclass
import hashlib

import math
from pathlib import Path
from typing import Optional, Tuple

import yaml

CONFIG_NAME = 'vehicle.yaml'
RECORD_QOS_NAME = 'record_qos.yaml'
SCHEMA = 'lhr.vehicle.v1'

Vec3 = Tuple[float, float, float]


@dataclass(frozen=True)
class Imu:
    """Independent per-axis native Gazebo errors; SI units, one-sided densities."""

    update_rate_hz: float
    noise_bandwidth_hz: float
    gyro_noise_density_rad_s_sqrt_hz: float
    accel_noise_density_m_s2_sqrt_hz: float
    gyro_bias_stddev_rad_s: float
    accel_bias_stddev_m_s2: float

    @property
    def gyro_stddev_rad_s(self) -> float:
        return self.gyro_noise_density_rad_s_sqrt_hz * math.sqrt(self.noise_bandwidth_hz)

    @property
    def accel_stddev_m_s2(self) -> float:
        return self.accel_noise_density_m_s2_sqrt_hz * math.sqrt(self.noise_bandwidth_hz)


def _load_imu(raw) -> Imu:
    if not isinstance(raw, dict):
        raise ValueError('imu: require a configuration mapping')
    values = {}
    for field in Imu.__dataclass_fields__:
        value = raw.get(field)
        if (type(value) not in (int, float) or not math.isfinite(value) or value < 0):
            raise ValueError(f'imu.{field}: require a finite non-negative number')
        values[field] = float(value)
    if values['update_rate_hz'] <= 0:
        raise ValueError('imu.update_rate_hz: require a positive rate')
    if values['noise_bandwidth_hz'] > values['update_rate_hz'] / 2:
        raise ValueError('imu.noise_bandwidth_hz: cannot exceed Nyquist frequency')
    return Imu(**values)


@dataclass(frozen=True)
class Brakes:
    """Regen service-brake cap and spring-brake EBS; decelerations in m/s^2."""

    service_max_decel_mps2: float
    ebs_decel_mps2: float
    ebs_reaction_s: float


def _load_brakes(raw) -> Brakes:
    if not isinstance(raw, dict):
        raise ValueError('brakes: require a configuration mapping')
    values = {}
    for field in Brakes.__dataclass_fields__:
        value = raw.get(field)
        if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
            raise ValueError(f'brakes.{field}: require a finite non-negative number')
        values[field] = float(value)
    for field in ('service_max_decel_mps2', 'ebs_decel_mps2'):
        if values[field] <= 0:
            raise ValueError(f'brakes.{field}: require a positive deceleration')
    return Brakes(**values)


@dataclass(frozen=True)
class StereoCamera:
    """One ideal rectified ZED 2i rig; mount pose is in base_link."""

    model: str
    lens_focal_length_mm: float
    position_m: Vec3
    rpy_rad: Vec3
    baseline_m: float
    image_width: int
    image_height: int
    update_rate_hz: float
    horizontal_fov_rad: float

    @property
    def fx_px(self) -> float:
        """Pixel focal length used by both rendering and calibration."""
        return self.image_width / (2.0 * math.tan(self.horizontal_fov_rad / 2.0))

    @property
    def fy_px(self) -> float:
        """Return the same focal length for the ideal square pixels."""
        return self.fx_px

    @property
    def cx_px(self) -> float:
        """Horizontal principal point at image center."""
        return self.image_width / 2.0

    @property
    def cy_px(self) -> float:
        """Vertical principal point at image center."""
        return self.image_height / 2.0


@dataclass(frozen=True)
class Vehicle:
    """Vehicle parameters. Lengths in m, masses in kg, angles in rad."""

    name: str
    wheelbase_m: float
    track_m: float
    wheel_radius_m: float
    wheel_width_m: float
    body_length_m: float
    body_width_m: float
    body_height_m: float
    body_center_x_m: float
    body_center_z_m: float
    chassis_z_m: float
    chassis_mass_kg: float
    chassis_inertia_kg_m2: Vec3
    wheel_mass_kg: float
    max_steer_rad: float
    max_steer_rate_rad_s: float
    max_speed_mps: float
    lidar_position_m: Vec3
    lidar_rpy_rad: Vec3
    lidar_range_noise_std_m: float
    stereo_camera: StereoCamera
    imu: Imu
    brakes: Brakes

    @property
    def chassis_center_x_m(self) -> float:
        """Chassis link origin, halfway along the wheelbase."""
        return self.wheelbase_m / 2.0

    @property
    def half_track_m(self) -> float:
        return self.track_m / 2.0

    @property
    def body_front_x_m(self) -> float:
        """Foremost point of the body box, ahead of base_link."""
        return self.body_center_x_m + self.body_length_m / 2.0

    @property
    def body_rear_x_m(self) -> float:
        """Rearmost point of the body box, negative behind base_link."""
        return self.body_center_x_m - self.body_length_m / 2.0


def _source_tree_config(name: str = CONFIG_NAME) -> Path:
    return Path(__file__).resolve().parents[1] / 'config' / name


def _config_file(name: str) -> Path:
    try:
        from ament_index_python.packages import (
            PackageNotFoundError, get_package_share_directory)
    except ImportError:
        installed = None
    else:
        try:
            installed = Path(get_package_share_directory('lhr_vehicle'))
        except PackageNotFoundError:
            installed = None

    candidates = []
    if installed is not None:
        candidates.append(installed / 'config' / name)
    candidates.append(_source_tree_config(name))
    for candidate in candidates:
        if candidate.exists():
            return candidate
    raise FileNotFoundError(
        f'{name} not found; looked in: '
        + ', '.join(str(c) for c in candidates))


def config_path() -> Path:
    """
    Locate vehicle.yaml.

    The installed copy when the package is built; the source-tree copy when
    this module is imported straight from the checkout (the model generator
    does that). Anything else is an error worth seeing, not a guess.
    """
    return _config_file(CONFIG_NAME)


def record_qos_path() -> Path:
    """
    Locate record_qos.yaml, the QoS overrides for ``ros2 bag record``.

    It pins the latched car scene to transient local, so a recorder asks
    for it rather than inferring the QoS from whoever publishes. Found the
    same way as vehicle.yaml.
    """
    return _config_file(RECORD_QOS_NAME)


def vehicle_sha256(path: Optional[Path] = None) -> str:
    """
    Fingerprint the vehicle file's bytes.

    Stamped onto anything derived from these numbers, so a stored
    result says which car description produced it. A commit id does
    not cover that: the file is often edited without being committed.

    Same formula as the study harness in ``simulation/tools``, so a
    sim run and a BobDyn study are comparable on this field.
    """
    source = Path(path) if path is not None else config_path()
    return hashlib.sha256(source.read_bytes()).hexdigest()


# Every field is type-checked rather than passed through float() or str(),
# which accept a quoted number, a boolean or a NaN. The C++ loader
# (include/lhr_vehicle/vehicle.hpp) makes the same checks in the same order,
# so the two refuse the same files with the same messages.

def _section(raw, key) -> dict:
    value = raw.get(key)
    if not isinstance(value, dict):
        raise ValueError(f'{key}: require a configuration mapping')
    return value


def _is_finite_number(value) -> bool:
    return type(value) in (int, float) and math.isfinite(value)


def _number(raw, section, field) -> float:
    value = raw.get(field)
    if not _is_finite_number(value):
        raise ValueError(f'{section}.{field}: require a finite number')
    return float(value)


def _three_numbers(raw, section, field) -> Vec3:
    values = raw.get(field)
    if (not isinstance(values, (list, tuple)) or len(values) != 3
            or not all(_is_finite_number(v) for v in values)):
        raise ValueError(f'{section}.{field}: require three finite numbers')
    x, y, z = (float(v) for v in values)
    return (x, y, z)


def _load_stereo_camera(raw) -> StereoCamera:
    if not isinstance(raw, dict):
        raise ValueError('stereo_camera: require a configuration mapping')
    if raw.get('model') != 'zed2i':
        raise ValueError('stereo_camera.model: require zed2i')
    lens = _number(raw, 'stereo_camera', 'lens_focal_length_mm')
    if lens != 2.1:
        raise ValueError('stereo_camera.lens_focal_length_mm: require 2.1')
    baseline = _number(raw, 'stereo_camera', 'baseline_m')
    rate = _number(raw, 'stereo_camera', 'update_rate_hz')
    fov = _number(raw, 'stereo_camera', 'horizontal_fov_deg')
    for field, value in (('baseline_m', baseline), ('update_rate_hz', rate)):
        if value <= 0:
            raise ValueError(f'stereo_camera.{field}: require a positive value')
    if not 0 < fov < 180:
        raise ValueError('stereo_camera.horizontal_fov_deg: require 0 < FOV < 180')
    for field in ('image_width', 'image_height'):
        if type(raw.get(field)) is not int or raw[field] <= 0:
            raise ValueError(f'stereo_camera.{field}: require a positive integer')
    return StereoCamera(
        model='zed2i', lens_focal_length_mm=lens,
        position_m=_three_numbers(raw, 'stereo_camera', 'position_m'),
        rpy_rad=_three_numbers(raw, 'stereo_camera', 'rpy_rad'), baseline_m=baseline,
        image_width=raw['image_width'], image_height=raw['image_height'],
        update_rate_hz=rate, horizontal_fov_rad=math.radians(fov),
    )


def _lidar_range_noise(lidar) -> float:
    value = lidar.get('range_noise_std_m')
    if (type(value) not in (int, float) or not math.isfinite(value) or value < 0):
        raise ValueError('lidar.range_noise_std_m: require a finite non-negative number')
    return float(value)


def load_vehicle(path: Optional[Path] = None) -> Vehicle:
    """Parse ``vehicle.yaml`` (or ``path``) into a ``Vehicle``."""
    source = Path(path) if path is not None else config_path()
    with open(source, encoding='utf-8') as f:
        raw = yaml.safe_load(f)

    if not isinstance(raw, dict):
        raise ValueError(f'{source}: expected a mapping at the top level')
    if raw.get('schema') != SCHEMA:
        raise ValueError(
            f'{source}: expected schema {SCHEMA!r}, got {raw.get("schema")!r}')

    name = _section(raw, 'vehicle').get('name')
    if not isinstance(name, str):
        raise ValueError('vehicle.name: require a string')
    geometry = _section(raw, 'geometry')
    mass = _section(raw, 'mass')
    steering = _section(raw, 'steering')
    limits = _section(raw, 'limits')
    sensors = _section(raw, 'sensors')
    lidar = _section(sensors, 'lidar')

    return Vehicle(
        name=name,
        wheelbase_m=_number(geometry, 'geometry', 'wheelbase_m'),
        track_m=_number(geometry, 'geometry', 'track_m'),
        wheel_radius_m=_number(geometry, 'geometry', 'wheel_radius_m'),
        wheel_width_m=_number(geometry, 'geometry', 'wheel_width_m'),
        body_length_m=_number(geometry, 'geometry', 'body_length_m'),
        body_width_m=_number(geometry, 'geometry', 'body_width_m'),
        body_height_m=_number(geometry, 'geometry', 'body_height_m'),
        body_center_x_m=_number(geometry, 'geometry', 'body_center_x_m'),
        body_center_z_m=_number(geometry, 'geometry', 'body_center_z_m'),
        chassis_z_m=_number(geometry, 'geometry', 'chassis_z_m'),
        chassis_mass_kg=_number(mass, 'mass', 'chassis_kg'),
        chassis_inertia_kg_m2=_three_numbers(mass, 'mass', 'chassis_inertia_kg_m2'),
        wheel_mass_kg=_number(mass, 'mass', 'wheel_kg'),
        max_steer_rad=_number(steering, 'steering', 'max_angle_rad'),
        max_steer_rate_rad_s=_number(steering, 'steering', 'max_rate_rad_s'),
        max_speed_mps=_number(limits, 'limits', 'max_speed_mps'),
        lidar_position_m=_three_numbers(lidar, 'lidar', 'position_m'),
        lidar_rpy_rad=_three_numbers(lidar, 'lidar', 'rpy_rad'),
        lidar_range_noise_std_m=_lidar_range_noise(lidar),
        stereo_camera=_load_stereo_camera(sensors.get('stereo_camera')),
        imu=_load_imu(sensors.get('imu')),
        brakes=_load_brakes(raw.get('brakes')),
    )
