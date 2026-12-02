"""Opt-in checks on the real compiled Orion model, without substitute physics."""

import csv
import math
import os
from pathlib import Path
import statistics

from lhr_sim_fmu.plant import DEFAULT_TOLERANCE, FmuPlant
from lhr_vehicle import load_vehicle
import pytest

ARTIFACT = os.environ.get('LHR_TEST_FMU')
pytestmark = pytest.mark.skipif(not ARTIFACT, reason='Set LHR_TEST_FMU to a built Orion FMU')


def test_real_wait_launch_turn_stop_and_relaunch():
    plant = FmuPlant(load_vehicle(), (10., 5., .7), Path(ARTIFACT))
    try:
        assert plant.session.reference[1] == 0.
        assert plant.rear_state()[:3] == pytest.approx((10., 5., .7))
        for _ in range(250):
            waiting = plant.step(.02, 0., 0.)
        assert abs(waiting[3]) < .05
        for _ in range(250):
            moving = plant.step(.02, 5., 0.)
        assert 4. < moving[3] < 6.
        assert math.dist(waiting[:2], moving[:2]) > 10.
        for _ in range(100):
            turning = plant.step(.02, 5., .1)
        assert turning[2] > moving[2]+.2
        assert turning[5] > .1
        for _ in range(250):
            stopped = plant.step(.02, 0., 0.)
        assert abs(stopped[3]) < .05
        for _ in range(250):
            restarted = plant.step(.02, 5., 0.)
        assert restarted[3] > 4.
        for _ in range(100):
            right = plant.step(.02, 5., -.1)
        assert right[2] < restarted[2]-.2
        assert right[5] < -.1
    finally:
        plant.close()


def ramp_up(plant, dt, top, state):
    """Speed up the way pursuit does, at 2 m/s^2, then hold for 2 s."""
    # A step to speed from rest fails the 11/29 artifact's solver at 0.04 s
    # (BobLib's pull-away failure, see the package guide); a ramp does not.
    target = state[3]
    for _ in range(round((top-target)/(2.*dt)) + round(2./dt)):
        target = min(top, target+2.*dt)
        state = plant.step(dt, target, 0.)
    return state


def test_real_regen_cap_and_spring_brake_floor():
    """Size check on the compiled car: mass, spinning parts and pedal torque together."""
    vehicle = load_vehicle()
    brakes, dt = vehicle.brakes, .02
    plant = FmuPlant(vehicle, (0., 0., 0.), Path(ARTIFACT))
    try:
        state = ramp_up(plant, dt, 8., plant.rear_state())
        speeds = [state[3]]
        assert speeds[0] > 5.
        while speeds[-1] > 1. and len(speeds) < 500:
            speeds.append(plant.step(dt, 0., 0.)[3])
        # 0.2 s windows smooth tire and pitch transients out of the comparison.
        window = [(a-b)/.2 for a, b in zip(speeds, speeds[10:])]
        assert max(window) <= brakes.service_max_decel_mps2 + .5, max(window)
        assert (speeds[0]-speeds[-1])/(dt*(len(speeds)-1)) >= .8*brakes.service_max_decel_mps2
        state = ramp_up(plant, dt, 8., plant.rear_state())
        start, speed = state[:2], state[3]
        assert speed > 5.
        plant.engage_ebs()
        trace = [state]
        while trace[-1][3] > .05 and len(trace) < 500:
            trace.append(plant.step(dt, 8., 0.))
        reaction = round(brakes.ebs_reaction_s/dt)
        # Torque enable is gone during the reaction: the car coasts, no drive.
        assert trace[reaction][3] <= speed + .01
        assert trace[-1][3] <= .05
        braking = [row[3] for row in trace[reaction:]]
        # Mean fully developed deceleration (ECE R13): 80% to 10% of onset speed.
        high = next(i for i, v in enumerate(braking) if v <= .8*braking[0])
        low = next(i for i, v in enumerate(braking) if v <= .1*braking[0])
        mfdd = (braking[high]-braking[low])/(dt*(low-high))
        assert mfdd >= brakes.ebs_decel_mps2, mfdd
        # The fault matrix's distance with the trip at engagement, plus two
        # steps for the tires to build force.
        distance = math.dist(start, trace[-1][:2])
        limit = speed*brakes.ebs_reaction_s + speed**2/(2*brakes.ebs_decel_mps2)
        assert distance <= limit + 2*dt*speed, (distance, limit)
        # Hold 4 s at standstill on the spring brake while the controller
        # still asks for speed: every step is accepted (a rejected one
        # raises) and the car stays stopped by the gate's 0.5 m/s rule.
        stopped = trace[-1]
        hold = [plant.step(dt, 8., 0.) for _ in range(200)]
        assert max(abs(row[3]) for row in hold) < .5, max(abs(row[3]) for row in hold)
        assert math.dist(stopped[:2], hold[-1][:2]) < .2
        assert plant.controls[1] == 0.
    finally:
        plant.close()


