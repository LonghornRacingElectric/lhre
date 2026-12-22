"""
Orion's physical parameters for the autonomy stack.

The loader lives in the repo's ``vehicle/loader/`` folder, next to the car
files, and has no ROS dependency (vehicle/loader/README.md). This package
builds and installs it and re-exports it, so nodes keep writing
``from lhr_vehicle import load_vehicle``. What is added here is the ROS
part: the files are found through the ament index when the package is
installed, and the ``ros2 bag record`` QoS file lives here.
"""

from pathlib import Path
from typing import Optional, Tuple

import vehicle_loader
from vehicle_loader import (  # noqa: F401 (re-exported)
    Brakes,
    CONFIG_NAME,
    DYNAMICS_NAME,
    DYNAMICS_SCHEMA,
    Imu,
    SAME_AXLE_TOLERANCE_M,
    SCHEMA,
    source_config_path,
    source_vehicle_dirs,
    StereoCamera,
    Vec3,
    Vehicle,
)

RECORD_QOS_NAME = 'record_qos.yaml'


def _source_tree_config(name: str = RECORD_QOS_NAME) -> Path:
    return Path(__file__).resolve().parents[1] / 'config' / name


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
    return _config_file(CONFIG_NAME, source_vehicle_dirs())


def dynamics_path(path: Optional[Path] = None) -> Path:
    """Return the vehicle.yml that ``load_vehicle(path)`` reads beside autonomy.yml."""
    return vehicle_loader.dynamics_path(path if path is not None else config_path())


def record_qos_path() -> Path:
    """
    Locate record_qos.yaml, the QoS overrides for ``ros2 bag record``.

    It pins the latched car scene to transient local, so a recorder asks
    for it rather than inferring the QoS from whoever publishes. It is
    installed from this package's config/ folder.
    """
    return _config_file(RECORD_QOS_NAME, (_source_tree_config().parent,))


def vehicle_sha256(path: Optional[Path] = None) -> str:
    """Fingerprint both vehicle files, as ``vehicle_loader.vehicle_sha256`` describes."""
    return vehicle_loader.vehicle_sha256(path if path is not None else config_path())


def load_vehicle(path: Optional[Path] = None) -> Vehicle:
    """Load autonomy.yml (or ``path``) and the vehicle.yml beside it."""
    return vehicle_loader.load_vehicle(path if path is not None else config_path())
