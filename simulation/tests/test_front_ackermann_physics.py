"""Holds the physics of the front Ackermann study against hand calculations.

The study picks steering geometry for the car. A flipped sign or a wrong
unit in it would still make a complete report, so each test here compares a
result with statics, geometry or Newton's law, worked out apart from run.py.
"""

import importlib.util
import math
import types
from pathlib import Path

import numpy as np
import pytest
import yaml

from bobsim.vehicle.vehicle_io import parse_tir

REPO = Path(__file__).resolve().parents[2]
STUDY = REPO / "simulation" / "studies" / "front-ackermann"
VEHICLE = yaml.safe_load((REPO / "vehicle" / "vehicle.yml").read_text(encoding="utf-8"))
_spec = importlib.util.spec_from_file_location("front_ackermann_run", STUDY / "run.py")
study = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(study)

G = 9.80665
MASS, WHEELBASE, CG_HEIGHT, FRONT, LLTD = 263.0, 1.55, 0.28, 0.45, 0.4
TRACK_F, TRACK_R = 1.22, 1.18
WEIGHT = MASS * G
TO_FRONT, TO_REAR = 0.55 * WHEELBASE, 0.45 * WHEELBASE
# Front left, front right, rear left, rear right, seen from the centre of mass. x is forward, y is left.
WHEELS = np.array([
    (TO_FRONT, TRACK_F / 2), (TO_FRONT, -TRACK_F / 2), (-TO_REAR, TRACK_R / 2), (-TO_REAR, -TRACK_R / 2),
])
OUTER_MAX = math.radians(35.0)


@pytest.fixture(scope="module")
def inputs():
    return study.load_inputs(STUDY / "study.yml", VEHICLE)


@pytest.fixture(scope="module")
def tire(inputs):
    return inputs.tire(parse_tir(next((REPO / "vehicle" / "tires").glob("*.tir"))), "lky_1")


@pytest.fixture(scope="module")
def car(inputs, tire):
    ggv = types.SimpleNamespace(
        mass=MASS, wheelbase=WHEELBASE, cg_height=CG_HEIGHT, track_front=TRACK_F, track_rear=TRACK_R,
        front_static_frac=FRONT)
    return study.Car(ggv, (tire,) * 4, LLTD, inputs)


def parallel(outer):
    return outer


def rows(ay_max, radii, ax_values, curve=study.BASELINE, **labels):
    return [{"curve": curve, "radius_m": r, "ax_g": ax, "ay_max_g": ay_max(r, ax), **labels} for r in radii for ax in ax_values]


def test_inputs_are_converted_to_si_units(inputs):
    team = inputs.team_2027
    assert team["mass"] == pytest.approx((430 + 150) * 0.45359237)
    assert team["cg_height"] == pytest.approx(11 * 0.0254)
    hardpoints = yaml.safe_load((STUDY / "study.yml").read_text(encoding="utf-8"))["front_geometry"]["hardpoints_mm"]
    assert inputs.front_m["wheel_center_m"] == pytest.approx([0.001 * c for c in hardpoints["wheel_center_m"]])


@pytest.mark.parametrize("change", [("toe_deg", 0.5), ("camber_deg", -9.0)])
def test_a_car_that_the_model_cannot_describe_is_refused(change):
    vehicle = yaml.safe_load(yaml.safe_dump(VEHICLE))
    vehicle["front"]["wheel"][change[0]] = change[1]
    with pytest.raises(SystemExit, match="trim model"):
        study.load_inputs(STUDY / "study.yml", vehicle)


def test_ackermann_is_100_percent_when_the_front_wheels_share_a_turn_centre():
    # The rear axle line holds the turn centre, 4 m to the left of the car.
    inner, outer = math.atan(WHEELBASE / (4.0 - TRACK_F / 2)), math.atan(WHEELBASE / (4.0 + TRACK_F / 2))
    assert study.ackermann_pct(inner, outer, TRACK_F, WHEELBASE) == pytest.approx(100.0)
    assert study.ackermann_pct(outer, outer, TRACK_F, WHEELBASE) == pytest.approx(0.0, abs=1e-9)
    assert study.ackermann_pct(outer, inner, TRACK_F, WHEELBASE) == pytest.approx(-100.0)
    assert study.ConstantAckermann(100, TRACK_F, WHEELBASE)(outer) == pytest.approx(inner)


