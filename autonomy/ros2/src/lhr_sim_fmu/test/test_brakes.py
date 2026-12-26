"""The plant, not the controller, limits braking to regen and fires the spring brake."""

import json
import math
from types import SimpleNamespace

from lhr_sim_fmu.brakes import (
    brake_parameters, equivalent_mass_kg, FmuBrakes, ShutdownLoop)
from lhr_sim_fmu.plant import FmuPlant
from lhr_sim_fmu.sim_node import SimFmu
from lhr_vehicle import load_vehicle
import pytest
import rclpy
from rclpy.time import Time
from rosgraph_msgs.msg import Clock
from std_msgs.msg import Bool, String

DT = .02
MASS, RADIUS, TORQUE = 270., .2045, 1500.


class PointMass:
    """Only the FMU's pedal contract: brake scales one combined wheel torque."""

    def __init__(self, speed, mass=MASS):
        self.time, self.x, self.u, self.mass = 0., 0., speed, mass

    def step(self, dt, controls):
        _, accelerator, brake = controls
        accel = 2.*accelerator - brake*TORQUE/(self.mass*RADIUS)
        self.u = max(0., self.u+accel*dt)
        self.x += self.u*dt
        self.time += dt
        return (self.x, 0., 0., self.u, 0., 0.)

    def close(self):
        pass


def point_mass_plant(speed, mass=MASS):
    """Wire a real FmuPlant step to the point mass, sized for MASS like the real plant."""
    plant = FmuPlant.__new__(FmuPlant)
    plant.geometry, plant.pose = load_vehicle(), (0., 0., 0.)
    plant.origin, plant.native = (0., 0., 0.), (0., 0., 0., speed, 0., 0.)
    plant.steering, plant.time, plant.gain, plant.rack_travel = 0., 0., .1, .1
    plant.kinematics = SimpleNamespace(rack_from_steering=lambda steer: 0.)
    plant.session = PointMass(speed, mass)
    plant.brakes = FmuBrakes(plant.geometry.brakes, MASS*RADIUS/TORQUE)
    return plant


def drive(plant, target, steps):
    speeds = [plant.native[3]]
    for _ in range(steps):
        speeds.append(plant.step(DT, target, 0.)[3])
    return speeds


def test_service_braking_is_capped_at_regen_not_at_the_speed_error():
    brakes = load_vehicle().brakes
    plant = point_mass_plant(8.)
    speeds = drive(plant, 0., 200)
    decels = [(a-b)/DT for a, b in zip(speeds, speeds[1:])]
    # An 8 m/s error asks for 0.8 pedal, about 22 m/s^2; regen gives 3.
    assert plant.controls[1] == 0.
    assert max(decels) == pytest.approx(brakes.service_max_decel_mps2)
    assert decels[0] == pytest.approx(brakes.service_max_decel_mps2)
    assert speeds[-1] < .05
    assert not plant.brakes.engaged


def test_small_braking_demands_stay_proportional_and_exclusive():
    brakes = FmuBrakes(load_vehicle().brakes, .04)
    assert brakes.service_pedal == pytest.approx(.12)
    assert brakes.pedals(0., -.05) == pytest.approx((0., .05))
    assert brakes.pedals(0., -.5) == pytest.approx((0., .12))
    assert brakes.pedals(0., .5) == pytest.approx((.5, 0.))
    assert brakes.pedals(0., 5.) == pytest.approx((1., 0.))


@pytest.mark.parametrize('speed', [3., 5., 8.])
def test_ebs_coasts_through_its_reaction_then_stops_at_the_floor(speed):
    brakes = load_vehicle().brakes
    plant = point_mass_plant(speed)
    plant.engage_ebs()
    reaction = round(brakes.ebs_reaction_s/DT)
    # The controller still asks for speed: the open loop has cut torque enable.
    speeds = drive(plant, 15., 400)
    assert speeds[reaction] == pytest.approx(speed)
    decels = [(a-b)/DT for a, b in zip(speeds[reaction:], speeds[reaction+1:]) if b > 0]
    assert min(decels) >= brakes.ebs_decel_mps2 - 1e-9
    assert speeds[-1] == 0.
    # The fault matrix's limit with the trip at engagement (T = 0).
    limit = speed*brakes.ebs_reaction_s + speed**2/(2*brakes.ebs_decel_mps2)
    assert plant.session.x <= limit + speed*DT
    assert plant.controls[1] == 0.


