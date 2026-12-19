"""Where a drive day's sensors sat on the car, and how their readings move to the model's ref node.

The replay compares the model's ref node with the real car. The ref node sits at the sprung centre of mass of
vehicle.yml, on the centreline. The real car's sensors sit elsewhere, so their position, speed and sideslip belong to
other points of the car. The car is a rigid body here: the velocity of a point p is v + r x p, with v the ref node's
velocity and r the yaw rate. See the README, "Sensor positions".
"""
import math

import numpy as np

# The sensors of the 2026-12-08 drive day, in the vehicle frame of vehicle.yml: x forward from the front axle and y to
# the left, in m. The replay works in the ground plane, so it needs no z.
# - "gps": the point that the telemetry field `dynamics.gps_precise` reports. Its latitude and longitude give the real
#   path and the course in the sideslip. All the car's GPS fields (`gps`, `gps_speed` and `gps_precise`) are one
#   LocusLock solution. In every test of 2026-12-12, one of them without the motor, it behaves as a point 0.6 m to
#   0.7 m ahead of the rear axle and about 0.1 m left. A fit of `dynamics.gps_speed` against the motor speed at low
#   torque gives 0.56 m (95%: -0.54 m to 0.92 m) and 0.11 m left. The receiver most likely reports at its own
#   reference point, the unit in the enclosure behind the seat, near the main hoop (CAD x = -1.04 m). The puck by
#   the dash was the only antenna on, but the data do not behave as that point. drive_day_1208_dash_puck keeps it
#   for comparison only.
# - "speed": the GoPro on top of the main hoop. The speed column of the aligned table is its own GPS speed (GPMF
#   GPS5, 2D). The camera fit gives the lens position (README, "Roll hoop and chase cameras").
GOPRO_1208 = (-1.012, 0.035)
DRIVE_DAY_1208_MAIN_HOOP = {"gps": (-1.02, 0.11), "speed": GOPRO_1208}
DRIVE_DAY_1208_DASH_PUCK = {"gps": (-0.04, 0.17), "speed": GOPRO_1208}
# The sensor sets by name, for `prepare --sensors`. The first is the default.
SENSOR_SETS = {"drive_day_1208_main_hoop": DRIVE_DAY_1208_MAIN_HOOP, "drive_day_1208_dash_puck": DRIVE_DAY_1208_DASH_PUCK}


def ref_node_x():
    """The ref node's x in the vehicle frame, in m: the sprung centre of mass of vehicle.yml, as the generator puts it."""
    from beamng.generator.model import load_car

    return float(load_car().sprung.cg[0])


def from_ref_node(sensors, ref_x):
    """Each sensor as (forward, left) from the ref node, in m. sensors: {name: (x, y, ...)} in the vehicle frame."""
    return {k: (round(float(p[0]) - ref_x, 4), round(float(p[1]), 4)) for k, p in sensors.items()}


def point_velocity(vx, vy, yaw_rate, point):
    """The velocity of a point fixed to the car, (forward, left) from the ref node: v + r x p, in the car's axes."""
    r = np.asarray(yaw_rate, float)
    return np.asarray(vx, float) - r * point[1], np.asarray(vy, float) + r * point[0]


def ref_node_velocity(speed_mps, sideslip_deg, yaw_rate, course_point, speed_point):
    """The ref node's forward and left velocity, in m/s, from readings at two other points.

    sideslip_deg is heading minus the course of course_point. speed_mps is the speed of speed_point. The points are
    (forward, left) from the ref node, in m. The sideslip gives the direction of course_point's velocity and the speed
    gives the size of speed_point's velocity. Where the sideslip is nan, the ref node moves along the car's x axis.
    Where the yaw rate is nan, the speed and the sideslip stay as measured.
    """
    v = np.asarray(speed_mps, float)
    # nan times a zero lever arm is nan, so a missing yaw rate would make good readings nan.
    r = np.asarray(yaw_rate, float)
    r = np.where(np.isfinite(r), r, 0.0)
    b = np.radians(np.asarray(sideslip_deg, float))
    known = np.isfinite(b)
    b = np.where(known, b, 0.0)
    cf = np.where(known, course_point[0], 0.0)
    cl = np.where(known, course_point[1], 0.0)
    # The ref node's velocity is s u - r x c, with u the direction of travel of the course point and s its speed.
    ux, uy = np.cos(b), -np.sin(b)
    wcx, wcy = -r * cl, r * cf
    dx, dy = -r * speed_point[1] - wcx, r * speed_point[0] - wcy
    # |s u + d| = speed, so s = -(u . d) + sqrt((u . d)^2 - |d|^2 + speed^2).
    ud = ux * dx + uy * dy
    s = -ud + np.sqrt(np.maximum(ud ** 2 - (dx ** 2 + dy ** 2) + v ** 2, 0.0))
    return s * ux - wcx, s * uy - wcy


def ref_node_motion(speed_mps, sideslip_deg, yaw_rate, course_point, speed_point):
    """The ref node's speed (m/s), sideslip (deg, nan where the input sideslip is nan) and forward speed (m/s)."""
    vx, vy = ref_node_velocity(speed_mps, sideslip_deg, yaw_rate, course_point, speed_point)
    beta = np.where(np.isfinite(np.asarray(sideslip_deg, float)), -np.degrees(np.arctan2(vy, vx)), math.nan)
    return np.hypot(vx, vy), beta, vx
