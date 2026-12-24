import math
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import yaml

from beamng.course import cli as course_cli
from beamng.course import line as course_line
from beamng.course import place as course_place
from beamng.humandriver import showcase, take
from beamng.paths import REPO

FOLDER = Path(__file__).resolve().parent / "scenarios"
AUSTIN = (30.27, -97.74)
CLOUDS = {"clear": 0, "overcast": 4}
STEP_MS = 10


class ScenarioError(ValueError):
    pass


@dataclass(frozen=True)
class Drive:
    lateral_mps2: float = 4.0
    accel_mps2: float = 2.0
    brake_mps2: float = 3.0
    top_mps: float = 7.0
    # Rows of time in s, steering (-1 left to 1 right), throttle and brake (0 to 1). They replace the driver.
    inputs: tuple = ()


@dataclass(frozen=True)
class Light:
    name: str
    sun_elevation_deg: float
    sun_bearing_deg: float = None
    sun_azimuth_deg: float = None
    clouds: str = "clear"


@dataclass(frozen=True)
class Scenario:
    name: str
    course: str
    level: str
    area: str
    light: Light
    drive: Drive = field(default_factory=Drive)
    start_m: float = 0.0
    still_s: float = 1.0
    moving_s: float = 11.0
    exposure: float = None
    seed: int = 1
    source: dict = field(default_factory=dict)

    @property
    def end_ms(self):
        return round((self.still_s + self.moving_s) * 1000)


def sun_position(when, latitude_deg=AUSTIN[0], longitude_deg=AUSTIN[1]):
    """The sun's elevation and its compass azimuth in deg, to about 0.1 deg (the Astronomical Almanac's short form)."""
    if when.tzinfo is None:
        raise ScenarioError(f"the time {when} needs its UTC offset, for example 2027-04-17T09:30-05:00")
    n = (when - datetime(2000, 1, 1, 12, tzinfo=timezone.utc)).total_seconds() / 86400
    mean, anomaly = 280.460 + 0.9856474 * n, math.radians(357.528 + 0.9856003 * n)
    ecliptic = math.radians(mean + 1.915 * math.sin(anomaly) + 0.020 * math.sin(2 * anomaly))
    tilt = math.radians(23.439 - 4e-7 * n)
    ascension = math.atan2(math.cos(tilt) * math.sin(ecliptic), math.cos(ecliptic))
    declination = math.asin(math.sin(tilt) * math.sin(ecliptic))
    sidereal = math.radians(280.46061837 + 360.98564736629 * n + longitude_deg)
    hour, lat = sidereal - ascension, math.radians(latitude_deg)
    up = math.sin(lat) * math.sin(declination) + math.cos(lat) * math.cos(declination) * math.cos(hour)
    east = -math.cos(declination) * math.sin(hour)
    north = math.cos(lat) * math.sin(declination) - math.sin(lat) * math.cos(declination) * math.cos(hour)
    return math.degrees(math.asin(up)), math.degrees(math.atan2(east, north)) % 360


def _number(data, key, low, high, where):
    value = data[key]
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not low <= value <= high:
        raise ScenarioError(f"{where}.{key} must be a number from {low:g} to {high:g}, not {value!r}")
    return float(value)


def _keys(data, allowed, needed, where):
    if not isinstance(data, dict):
        raise ScenarioError(f"{where} must be a table")
    unknown, missing = sorted(set(data) - set(allowed)), sorted(set(needed) - set(data))
    if unknown or missing:
        raise ScenarioError(f"{where}: unknown keys {unknown}, missing keys {missing}")


def _light(data):
    _keys(data, ("name", "sun_elevation_deg", "sun_bearing_deg", "sun_azimuth_deg", "time", "clouds"), ("name",),
          "light")
    clouds = data.get("clouds", "clear")
    if clouds not in CLOUDS:
        raise ScenarioError(f"light.clouds must be one of {sorted(CLOUDS)}, not {clouds!r}")
    if "time" in data:
        if set(data) & {"sun_elevation_deg", "sun_bearing_deg", "sun_azimuth_deg"}:
            raise ScenarioError("light.time gives the sun position, so it cannot go with the sun angles")
        try:
            when = datetime.fromisoformat(str(data["time"]))
        except ValueError as err:
            raise ScenarioError(f"light.time {data['time']!r} is not an ISO 8601 time") from err
        elevation, azimuth = sun_position(when)
        if elevation < 0:
            raise ScenarioError(f"the sun is {-elevation:.0f} deg below the horizon at {data['time']}")
        return Light(data["name"], elevation, None, azimuth, clouds)
    if "sun_elevation_deg" not in data or len({"sun_bearing_deg", "sun_azimuth_deg"} & set(data)) != 1:
        raise ScenarioError("light needs time, or sun_elevation_deg with one of sun_bearing_deg and sun_azimuth_deg")
    angles = {k: _number(data, k, -360, 360, "light") for k in ("sun_bearing_deg", "sun_azimuth_deg") if k in data}
    return Light(data["name"], _number(data, "sun_elevation_deg", 0, 90, "light"), clouds=clouds, **angles)