def ebs_decels(plant):
    plant.engage_ebs()
    speeds = drive(plant, 15., 400)
    return [(a-b)/DT for a, b in zip(speeds, speeds[1:]) if b > 0 and a < speeds[0]]


@pytest.mark.parametrize('error', [1., .97, 1.05, 1.2])
def test_spring_is_a_fixed_torque_sized_over_the_floor(error):
    # A sizing that misses mass by up to the margin still meets the floor;
    # one that misses more does not, and the plant does not hide it.
    floor = load_vehicle().brakes.ebs_decel_mps2
    plant = point_mass_plant(8., error*MASS)
    decels = ebs_decels(plant)
    expected = floor*FmuBrakes.EBS_SIZING_MARGIN/error
    assert min(decels) == pytest.approx(expected) and max(decels) == pytest.approx(expected)
    assert (min(decels) >= floor - 1e-9) is (error <= FmuBrakes.EBS_SIZING_MARGIN)
    assert plant.brakes.ebs_pedal == pytest.approx(
        MASS*RADIUS/TORQUE*floor*FmuBrakes.EBS_SIZING_MARGIN)


def test_ebs_holds_until_released_and_a_repeat_trigger_keeps_its_onset():
    brakes = FmuBrakes(load_vehicle().brakes, .04)
    pedal = .04*6.*FmuBrakes.EBS_SIZING_MARGIN
    brakes.engage(1.)
    brakes.engage(1.1)
    assert brakes.pedals(1.19, 1.) == (0., 0.)
    assert brakes.pedals(1.2, 1.) == (0., pytest.approx(pedal))
    assert brakes.pedals(60., 1.) == (0., pytest.approx(pedal))
    brakes.release()
    assert brakes.pedals(60., 1.) == (1., 0.)


def test_a_torque_limit_that_cannot_reach_the_floor_is_rejected():
    with pytest.raises(ValueError, match='cannot reach'):
        FmuBrakes(load_vehicle().brakes, .2)
    with pytest.raises(ValueError, match='positive'):
        FmuBrakes(load_vehicle().brakes, float('nan'))


def test_equivalent_mass_counts_both_corners_the_driver_and_spinning_parts():
    data = {
        'sprung_mass': {'mass_kg': 100.}, 'driver_mass': {'mass_kg': 50.},
        'front': {'masses': {'upright': {'mass_kg': 5.}, 'arm': {'mass_kg': 1.}},
                  'tire': {'wheel_inertia_kg_m2': .1}},
        'rear': {'masses': {'upright': {'mass_kg': 4.}}, 'tire': {'wheel_inertia_kg_m2': .1}},
        'powertrain': {'pMotor': {'rotorJ': .01}, 'pDriveline': {
            'finalDriveRatio': 3., 'diffInputRotorJ': .04,
            'halfshaftLeftJEquivalent': .02, 'halfshaftRightJEquivalent': .02}},
    }
    spin = (4*.1 + .01*9 + .04 + .04)/.2**2
    assert equivalent_mass_kg(data, .2) == pytest.approx(170.+spin)
    data.pop('driver_mass')
    assert equivalent_mass_kg(data, .2) == pytest.approx(120.+spin)


def model(**starts):
    return SimpleNamespace(modelVariables=[
        SimpleNamespace(name=name, start=value) for name, value in starts.items()])


def test_brake_parameters_come_from_the_compiled_model():
    # The 11/29 artifact's names: a controller record, regen compiled off,
    # and the VCU's copy only as a calculated parameter without a start.
    assert brake_parameters(model(**{
        'pVehicle.controller.mechanicalBrakeTorqueLimit': '1500.0',
        'vcu.pVCU.mechanicalBrakeTorqueLimit': None,
        'vcu.enableRegenerativeBraking': 'false',
        'pVehicle.brakes.frontBrakeBias': '0.84'})) == (1500., .84)
    assert brake_parameters(model(**{
        'pVehicle.pVCU.mechanicalBrakeTorqueLimit': '900',
        'pVehicle.brakes.frontBrakeBias': '0.6'})) == (900., .6)