def test_static_toe_out_turns_each_wheel_away_from_the_other():
    toed = study.ToeCurve(parallel, 1.0)
    assert math.degrees(toed(math.radians(10.0))) == pytest.approx(11.0)


def test_the_steering_arm_is_measured_square_to_the_kingpin_axis():
    suspension = {"lower_o_m": [0.0, 0.6, 0.1], "upper_o_m": [0.0, 0.6, 0.3], "tie_o_m": [-0.06, 0.52, 0.17]}
    assert study.arm_offset_mm({"front": {"suspension": suspension}}) == pytest.approx(100.0)


def test_the_steering_table_turns_both_wheels_left_with_the_inner_one_first(inputs):
    table, corner = study.steer_table(study.with_front(VEHICLE, inputs), np.array([0.0, 5.0, 10.0]))
    rack, inner, outer = table.T
    assert list(rack) == [0.0, 5.0, 10.0]
    assert inner[0] == pytest.approx(-outer[0])
    assert (np.diff(inner) > 0).all() and (np.diff(outer) > 0).all()
    # For a small rack move, toe changes by the move over the steering arm.
    tie, axle = corner.tie_o_initial, corner.wheel_center_initial
    arm_m = abs(tie[0] - axle[0])
    assert inner[1] - inner[0] == pytest.approx(0.005 / arm_m, rel=0.25)


@pytest.mark.parametrize("ay, decel", [(0.0, 0.0), (0.7, 0.0), (0.0, 0.6), (0.6, 0.4), (0.5, -0.4)])
def test_wheel_loads_hold_the_car_in_balance(car, ay, decel):
    loads = np.array(car.loads(ay, decel))
    assert loads.sum() == pytest.approx(WEIGHT)
    # The load times its lever carries the moment of the inertia force at the centre of mass.
    assert loads @ WHEELS[:, 1] == pytest.approx(-WEIGHT * ay * CG_HEIGHT)
    assert loads @ WHEELS[:, 0] == pytest.approx(WEIGHT * decel * CG_HEIGHT)
    if ay:
        front, rear = (loads[1] - loads[0]) * TRACK_F, (loads[3] - loads[2]) * TRACK_R
        assert front / (front + rear) == pytest.approx(LLTD)


def test_a_wheel_that_lifts_carries_no_load_and_gives_no_force(car):
    loads = car.loads(3.0)
    assert loads[0] == loads[2] == 0.0
    assert car.lateral(0, 0.0, 0.1, 0.0, 1.0)[0] == 0.0


@pytest.mark.parametrize("lon", [None, "brake", "drive"])
def test_a_trimmed_car_obeys_newton(car, inputs, lon):
    """The tyre forces must turn the car on its radius, change its speed as asked, and not spin it."""
    radius, ay, decel = 6.0, 0.5, {None: 0.0, "brake": 0.25, "drive": -0.2}[lon]
    if lon == "brake":
        lon = study.Longitudinal(decel, bias=0.65)
    elif lon == "drive":
        lon = study.Longitudinal(decel, diff=(5.0, 0.6, 0.8), wheel_radius=0.2)
    z = study.trim(car, parallel, radius, 1.0, ay, OUTER_MAX, lon=lon)
    beta, outer = z[:2]
    s = study.state(car, parallel, radius, 1.0, beta, outer, ay, lon, z[2] if lon else 0.0)

    speed = math.sqrt(ay * G * radius)
    along = np.array([math.cos(beta), math.sin(beta)])  # the way the car goes
    inward = np.array([-along[1], along[0]])
    total, moment = np.zeros(2), 0.0
    for wheel, steer, side, drive, slip in zip(WHEELS, (outer, outer, 0, 0), s["forces"], s["wheel_fx"], s["alphas"], strict=True):
        heading = np.array([math.cos(steer), math.sin(steer)])
        force = drive * heading + side * np.array([-heading[1], heading[0]])
        velocity = speed * along + speed / radius * np.array([-wheel[1], wheel[0]])
        assert slip == pytest.approx(steer - math.atan2(velocity[1], velocity[0]))
        total += force
        moment += wheel[0] * force[1] - wheel[1] * force[0]
    if lon:
        assert total @ inward == pytest.approx(MASS * speed**2 / radius, rel=1e-4)
        assert total @ along == pytest.approx(-WEIGHT * decel, abs=1e-4 * WEIGHT)
    else:
        # With no drive force the front tyres drag the car, so only the force across the car balances.
        assert total[1] == pytest.approx(MASS * speed**2 / radius * math.cos(beta), rel=1e-4)
    assert moment == pytest.approx(0.0, abs=1e-4 * WEIGHT)


