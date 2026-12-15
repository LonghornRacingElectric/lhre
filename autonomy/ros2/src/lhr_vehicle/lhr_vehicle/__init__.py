"""
Orion's physical parameters, loaded from the repo's ``vehicle/`` folder.

Every node that needs vehicle geometry calls ``load_vehicle()`` instead of
carrying its own constant, so the controller, the simulators and the
generated Gazebo model cannot drift apart.

Two files in ``vehicle/`` describe the car. ``vehicle.yml`` is the car file
that BobSim and the FMU read. The loader takes the wheelbase, track, wheel
radius, sprung mass, sprung inertia and wheel masses from it.
``autonomy.yml`` holds what only autonomy uses: the body box, steering,
limits, brakes and sensor mounts. Each file records where its numbers came
from.
"""

from dataclasses import dataclass
import hashlib

import math
from pathlib import Path
from typing import Optional, Tuple

import yaml

CONFIG_NAME = 'autonomy.yml'
DYNAMICS_NAME = 'vehicle.yml'
RECORD_QOS_NAME = 'record_qos.yaml'
SCHEMA = 'lhr.vehicle.v2'
DYNAMICS_SCHEMA = 'boblib.vehicle.v1'
# Orion's left wheel centres differ in y by 2.5e-9 m between the axles. The
# autonomy model has one track and one wheel radius, so the axles must
# agree to this tolerance.
SAME_AXLE_TOLERANCE_M = 1e-3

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
    front_wheel_mass_kg: float
    rear_wheel_mass_kg: float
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


def _source_tree_config(name: str = RECORD_QOS_NAME) -> Path:
    return Path(__file__).resolve().parents[1] / 'config' / name


def _source_tree_vehicle_dirs() -> Tuple[Path, ...]:
    """
    Return the repo's vehicle/ folders that a checkout can have.

    The first folders are the vehicle/ folders above this file. This
    module runs from the source tree and from install/, so its depth in
    the checkout changes. The dev container mounts autonomy/ away from
    the rest of the repo and mounts the repo at /opt/lhr, so the last is
    the folder there.
    """
    here = Path(__file__).resolve()
    ancestors = tuple(
        parent / 'vehicle' for parent in here.parents
        if (parent / 'vehicle' / CONFIG_NAME).is_file())
    return ancestors + (Path('/opt/lhr/vehicle'),)


def _config_file(name: str, source_dirs: Tuple[Path, ...]) -> Path:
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
    candidates.extend(folder / name for folder in source_dirs)
    for candidate in candidates:
        if candidate.exists():
            return candidate
    raise FileNotFoundError(
        f'{name} not found; looked in: '
        + ', '.join(str(c) for c in candidates))


def config_path() -> Path:
    """
    Locate autonomy.yml. vehicle.yml is the file beside it.

    The installed copy when the package is built; the repo's vehicle/ copy
    when this module is imported straight from the checkout (the model
    generator does that). Anything else is an error worth seeing, not a
    guess.
    """
    return _config_file(CONFIG_NAME, _source_tree_vehicle_dirs())


def source_config_path() -> Path:
    """
    Locate the repo's autonomy.yml and never the installed copy.

    The model and world generators use it, because an installed copy can
    be older than an edit. vehicle.yml is the file beside it.
    """
    candidates = [folder / CONFIG_NAME for folder in _source_tree_vehicle_dirs()]
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    raise FileNotFoundError(
        f'{CONFIG_NAME} not found; looked in: '
        + ', '.join(str(c) for c in candidates))


def dynamics_path(path: Optional[Path] = None) -> Path:
    """Return the vehicle.yml that ``load_vehicle(path)`` reads beside autonomy.yml."""
    source = Path(path) if path is not None else config_path()
    return source.parent / DYNAMICS_NAME


def record_qos_path() -> Path:
    """
    Locate record_qos.yaml, the QoS overrides for ``ros2 bag record``.

    It pins the latched car scene to transient local, so a recorder asks
    for it rather than inferring the QoS from whoever publishes. It is
    installed from this package's config/ folder.
    """
    return _config_file(RECORD_QOS_NAME, (_source_tree_config().parent,))