def _drive(data):
    limits = {"lateral_mps2": (0.5, 15), "accel_mps2": (0.2, 10), "brake_mps2": (0.5, 15), "top_mps": (1, 30)}
    _keys(data, (*limits, "inputs"), (), "drive")
    if "inputs" not in data:
        return Drive(**{k: _number(data, k, *limits[k], "drive") for k in data})
    if len(data) > 1:
        raise ScenarioError("drive.inputs replaces the driver, so it cannot go with the driver's limits")
    rows, last = [], -1.0
    for row in data["inputs"]:
        if not isinstance(row, list) or len(row) != 4:
            raise ScenarioError(f"drive.inputs needs rows of [time, steering, throttle, brake], not {row!r}")
        t, steer, throttle, brake = map(float, row)
        if t <= last or not (-1 <= steer <= 1 and 0 <= throttle <= 1 and 0 <= brake <= 1):
            raise ScenarioError(f"drive.inputs row {row!r} is out of order or out of range")
        rows.append((t, steer, throttle, brake))
        last = t
    if not rows:
        raise ScenarioError("drive.inputs has no rows")
    return Drive(inputs=tuple(rows))


def parse(data, name):
    _keys(data, ("course", "light", "drive", "start_m", "still_s", "moving_s", "exposure", "seed"),
          ("course", "light"), name)
    _keys(data["course"], ("file", "level", "area"), ("file", "level", "area"), "course")
    exposure = data.get("exposure", "auto")
    out = {}
    if exposure != "auto":
        out["exposure"] = _number(data, "exposure", 1e-6, 1, name)
    for key, low, high in (("start_m", -10000, 10000), ("still_s", 0.5, 60), ("moving_s", 1, 600)):
        if key in data:
            out[key] = _number(data, key, low, high, name)
    seed = data.get("seed", 1)
    if isinstance(seed, bool) or not isinstance(seed, int) or seed < 0:
        raise ScenarioError(f"{name}.seed must be a whole number of 0 or more, not {seed!r}")
    result = Scenario(name=name, course=data["course"]["file"], level=data["course"]["level"],
                      area=data["course"]["area"], light=_light(data["light"]), drive=_drive(data.get("drive", {})),
                      seed=seed, source=data, **out)
    for key in ("still_s", "moving_s"):
        if round(getattr(result, key) * 1000) % 100:
            raise ScenarioError(f"{name}.{key} must be a multiple of 0.1 s, the length of a LiDAR frame")
    return result


def read(path):
    path = Path(path)
    try:
        return parse(yaml.safe_load(path.read_text(encoding="utf-8")), path.stem)
    except yaml.YAMLError as err:
        raise ScenarioError(f"{path} is not YAML: {err}") from err


@dataclass(frozen=True)
class Plan:
    """Where everything goes in the level: the course, the car and the sun."""
    course: object
    placement: object
    ground_z: float
    start: tuple
    line: dict
    sun_azimuth_deg: float


def driver_line(course, placement, drive):
    line = course_line.clear_fallback_xy(course)
    line = line[0] if isinstance(line, tuple) else line
    options = take.TakeOptions(ay=drive.lateral_mps2, ax=drive.accel_mps2, brake=drive.brake_mps2, vmax=drive.top_mps,
                               slides=False, room_clip=False)
    arrays, _ = showcase.line_arrays(options, placement,
                                     line=(line, course_line.curvature(line), np.full(len(line), "")))
    showcase.smooth_line(arrays, options.smooth_xy_m, options.smooth_k_m)
    return arrays


def plan(scenario):
    args = course_cli.parse_args([str(REPO / scenario.course), "--level", scenario.level, "--area", scenario.area])
    course, placement, ground_z, summary = course_cli.plan(args)
    if not summary["fits"]:
        raise ScenarioError(f"{scenario.course} does not fit {scenario.level}/{scenario.area}")
    lying = sum(c.lying for c in course.cones)
    if lying:
        raise ScenarioError(f"{scenario.course} has {lying} lying cones. The labels need standing cones")
    line = driver_line(course, placement, scenario.drive)
    start = take.start_pose(line, -scenario.start_m)
    azimuth = scenario.light.sun_azimuth_deg
    if azimuth is None:
        azimuth = (90 - math.degrees(start[2]) - scenario.light.sun_bearing_deg) % 360
    return Plan(course, placement, ground_z, start, line, azimuth)


def cones(course, heights):
    """The cones in the map frame, which is the course file's own frame with z = 0 on the ground at the start."""
    return [{"id": i, "class": c.kind, "x": float(c.x), "y": float(c.y), "z": float(h)}
            for i, (c, h) in enumerate(zip(course.cones, heights, strict=True))]


__all__ = ["CLOUDS", "FOLDER", "STEP_MS", "Drive", "Light", "Plan", "Scenario", "ScenarioError", "cones",
           "course_place", "driver_line", "parse", "plan", "read", "sun_position"]
