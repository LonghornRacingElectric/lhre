"""joint_cmd_adapter slows the wheels no faster than the car's spring brake."""

from lhr_gazebo.joint_cmd_adapter import JointCmdAdapter
from lhr_vehicle import load_vehicle
import pytest
import rclpy

VEHICLE = load_vehicle()
DECEL = VEHICLE.brakes.ebs_decel_mps2
# pure_pursuit's command rate.
DT = 0.05


class _Recorder:
    """Stands in for a publisher and keeps what was published."""

    def __init__(self):
        self.values = []

    def publish(self, msg):
        self.values.append(msg.data)


@pytest.fixture
def adapter():
    rclpy.init()
    node = JointCmdAdapter()
    wheels = [_Recorder() for _ in range(4)]
    (node._pub_vel_fl, node._pub_vel_fr,
     node._pub_vel_rl, node._pub_vel_rr) = wheels
    node._pub_steer_fl = node._pub_steer_fr = _Recorder()
    yield node, wheels
    node.destroy_node()
    rclpy.shutdown()


def _speed(wheels):
    """Return the ground speed the rear-left wheel was last sent, going straight."""
    return wheels[2].values[-1] * VEHICLE.wheel_radius_m


def test_a_step_to_zero_ramps_down_at_the_spring_brake(adapter):
    # pure_pursuit commands 0 the moment the lap completes. Sent straight
    # through, it locked all four wheels at speed, and the sliding front
    # tyres knocked the steering knuckles to their stops: safety_node
    # tripped STEER_TRACKING after the finish.
    node, wheels = adapter
    node._apply(5.0, 0.0, 10.0)
    assert _speed(wheels) == pytest.approx(5.0)
    t, speeds = 10.0, []
    while t < 12.0:
        t += DT
        node._apply(0.0, 0.0, t)
        speeds.append(_speed(wheels))
    assert speeds[0] == pytest.approx(5.0 - DECEL * DT)
    assert all(a - b <= DECEL * DT + 1e-9 for a, b in zip([5.0, *speeds], speeds))
    # Down to the command, not past it.
    assert speeds[-1] == 0.0
    stopped = 10.0 + DT * (speeds.index(0.0) + 1)
    assert stopped == pytest.approx(10.0 + 5.0 / DECEL, abs=DT)


def test_a_ramp_holds_the_steering_split_on_every_wheel(adapter):
    node, wheels = adapter
    node._apply(5.0, 0.2, 10.0)
    before = [w.values[-1] for w in wheels]
    node._apply(0.0, 0.2, 10.0 + DT)
    scale = (5.0 - DECEL * DT) / 5.0
    assert [w.values[-1] for w in wheels] == pytest.approx([v * scale for v in before])


def test_speeding_up_and_slowing_gently_follow_the_command(adapter):
    # The controller's own limits (1 and 2 m/s^2 at the gate) are inside the brake's.
    node, wheels = adapter
    node._apply(0.0, 0.0, 10.0)
    node._apply(5.0, 0.0, 10.0 + DT)
    assert _speed(wheels) == pytest.approx(5.0)
    node._apply(4.9, 0.0, 10.0 + 2 * DT)
    assert _speed(wheels) == pytest.approx(4.9)


def test_a_command_above_the_ramp_is_followed(adapter):
    # The controller changing its mind part way down, still below where the
    # wheels started.
    node, wheels = adapter
    node._apply(5.0, 0.0, 10.0)
    node._apply(0.0, 0.0, 10.0 + DT)
    ramp = _speed(wheels)
    node._apply(ramp + 0.1, 0.0, 10.0 + 2 * DT)
    assert _speed(wheels) == pytest.approx(ramp + 0.1)


def test_the_first_command_is_followed_as_is(adapter):
    node, wheels = adapter
    node._apply(3.0, 0.0, 10.0)
    assert _speed(wheels) == pytest.approx(3.0)


def test_a_clock_that_jumps_backwards_follows_the_command(adapter):
    # A Gazebo world reset rewinds sim time; there is nothing to ramp from.
    node, wheels = adapter
    node._apply(5.0, 0.0, 50.0)
    node._apply(0.0, 0.0, 1.0)
    assert _speed(wheels) == 0.0


def test_the_watchdog_still_stops_the_wheels_at_once(adapter):
    # A dead controller is an emergency, and once the watchdog has stopped
    # the wheels a resumed stop command must not ramp them back up from 5 m/s.
    node, wheels = adapter
    node._apply(5.0, 0.0, 10.0)
    node._watchdog(10.0 + node._cmd_timeout + 0.01)
    assert all(w.values[-1] == 0.0 for w in wheels)
    node._apply(0.0, 0.0, 10.0 + node._cmd_timeout + 0.05)
    assert _speed(wheels) == 0.0
