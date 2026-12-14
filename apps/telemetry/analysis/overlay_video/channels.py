"""Orion telemetry channels for overlay videos: where each lives, its unit, and its quirks.

The units and quirks come from the CAN matrix and from the 12/08/2026 COTA
drive days (90-101). See README.md.
"""

from dataclasses import dataclass

import numpy as np

KNOT_MPS = 0.514444
ORION_CAR_ID = 5


@dataclass(frozen=True)
class Channel:
    table: str        # "dynamics" or "controls"
    column: str       # SQL expression on that table (arrays are 1-based)
    unit: str
    note: str = ""
    usable: bool = True


# Raw channels, as the export writes them. The CSV column is the key.
CHANNELS = {
    "steer_col_angle": Channel("dynamics", "steer_col_angle", "deg",
                               "Wrapped twice and clamp-coded. Decode with orion_steering."),
    "gps_speed_kn": Channel("dynamics", "gps_speed", "kn"),
    "lat": Channel("dynamics", "gps_precise[1]", "deg"),
    "lon": Channel("dynamics", "gps_precise[2]", "deg"),
    "gps_height_m": Channel("dynamics", "gps_precise[3]", "m"),
    "gps_sigma_h_m": Channel("dynamics", "gps_precise[4]", "m",
                             "1-sigma horizontal error. About 0.3 m with RTK, 13.8 m on day 99."),
    "gps_source": Channel("dynamics", "gps_precise[5]", "-", "1 standard, 2 RTK."),
    "gps_fix_time_s": Channel("dynamics", "gps_precise[6]", "s",
                              "Unix time of the fix. The packet clock follows it within 0.03 s."),
    "throttle_frac": Channel("dynamics", "accel_pedal_travel", "fraction",
                             "0 to 1, not %, although the CAN matrix says %. Exactly 0 at rest."),
    "apps1_frac": Channel("controls", "apps1_travel", "fraction", "Raw sensor travel. About 0.01 at rest."),
    "apps2_frac": Channel("controls", "apps2_travel", "fraction", "Raw sensor travel. About 0.03 at rest."),
    "brake_front_psi": Channel("controls", "brake_pressure_f", "psi", "Exactly 0 off the pedal."),
    "brake_rear_psi": Channel("controls", "brake_pressure_rbll", "psi",
                              "Rear circuit before the line lock. About 1.13 x front + 5 psi."),
    "brake_rear_after_lock_psi": Channel("controls", "brake_pressure_rall", "psi",
                                         "0 for all of 12/08/2026. The line lock was never on.", usable=False),
    "motor_torque_nm": Channel("controls", "torque_feedback", "Nm", "Negative is regen."),
    "torque_request_nm": Channel("controls", "torque_request", "Nm"),
    "torque_command_nm": Channel("controls", "torque_command", "Nm", "0 for all of 12/08/2026.", usable=False),
    "motor_speed_rpm": Channel("controls", "motor_speed", "rpm"),
    "fl_wheel_speed": Channel("dynamics", "fl_wheel_speed", "-",
                              "Front wheel speeds were 0 for all of 12/08/2026. Use GPS speed.", usable=False),
    "fr_wheel_speed": Channel("dynamics", "fr_wheel_speed", "-",
                              "Front wheel speeds were 0 for all of 12/08/2026. Use GPS speed.", usable=False),
}

# The channels an overlay video needs by default.
DEFAULT_EXPORT = ("steer_col_angle", "gps_speed_kn", "lat", "lon", "gps_sigma_h_m", "gps_fix_time_s",
                  "throttle_frac", "brake_front_psi", "brake_rear_psi", "motor_torque_nm", "motor_speed_rpm")

ALIAS = {"dynamics": "d", "controls": "c"}


def export_sql(day_id, names=DEFAULT_EXPORT, car_id=ORION_CAR_ID, allow_unusable=False):
    """SQL that returns one row per dynamics sample of one drive day, ordered by time."""
    cols = ["p.time AS time_ms"]
    tables = set()
    for name in names:
        if name not in CHANNELS:
            raise KeyError(f"unknown channel '{name}'. Known: {', '.join(sorted(CHANNELS))}")
        ch = CHANNELS[name]
        if not ch.usable and not allow_unusable:
            raise ValueError(f"channel '{name}' holds no data: {ch.note}")
        tables.add(ch.table)
        cols.append(f"{ALIAS[ch.table]}.{ch.column} AS {name}")
    join = "\nLEFT JOIN controls c ON c.packet_id = d.packet_id" if "controls" in tables else ""
    return (f"SELECT {', '.join(cols)}\n"
            f"FROM dynamics d\n"
            f"JOIN packet p ON p.packet_id = d.packet_id{join}\n"
            f"JOIN drive_day dd ON d.packet_id BETWEEN dd.packet_start AND dd.packet_end\n"
            f"WHERE dd.day_id = {int(day_id)} AND dd.car_id = {int(car_id)}\n"
            f"ORDER BY p.time")


def find_days_sql(date, car_id=ORION_CAR_ID):
    """SQL that lists the drive days of one date with their first and last packet times."""
    if not (len(date) == 10 and date[4] == "-" and date[7] == "-" and date.replace("-", "").isdigit()):
        raise ValueError(f"date must be YYYY-MM-DD, got '{date}'")
    return ("SELECT dd.day_id, dd.date, dd.packet_start, dd.packet_end,\n"
            "       (SELECT time FROM packet WHERE packet_id = dd.packet_start) AS first_ms,\n"
            "       (SELECT time FROM packet WHERE packet_id = dd.packet_end) AS last_ms\n"
            "FROM drive_day dd\n"
            f"WHERE dd.date = '{date}' AND dd.car_id = {int(car_id)}\n"
            "ORDER BY dd.day_id")


def derived(data):
    """Display channels computed from the raw export. `data` maps column names to arrays."""
    out = dict(data)
    if "throttle_frac" in data:
        out["throttle_pct"] = np.asarray(data["throttle_frac"], float) * 100
    if "gps_speed_kn" in data:
        out["speed_mps"] = np.asarray(data["gps_speed_kn"], float) * KNOT_MPS
        out["speed_kmh"] = out["speed_mps"] * 3.6
    return out