def vehicle_sha256(path: Optional[Path] = None) -> str:
    """
    Fingerprint the bytes of both vehicle files.

    Stamped onto anything derived from these numbers, so a stored
    result says which car description produced it. A commit id does
    not cover that: the files are often edited without being committed.

    The digest is the SHA-256 of two lines in ``sha256sum`` format, one
    for vehicle.yml and one for autonomy.yml, in that order. A study
    records the SHA-256 of vehicle.yml alone. The BobSim and FMU sims
    stamp that value too, as ``dynamics_vehicle_sha256``.
    """
    source = Path(path) if path is not None else config_path()
    lines = ''.join(
        f'{hashlib.sha256(file.read_bytes()).hexdigest()}  {file.name}\n'
        for file in (dynamics_path(source), source))
    return hashlib.sha256(lines.encode('utf-8')).hexdigest()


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


@dataclass(frozen=True)
class _Dynamics:
    """The numbers that load_vehicle() takes from vehicle.yml."""

    wheelbase_m: float
    track_m: float
    wheel_radius_m: float
    chassis_mass_kg: float
    chassis_inertia_kg_m2: Vec3
    front_wheel_mass_kg: float
    rear_wheel_mass_kg: float


def _dynamics_error(label: str, message: str) -> ValueError:
    return ValueError(f'{DYNAMICS_NAME}: {label}: {message}')


def _dynamics_section(raw, label: str) -> dict:
    value = raw.get(label.rsplit('.', 1)[-1])
    if not isinstance(value, dict):
        raise _dynamics_error(label, 'require a configuration mapping')
    return value


def _dynamics_number(raw, label: str) -> float:
    value = raw.get(label.rsplit('.', 1)[-1])
    if not _is_finite_number(value):
        raise _dynamics_error(label, 'require a finite number')
    return float(value)


def _dynamics_point(raw, label: str) -> Vec3:
    values = raw.get(label.rsplit('.', 1)[-1])
    if (not isinstance(values, (list, tuple)) or len(values) != 3
            or not all(_is_finite_number(v) for v in values)):
        raise _dynamics_error(label, 'require three finite numbers')
    x, y, z = (float(v) for v in values)
    return (x, y, z)


def _dynamics_principal_inertia(raw, label: str) -> Vec3:
    rows = raw.get(label.rsplit('.', 1)[-1])
    if (not isinstance(rows, (list, tuple)) or len(rows) != 3
            or not all(isinstance(row, (list, tuple)) and len(row) == 3
                       and all(_is_finite_number(v) for v in row) for row in rows)):
        raise _dynamics_error(label, 'require a 3 by 3 matrix of finite numbers')
    # The autonomy model takes the moments only. Orion's products of inertia
    # are at most 0.93 kg m^2.
    return (float(rows[0][0]), float(rows[1][1]), float(rows[2][2]))


def _dynamics_wheel_mass(axle, side: str) -> float:
    """Sum the axle's unsprung parts on one side, in file order."""
    masses = _dynamics_section(axle, f'{side}.masses')
    total = 0.0
    for part, values in masses.items():
        if not isinstance(part, str):
            raise _dynamics_error(f'{side}.masses', 'require part names that are strings')
        if not isinstance(values, dict):
            raise _dynamics_error(f'{side}.masses.{part}', 'require a configuration mapping')
        total += _dynamics_number(values, f'{side}.masses.{part}.mass_kg')
    if not total > 0:
        raise _dynamics_error(f'{side}.masses', 'require a positive total mass')
    return total