@pytest.mark.parametrize('starts,match', [
    ({'pVehicle.brakes.frontBrakeBias': '0.84'},
     'any of pVehicle.controller.mechanicalBrakeTorqueLimit, '
     'pVehicle.pVCU.mechanicalBrakeTorqueLimit;'),
    ({'pVehicle.controller.mechanicalBrakeTorqueLimit': '1500'},
     'any of pVehicle.brakes.frontBrakeBias;'),
    ({'pVehicle.controller.mechanicalBrakeTorqueLimit': '0',
      'pVehicle.brakes.frontBrakeBias': '0.84'}, 'positive'),
    ({'pVehicle.controller.mechanicalBrakeTorqueLimit': 'inf',
      'pVehicle.brakes.frontBrakeBias': '0.84'}, 'positive'),
    ({'pVehicle.controller.mechanicalBrakeTorqueLimit': '1500',
      'pVehicle.brakes.frontBrakeBias': '1.2'}, 'bias'),
    ({'pVehicle.controller.mechanicalBrakeTorqueLimit': '1500',
      'pVehicle.brakes.frontBrakeBias': '0.84',
      'vcu.enableRegenerativeBraking': 'true'}, 'enableRegenerativeBraking on'),
])
def test_missing_or_unphysical_brake_parameters_are_rejected(starts, match):
    with pytest.raises(ValueError, match=match):
        brake_parameters(model(**starts))


def heartbeats(loop, start, stop, period=.05):
    for k in range(round((stop-start)/period)+1):
        loop.heartbeat(start+k*period)


def test_normal_running_with_a_steady_heartbeat_never_opens_the_loop():
    loop = ShutdownLoop(.25)
    for state, start in (('OFF', 0.), ('READY', 10.), ('DRIVING', 15.), ('FINISHED', 60.)):
        loop.mission(state)
        heartbeats(loop, start, start+5.)
        assert loop.poll(start+5.) is None
    # After the finish a silent safety_node no longer fires it: the car is stopped.
    assert loop.poll(100.) is None


def test_without_safety_no_heartbeat_ever_arms_the_watchdog():
    loop = ShutdownLoop(.25)
    loop.mission('DRIVING')
    assert loop.poll(1000.) is None


@pytest.mark.parametrize('state', ['READY', 'DRIVING'])
def test_lost_heartbeat_while_armed_opens_the_loop(state):
    loop = ShutdownLoop(.25)
    loop.mission(state)
    heartbeats(loop, 0., 1.)
    assert loop.poll(1.25) is None
    assert loop.poll(1.26) == 'heartbeat_lost'
    # A heartbeat coming back does not close it; only a reset does.
    loop.heartbeat(1.3)
    assert loop.poll(1.3) == 'heartbeat_lost'


def test_dead_mission_manager_still_counts_as_armed():
    loop = ShutdownLoop(.25)
    loop.mission('DRIVING')
    heartbeats(loop, 0., 1.)
    # No more statuses arrive; safety latches MISSION_STALE and goes silent.
    loop.emergency()
    assert loop.poll(1.) == 'safety_latch'


def test_latch_outside_an_armed_state_is_ignored_like_mission_manager_does():
    loop = ShutdownLoop(.25)
    for state in (None, 'OFF', 'FINISHED'):
        if state:
            loop.mission(state)
        loop.emergency()
        assert loop.poll(0.) is None


def test_the_finish_opens_the_loop_with_its_own_reason_until_the_reset():
    loop = ShutdownLoop(.25)
    loop.mission('DRIVING')
    heartbeats(loop, 0., 1.)
    assert loop.poll(1.) is None
    # The request comes in the last ticks of DRIVING, before FINISHED.
    loop.hold()
    assert loop.poll(1.) == 'mission_finished'
    loop.mission('FINISHED')
    # The crew switches the stack off, or an emergency ends FINISHED. The
    # brake is on for the finish, so that stays the reason.
    assert loop.poll(500.) == 'mission_finished'
    loop.emergency()
    loop.mission('EMERGENCY')
    assert loop.poll(500.) == 'mission_finished'
    loop.mission('OFF')
    assert loop.poll(500.) is None


@pytest.mark.parametrize('state', [None, 'OFF', 'READY'])
def test_a_finish_brake_request_counts_only_at_the_end_of_a_run(state):
    # The tail of a reset run must not brake the next one.
    loop = ShutdownLoop(.25)
    if state:
        loop.mission(state)
    loop.hold()
    assert loop.poll(0.) is None


def test_a_plant_that_misses_the_request_in_driving_brakes_in_finished():
    loop = ShutdownLoop(.25)
    loop.mission('FINISHED')
    loop.hold()
    assert loop.poll(0.) == 'mission_finished'


@pytest.mark.parametrize('first, reason', [
    (lambda loop: loop.emergency(), 'safety_latch'),
    (lambda loop: loop.mission('EMERGENCY'), 'mission_emergency')])
