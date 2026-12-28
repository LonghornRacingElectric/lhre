# lhr_stress

Random courses with random sensor faults, in a fast closed loop. It finds
failures that nobody listed yet, and it shows what a change makes better or
worse.

The gate and the fault matrix run a few known cases in Gazebo, and one lap
takes minutes. Here one lap takes about 2 s on one CPU core, because there is
no ROS and no Gazebo. So one computer can drive thousands of laps in the time
of one gate. A failure here is a hint, not a proof: look at the picture, and
repeat the case in a simulator with ROS before you change the stack.

## What runs

The cores of the car are the real ones, with the values of the Gazebo launch:
the EKF, the LiDAR cone detector, the color evidence of the fusion, the
planner, pure pursuit, the mission manager and the safety node. The planner
and the mission manager get the same cone map.
`test_launch_values.py` fails when a value here is not the value of the
launch. The rest is simple and has a place in this package:

| File | What it does |
| --- | --- |
| `lhr_stress/courses.py` | The courses: the generators of `lhr_trackgen` with other cone distances, two maps of real events, and the acceleration event |
| `lhr_stress/faults.py` | One seed gives one case: a course, a start pose and zero to four faults |
| `lhr_stress/sensors.py` | What the LiDAR and the camera see |
| `lhr_stress/cores.py` | The cores and how the nodes connect them |
| `lhr_stress/loop.py` | The car, the marshal and the loop with steps of 10 ms |
| `lhr_stress/report.py` | The reduction, the groups and the comparison |
| `lhr_stress/plot.py` | A picture of one run |

One seed gives the same result to the last bit, also on another computer.

## Use

Source the workspace first. `python3 -m lhr_stress` and
`ros2 run lhr_stress stress` are the same.

```bash
# 2000 cases. Each result is one line of JSON.
python3 -m lhr_stress run 0-1999 --out runs.jsonl
# The smallest faults that still give each failure, in groups.
python3 -m lhr_stress reduce runs.jsonl --out small.jsonl
# A picture of one seed, or of one reduced case.
python3 -m lhr_stress show 105 case.png
python3 -m lhr_stress show small.jsonl:105 case.png
# Only some faults, or no fault at all.
python3 -m lhr_stress run 0-1999 --only ghosts missing --out ghosts.jsonl
python3 -m lhr_stress run 0-1999 --only --out clean.jsonl
```

`--workers` limits the processes. Set `OPENBLAS_NUM_THREADS=1`, or the math
library of each process starts one thread for each CPU core.

## Compare two versions

```bash
autonomy/ros2/src/lhr_stress/scripts/compare_refs.sh main my-branch 0-1999 14
```

This takes two git refs, the seeds and the number of processes. It builds each
ref once in the CI image and runs the same cases on both. Then it prints how
many runs got better and worse, for each fault and with their seeds. The
harness always comes from your clone, so the refs do not need to have it. The
seeds can also be a file with one seed on each line.

The work can be on another computer. That computer needs Docker, or a shell
that is already in the CI image:

```bash
STRESS_SHELL='ssh SERVER bash -s' STRESS_DOCKER='sudo -n docker' compare_refs.sh main my-branch
STRESS_SHELL='ssh SERVER bash -s' LHR_IN_IMAGE=1 compare_refs.sh main my-branch 0-9999 120
```

The builds and the results stay in `~/agents/stress` there (`STRESS_DIR`).

Read the comparison with care. A small change moves many cars by a few
centimeters, so some seeds that were just good fail, and the other way around.
A change is good when the bad outcomes become fewer over some thousand seeds.
Look at the pictures of the worse seeds in each case.

A ref can have a core with another binding. `cores.py` is the one place for
such differences.

## Outcomes

The worst first:

| Outcome | Meaning |
| --- | --- |
| `crash` | A core raised an exception |
| `left_course` | Four wheels were outside the lane for 0.2 s |
| `wrong_way` | The car drove back more than 10 m |
| `no_finish` | The car drove past the finish and did not stop |
| `early_finish`, `late_stop` | The car stopped before the finish line, or past the space for the stop |
| `cone_hit` | The lap is complete, but the car touched a cone |
| `stopped` | The car stood for 10 s in DRIVING, or it was too slow |
| `no_start` | The car did not start in 30 s |
| `safe_stop` | The safety node or the mission manager stopped the car |
| `ok` | The car stopped behind the finish and touched no cone |

Four outcomes also have a reason. `path outside` and `path good` say if the
path of the planner left the lane before the failure. So they tell a planner
problem from a control or a pose problem.

## Faults

The largest size of each fault. A draw is the largest size times the square of
a random number, so small faults are common.

| Fault | Largest | Meaning |
| --- | --- | --- |
| `position_noise` | 0.35 m | Noise of each detection, one sigma |
| `miss_rate` | 0.9 | Part of the detections that each scan loses |
| `short_range` | 14 m | Less range than the 20 m of the detector |
| `narrow_view` | 170 deg | Less view than 240 deg |
| `mount_yaw` | 0.07 rad | The LiDAR is turned on its mount |
| `pose_age` | 0.3 s | The pose for a scan is too old |
| `map_delay` | 0.6 s | The cone map arrives later |
| `map_drop` | 0.8 | Part of the scans that give no cone map |
| `map_gaps` | 3 of 1.5 s | Times without any cone map |
| `ghosts` | 1.5 | False detections for each scan, each at a random place |
| `missing` | 6 cones | The LiDAR never sees these cones |
| `spare_cones` | 8 cones | Real cones beside the lane |
| `wrong_color` | 6 cones | The camera always sees the other color |
| `color_noise` | 0.4 | Part of the color votes that are wrong |
| `no_color` | 1 | Part of the cones that never get a color |
| `gyro_bias` | 0.0175 rad/s | Three sigma of `vehicle/autonomy.yml` |
| `wheel_scale` | 0.04 | Part of the speed |
| `pose_jump` | 3 m, 0.3 rad | The pose moves once |
| `steer_offset` | 0.06 rad | Between the measured and the real angle |
| `steer_delay` | 0.25 s | The steering starts later |
| `speed_lag` | 0.6 s | The speed follows its command later |
| `width_setting` | 0.8 m | The track width of the planner is wrong |

## Limits of the model

- The car is a kinematic bicycle. It has delays, lags and limits, but the tires
  never slip.
- The ground is flat and the car has no pitch. So the detector uses the `band`
  ground model. This package says nothing about the fitted ground plane.
- The LiDAR gives one point for each cone. A cone does not hide another cone.
- The camera gives a color, not an image.
- The scans of the LiDAR never stop. `map_drop` and `map_gaps` only stop the
  cone map, because a stop of the scans is an emergency by design.
- There is no message transport. The delays are constant numbers. So a slow
  computer that trips a time limit of the safety node does not show here.
- The mission starts by itself (`auto_go`), and a run ends after 10 s of
  standstill. Nobody sends a go, a reset or an emergency.
- The skidpad has its own planner and is not here.

## Tests

`colcon test --packages-select lhr_stress` takes about 15 s. It also drives the
cases of `test/fixed_seeds.json` with all their faults. Together they have
each course family and each fault, and they still finish with eight other noise
seeds. So a change of the stack that makes one of them fail is a large change.

When a fixed seed fails:

1. Draw it with `show`, and find the cause.
2. If the stack got worse, repair the stack.
3. If the draw of the cases changed (`faults.py` or `courses.py`), each seed is
   another case now. Then choose new seeds that finish on `main`, and say so in
   the PR.

Do not remove a seed only because it fails.