def test_a_slow_car_with_full_ackermann_rolls_round_its_turn_centre(car):
    radius = 5.0
    curve = study.ConstantAckermann(100, TRACK_F, WHEELBASE)
    beta, outer = study.trim(car, curve, radius, 1.0, 0.01, OUTER_MAX)
    axle_radius = math.sqrt(radius**2 - TO_REAR**2)
    # The tyres still slip a little, for the camber and for the 0.01 g.
    assert math.degrees(beta) == pytest.approx(math.degrees(math.asin(TO_REAR / radius)), abs=0.3)
    assert math.degrees(outer) == pytest.approx(math.degrees(math.atan(WHEELBASE / (axle_radius + TRACK_F / 2))), abs=0.3)


def test_the_cornering_limit_is_the_last_speed_that_balances(car):
    radius = 6.0
    (beta, outer), ay = study.limit_ay(car, parallel, radius, 1.0, OUTER_MAX)
    assert study.trim(car, parallel, radius, 1.0, ay + 0.01, OUTER_MAX) is None
    # No tyre gives more than its peak, so the car cannot beat the sum of the peaks.
    loads = car.loads(ay)
    peaks = [max(study.lateral_n(car.tires[i], loads[i], a, 1.0, car.camber[i]) for a in np.linspace(0, 0.5, 200)) for i in range(4)]
    assert 0.85 * sum(peaks) / WEIGHT < ay < 1.02 * sum(peaks) / WEIGHT
    more = study.limit_ay(car.with_grip(front=1.1, rear=1.1), parallel, radius, 1.0, OUTER_MAX)[1]
    assert more / ay == pytest.approx(1.1, abs=0.03)


def test_a_braked_tyre_loses_side_force_on_the_friction_ellipse(car):
    free, unused = car.lateral(1, 900.0, 0.08, 0.0, 1.0)
    peak = car.peak(car.fx_max_n[-1], 1, 900.0)
    assert unused == 0.0 and free > 0.0
    half, use = car.lateral(1, 900.0, 0.08, -0.5 * peak, 1.0)
    assert (half / free, use) == (pytest.approx(math.sqrt(0.75)), pytest.approx(0.5))
    assert car.lateral(1, 900.0, 0.08, -1.2 * peak, 1.0)[0] == 0.0


def test_the_brakes_share_the_force_by_the_bias():
    fx = study.Longitudinal(0.5, bias=0.65).wheel_fx(1000.0)
    assert fx == pytest.approx((-325.0, -325.0, -175.0, -175.0))


def test_an_open_differential_splits_evenly_and_a_locked_one_feeds_the_slow_wheel(car):
    loads, speeds = (500.0, 900.0), (7.0, 7.6)
    assert study.lsd_split(600.0, (0.0, 0.0, 0.8), 0.2, car, loads, speeds) == (300.0, 300.0)
    # 2 x 5 Nm on a 0.2 m wheel is 50 N, and 60 percent of 600 N is 360 N. The clutch slips at 80 percent of the sum.
    inner, outer = study.lsd_split(600.0, (5.0, 0.6, 0.8), 0.2, car, loads, speeds)
    assert inner + outer == pytest.approx(600.0)
    assert 0.0 < inner - outer <= 410.0 + 1e-6
    # A preload that never slips turns both wheels at one speed. On a straight, equal loads share evenly.
    assert study.lsd_split(600.0, (1e4, 0.6, 0.8), 0.2, car, (700.0, 700.0), (7.0, 7.0)) == pytest.approx((300.0, 300.0), rel=1e-4)


def test_a_locked_differential_turns_both_wheels_at_one_speed(car, tire):
    speeds = (7.0, 7.2)
    fx = study.lsd_split(300.0, (1e4, 0.6, 0.8), 0.2, car, (700.0, 700.0), speeds)
    assert sum(fx) == pytest.approx(300.0, abs=0.1)
    slips = np.linspace(-0.05, 0.05, 2001)
    force = [study._mf52_fx_pure(tire, 700.0, k, 0.0) for k in slips]
    inner, outer = (v * (1.0 + np.interp(f, force, slips)) for v, f in zip(speeds, fx, strict=True))
    assert inner == pytest.approx(outer, rel=1e-3)


