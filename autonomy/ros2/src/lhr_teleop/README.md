# lhr_teleop

`teleop_bridge` lets a person drive the car from the pits
([#438](https://github.com/LonghornRacingElectric/lhre/issues/438)). It takes the
commands of the operator and sends them as `/lhr/vehicle/cmd`, the same command that
`pure_pursuit` sends. So the vehicle interface has one input for both.

It also holds the limits of teleop
([#439](https://github.com/LonghornRacingElectric/lhre/issues/439)): the speed cap, the
steering rate and the stop for old commands. They run on the car. A page with an error, or
a link that stops, cannot go around them.

**Only for tests.** The rules do not allow teleop at a competition (DO.2.2). So the car
stack starts this node only with `teleop:=true`.

## What exists

This node holds the limits. [`teleop_page`](../lhr_teleop_page/README.md) is the web page of
the operator, and it sends the commands. The video from the hardware encoder of the car
([#441](https://github.com/LonghornRacingElectric/lhre/issues/441)) does not exist yet.
Nobody has driven the real car with this node. The default cap is a first value. The real one
comes from drives in Gazebo with a delay on the commands
([#440](https://github.com/LonghornRacingElectric/lhre/issues/440)).

## Topics

| Topic | Type | Meaning |
| --- | --- | --- |
| `/lhr/teleop/command` (in) | `ackermann_msgs/AckermannDriveStamped` | From the operator: `speed` in m/s, `steering_angle` in rad (positive is left) and the time on the operator's clock in `header.stamp`. Send at least 10 each second, also while nothing changes. 20 each second is better |
| `/lhr/mission/selected`, `/lhr/mission/status` (in) | `std_msgs/String` | From `mission_manager` |
| `/lhr/vehicle/cmd` (out) | `ackermann_msgs/AckermannDriveStamped` | The limited command, only while the mission is `teleop` |
| `/lhr/teleop/ready` (out) | `std_msgs/Bool` | Good commands arrive, and the pedal is released. The car gets `READY` only with it |
| `/lhr/teleop/state` (out) | `std_msgs/String` | What the page shows ([below](#states)) |

## Limits

| Parameter | Default | Meaning |
| --- | --- | --- |
| `max_speed` | `1.4` | Speed cap in m/s (5 km/h). There is no reverse: a negative speed is a stop |
| `max_accel` | `1.0` | How fast the speed command may go up, in m/s². It goes down at once |
| `max_steer` | from [`lhr_vehicle`](../lhr_vehicle/README.md) | Largest steering angle in rad |
| `max_steer_rate` | `0.5` | How fast the steering command may move, in rad/s. From lock to lock it needs 2.2 s |
| `command_timeout_s` | `0.25` | Without a good command for longer than this, the speed command is 0 |
| `max_extra_delay_s` | `0.25` | A command that is this much later than the fastest one of the run does not count |
| `control_hz` | `20.0` | Rate of the commands, from 10 Hz to 1 kHz |

The node stops at startup for a value that is not finite and more than 0. No parameter
changes while it runs.

`safety_node` checks the speed cap a second time, on the command and on the measured speed
([`SPEED_CAP`](../lhr_safety/README.md#teleop-and-inspection)). `car.launch.py` and
`gazebo_demo.launch.py` give the same cap to both nodes.

## When the car moves

- **The operator must release the pedal first.** After the go, the car moves only when a
  command of 0.05 m/s or less arrived. The same is true after each gap in the commands. So
  a car never starts by itself because the link came back with the pedal down.
- **A gap is a stop.** The speed command is 0, and the wheels keep their angle, because the
  car still rolls. The mission stays in `DRIVING`. When the car stands still for 30 s, it
  ends in `EMERGENCY` ([why](../lhr_mission_manager/README.md#standstill-in-driving)).
- **Only a newer command counts.** The link can change the order of the commands. One with
  an older or an equal stamp is dropped, and one with a NaN or an infinity too.
- **An old mission state is a stop** after 0.6 s, as in
  [`pure_pursuit`](../lhr_control/README.md#a-mission-status-that-is-too-old).
- **A pause of the process is a gap.** The messages that waited look new after it.

**What the node cannot see.** The clocks of the car and the operator are not the same. So the
node sees when the delay grows in a run, but not a delay that is large from the start. The
page measures the round trip and shows it. The smallest delay starts again in `OFF`, because
the two clocks drift apart.

## States

| State | Meaning |
| --- | --- |
| `IDLE` | Another mission is selected. The node sends no command |
| `NO_COMMAND` | No good command arrives |
| `LATE_COMMAND` | Commands arrive, but too late to drive with |
| `RELEASE_PEDAL` | The operator must release the pedal |
| `WAITING` | The operator is ready, and the mission is not in `DRIVING` |
| `DRIVING` | The car follows the operator |

## Use

On the car computer, from `ros2/`:

```bash
source scripts/car_env.sh
ros2 launch lhr_jetson car.launch.py teleop:=true
```

This also starts the page. [Its README](../lhr_teleop_page/README.md#use) has the steps for the
operator. Then [select the mission](../lhr_mission_manager/README.md#teleop) `teleop`. The go,
the heartbeats and the reset are the same as in the other missions.

In Gazebo, start the demo with `mission:=teleop`
([how](../lhr_gazebo/README.md#teleop)).

## Code layout

It is a C++ core in a component shell
([ADR-020](../../../../docs/architecture/020-cpp-node-packages.md)):

| Piece | Where | What it does |
| --- | --- | --- |
| Core | `include/lhr_teleop/teleop.hpp`, `src/teleop.cpp` | `TeleopCore`: which command counts, and the limits. No ROS |
| Shell | `src/teleop_shell.cpp`, component `lhr_teleop::TeleopShell` | Parameters, topics and the timer |

The times are on the steady clock, so a step of the system clock changes nothing
([clocks on the car](../../README.md#clocks-on-the-car)).

## Tests

- `test_teleop.cpp`: each limit at its edge, the order and the age of the commands, the
  pedal, and the states.
- `test_teleop_shell.cpp`: the parameters, the timer, and messages to commands.
- `test_car_launch.py` in [`lhr_jetson`](../lhr_jetson/README.md#tests) drives a fake car with
  the real nodes: the cap, an operator that goes silent, and the death of this node.
