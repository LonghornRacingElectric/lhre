"""The cone map as a course YAML: the AMZ fssim keys that the BeamNG course tool reads, plus every cone with its type.

The fssim keys hold the standing cones only, less the likely copies (low
confidence): cones_left and cones_right by the side on which the car passes
them. The course tool reads only those keys
today. lhr_cones holds every cone, tipped ones included, with its type and
its uncertainty. The frame is the course frame of lhr_georeference: x along
the bearing, y to its left, in m.
"""

import math

import numpy as np
import yaml


def enu_to_course(e, n, x_axis_bearing_deg):
    """East and north (m, about the course origin) to course x and y."""
    b = math.radians(x_axis_bearing_deg)
    e, n = np.asarray(e, float), np.asarray(n, float)
    return e * math.sin(b) + n * math.cos(b), -e * math.cos(b) + n * math.sin(b)


def course_yaw(enu_angle_rad, x_axis_bearing_deg):
    """An angle counterclockwise from east to an angle counterclockwise from the course x axis, in rad."""
    a = enu_angle_rad - (math.pi / 2 - math.radians(x_axis_bearing_deg))
    return (a + math.pi) % (2 * math.pi) - math.pi


def to_yaml(cones, georef, start_pose, header, note):
    """The course file text.

    cones: dicts with x, y (course frame, m), type, side ('left', 'right' or
    None), sigma_m, passes, sessions, an optional id (default: the index) and,
    for a pointer or a tipped cone, yaw_rad (the direction of the tipped
    cone's tip in the course frame).
    """
    def pt(c):
        return [round(float(c["x"]), 3), round(float(c["y"]), 3)]

    # The fssim keys hold the cones to drive: standing ones that are not likely copies (low confidence).
    standing = [c for c in cones if c["type"] != "tipped"
                and (c.get("confidence") != "low" or c.get("review") in ("confirmed", "fixed"))]
    left = [pt(c) for c in standing if c.get("side") == "left"]
    right = [pt(c) for c in standing if c.get("side") == "right"]
    other = [pt(c) for c in standing if c.get("side") not in ("left", "right")]
    records = []
    for i, c in enumerate(cones):
        r = {"id": c.get("id", i), "x": pt(c)[0], "y": pt(c)[1], "type": c["type"], "tipped": c["type"] == "tipped"}
        for k in ("size", "side", "role", "sigma_m", "passes", "sessions", "confidence", "points_at", "review"):
            if c.get(k) is not None:
                v = c[k]
                r[k] = round(float(v), 3) if isinstance(v, float) else v
        if c.get("yaw_rad") is not None:
            r["yaw_deg"] = round(math.degrees(c["yaw_rad"]), 1)
        records.append(r)
    data = {"note": note, "lhr_georeference": georef, "starting_pose_front_wing": start_pose,
            "cones_left": left, "cones_right": right}
    if other:
        data["cones_orange"] = other
    data["lhr_cones"] = records
    body = yaml.safe_dump(data, sort_keys=False, default_flow_style=None, width=120)
    return "".join(f"# {line}\n" if line else "#\n" for line in header) + body