@pytest.mark.parametrize("bias", [0.55, 0.84])
def test_each_axle_locks_where_its_brake_force_meets_its_grip(car, bias):
    for axle, share in ((0, bias), (1, 1.0 - bias)):
        decel = study.axle_lock_g(car, bias, axle)
        moved = decel * CG_HEIGHT / WHEELBASE * (1 if axle == 0 else -1)
        wheel_load = WEIGHT * ((FRONT if axle == 0 else 1.0 - FRONT) + moved) / 2
        assert share * WEIGHT * decel / 2 == pytest.approx(car.peak(car.fx_max_n[-1], 2 * axle, wheel_load), rel=1e-6)


def test_the_best_bias_locks_both_axles_together(car):
    limit = study.braking_limit_g(car, 0.84)
    assert limit["locks_first"] == "front" and limit["limit_g"] == limit["front_lock_g"] < limit["rear_lock_g"]
    best = limit["ideal_front_bias"]
    assert study.axle_lock_g(car, best, 0) == pytest.approx(study.axle_lock_g(car, best, 1), rel=0.01)
    assert limit["ideal_limit_g"] >= limit["limit_g"]
    assert study.braking_limit_g(car, 0.45)["locks_first"] == "rear"


def test_drive_out_of_a_corner_is_the_smaller_of_grip_and_motor(car):
    assert study.exit_accel_g(car, 0.2 * WEIGHT) == pytest.approx(0.2)
    accel = study.exit_accel_g(car, 1e9)
    rear_load = WEIGHT * (1.0 - FRONT + accel * CG_HEIGHT / WHEELBASE) / 2
    assert MASS * G * accel == pytest.approx(2.0 * car.peak(car.fx_max_n[1], 2, rear_load), rel=1e-4)


def test_the_speed_envelope_follows_the_trim_limits_and_the_power(inputs):
    grip = rows(lambda r, ax: 1.4 * math.sqrt(1.0 - (ax / 1.5) ** 2), inputs.map_radii_m, inputs.map_ax_g)
    power = 32000.0
    ggv = study.envelope_ggv(grip, study.BASELINE, 1.5, 1.5, MASS, power, inputs)
    slow, fast = min(inputs.qss_speeds_mps), max(inputs.qss_speeds_mps)
    for speed in (slow, fast):
        assert ggv.lateral_limit(speed) == pytest.approx(1.4 * G, rel=1e-3)
    ax = max(x for x in inputs.map_ax_g if x > 0)
    ay = 1.4 * math.sqrt(1.0 - (ax / 1.5) ** 2) * G
    assert ggv.longitudinal_limit(slow, ay, "drive") == pytest.approx(ax * G, rel=0.05)
    assert ggv.longitudinal_limit(slow, ay, "brake") == pytest.approx(-ax * G, rel=0.05)
    assert ggv.longitudinal_limit(fast, 0.0, "drive") == pytest.approx(power / (MASS * fast))


def test_a_lap_on_a_circle_takes_the_time_of_the_hand_calculation(inputs):
    grip = rows(lambda r, ax: 1.2 if ax == 0.0 else 0.9, inputs.map_radii_m, inputs.map_ax_g)
    result = study.circle_check(grip, 1.5, 0.8, MASS, 32000.0, inputs)
    radius = inputs.circle_check_radius_m
    assert result["qss_s"] == pytest.approx(2 * math.pi * radius / math.sqrt(1.2 * G * radius), rel=0.005)
    assert study.skidpad_time_s(grip, study.BASELINE, inputs) == pytest.approx(2 * math.pi * 9.125 / math.sqrt(1.2 * G * 9.125))
    assert study.hairpin_time_s(grip, study.BASELINE, radius) == pytest.approx(math.pi * radius / math.sqrt(1.2 * G * radius))


