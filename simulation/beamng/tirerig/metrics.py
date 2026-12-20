import math

import numpy as np

SMALL_SLIP_DEG = 2.0
# The rig holds each slip angle to a few hundredths of a degree, so a point at 2 deg can read 2.01 deg.
SLIP_MARGIN_DEG = 0.1
SMALL_SLIP_POINTS = 5
FIT_DEGREE = 3
TOLERANCE_PCT = {"fy_peak_n": 10.0, "cornering_stiffness_n_per_rad": 10.0, "mz_peak_nm": 15.0,
                 "pneumatic_trail_m": 15.0}


def _peak(alpha, y):
    i = int(np.argmax(y))
    if 0 < i < len(y) - 1:
        c2, c1, c0 = np.polyfit(alpha[i - 1:i + 2], y[i - 1:i + 2], 2)
        if c2 < 0:
            at = float(np.clip(-c1 / (2 * c2), alpha[i - 1], alpha[i + 1]))
            return float(c0 + c1 * at + c2 * at * at), at
    return float(y[i]), float(alpha[i])


def metrics(alpha_deg, fy_n, mz_nm):
    a = np.radians(np.asarray(alpha_deg, float))
    order = np.argsort(a)
    a, fy, mz = a[order], np.asarray(fy_n, float)[order], np.asarray(mz_nm, float)[order]
    if not (np.all(np.isfinite(a)) and np.all(np.isfinite(fy)) and np.all(np.isfinite(mz))):
        raise ValueError("the sweep has a value that is not finite")
    small = a <= math.radians(SMALL_SLIP_DEG + SLIP_MARGIN_DEG)
    if np.count_nonzero(small) < SMALL_SLIP_POINTS:
        raise ValueError(f"the sweep needs {SMALL_SLIP_POINTS} or more points from 0 to {SMALL_SLIP_DEG} deg")
    # The cubic keeps the curvature of the curve out of the slope at zero slip. The constant term takes an offset.
    stiffness = float(np.polynomial.polynomial.polyfit(a[small], fy[small], FIT_DEGREE)[1])
    mz_slope = float(np.polynomial.polynomial.polyfit(a[small], mz[small], FIT_DEGREE)[1])
    fy_peak, fy_at = _peak(a, fy)
    mz_peak, mz_at = _peak(a, -mz)
    return {
        "fy_peak_n": fy_peak,
        "alpha_fy_peak_deg": math.degrees(fy_at),
        "cornering_stiffness_n_per_rad": stiffness,
        "cornering_stiffness_n_per_deg": stiffness * math.pi / 180.0,
        "mz_peak_nm": mz_peak,
        "alpha_mz_peak_deg": math.degrees(mz_at),
        "pneumatic_trail_m": -mz_slope / stiffness if stiffness else float("nan"),
    }


def compare(measured, reference):
    out = {}
    for key, tol in TOLERANCE_PCT.items():
        error = 100.0 * (measured[key] - reference[key]) / reference[key]
        out[key] = {"measured": measured[key], "reference": reference[key], "error_pct": error,
                    "tolerance_pct": tol, "pass": bool(abs(error) <= tol)}
    return out
