"""The stuck-tilt watch: a body tilt the FMU holds while the car stands still."""

import math

from lhr_sim_fmu.stuck_tilt import HOLD_S, SPEED_MPS, StuckTilt, TILT_DEG
import pytest

DT = .02
STUCK = math.radians(.69)  # what the two stuck 12/8 gate runs held at rest
HEALTHY = math.radians(.044)  # the most a healthy run tilted at rest


def drive(watch, seconds, roll=0., pitch=0., speed=0., start=0.):
    """Feed steady steps; return the step times at which an episode started."""
    steps = int(round(seconds / DT))
    return [start + k * DT for k in range(steps)
            if watch.update(start + k * DT, roll, pitch, speed)]


def test_the_defaults_are_the_documented_limits():
    assert (TILT_DEG, SPEED_MPS, HOLD_S) == (.25, .1, 2.)


def test_a_tilt_held_at_standstill_starts_one_episode_after_the_hold():
    watch = StuckTilt()
    starts = drive(watch, 10., pitch=-STUCK, speed=.05)
    assert starts == [pytest.approx(HOLD_S)]
    assert watch.episodes == 1
    assert watch.worst_deg == pytest.approx(.69)


def test_a_healthy_car_at_rest_never_triggers():
    watch = StuckTilt()
    assert drive(watch, 30., roll=HEALTHY, pitch=-HEALTHY) == []
    assert (watch.episodes, watch.worst_deg) == (0, 0.)


def test_tilt_while_driving_is_not_a_stuck_tilt():
    # 1 deg of roll in a corner is the car doing its job.
    watch = StuckTilt()
    assert drive(watch, 10., roll=math.radians(1.2), speed=4.8) == []


def test_a_short_stop_with_a_tilt_is_not_an_episode():
    watch = StuckTilt()
    drive(watch, 1.9, roll=STUCK)
    assert drive(watch, 5., roll=STUCK, speed=1., start=1.9) == []
    assert watch.episodes == 0


def test_each_new_still_tilted_spell_is_its_own_episode():
    watch = StuckTilt()
    first = drive(watch, 3., roll=STUCK)
    drive(watch, 1., roll=STUCK, speed=2., start=3.)
    second = drive(watch, 3., roll=-1.2 * STUCK, start=4.)
    assert (len(first), len(second), watch.episodes) == (1, 1, 2)
    assert watch.worst_deg == pytest.approx(1.2 * .69)


def test_dipping_below_the_limit_ends_the_episode():
    watch = StuckTilt()
    drive(watch, 3., pitch=STUCK)
    drive(watch, .1, pitch=math.radians(.1), start=3.)
    assert drive(watch, 3., pitch=STUCK, start=3.1) == [pytest.approx(5.1)]


def test_the_worst_counts_the_whole_spell_including_the_hold():
    watch = StuckTilt()
    drive(watch, 1., roll=math.radians(.9))
    drive(watch, 2., roll=math.radians(.5), start=1.)
    assert watch.worst_deg == pytest.approx(.9)


def test_the_limits_are_parameters():
    watch = StuckTilt(tilt_deg=1., speed_mps=.5, hold_s=.5)
    assert drive(watch, 2., roll=STUCK, speed=.3) == []
    assert drive(watch, 2., roll=math.radians(1.1), speed=.3, start=2.) == [
        pytest.approx(2.5)]


@pytest.mark.parametrize('name', ['tilt_deg', 'speed_mps', 'hold_s'])
@pytest.mark.parametrize('value', [0., -1., math.nan, math.inf])
def test_bad_limits_are_refused(name, value):
    with pytest.raises(ValueError, match=f'stuck tilt {name} must be finite and positive'):
        StuckTilt(**{name: value})


def test_the_record_carries_the_count_the_worst_and_the_limits():
    watch = StuckTilt()
    drive(watch, 3., roll=.001, pitch=-STUCK)
    record = watch.record(3., .001, -STUCK)
    assert record['episodes'] == 1 and record['worst_deg'] == pytest.approx(.69)
    assert record['pitch_deg'] == pytest.approx(-.69)
    assert (record['tilt_deg'], record['speed_mps'], record['hold_s']) == (.25, .1, 2.)