def test_a_gap_in_the_envelope_is_an_error_and_a_cap_is_reported(inputs):
    levels = sorted(x for x in inputs.map_ax_g if x < 0)
    radius = inputs.map_radii_m[0]

    def grip(*missing):
        return rows(lambda r, ax: math.nan if (r, ax) in missing else 1.0, inputs.map_radii_m, inputs.map_ax_g)

    assert study.check_map(grip(), study.BASELINE, 1.5, 0.8, inputs) == []
    cap, = study.check_map(grip((radius, levels[0])), study.BASELINE, 1.5, 0.8, inputs)
    assert (cap["radius_m"], cap["side"], cap["cap_g"]) == (radius, "brake", abs(levels[1]))
    drive = [x for x in inputs.map_ax_g if x > 0]
    cap, = study.check_map(grip(*((radius, x) for x in drive)), study.BASELINE, 1.5, 0.8, inputs)
    assert (cap["side"], cap["cap_g"], cap["endpoint_g"]) == ("drive", 0.0, 0.8)
    cap, = study.check_map(grip(*((radius, x) for x in drive[1:])), study.BASELINE, 1.5, 0.8, inputs)
    assert cap["cap_g"] == drive[0]
    with pytest.raises(RuntimeError, match="envelope gap"):
        study.check_map(grip((radius, levels[-1])), study.BASELINE, 1.5, 0.8, inputs)
    with pytest.raises(RuntimeError, match="no steady limit"):
        study.check_map(grip((radius, 0.0)), study.BASELINE, 1.5, 0.8, inputs)


def test_the_lap_line_closes_and_stays_on_the_track():
    lap = {"boundary_csv": "bobsim/tracks/demo_oval.csv", "vehicle_width_m": 1.4, "safety_margin_m": 0.2, "sample_step_m": 1.0}
    line = study.minimum_curvature_line(lap)
    # One lap of an oval turns the car through one full circle.
    assert abs(np.sum(line["curvature"] * line["segment"])) == pytest.approx(2 * math.pi, rel=0.02)
    assert np.sum(line["segment"]) == pytest.approx(line["length_m"], rel=1e-3)


def test_corners_are_found_with_their_angle_and_tightest_radius():
    # 90 degrees at 10 m that runs over the start line, a straight, then 180 degrees at 5 m to the right.
    ten, five = np.full(10, 0.1), np.full(20, -0.2)
    curvature = np.r_[ten[:4], np.zeros(20), five, np.zeros(20), ten[4:]]
    segment = np.where(np.abs(curvature) > 0.15, math.pi * 5 / 20, math.pi / 2)
    corners = study.track_corners({"curvature": curvature, "segment": segment}, 25.0)
    assert sorted((round(math.degrees(a)), round(r, 6)) for a, r in corners) == [(90, 10.0), (180, 5.0)]


def test_the_report_names_the_law_that_loses_least(inputs):
    law = {"+0%": {4.0: 1.00, 8.0: 1.00}, "+50%": {4.0: 1.10, 8.0: 0.99}}
    table = [{"curve": c, "radius_m": r, "ax_g": 0.0, "ay_max_g": ay, "mu": 0.6, "rear": "open"}
             for c, cells in law.items() for r, ay in cells.items()]
    region = study.robust_region(table, (0.5, 10.0))
    assert region["+0%"]["worst_shortfall_pct"] == pytest.approx(100 * (1 - 1 / 1.1), abs=0.01)
    assert region["+50%"]["worst_shortfall_pct"] == pytest.approx(1.0)
    assert "4 m" in region["+0%"]["binding"] and "8 m" in region["+50%"]["binding"]
    assert region["+50%"]["in_region"] == {"0.5": True, "10": True}
    assert region["+0%"]["in_region"] == {"0.5": False, "10": True}
    assert study.answer(["+25%", "+50%"], types.SimpleNamespace(map_pcts=(-50, 25, 50))).startswith("Pro-Ackermann")
    assert study.answer(["-50%"], types.SimpleNamespace(map_pcts=(-50, 25, 50))).startswith("Anti-Ackermann")
    assert study.answer(["-50%", "+25%"], types.SimpleNamespace(map_pcts=(-50, 25, 50))).startswith("No clear")


def case(car, lon=None, *laws, **options):
    curves = {study.BASELINE: parallel} | {name: study.ConstantAckermann(float(name[:-1]), TRACK_F, WHEELBASE) for name in laws}
    return {"car": car, "curves": curves, "radius": 5.0, "lon": lon, "outer_max": OUTER_MAX, "labels": {"mu": 0.6}, "tol": 1e-3,
            "probe": False, "deriv": False, "grip_probe": 1.05, "deriv_fraction": 0.5, **options}


