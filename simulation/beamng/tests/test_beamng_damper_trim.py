import json

import numpy as np
import pytest

from beamng.generator import build as b
from beamng.paths import BEAMNG

PITCH = json.loads((BEAMNG / "generator" / "data" / "pitch_1208.json").read_text(encoding="utf-8"))


def second_order(f, gain, fn, zeta):
    s = 1j * np.asarray(f) / fn
    return gain / (1 + 2 * zeta * s + s * s)


def peak(gain, fn, zeta):
    f = np.linspace(0.2, 15.0, 6000)
    h = np.abs(second_order(f, gain, fn, zeta))
    return float(h.max()), float(f[np.argmax(h)])


def test_second_order_peak_matches_the_closed_form():
    gain, fn, zeta = 1.1, 4.2, 0.3
    value, at = peak(gain, fn, zeta)
    assert value == pytest.approx(gain / (2 * zeta * np.sqrt(1 - zeta ** 2)), rel=1e-4)
    assert at == pytest.approx(fn * np.sqrt(1 - 2 * zeta ** 2), abs=0.01)


def test_the_recorded_fits_are_for_the_scale_in_the_generator():
    # A new DAMPER_SCALE needs new BeamNG.tech pitch runs and a new pitch_1208.json.
    assert PITCH["damper_scale"] == b.DAMPER_SCALE


def test_beamng_pitch_response_is_inside_the_real_car_band():
    band = PITCH["band"]
    fits = PITCH["beamng_fits"]
    peaks = [peak(f["gain_deg_per_g"], f["fn_hz"], f["zeta"]) for f in fits]
    mean_peak = np.mean([p for p, _ in peaks])
    mean_at = np.mean([a for _, a in peaks])
    mean_gain = np.mean([f["gain_deg_per_g"] for f in fits])
    assert band["peak_deg_per_g"][0] <= mean_peak <= band["peak_deg_per_g"][1]
    assert band["peak_hz"][0] <= mean_at <= band["peak_hz"][1]
    assert band["gain_deg_per_g"][0] <= mean_gain <= band["gain_deg_per_g"][1]
    real = PITCH["real_car"]
    assert band["peak_deg_per_g"][0] <= real["peak_deg_per_g"] <= band["peak_deg_per_g"][1]
    for half in real["halves"]:
        assert band["peak_deg_per_g"][0] <= half["peak_deg_per_g"] <= band["peak_deg_per_g"][1]


def test_the_scale_sits_where_the_sweep_crosses_the_real_peak():
    sweep = {float(k): v for k, v in PITCH["sweep_mean_peak_deg_per_g"].items()}
    scales = sorted(sweep)
    # More damping gives a lower peak, and the sweep brackets the real car.
    assert all(sweep[a] > sweep[c] for a, c in zip(scales[:-1], scales[1:], strict=True))
    target = PITCH["real_car"]["peak_deg_per_g"]
    assert sweep[scales[0]] > target > sweep[scales[-1]]
    best = min(scales, key=lambda k: abs(sweep[k] - target))
    assert best == pytest.approx(b.DAMPER_SCALE)
    assert sweep[1.0] > PITCH["band"]["peak_deg_per_g"][1]


def test_the_cfd_trim_puts_the_cfd_balance_at_the_real_peak():
    # The team CFD balance has almost no aero pitch drift, so it needs more damping than the vehicle.yml balance.
    # A new CFD_DAMPER_SCALE_AIR needs new BeamNG.tech pitch runs and a new cfd_air block.
    cfd = PITCH["cfd_air"]
    assert cfd["damper_scale"] == b.CFD_DAMPER_SCALE_AIR
    band = PITCH["band"]
    peaks = [peak(f["gain_deg_per_g"], f["fn_hz"], f["zeta"]) for f in cfd["beamng_fits"]]
    assert band["peak_deg_per_g"][0] <= np.mean([p for p, _ in peaks]) <= band["peak_deg_per_g"][1]
    assert band["peak_hz"][0] <= np.mean([a for _, a in peaks]) <= band["peak_hz"][1]
    # The gain is 0.89 deg/g, under the band. The vehicle.yml fits carry that balance's nose-up drift in their gain.
    sweep = {float(k): v for k, v in cfd["sweep_mean_peak_deg_per_g"].items()}
    scales = sorted(sweep)
    assert all(sweep[a] > sweep[c] for a, c in zip(scales[:-1], scales[1:], strict=True))
    target = PITCH["real_car"]["peak_deg_per_g"]
    assert min(scales, key=lambda k: abs(sweep[k] - target)) == pytest.approx(b.CFD_DAMPER_SCALE_AIR)
    assert sweep[b.DAMPER_SCALE_AIR] > band["peak_deg_per_g"][1]