def test_compiled_imu_axes_and_wheel_signs_in_both_turns():
    """Gravity up, forward hubs positive, and the gyro and lateral force agree with the pose."""
    vehicle = load_vehicle()
    dt = .02
    plant = FmuPlant(vehicle, (0., 0., 0.), Path(ARTIFACT))
    try:
        for _ in range(50):
            plant.step(dt, 0., 0.)
        rest = plant.sensors
        assert rest.acceleration == pytest.approx((0., 0., 9.81), abs=.3)
        assert rest.angular_rate == pytest.approx((0., 0., 0.), abs=.01)
        state = ramp_up(plant, dt, 5., plant.rear_state())
        wheels = plant.sensors.wheel_speed
        assert all(w > 0. for w in wheels)
        assert [w*vehicle.wheel_radius_m for w in wheels] == pytest.approx([state[3]]*4, rel=.05)
        for steer, sign in ((.1, 1.), (-.1, -1.)):
            for _ in range(150):  # settle into the turn
                state = plant.step(dt, 5., steer)
            rates, lateral, headings = [], [], []
            for _ in range(25):
                previous = state
                state = plant.step(dt, 5., steer)
                # The heading change of the exported pose, not the IMU's own channel.
                headings.append(math.remainder(state[2]-previous[2], math.tau)/dt)
                rates.append(plant.sensors.angular_rate[2])
                lateral.append((plant.sensors.acceleration[1], state[3]*state[5]))
            assert sign*statistics.mean(rates) > .1
            assert statistics.mean(rates) == pytest.approx(statistics.mean(headings), rel=.05)
            # Left is +y: the centripetal force points into the turn.
            measured = statistics.mean(a for a, _ in lateral)
            expected = statistics.mean(e for _, e in lateral)
            assert sign*measured > .3
            assert measured == pytest.approx(expected, rel=.3)
    finally:
        plant.close()