def test_a_trip_before_the_finish_keeps_its_reason(first, reason):
    loop = ShutdownLoop(.25)
    loop.mission('DRIVING')
    first(loop)
    loop.hold()
    assert loop.poll(0.) == reason


def test_emergency_holds_until_the_reset_returns_the_mission_to_off():
    loop = ShutdownLoop(.25)
    loop.mission('DRIVING')
    loop.emergency()
    loop.mission('EMERGENCY')
    assert loop.poll(0.) == 'safety_latch'
    heartbeats(loop, 0., 2.)
    assert loop.poll(2.) == 'safety_latch'
    loop.mission('OFF')
    assert loop.poll(2.) is None
    loop.emergency()
    assert loop.poll(2.) is None
    loop.mission('EMERGENCY')
    assert loop.poll(2.) == 'mission_emergency'


def test_the_crew_closes_the_loop_2_s_after_the_first_status():
    loop = ShutdownLoop(.25, start_open=True)
    assert loop.poll(50.) == 'power_on' and not loop.others_closed
    loop.mission('OFF')
    assert loop.poll(60.) == 'power_on'
    loop.mission('OFF')
    assert loop.poll(61.9) == 'power_on' and not loop.others_closed
    assert loop.poll(62.) is None and loop.others_closed
    # It stays closed.
    assert loop.poll(500.) is None


def test_the_remote_stop_opens_the_loop_and_the_stack_keeps_it_open():
    loop = ShutdownLoop(.25)
    loop.mission('DRIVING')
    assert loop.poll(0.) is None and loop.others_closed
    loop.remote(True)
    assert loop.poll(1.) == 'remote_stop' and not loop.others_closed
    # mission_manager sees it, and the relay closes again.
    loop.mission('EMERGENCY')
    loop.remote(False)
    assert loop.others_closed
    # The first reason stays, so this is one stop and not two.
    assert loop.poll(2.) == 'remote_stop'
    loop.mission('OFF')
    assert loop.poll(3.) is None


def test_a_remote_stop_that_the_stack_does_not_see_ends_with_the_relay():
    loop = ShutdownLoop(.25)
    loop.mission('DRIVING')
    loop.remote(True)
    assert loop.poll(1.) == 'remote_stop'
    loop.remote(False)
    assert loop.poll(2.) is None


def test_what_the_stack_opens_does_not_count_as_another_contact():
    # Otherwise the brake request at the finish would read as a remote stop.
    loop = ShutdownLoop(.25)
    loop.mission('DRIVING')
    loop.hold()
    assert loop.poll(0.) == 'mission_finished' and loop.others_closed


@pytest.mark.parametrize('timeout', [0., -1., float('nan'), float('inf')])
def test_watchdog_timeout_must_be_finite_and_positive(timeout):
    with pytest.raises(ValueError, match='ebs_heartbeat_timeout_s'):
        ShutdownLoop(timeout)


class RecordingPlant:
    def __init__(self, *args, **kwargs):
        self.time, self.provenance, self.steering = 0., {}, 0.
        self.events = []
        self.brakes = SimpleNamespace(applied=lambda _: bool(
            self.events and self.events[-1][0] == 'engage'))

    def step(self, dt, *args):
        self.time += dt
        return (self.time, 0., 0., 5., 0., 0.)

    def engage_ebs(self):
        self.events.append(('engage', round(self.time, 6)))

    def release_ebs(self):
        self.events.append(('release', round(self.time, 6)))

    def close(self):
        pass


@pytest.fixture
def node(monkeypatch, request):
    monkeypatch.setattr('lhr_sim_fmu.sim_node.FmuPlant', RecordingPlant)
    rclpy.init(args=['--ros-args', '-p', 'external_clock:=true', '-p', 'use_sim_time:=true',
                     *getattr(request, 'param', [])])
    sim = SimFmu()
    sim.circuit = []  # (closed, brake on) after each step
    sim._closed_pub = SimpleNamespace(publish=lambda m: sim.circuit.append([m.data]))
    sim._brake_pub = SimpleNamespace(publish=lambda m: sim.circuit[-1].append(m.data))
    sim.reports, sim.timing = [], []
    sim._ebs_pub = SimpleNamespace(publish=lambda m: sim.reports.append(json.loads(m.data)))
    sim._timing_pub = SimpleNamespace(publish=lambda m: sim.timing.append(json.loads(m.data)))
    sim._steering_pub = SimpleNamespace(publish=lambda _: None)
    sim._publish_state = lambda _: None
    sim._clock_cb(Clock(clock=Time(seconds=1.).to_msg()))
    yield sim
    sim.destroy_node()
    rclpy.shutdown()


