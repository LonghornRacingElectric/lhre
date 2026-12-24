import importlib.util
import sys

from beamng.generator.model import vehicle_loader
from beamng.paths import REPO

ROS2 = REPO / "autonomy" / "ros2" / "src"
SOURCES = {
    "lhr_ros_bag": REPO / "autonomy" / "testing" / "tools" / "drives" / "ros_bag.py",
    "lhr_drive_labels": REPO / "autonomy" / "testing" / "tools" / "drives" / "labels.py",
    "lhr_mid360": ROS2 / "lhr_lidar_sim" / "lhr_lidar_sim" / "mid360.py",
    "lhr_fmu_sensors": ROS2 / "lhr_sim_fmu" / "lhr_sim_fmu" / "sensors.py",
}


def load(name):
    if name not in sys.modules:
        spec = importlib.util.spec_from_file_location(name, SOURCES[name])
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        try:
            spec.loader.exec_module(module)
        except BaseException:
            del sys.modules[name]
            raise
    return sys.modules[name]


def vehicle():
    return vehicle_loader().load_vehicle(REPO / "vehicle" / "autonomy.yml")
