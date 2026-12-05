# Orin compute headroom, 2026-12-05

## Question

How much compute headroom does the car-side stack have on Orion's computer,
jet-sone (Jetson AGX Orin 64 GB), when it runs alone on the wall clock with
recorded sensor data and no simulator, at MAXN and at 30 W? Which nodes need
porting or GPU offload?
([#363](https://github.com/LonghornRacingElectric/lhre/issues/363); feeds
the compute line of the Bench Prep pass criteria,
[#356](https://github.com/LonghornRacingElectric/lhre/issues/356).)

## Answer

Measurements in progress.

## How to rerun

On the Jetson, after `../../ros2/scripts/build.sh`:

```bash
./record.sh                                   # input bags, once (raw data stays off git)
./headroom.sh <label> <bag> <gazebo_demo args>  # one measured replay
python3 report.py ~/hr-data/runs/*            # tables
```