def run(sim, seconds, beat=True):
    """Step the plant in 20 ms clock ticks, with a heartbeat every 60 ms of plant time."""
    for _ in range(round(seconds/DT)):
        if beat and round(sim._plant.time/DT) % 3 == 0:
            sim._heartbeat_cb(None)
        stamp = sim._clock_origin_ns + round((sim._plant.time+DT)*1e9)
        sim._clock_cb(Clock(clock=Time(nanoseconds=stamp).to_msg()))


def test_node_fires_the_brake_on_a_lost_heartbeat_and_holds_it_until_reset(node):
    node._mission_cb(String(data='READY'))
    node._mission_cb(String(data='DRIVING'))
    run(node, 2.)
    assert node._plant.events == [] and node.reports == []
    assert all(row['ebs'] is None for row in node.timing)
    last_beat = node._loop.last_heartbeat
    run(node, 1., beat=False)
    (event, when), = node._plant.events
    assert event == 'engage'
    assert .25 < when-last_beat <= .25+DT+1e-9
    assert node.reports == [{'engaged': True, 'reason': 'heartbeat_lost',
                             'fmu_time_sec': pytest.approx(when), 'speed_mps': 5.}]
    assert node.timing[-1]['ebs'] == 'heartbeat_lost'
    run(node, 1.)
    node._mission_cb(String(data='EMERGENCY'))
    assert len(node._plant.events) == 1
    node._mission_cb(String(data='OFF'))
    assert node._plant.events[-1][0] == 'release'
    assert node.reports[-1]['engaged'] is False and node.reports[-1]['reason'] is None


def test_node_fires_the_brake_on_the_safety_latch_without_waiting_for_a_step(node):
    node._emergency_cb(Bool(data=True))
    assert node._plant.events == []
    node._mission_cb(String(data='DRIVING'))
    run(node, 1.)
    node._emergency_cb(Bool(data=False))
    assert node._plant.events == []
    node._emergency_cb(Bool(data=True))
    assert node._plant.events == [('engage', pytest.approx(1.))]
    assert node.reports[-1]['reason'] == 'safety_latch'


@pytest.mark.parametrize('last_word', ['heartbeat_lost', 'safety_latch'])
def test_hung_safety_node_brakes_the_car_while_the_mission_still_says_driving(
        monkeypatch, last_word):
    # safety_node hangs, after its latch or without one, and mission_manager
    # keeps publishing DRIVING at 10 Hz. Those statuses must not re-arm the
    # loop, including in the first 0.25 s, before the watchdog would fire.
    plant = point_mass_plant(8.)
    plant.provenance = {}
    monkeypatch.setattr('lhr_sim_fmu.sim_node.FmuPlant', lambda *a, **k: plant)
    rclpy.init(args=['--ros-args', '-p', 'external_clock:=true', '-p', 'use_sim_time:=true'])
    sim = SimFmu()
    reports = []
    sim._ebs_pub = SimpleNamespace(publish=lambda m: reports.append(json.loads(m.data)))
    sim._timing_pub = sim._steering_pub = SimpleNamespace(publish=lambda _: None)
    sim._publish_state = lambda _: None
    # A live controller that keeps asking for 8 m/s.
    sim._target_speed, sim._command_time = 8., math.inf
    try:
        sim._clock_cb(Clock(clock=Time(seconds=1.).to_msg()))
        brakes = load_vehicle().brakes
        speeds, beating = [], True
        for k in range(150):
            if k == 51:
                beating = False
                if last_word == 'safety_latch':
                    sim._emergency_cb(Bool(data=True))
            if k % 5 == 0:
                sim._mission_cb(String(data='DRIVING'))
            if beating and k % 3 == 0:
                sim._heartbeat_cb(None)
            stamp = sim._clock_origin_ns + round((plant.time+DT)*1e9)
            sim._clock_cb(Clock(clock=Time(nanoseconds=stamp).to_msg()))
            speeds.append(plant.session.u)
        assert [r['reason'] for r in reports] == [last_word]
        if last_word == 'safety_latch':
            assert plant.brakes.triggered_at == pytest.approx(51*DT)
        assert plant.brakes.engaged
        assert plant.controls[1:] == (0., plant.brakes.ebs_pedal)
        onset = round((plant.brakes.triggered_at+brakes.ebs_reaction_s)/DT)
        assert speeds[onset-1] == pytest.approx(8.)
        assert (speeds[onset+20]-speeds[onset+40])/(20*DT) >= brakes.ebs_decel_mps2
    finally:
        sim.destroy_node()
        rclpy.shutdown()