def test_each_law_is_compared_with_parallel_steer(car):
    flat, curved = study.solve_map_case(case(car, None, "+50%"))
    assert flat["ay_change_pct"] == 0.0
    assert curved["ay_change_pct"] == pytest.approx(100 * (curved["ay_max_g"] / flat["ay_max_g"] - 1))
    assert curved["lock_margin_deg"] == pytest.approx(35.0 - curved["outer_deg"])
    inner, outer = math.radians(curved["inner_deg"]), math.radians(curved["outer_deg"])
    assert study.ackermann_pct(inner, outer, TRACK_F, WHEELBASE) == pytest.approx(50.0)


def test_the_braking_table_holds_the_weight_and_the_bias(car):
    row, = study.solve_braking_case(case(car, study.Longitudinal(0.3, bias=0.65)))
    wheels = ("fl", "fr", "rl", "rr")
    assert sum(row[f"fz_{c}_n"] for c in wheels) == pytest.approx(WEIGHT)
    brakes = [row[f"fx_{c}_n"] for c in wheels]
    assert sum(brakes) == pytest.approx(-row["longitudinal_n"])
    assert sum(brakes[:2]) / sum(brakes) == pytest.approx(0.65)
    assert row["max_wheel_use"] == max(row[f"brake_use_{c}"] for c in wheels) < 1.0


def test_the_axle_that_gains_from_grip_is_the_one_that_limits(car):
    for weak in ("front", "rear"):
        row = study.solve_map_case(case(car.with_grip(**{weak: 0.85}), probe=True))[0]
        assert row["limiting_axle"] == weak


def test_the_yaw_derivatives_have_the_signs_of_a_steered_car(car):
    row = study.solve_map_case(case(car, deriv=True))[0]
    assert row["deriv_ay_g"] == pytest.approx(0.5 * row["ay_max_g"])
    ay = row["deriv_ay_g"]
    beta, outer = study.trim(car, parallel, 5.0, 1.0, ay, OUTER_MAX)

    def moment(more_beta=0.0, more_steer=0.0):
        turned = study.state(car, parallel, 5.0, 1.0, beta + math.radians(more_beta), outer + math.radians(more_steer), ay)
        return turned["mz"] / (WEIGHT * WHEELBASE)

    # The car is in trim, so a tenth of a degree gives a tenth of the moment. More left steer turns it left.
    assert moment() == pytest.approx(0.0, abs=1e-6)
    assert row["n_delta_per_deg"] == pytest.approx(10 * moment(more_steer=0.1), rel=0.05)
    assert row["n_beta_per_deg"] == pytest.approx(10 * moment(more_beta=0.1), rel=0.1)
    assert row["n_delta_per_deg"] > 0.0


def test_a_state_past_the_tyre_peak_is_not_a_limit(car):
    beta, outer = study.trim(car, parallel, 6.0, 1.0, 0.5, OUTER_MAX)
    assert study.is_feasible(car, parallel, 6.0, 1.0, (beta, outer), 0.5)
    assert not study.is_feasible(car, parallel, 6.0, 1.0, (beta, outer + 0.4), 0.5)
    locked = study.Longitudinal(1.0, bias=1.0)
    assert not study.is_feasible(car, parallel, 6.0, 1.0, (beta, outer, 2.0 * WEIGHT), 0.5, locked)


def test_the_balanced_roll_split_is_the_one_with_the_most_grip(car, inputs, tire, monkeypatch):
    monkeypatch.setattr(study, "limit_ay", lambda car, *_: (None, 1.5 - (car.lltd - 0.62) ** 2))
    ggv = types.SimpleNamespace(mass=MASS, wheelbase=WHEELBASE, cg_height=CG_HEIGHT, track_front=TRACK_F,
                                track_rear=TRACK_R, front_static_frac=FRONT)
    assert study.balanced_lltd(ggv, tire, parallel, OUTER_MAX, inputs) == pytest.approx(0.62, abs=2e-3)


