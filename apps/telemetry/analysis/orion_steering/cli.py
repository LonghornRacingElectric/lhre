"""Unwrap a CSV export of Orion's steering column angle.

Input columns: time_ms, steer_col_angle, and optionally speed_mps (or
gps_speed_kn) and yaw_rate_rad_s (+ = left). See README.md.
"""

import argparse
import csv
import sys

import numpy as np

from orion_steering import steering

KNOT_MPS = 0.514444


def read_csv(path):
    rows, lines = [], []
    with open(path, newline="") as f:
        reader = csv.DictReader(f)
        for r in reader:
            rows.append(r)
            lines.append(reader.line_num)       # the file line, which counts the blank lines that DictReader skips
    if not rows:
        raise SystemExit(f"{path}: no rows")
    missing = {"time_ms", "steer_col_angle"} - set(rows[0])
    if missing:
        raise SystemExit(f"{path}: missing column(s) {', '.join(sorted(missing))}")

    def col(name):
        if name not in rows[0]:
            return None
        return np.array([float(r[name]) if r[name] not in ("", None) else np.nan for r in rows])

    data = {name: col(name) for name in ("time_ms", "steer_col_angle", "speed_mps", "gps_speed_kn", "yaw_rate_rad_s")}
    # A blank time sorts last and breaks the continuity that the unwrap needs.
    bad = np.flatnonzero(~np.isfinite(data["time_ms"]))
    if len(bad):
        more = f" and {len(bad) - 1} other line(s)" if len(bad) > 1 else ""
        raise SystemExit(f"{path}: time_ms is blank or not finite on line {lines[bad[0]]}{more}")
    # dynamics.gps_speed is in knots: the gateway stores the NMEA speed as it comes.
    if data["speed_mps"] is None and data["gps_speed_kn"] is not None:
        data["speed_mps"] = data["gps_speed_kn"] * KNOT_MPS
    return data


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("input", help="CSV export (see README.md for the query)")
    p.add_argument("output", help="CSV to write")
    p.add_argument("--theta0", type=float, default=steering.ORION_THETA0_DEG,
                   help="unwrapped angle when driving straight, firmware deg (default: %(default)s, 12/08/2026)")
    p.add_argument("--fit", action="store_true",
                   help="fit zero and ratio against yaw_rate_rad_s and speed, and use the fitted zero")
    p.add_argument("--wheelbase", type=float, default=steering.ORION_WHEELBASE_M, help="m (default: %(default)s)")
    a = p.parse_args(argv)

    d = read_csv(a.input)
    order = np.argsort(d["time_ms"], kind="stable")
    d = {k: (v[order] if v is not None else None) for k, v in d.items()}
    t = d["time_ms"] / 1000.0
    u = steering.unwrap(t, d["steer_col_angle"])
    theta0 = a.theta0
    if a.fit:
        if d["yaw_rate_rad_s"] is None or d["speed_mps"] is None:
            raise SystemExit("--fit needs yaw_rate_rad_s and speed_mps (or gps_speed_kn) columns")
        f = steering.fit_reference(t, u.theta, d["yaw_rate_rad_s"], d["speed_mps"], wheelbase_m=a.wheelbase)
        theta0 = f.theta0
        print(f"fit: theta0 {f.theta0:.2f} deg (logs as {steering.logged_from_theta(f.theta0):.1f}), "
              f"ratio {f.ratio:.2f}, understeer {f.understeer_deg_per_g:.1f} deg/g, lag {f.lag_s:.3f} s, "
              f"{f.n} of {f.n_in_range} samples kept after the trim. Over all {f.n_in_range}: "
              f"median |residual| {f.median_abs_residual_deg:.1f} deg, {100 * f.within_20_deg:.0f}% within 20 deg")
    col = steering.column_angle(u.theta, theta0)
    with open(a.output, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["time_ms", "steer_col_angle", "theta_deg", "column_deg", "status", "margin"])
        for row in zip(d["time_ms"], d["steer_col_angle"], u.theta, col, u.status, u.margin, strict=True):
            tm, raw, th, c, s, m = row
            w.writerow([f"{tm:.0f}", f"{raw:.3f}", "" if np.isnan(th) else f"{th:.3f}",
                        "" if np.isnan(c) else f"{c:.2f}", s, "" if np.isnan(m) else f"{m:.1f}"])
    counts = {s: int(np.sum(u.status == s)) for s in ("ok", "clamp", "glitch", "missing")}
    print(f"wrote {len(t)} rows to {a.output}: {counts}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