def _load_dynamics(source: Path) -> _Dynamics:
    """Read the shared numbers from vehicle.yml (BobSim's car file)."""
    with open(source, encoding='utf-8') as f:
        raw = yaml.safe_load(f)
    if not isinstance(raw, dict):
        raise ValueError(f'{source}: expected a mapping at the top level')
    if raw.get('schema') != DYNAMICS_SCHEMA:
        raise ValueError(
            f'{source}: expected schema {DYNAMICS_SCHEMA!r}, got {raw.get("schema")!r}')

    sprung = _dynamics_section(raw, 'sprung_mass')
    chassis_mass = _dynamics_number(sprung, 'sprung_mass.mass_kg')
    inertia = _dynamics_principal_inertia(sprung, 'sprung_mass.inertia_kg_m2')
    centers = {}
    radii = {}
    wheel_masses = {}
    for side in ('front', 'rear'):
        axle = _dynamics_section(raw, side)
        suspension = _dynamics_section(axle, f'{side}.suspension')
        centers[side] = _dynamics_point(suspension, f'{side}.suspension.wheel_center_m')
        radii[side] = _dynamics_number(
            _dynamics_section(axle, f'{side}.wheel'), f'{side}.wheel.radius_m')
        wheel_masses[side] = _dynamics_wheel_mass(axle, side)

    # vehicle.yml stores the left wheels (y > 0), with x = 0 at the front axle.
    wheelbase = centers['front'][0] - centers['rear'][0]
    if not wheelbase > 0:
        raise _dynamics_error(
            'rear.suspension.wheel_center_m', 'require the rear axle behind the front axle')
    if not centers['front'][1] > 0:
        raise _dynamics_error(
            'front.suspension.wheel_center_m', 'require the left wheel centre (y > 0)')
    if not abs(centers['front'][1] - centers['rear'][1]) <= SAME_AXLE_TOLERANCE_M / 2.0:
        raise _dynamics_error(
            'rear.suspension.wheel_center_m', 'require the front track within 1 mm')
    if not radii['front'] > 0:
        raise _dynamics_error('front.wheel.radius_m', 'require a positive radius')
    if not abs(radii['front'] - radii['rear']) <= SAME_AXLE_TOLERANCE_M:
        raise _dynamics_error('rear.wheel.radius_m', 'require the front radius within 1 mm')
    return _Dynamics(
        wheelbase_m=wheelbase, track_m=2.0 * centers['front'][1],
        wheel_radius_m=radii['front'], chassis_mass_kg=chassis_mass,
        chassis_inertia_kg_m2=inertia, front_wheel_mass_kg=wheel_masses['front'],
        rear_wheel_mass_kg=wheel_masses['rear'])


def _lidar_range_noise(lidar) -> float:
    value = lidar.get('range_noise_std_m')
    if (type(value) not in (int, float) or not math.isfinite(value) or value < 0):
        raise ValueError('lidar.range_noise_std_m: require a finite non-negative number')
    return float(value)


def load_vehicle(path: Optional[Path] = None) -> Vehicle:
    """
    Parse autonomy.yml (or ``path``) and the vehicle.yml beside it.

    The two files must be in the same folder, as they are in the repo's
    vehicle/ folder and in the installed package.
    """
    source = Path(path) if path is not None else config_path()
    with open(source, encoding='utf-8') as f:
        raw = yaml.safe_load(f)

    if not isinstance(raw, dict):
        raise ValueError(f'{source}: expected a mapping at the top level')
    if raw.get('schema') != SCHEMA:
        raise ValueError(
            f'{source}: expected schema {SCHEMA!r}, got {raw.get("schema")!r}')

    dynamics = _load_dynamics(dynamics_path(source))

    name = _section(raw, 'vehicle').get('name')
    if not isinstance(name, str):
        raise ValueError('vehicle.name: require a string')
    geometry = _section(raw, 'geometry')
    steering = _section(raw, 'steering')
    limits = _section(raw, 'limits')
    sensors = _section(raw, 'sensors')
    lidar = _section(sensors, 'lidar')

    return Vehicle(
        name=name,
        wheelbase_m=dynamics.wheelbase_m,
        track_m=dynamics.track_m,
        wheel_radius_m=dynamics.wheel_radius_m,
        wheel_width_m=_number(geometry, 'geometry', 'wheel_width_m'),
        body_length_m=_number(geometry, 'geometry', 'body_length_m'),
        body_width_m=_number(geometry, 'geometry', 'body_width_m'),
        body_height_m=_number(geometry, 'geometry', 'body_height_m'),
        body_center_x_m=_number(geometry, 'geometry', 'body_center_x_m'),
        body_center_z_m=_number(geometry, 'geometry', 'body_center_z_m'),
        chassis_z_m=_number(geometry, 'geometry', 'chassis_z_m'),
        chassis_mass_kg=dynamics.chassis_mass_kg,
        chassis_inertia_kg_m2=dynamics.chassis_inertia_kg_m2,
        front_wheel_mass_kg=dynamics.front_wheel_mass_kg,
        rear_wheel_mass_kg=dynamics.rear_wheel_mass_kg,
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