def test_the_25_percent_part_keeps_the_default_trim_on_the_drive_day_grip():
    # With the CFD trim's method, the 25% part is at the real peak at the vehicle.yml trim. A new CFD25_DAMPER_SCALE_AIR
    # needs new BeamNG.tech pitch runs and a new cfd25_air block.
    mid = PITCH["cfd25_air"]
    assert mid["damper_scale"] == b.CFD25_DAMPER_SCALE_AIR == b.DAMPER_SCALE_AIR
    assert mid["brake_pedal"] == PITCH["cfd_air"]["brake_pedal"]
    band = PITCH["band"]
    peaks = [peak(f["gain_deg_per_g"], f["fn_hz"], f["zeta"]) for f in mid["beamng_fits"]]
    assert band["peak_deg_per_g"][0] <= np.mean([p for p, _ in peaks]) <= band["peak_deg_per_g"][1]
    assert band["peak_hz"][0] <= np.mean([a for _, a in peaks]) <= band["peak_hz"][1]
    sweep = {float(k): v for k, v in mid["sweep_mean_peak_deg_per_g"].items()}
    scales = sorted(sweep)
    assert all(sweep[a] >= sweep[c] for a, c in zip(scales[:-1], scales[1:], strict=True))
    target = PITCH["real_car"]["peak_deg_per_g"]
    assert min(scales, key=lambda k: abs(sweep[k] - target)) == pytest.approx(b.CFD25_DAMPER_SCALE_AIR)
    # In the tires' linear range the grip of the config does not move the peak, and the 25% part at its trim rings as
    # the CFD part does at its own.
    small = mid["small_steps_mean_peak_deg_per_g"]
    trim = str(b.CFD25_DAMPER_SCALE_AIR)
    assert small["grip_0.5"][trim] == pytest.approx(small["raw_grip"][trim], abs=0.1)
    assert small["raw_grip"][trim] == pytest.approx(small["cfd_part_raw_grip"][str(b.CFD_DAMPER_SCALE_AIR)], abs=0.1)


@pytest.fixture(scope="module")
def model():
    return b.build(with_meshes=False)


def test_damper_beams_carry_the_scale_on_the_curve(model):
    resolve = b._damper_resolver()
    susp = model.derived["suspension"]
    names = {f"damper_{c}": axle for c, (axle, _) in b.CORNERS.items()}
    dampers = [beam for beam in model.beams if beam.options.get("name") in names]
    assert len(dampers) == 4
    for beam in dampers:
        axle = names[beam.options["name"]]
        s = susp[axle]
        ratio = s["shock_motion_ratio"] / s["beam_motion_ratio"]
        plain = b._damper_options(resolve(model.car.axles[axle].damper), ratio,
                                  s["shock_motion_ratio"] * s["beam_motion_ratio"] > 0)
        assert beam.damp == pytest.approx(plain["beamDamp"])
        for key in ("beamDampFast", "beamDampRebound", "beamDampReboundFast", "beamDampVelocitySplit"):
            assert beam.options[key] == pytest.approx(plain[key])
        scale = b.DAMPER_SCALE
        b.DAMPER_SCALE = 1.0
        try:
            unscaled = b._damper_options(resolve(model.car.axles[axle].damper), ratio,
                                         s["shock_motion_ratio"] * s["beam_motion_ratio"] > 0)
        finally:
            b.DAMPER_SCALE = scale
        assert beam.damp == pytest.approx(unscaled["beamDamp"] * scale)
        assert beam.options["beamDampVelocitySplit"] == pytest.approx(unscaled["beamDampVelocitySplit"])