def test_compiled_imu_and_wheel_slip_under_hard_braking(tmp_path):
    vehicle = load_vehicle()
    plant = FmuPlant(vehicle, (0., 0., 0.), Path(ARTIFACT), pedal_gain=.25)
    samples = []

    def sample(phase, target):
        _, _, _, true_speed, _, _ = plant.step(.02, target, 0.)
        acceleration = plant.sensors.acceleration
        wheels = plant.sensors.wheel_speed
        rear_speed = vehicle.wheel_radius_m * (wheels[2] + wheels[3])/2.
        samples.append((plant.time, phase, true_speed, rear_speed, *acceleration, *wheels))
        return true_speed, rear_speed, acceleration

    try:
        for _ in range(50):
            _, _, rest = sample('rest', 0.)
        for index in range(400):
            sample('pull_away', min(5., (index+1)*.015))
        cruise = [sample('cruise', 5.) for _ in range(100)]
        plant.engage_ebs()
        braking = [sample('brake', 5.) for _ in range(200)]
    finally:
        plant.close()
        with (tmp_path/'fmu-slip.csv').open('w', newline='') as stream:
            csv.writer(stream).writerows([
                ('t_s', 'phase', 'truth_mps', 'rear_wheel_mps', 'accel_x_mps2',
                 'accel_y_mps2', 'accel_z_mps2', 'fl_rad_s', 'fr_rad_s', 'rl_rad_s', 'rr_rad_s'),
                *samples,
            ])

    assert rest[2] == pytest.approx(9.81, abs=.5)
    assert cruise[-1][0] > 4.
    assert min(accel[0] for _, _, accel in braking) < -1.
    cruise_error = statistics.median(speed-wheel for speed, wheel, _ in cruise)
    brake_gaps = [speed-wheel for speed, wheel, _ in braking if speed > 1. and wheel > 0.]
    assert brake_gaps and max(brake_gaps) - cruise_error > .05


def test_compiled_aero_references_are_our_car_instead_of_boblib_defaults(monkeypatch):
    from fmpy import read_model_description
    from lhr_sim_bobsim.plant import dependency_paths
    root, vehicle_file = dependency_paths()
    monkeypatch.syspath_prepend(str(root))
    from common.vehicle_io import load_yaml
    data = load_yaml(vehicle_file)
    variables = {v.name: v for v in read_model_description(ARTIFACT).modelVariables}
    for side, key in [('front', 'front_left_ride_height_ref_m'),
                      ('rear', 'rear_left_ride_height_ref_m')]:
        actual = [float(variables[f'pVehicle.chassis.{side}Axle.rideHeightReference[{i}]'].start)
                  for i in range(1, 4)]
        assert actual == pytest.approx(data['aero'][key])


def test_compiled_brake_bias_is_canonical(monkeypatch):
    from fmpy import read_model_description
    from lhr_sim_bobsim.plant import dependency_paths
    root, vehicle_file = dependency_paths()
    monkeypatch.syspath_prepend(str(root))
    from common.vehicle_io import load_yaml
    variables = {v.name: v for v in read_model_description(ARTIFACT).modelVariables}
    assert float(variables['pVehicle.brakes.frontBrakeBias'].start) == pytest.approx(
        load_yaml(vehicle_file)['brake']['front_bias'])


def test_default_solver_tolerance_tracks_a_tight_solve():
    """Keep pose and sensors at the default tolerance next to a 1e-6 solve (see package guide)."""
    vehicle, dt = load_vehicle(), .02
    runs = []
    for tolerance in (DEFAULT_TOLERANCE, 1e-6):
        plant = FmuPlant(vehicle, (0., 0., 0.), Path(ARTIFACT), tolerance=tolerance)
        try:
            trace = []
            state = plant.rear_state()
            for steer in (0., .1, -.1):
                target = state[3]
                for _ in range(200):
                    target = min(5., target+2.*dt)
                    state = plant.step(dt, target, steer)
                    sensors = plant.sensors
                    trace.append((*state[:2], *sensors.acceleration, *sensors.wheel_speed))
            runs.append(trace)
        finally:
            plant.close()
    loose, tight = runs
    pose = max(math.dist(a[:2], b[:2]) for a, b in zip(loose, tight))
    accel = sorted(max(abs(x-y) for x, y in zip(a[2:5], b[2:5])) for a, b in zip(loose, tight))
    wheel = sorted(max(abs(x-y) for x, y in zip(a[5:], b[5:])) for a, b in zip(loose, tight))
    assert tight[-1][0] > 20.
    assert pose < .005, pose
    # The 99th percentile, so that one sample at a contact change does not decide it.
    assert accel[int(.99*len(accel))] < .1, accel[-5:]
    assert wheel[int(.99*len(wheel))] < .5, wheel[-5:]
