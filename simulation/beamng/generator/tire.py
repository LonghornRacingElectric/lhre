import math
import re

import numpy as np

# Tire rig on smallgrid, 0.40.6: at the Fy peak the tread slides, and Stribeck lowers the static 0.98 to this.
PEAK_GROUND_FRICTION = 0.95
# Tire rig, 0.40.6: the node load sensitivity acts on this share of the wheel load, not on a quarter of it.
LOAD_SENSITIVITY_SHARE = 0.79
# Measured in BeamNG.drive 0.40.6: sidewall spring to static vertical stiffness, N/m, at 12 psi and 640 N.
SIDEWALL_CALIBRATION = ((3060, 23100), (30000, 72300), (45000, 84200), (55000, 90100), (60000, 92800),
                        (75000, 98500), (90000, 101600))
# Above this sidewall spring the light tread nodes went unstable under wheelspin in 0.40.6.
SIDEWALL_MAX = 55000.0


def read_tir(path):
    values = {}
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        m = re.match(r"\s*([A-Z_][A-Z0-9_]*)\s*=\s*([-+0-9.eE]+)", line)
        if m:
            values[m.group(1)] = float(m.group(2))
    for key in ("FNOMIN", "PDY1", "PDY2", "PDX1", "PDX2", "UNLOADED_RADIUS", "WIDTH", "RIM_RADIUS", "RIM_WIDTH"):
        if key not in values:
            raise ValueError(f"{path}: missing {key}")
    return values


def mu_lateral(tir, fz):
    dfz = (fz - tir["FNOMIN"]) / tir["FNOMIN"]
    return abs(tir["PDY1"] + tir["PDY2"] * dfz)


def mu_longitudinal(tir, fz):
    dfz = (fz - tir["FNOMIN"]) / tir["FNOMIN"]
    return tir["PDX1"] + tir["PDX2"] * dfz


def load_curve(tir):
    f0 = tir["FNOMIN"] * LOAD_SENSITIVITY_SHARE
    targets = [(0.5, mu_lateral(tir, 0.5 * tir["FNOMIN"]) / mu_lateral(tir, tir["FNOMIN"])),
               (2.0, mu_lateral(tir, 2.0 * tir["FNOMIN"]) / mu_lateral(tir, tir["FNOMIN"]))]

    def ratios(ratio, slope):
        def c(f):
            return ratio + (1 - ratio) * math.exp(-slope * f)
        return [c(k * f0) / c(f0) for k, _ in targets]

    best = None
    for ratio in np.linspace(0.3, 0.95, 131):
        for slope in np.geomspace(1e-5, 1e-1, 241):
            err = sum((r - t) ** 2 for r, (_, t) in zip(ratios(ratio, slope), targets, strict=True))
            if best is None or err < best[0]:
                best = (err, float(ratio), float(slope))
    _, ratio, slope = best
    no_load = 1.0 / (ratio + (1 - ratio) * math.exp(-slope * f0))
    return {"noLoadCoef": no_load, "fullLoadCoef": ratio * no_load, "loadSensitivitySlope": slope}


def sidewall_spring(vertical_stiffness):
    side, vert = zip(*SIDEWALL_CALIBRATION, strict=True)
    if not vert[0] <= vertical_stiffness <= vert[-1]:
        raise ValueError(f"tire vertical stiffness {vertical_stiffness:.0f} N/m is outside the calibration")
    return min(float(np.interp(vertical_stiffness, vert, side)), SIDEWALL_MAX)


def vertical_stiffness_of(sidewall):
    side, vert = zip(*SIDEWALL_CALIBRATION, strict=True)
    return float(np.interp(sidewall, side, vert))


# The range of the tire grip scale in the tuning menu. The game can clamp a config outside it.
GRIP_RANGE = (0.4, 1.6)


def grip_scale(tir, friction):
    scale = round(friction / (mu_lateral(tir, tir["FNOMIN"]) * tir.get("LMUY", 1.0)), 4)
    low, high = GRIP_RANGE
    if not low <= scale <= high:
        raise ValueError(f"a friction of {friction:g} needs a grip scale of {scale:g} on this tire, outside the "
                         f"{low:g} to {high:g} of the tuning menu")
    return scale


PA_PER_PSI = 6894.757


def tire_settings(tir, radius, vertical_stiffness, mu_scale=1.0):
    # BobSim scales the peak friction by the .tir's LMUY, so the game does too. mu_scale comes on top.
    mu = mu_lateral(tir, tir["FNOMIN"]) * tir.get("LMUY", 1.0) * mu_scale
    friction = mu / PEAK_GROUND_FRICTION
    return {
        "radius": radius,
        "tireWidth": tir["WIDTH"],
        "hubRadius": tir["RIM_RADIUS"],
        "hubWidth": tir["RIM_WIDTH"],
        "frictionCoef": friction,
        "slidingFrictionCoef": friction,
        "mu_nominal": mu,
        # The tire's inflation pressure, from the .tir file's IP in Pa.
        "pressurePSI": round(tir["IP"] / PA_PER_PSI, 2) if "IP" in tir else None,
        "wheelSideBeamSpring": sidewall_spring(vertical_stiffness),
        "vertical_stiffness": vertical_stiffness_of(sidewall_spring(vertical_stiffness)),
        **load_curve(tir),
    }
