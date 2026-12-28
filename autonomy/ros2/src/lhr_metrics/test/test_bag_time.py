"""Bag messages are timed in sim seconds, never by wall seconds carried forward."""

from types import SimpleNamespace as NS

from lhr_metrics.bag_time import clock_map, clock_pause, header_stamp, on_sim_time
import pytest

WALL0 = 1796025000.0


def _time(seconds):
    sec = int(seconds)
    return NS(sec=sec, nanosec=round((seconds - sec) * 1e9))


def _clock(*samples):
    """Return [(receive time, Clock)] from (wall seconds after WALL0, sim seconds) pairs."""
    return [(WALL0 + wall, NS(clock=_time(sim))) for wall, sim in samples]


def _stamped(seconds):
    return NS(header=NS(stamp=_time(seconds)))


def test_without_a_clock_receive_time_is_the_time():
    assert clock_map([])(WALL0) == WALL0


def test_receive_time_is_interpolated_between_clock_samples():
    """At 0.1x, a tenth of the way through a wall second is a hundredth of a sim second."""
    to_sim = clock_map(_clock((0., 10.), (1., 10.1)))
    assert to_sim(WALL0 + .1) == pytest.approx(10.01)
    assert to_sim(WALL0 + 1.) == pytest.approx(10.1)


def test_a_clock_stall_holds_sim_time_still():
    """The red-mesa case: /clock repeats one value across a 0.335 s wall gap."""
    to_sim = clock_map(_clock((0., 32.982), (.335, 32.982), (.337, 32.983)))
    assert to_sim(WALL0 + .263) == pytest.approx(32.982)


def test_nothing_is_extrapolated_past_either_end_of_the_clock():
    to_sim = clock_map(_clock((1., 5.), (2., 5.1)))
    assert to_sim(WALL0) == pytest.approx(5.)
    assert to_sim(WALL0 + 60.) == pytest.approx(5.1)


def test_the_timeline_never_runs_backwards():
    """A lagging second /clock publisher, a repeated receive time and unsorted input."""
    to_sim = clock_map(_clock((2., 1.2), (0., 1.), (1., 1.1), (1., 1.15), (1.5, .4)))
    times = [to_sim(WALL0 + w / 10.) for w in range(21)]
    assert times == sorted(times)
    assert to_sim(WALL0 + 1.) == pytest.approx(1.15)
    assert to_sim(WALL0 + 1.5) == pytest.approx(1.15)


def _status(*samples):
    return [(WALL0 + wall, NS(data=state)) for wall, state in samples]


@pytest.mark.parametrize(('clock', 'pause'), [
    # The simulation runs at 0.1x, so 0.5 s of real time are 0.05 s of sim time.
    ([(0., 1.), (.5, 1.05), (1., 1.1), (1.25, 1.125)], .5),
    ([(0., 1.), (.5, 1.05), (2.5, 1.05), (2.75, 1.075)], 2.),
    # The start of the simulation is slow, and no result depends on it.
    ([(-9., 0.), (0., 1.), (.5, 1.05)], .5),
    # A pause that starts before the go and ends after it is a pause of the drive.
    ([(-3., 1.), (.25, 1.)], 3.25),
    # The recorder can write its messages in another order.
    ([(0., 1.), (1., 1.1), (.5, 1.05)], .5),
    ([(-2., 1.), (-1., 1.1)], None),
    ([], None),
])
def test_the_longest_pause_of_the_clock_is_real_time_from_the_go_on(clock, pause):
    topics = {'/clock': _clock(*clock),
              '/lhr/mission/status': _status((-5., 'READY'), (0., 'DRIVING'), (1., 'DRIVING'))}
    assert clock_pause(topics) == (None if pause is None else pytest.approx(pause))


def test_a_car_that_never_drives_has_no_pause_to_score():
    clock = _clock((0., 1.), (9., 1.1))
    assert clock_pause({'/clock': clock, '/lhr/mission/status': _status((0., 'READY'))}) is None
    assert clock_pause({'/clock': clock}) is None


@pytest.mark.parametrize(('msg', 'expected'), [
    (NS(data='DRIVING'), None),
    (_stamped(0.), None),  # an unstamped message, not one sent at sim zero
    (_stamped(32.981), 32.981),
])
def test_header_stamp(msg, expected):
    assert header_stamp(msg) == (expected if expected is None else pytest.approx(expected))


def test_a_header_stamp_wins_over_the_receive_time():
    clock = _clock((0., 32.982), (.335, 32.982))
    late = _stamped(32.981)
    unstamped = _stamped(0.)
    timed = on_sim_time({'/clock': clock, '/odom': [(WALL0 + .263, late)],
                         '/status': [(WALL0 + .1, NS(data='x')), (WALL0 + .2, unstamped)]})
    assert timed['/odom'] == [(pytest.approx(32.981), late)]
    assert [t for t, _ in timed['/status']] == [pytest.approx(32.982)] * 2


def test_a_stamp_from_another_clock_is_not_mixed_in():
    """A node stamping wall time would put its messages decades after the run."""
    wall_stamped = _stamped(WALL0 + .5)
    timed = on_sim_time({'/clock': _clock((0., 10.), (1., 10.1)),
                         '/odom': [(WALL0 + .5, wall_stamped)]})
    assert timed['/odom'] == [(pytest.approx(10.05), wall_stamped)]


def test_each_topic_comes_back_in_sim_time_order():
    early, late = _stamped(10.02), _stamped(10.05)
    timed = on_sim_time({'/clock': _clock((0., 10.), (1., 10.1)),
                         '/odom': [(WALL0 + .2, late), (WALL0 + .3, early)]})
    assert [m for _, m in timed['/odom']] == [early, late]


def test_a_bag_without_a_clock_keeps_one_time_base():
    """Without /clock there is no sim time to set stamps against, so receive times stay."""
    odom = _stamped(3.)
    timed = on_sim_time({'/odom': [(WALL0 + 2., odom), (WALL0 + 1., NS(data='x'))]})
    assert [t for t, _ in timed['/odom']] == [WALL0 + 1., WALL0 + 2.]