@pytest.mark.parametrize('node', [['-p', 'shutdown_open_at_start:=true']], indirect=True)
def test_node_starts_with_the_brake_on_and_makes_no_record_of_it(node):
    run(node, 1.)
    assert node._plant.events == [('engage', 0.)]
    assert node.circuit == [[False, True]]*50
    node._mission_cb(String(data='OFF'))
    run(node, 3.)
    assert node._plant.events[1:] == [('release', pytest.approx(3., abs=DT+1e-9))]
    assert node.circuit[-1] == [True, False]
    # The records on /lhr/sim/ebs say what stopped a car that drives.
    assert node.reports == []


def test_node_tells_the_stack_of_a_remote_stop_without_waiting_for_a_step(node):
    node._mission_cb(String(data='DRIVING'))
    run(node, 1.)
    assert node.circuit[-1] == [True, False]
    subscription, = [s for s in node.subscriptions if s.topic_name == '/lhr/sim/remote_stop']
    subscription.callback(Bool(data=True))
    assert node.circuit[-1] == [False, True]
    assert node.reports[-1]['reason'] == 'remote_stop'
    node._mission_cb(String(data='EMERGENCY'))
    subscription.callback(Bool(data=False))
    # The relay is closed again. The brake is on, because the stack holds the circuit open.
    run(node, 1.)
    assert node.circuit[-1] == [True, True]
    assert [event for event, _ in node._plant.events] == ['engage']
    assert len(node.reports) == 1


def hold_brake(node, data):
    """Give one brake request to the callback that the node subscribed with."""
    subscription, = [s for s in node.subscriptions if s.topic_name == '/lhr/mission/hold_brake']
    subscription.callback(Bool(data=data))


def test_node_fires_the_brake_once_in_a_clean_run_at_the_finish(node):
    for state, seconds in (('OFF', 3.), ('READY', 5.), ('DRIVING', 30.)):
        node._mission_cb(String(data=state))
        hold_brake(node, False)
        run(node, seconds)
    assert node._plant.events == [] and node.reports == []
    # mission_manager repeats the request on every tick.
    for state in ('DRIVING', 'DRIVING', 'FINISHED', 'FINISHED'):
        hold_brake(node, True)
        node._mission_cb(String(data=state))
        run(node, .1)
    assert node._plant.events == [('engage', pytest.approx(38.))]
    assert node.reports == [{'engaged': True, 'reason': 'mission_finished',
                             'fmu_time_sec': pytest.approx(38.), 'speed_mps': 5.}]
    # The stack goes silent, or a late false arrives: the brake stays on.
    hold_brake(node, False)
    run(node, 60., beat=False)
    assert len(node.reports) == 1
    node._mission_cb(String(data='EMERGENCY'))
    assert len(node.reports) == 1
    hold_brake(node, False)
    node._mission_cb(String(data='OFF'))
    assert node._plant.events[-1][0] == 'release'
    assert node.reports[-1]['engaged'] is False


def test_the_finish_brake_takes_the_accelerator_and_holds_the_pedal(monkeypatch):
    # The last command before the stack goes silent must not move the car.
    plant = point_mass_plant(.02)
    plant.provenance = {}
    monkeypatch.setattr('lhr_sim_fmu.sim_node.FmuPlant', lambda *a, **k: plant)
    rclpy.init(args=['--ros-args', '-p', 'external_clock:=true', '-p', 'use_sim_time:=true'])
    sim = SimFmu()
    sim._ebs_pub = sim._timing_pub = sim._steering_pub = SimpleNamespace(publish=lambda _: None)
    sim._publish_state = lambda _: None
    sim._target_speed, sim._command_time = 1., math.inf
    try:
        sim._clock_cb(Clock(clock=Time(seconds=1.).to_msg()))
        sim._mission_cb(String(data='DRIVING'))
        hold_brake(sim, True)
        sim._mission_cb(String(data='FINISHED'))
        run(sim, 5.)
        assert plant.controls[1:] == (0., plant.brakes.ebs_pedal)
        assert plant.session.u == 0.
        assert plant.session.x < .01
    finally:
        sim.destroy_node()
        rclpy.shutdown()