def test_the_steering_fix_reaches_its_target_on_the_real_linkage(inputs):
    vehicle = study.with_front(VEHICLE, inputs)
    fix = study.steering_fix(vehicle, 25.0, 40.0, TRACK_F, WHEELBASE, inputs)
    assert fix["solved"] and fix["target_ackermann_pct"] == 40.0
    rack, inner, outer = np.array(fix["table"]).T
    at = fix["target_rack_mm"]
    assert at == pytest.approx(inputs.steer_reserve * inputs.rack_travel_mm, abs=0.01)
    inner, outer = np.interp(at, rack, inner), np.interp(at, rack, outer)
    assert math.degrees(inner + outer) / 2 == pytest.approx(25.0, abs=0.2)
    assert study.ackermann_pct(inner, outer, TRACK_F, WHEELBASE) == pytest.approx(40.0, abs=2.0)
    wheel = fix["inner_wheel_at_travel"]
    assert wheel["toggle_margin_deg"] == pytest.approx(min(wheel["arm_to_tie_rod_angle_deg"], 180 - wheel["arm_to_tie_rod_angle_deg"]))
    assert 0.0 < wheel["toggle_margin_deg"] < 90.0


def test_the_lock_check_measures_the_tightest_turn(car, inputs, monkeypatch):
    # The rack turns both wheels 0.8 degrees for each millimetre.
    rack = np.linspace(0.0, 40.0, 41)
    table = np.column_stack([rack, np.radians(0.8 * rack), np.radians(0.8 * rack)])
    rows = [{"curve": inputs.design, "radius_m": r, "inner_deg": d, "outer_deg": d} for r, d in ((3.5, 28.0), (6.0, 20.0))]
    monkeypatch.setattr(study, "is_nominal", lambda r: True)
    check = study.lock_check(table, rows, car, study.ConstantAckermann(100, TRACK_F, WHEELBASE), math.radians(45), 0.2, inputs)
    travel = 0.8 * inputs.rack_travel_mm
    assert check["mean_steer_at_travel_deg"] == pytest.approx(travel, abs=0.06)
    assert check["rack_needed_for_3p5m_at_limit_mm"] == pytest.approx(35.0)
    assert check["tightest_cg_radius_at_limit_m"] == pytest.approx(3.5 + 2.5 * (28.0 - travel) / 8.0, abs=0.01)
    # The outer front tyre touches the outside of the hairpin.
    across = check["rule_hairpin_cg_radius_m"]
    outside = math.hypot(across, WHEELBASE * 0.55) + TRACK_F / 2 + 0.1
    assert 2 * outside == pytest.approx(inputs.hairpin_outside_diameter_m, abs=0.02)
    # At a walking pace with full Ackermann, every wheel rolls round one turn centre.
    slow = math.hypot(WHEELBASE / math.tan(math.radians(travel)) - TRACK_F / 2, TO_REAR)
    assert check["min_cg_radius_low_speed_m"] == pytest.approx(slow, abs=0.1)


def test_the_share_of_a_lap_that_the_car_can_trim(car):
    lap = {"car": car, "curve": parallel, "outer_max": OUTER_MAX, "bias": 0.65, "drive_diff": (5.0, 0.6, 0.8),
           "rear_radius": 0.2, "demand": 0.9,
           "points": [(6.0, -0.2, 0.5, 0.1, "braking"), (6.0, 0.0, 0.5, 0.2, "steady"), (6.0, 0.2, 0.5, 0.3, "exit"),
                      (6.0, 0.0, 3.0, 0.4, "steady")]}
    assert study.coverage_case(lap) == [("braking", 0.1, True), ("steady", 0.2, True), ("exit", 0.3, True), ("steady", 0.4, False)]


def test_the_coverage_is_a_share_of_time_in_each_phase(car, inputs, monkeypatch):
    # Four pieces of a 6 m corner, then a straight that does not count. The car can hold all but the 3 g piece.
    time_s = np.array([1.0, 2.0, 3.0, 4.0, 9.0])
    ay = np.array([0.5, 0.5, 0.5, 3.0, 0.0]) * G
    lap = {"ax_mps2": np.array([-0.2, 0.0, 0.2, 0.0, 0.3]) * G, "speed_mps": np.sqrt(ay * 6.0), "segment_time_s": time_s}
    curvature = np.array([1 / 6, -1 / 6, 1 / 6, 1 / 6, 0.0])
    monkeypatch.setattr(study, "map_cases", lambda solve, cases: map(solve, cases))
    out = study.trim_coverage(lap, curvature, car, parallel, OUTER_MAX, (5.0, 0.6, 0.8), 0.2, 0.65,
                              types.SimpleNamespace(coverage_step=1, corner_radius_max_m=25.0, coverage_demand=0.9))
    assert out["points"] == 4
    assert [out[k] for k in ("braking", "steady", "exit", "all")] == pytest.approx([1.0, 2 / 6, 1.0, 6 / 10], abs=1e-3)


def test_the_best_law_needs_a_gain_that_matters(inputs):
    def table(change):
        return [{"mu": inputs.mu, "radius_m": r, "ax_g": ax, "curve": c, "ay_max_g": 1.0, "ay_change_pct": change(c)}
                for r in inputs.map_radii_m for ax in inputs.map_ax_g for c in (study.BASELINE, *(f"{p:+d}%" for p in inputs.map_pcts))]

    spot = (inputs.map_radii_m[0], 0.0)
    top = inputs.map_pcts[-1]
    assert study.best_laws(table(lambda c: 2.0 if c == f"{top:+d}%" else 0.0), inputs)[spot] == (top, 2.0)
    assert study.best_laws(table(lambda c: 0.5 * inputs.best_min_gain_pct if c == f"{top:+d}%" else 0.0), inputs)[spot] == (0, 0.0)


def test_a_filled_cap_reports_only_the_change_that_the_fill_made(inputs):
    def laps(base, law):
        return [{"mu": inputs.mu, "curve": study.BASELINE, "lap_time_s": base}, {"mu": inputs.mu, "curve": "+50%", "lap_time_s": law}]

    # Capped, the law gains 0.100 s. Filled, it gains 0.130 s.
    result = study.cap_check_result(laps(60.0, 59.9), laps(59.5, 59.37), inputs)
    assert result == {"laws": {"+50%": pytest.approx(-30.0)}, "max_change_ms": pytest.approx(30.0)}
    assert study.cap_check_result([], [], inputs)["max_change_ms"] == 0.0


def test_missing_cells_take_the_best_law_of_the_same_condition(inputs):
    rows = [{"mu": inputs.mu, "radius_m": 5.0, "ax_g": -0.6, "curve": c, "ay_max_g": ay}
            for c, ay in ((study.BASELINE, math.nan), ("+50%", 0.8), ("+75%", 0.9))]
    laps = [{"labels": {"mu": inputs.mu, "curve": study.BASELINE}}]
    filled, = study.cap_fill_cases(laps, rows, [{"mu": inputs.mu}], inputs)
    assert [r["ay_max_g"] for r in filled["rows"]] == [0.9, 0.8, 0.9]
    assert filled["labels"]["fill"] is True
    assert study.cap_fill_cases(laps, rows, [], inputs) == []


def test_braking_that_raises_grip_is_counted():
    table = [{"mu": 0.6, "radius_m": 5.0, "curve": "+0%", "ax_g": ax, "ay_max_g": ay}
             for ax, ay in ((0.0, 1.2), (-0.3, 1.25), (-0.6, 1.0), (0.3, 1.5))]
    found = study.clipped_braking(table)
    assert (found["cells"], found["of"], found["max_g"], found["max_at"]["ax_g"]) == (1, 2, 0.05, -0.3)


def test_the_lap_gain_is_split_by_phase_and_corner_radius(inputs):
    small, large = inputs.lap_radius_bands_m
    curvature = np.array([1 / (0.5 * small), 1 / (0.5 * (small + large)), 0.0])
    base = {"mu": 0.6, "curve": study.BASELINE, "lap_time_s": 6.0, "segment_time_s": np.array([1.0, 2.0, 3.0]),
            "ax_mps2": np.array([-5.0, 0.0, 5.0])}
    law = {**base, "curve": "+50%", "lap_time_s": 5.4, "segment_time_s": np.array([0.9, 1.8, 2.7])}
    grip = rows(lambda r, ax: 1.2, inputs.map_radii_m, [0.0], mu=0.6) + rows(lambda r, ax: 1.3, inputs.map_radii_m, [0.0], "+50%", mu=0.6)
    out = study.lap_phases([base, law], curvature, grip, inputs)["0.6"]
    gain = out["+50%"]
    assert gain["delta_s"] == pytest.approx(-0.6)
    assert [gain[f"delta_{k}_s"] for k in ("braking", "corner", "exit")] == pytest.approx([-0.1, -0.2, -0.3])
    assert [gain[f"delta_band_{i}_s"] for i in range(3)] == pytest.approx([-0.1, -0.2, -0.3])
    assert gain["skidpad_delta_s"] < 0.0
    assert list(out[study.BASELINE]["time_share_by_band"].values()) == pytest.approx([1 / 6, 2 / 6, 3 / 6], abs=1e-3)
