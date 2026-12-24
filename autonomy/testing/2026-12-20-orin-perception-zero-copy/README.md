---
campaign:
  question: >-
    What is the Orin cost of the live perception handoffs and matched perception replay?
  status: >-
    Live handoffs and matched perception replays measured. The 2026-12-23
    campaign compares the stack with all C++ nodes
  data: "[SharePoint](https://utexas.sharepoint.com/sites/ENGR-LonghornRacing/LHR%20Electric/Design/_VMS_/Autonomous/Test%20Data/2026-12-20-orin-perception-zero-copy)"
---
# Orin perception zero-copy, 2026-12-20

## Validation status

The live traces measured the Mid-360 and ZED handoffs with intra-process
communication enabled and disabled. Matched replays measured both
perception implementations at MAXN and 30 W. The
[2026-12-23 campaign](../2026-12-23-orin-cpp-stack/README.md) has the final
comparison, with all C++ nodes and three repeats of each measurement.

[PR #473](https://github.com/LonghornRacingElectric/lhre/pull/473) added the
component launch and benchmark tools. Use the [tool guide](../tools/perception_zero_copy/README.md)
for trace capture, CPU sampling, and replay reporting.

## Data archive

The [SharePoint campaign folder](https://utexas.sharepoint.com/sites/ENGR-LonghornRacing/LHR%20Electric/Design/_VMS_/Autonomous/Test%20Data/2026-12-20-orin-perception-zero-copy) contains the raw data:

- `autocross_s1_r1.tar.gz.part-aa` and `autocross_s1_r1.tar.gz.part-ab` contain
  the input bag and launch arguments.
- `orin-perception-run-data.tar.gz` contains raw traces, process samples,
  logs, commands, and reports.

Download both input archive parts to the same directory. Join and extract
them in this order.

```sh
cat autocross_s1_r1.tar.gz.part-aa autocross_s1_r1.tar.gz.part-ab | tar -xzf -
```

Set `recorded_run` to the extracted `autocross_s1_r1` directory.

## Orin preflight and Python baseline

### Recording

The baseline uses the simulated autocross run `autocross_s1_r1` from the
[Orin headroom campaign](../2026-12-05-orin-headroom/README.md#data).
Use `autocross_s1_r1` from the campaign archive.
Keep `args.txt` with `bag/`. The SHA-256 digest of `bag_0.mcap` is
`95824769361704faf786b44cdcae692c8982f788041d6b0b6dbc06fc72db8857`.

| Input | Recorded messages |
| --- | ---: |
| Mid-360 point clouds | 467 |
| Left rectified images | 321 |
| Left camera calibration | 1,407 |
| IMU | 4,690 |
| Wheel speeds | 2,343 |
| Measured steering | 2,343 |
| Seed odometry source | 2,344 |

The recorder captured 321 images. The player repeats the latest recorded
image with its camera calibration at 30 Hz to reproduce the camera message
load. Use the same bag and player settings for the C++ comparison.

### Trace and ZED checks

- LTTng and the trace reporter matched five ROS demo deliveries in each mode.
  The demo used one container with intra-process communication enabled or
  disabled. The capture checks the trace pipeline.
- The Orin registered `zed_components` with plugin `stereolabs::ZedCamera`.
  The component loaded with intra-process communication enabled and opened
  the attached ZED 2i with SDK 5.6.0 and camera firmware 1523.
- With depth disabled and left and right publication enabled, ROS received
  a 1,280-pixel-wide image and camera calibration with the same width. Use
  `/zed/zed_node/left/color/rect/image` as `zed_image_source` and
  `/zed/zed_node/left/color/rect/camera_info` as `zed_info_source`.
- The ZED wrapper reported CPU buffer transport on Jazzy. The live fusion
  captures below followed this preflight.

### Python replay at MAXN and 30 W

Run the headroom harness on an idle Orin at stock clocks. Use the same
repository revision, recording, and arguments in both power modes.
The baseline selects the Python versions of the extended Kalman filter (EKF),
mission manager, and safety node. The LiDAR detector and fusion on this
revision also use Python. The replay starts the car-side nodes with simulated
sensor messages at their recorded rates.

```bash
input="$recorded_run"
headroom=autonomy/testing/2026-12-05-orin-headroom
mapfile -t args < <(tail -n +5 "$input/args.txt" | grep -v '^output_csv:=')
"$headroom/headroom.sh" "$label" "$input/bag" "${args[@]}" \
  lidar_ground_model:=band ekf_impl:=python mission_impl:=python \
  safety_impl:=python skidpad_planner_impl:=python \
  track_builder_impl:=python pursuit_impl:=python
```

On a later revision, where C++ is the default detector and fusion node, also
add `detector_impl:=python fusion_impl:=python`. After
[#382](https://github.com/LonghornRacingElectric/lhre/issues/382),
no Python node is left. The launch then ignores these arguments without a
warning and runs the C++ nodes.

Set `label` to `MAXN-python` or `30W-python` before each run.
Use the [power-mode instructions](../2026-12-05-orin-headroom/README.md#how-to-rerun)
to change modes. Check `nvpmodel -q --verbose` and `jetperf status` before
recording results.



### Baseline results

On December 17, 2026, both runs used the same Release build at
[2baf6ef](https://github.com/LonghornRacingElectric/lhre/commit/2baf6ef06f4c3e9320f075d374774e39a0d54757).
The runs used stock clocks with 12 cores online at MAXN and 8 cores at 30 W.
Each run replayed 46.9 s. The player sent the same counts on all seven input
topics, including 467 LiDAR scans and 1,402 left camera frames.

| Replay measurement | MAXN | 30 W |
| --- | ---: | ---: |
| Scan-to-command age p50 / p95 | 325 / 525 ms | 383 / 582 ms |
| Command samples | 921 | 930 |
| LiDAR scans processed, estimated from callbacks | 443 / 467 | 466 / 467 |
| Fusion timer ticks run / expected | 406 / 469 | 379 / 469 |
| Whole-stack mean CPU | 3.24 cores | 3.10 cores |
| Replay publication lateness p99 | 5.6 ms | 5.0 ms |

| Mean process CPU | MAXN | 30 W |
| --- | ---: | ---: |
| LiDAR detector | 0.47 cores | 0.46 cores |
| Camera and LiDAR fusion | 1.03 cores | 1.02 cores |
| EKF | 0.29 cores | 0.27 cores |
| Track builder | 0.47 cores | 0.42 cores |
| Pursuit controller | 0.18 cores | 0.17 cores |
| Mission manager | 0.18 cores | 0.17 cores |
| Safety node | 0.61 cores | 0.58 cores |

Both runs completed playback. The Python nodes logged shutdown exceptions
after the harness requested shutdown. Scan-to-command age comes from replay
and excludes live sensor capture and driver latency. The fusion row counts
missed timer slots. It gives no per-image drop count. These results cover
one matched replay per power mode.


## C++ integration smoke test

On December 18, 2026, the Orin built 20 packages in Release mode from
[fusion draft c2b4c105](https://github.com/LonghornRacingElectric/lhre/commit/c2b4c105d9b97289e02fb19ad1ede5bc0a7428ad).
That revision includes [detector eebdc452](https://github.com/LonghornRacingElectric/lhre/commit/eebdc452fb732f05885168c28a3dbf159eaffebc).
The Orin ran at MAXN with stock clocks.

### Live components

The Livox driver and C++ detector loaded in one container. The ZED driver
and C++ fusion loaded in a second container. The Mid-360 did not respond to
ping or deliver point clouds during this check. The Livox container needed
forced termination during shutdown.

The ZED-only check used the attached ZED 2i at 15 Hz with depth disabled.
Both captures used the same multi-threaded container and topic remaps.
The trace reporter matched 370 left-image deliveries in each mode.

| ZED publication to fusion callback | Intra-process enabled | Intra-process disabled |
| --- | ---: | ---: |
| Median | 1.49 ms | 1.94 ms |
| p95 | 3.07 ms | 4.72 ms |

The trace confirmed the delivery mode. The check did not measure edge CPU
use or buffer copies inside the ZED driver.

### Autocross replay

The headroom harness replayed the Python baseline bag for 46.9 s.
It selected `detector_impl:=cpp` and `fusion_impl:=cpp` and kept the other
implementation settings from the baseline. The launch log and process
samples confirmed both C++ executables. Playback completed before shutdown.

| Replay check | Result |
| --- | ---: |
| LiDAR callbacks / scans sent | 467 / 467 |
| Fusion image callbacks / images sent | 1,166 / 1,402 |
| Fusion camera calibration callbacks / messages sent | 1,402 / 1,402 |
| Detector mean process CPU | 0.06 cores |
| Fusion mean process CPU | 0.78 cores |

The image trace had 236 fewer callbacks than replayed images. It does not
identify the cause. Callback entry shows which messages reached the node.
It does not show which queued scans the detector processed or which images
fusion used. This smoke run preceded the processed-scan trace. The matched
replay below used C++ scan records from [#549](https://github.com/LonghornRacingElectric/lhre/pull/549).

## Live ZED handoff and container CPU

The ZED 2i captured at 30 Hz and published rectified images at 15 Hz. The
capture used HD720, ZED SDK 5.6.0, firmware 1523, and stock MAXN clocks.
Depth and positional tracking were disabled. The same multi-threaded
container held the ZED wrapper and C++ fusion in both runs.

| Metric | Intra-process enabled | Intra-process disabled |
| --- | ---: | ---: |
| Matched left-image deliveries | 239 | 240 |
| Measured interval | 15.94 s | 16.00 s |
| Median publication-to-callback latency | 1.515 ms | 1.941 ms |
| 95th-percentile publication-to-callback latency | 1.803 ms | 3.400 ms |
| Container CPU time per left-image delivery | 12.41 ms | 13.16 ms |

The CPU measurement includes camera acquisition and the fusion process
work in this isolated image capture. The camera ran without LiDAR input,
so the result does not include LiDAR and image fusion under driving load.
The wrapper used CPU buffers. The trace verified ROS delivery mode and
did not measure copies inside the camera wrapper.

To repeat the test, build the C++ fusion node from
[PR #534](https://github.com/LonghornRacingElectric/lhre/pull/534).
Use the ZED topic remaps above and run
[Capture and report](../tools/perception_zero_copy/README.md#capture-and-report) in each mode. Use
`/zed/zed_node` as the publisher and `/camera_lidar_fusion` as the
subscriber. The campaign archive contains both captures, CPU samples, and reports.

## Live Mid-360 handoff

The Orin received live point clouds at 10 Hz from the Mid-360. The
[instrumented detector build](https://github.com/LonghornRacingElectric/lhre/pull/549)
ran at MAXN with stock clocks. Both runs placed the Livox driver and C++
detector in the same multi-threaded container. The launch changed only
the intra-process switch between runs.

| Metric | Intra-process enabled | Intra-process disabled |
| --- | ---: | ---: |
| Matched point-cloud deliveries | 161 | 160 |
| Measured interval | 16.00 s | 15.90 s |
| Median publication-to-callback latency | 0.410 ms | 0.736 ms |
| 95th-percentile publication-to-callback latency | 0.437 ms | 0.856 ms |
| Container CPU time per delivery | 19.24 ms | 19.60 ms |

The trace confirmed both delivery modes. The CPU measurement includes
driver and detector work. Repeat the captures to quantify CPU variation.
The detector used its fixed ground band because the stationary scene
provided too few points for a ground fit. These measurements describe this
bench scene. They do not measure the driving workload or sensor-to-command
latency.

### Repeat the capture

1. Hold both bench locks and use an isolated ROS domain.
2. Publish static transforms from `map` to `base_link` and from `base_link`
   to `livox_frame`. This capture used a stationary base and the default
   bench mount height of 0.58 m.
3. Prepare the Livox parameter file with the
   [bench configuration](../2026-12-06-bench-session/README.md).
   Set `xfer_format=0`, `publish_freq=10.0`, and `frame_id=livox_frame`.
4. Start the component launch below with the desired `intra_process` setting.
5. Follow [Capture and report](../tools/perception_zero_copy/README.md#capture-and-report). Use
   `/livox_lidar_publisher` as the publisher. Capture a steady interval for
   each `intra_process` setting.

This command is for the revision of this capture. Since
[#382](https://github.com/LonghornRacingElectric/lhre/issues/382),
use `fusion:=false` in place of `fusion_impl:=off`, and leave out
`lidar_impl`, `lidar_package` and `lidar_plugin`.

Set `livox_params` to the absolute path of the Livox ROS parameter file.
Set `ipc` to `true` or `false` before each capture.

```sh
ros2 launch lhr_perception perception_components.launch.py \
  lidar_impl:=cpp lidar_package:=lhr_lidar_cone_detector \
  lidar_plugin:=lhr_lidar_cone_detector::DetectorShell fusion_impl:=off \
  livox_package:=livox_ros_driver2 livox_plugin:=livox_ros::DriverNode \
  livox_name:=livox_lidar_publisher livox_params:="$livox_params" \
  livox_points_source:=/livox/lidar container_executable:=component_container_mt \
  intra_process:="$ipc"
```

The detector processed clouds during both captures. Both container
processes exited with signal 11 after the timed stop and Livox SDK
deinitialization. The traces end their measurement windows before shutdown.
The campaign archive contains both captures and their CPU samples.

## Matched detector and fusion replay

Both variants used the same Orin build of
[fusion draft d69b4223](https://github.com/LonghornRacingElectric/lhre/commit/d69b42236b11db39eacc715658104a9ffd309e88)
with the scan instrumentation from
[#549](https://github.com/LonghornRacingElectric/lhre/pull/549). Only the
standalone LiDAR detector and camera fusion implementations changed.
Both variants used the fixed-band detector model, C++ state estimation,
mission and safety nodes, and the Python planner and pursuit controller.
This comparison measures the two perception ports in the stack.

Each variant replayed the same autocross bag for 46.9 s. The player sent
467 point clouds, 1,402 images, 1,402 camera calibration messages, and
the same counts for the other four inputs. The bag digest is in the
[Python baseline](#recording). Both power modes used stock clocks.

| Power mode | Detector and fusion | Scan-to-command median / p95 | Commands traced | Scans processed / sent | Stack CPU |
| --- | --- | ---: | ---: | ---: | ---: |
| MAXN | Python | 414 / 564 ms | 913 | Estimated 459 / 467 | 2.29 cores |
| MAXN | C++ | 192 / 242 ms | 935 | 467 / 467 | 1.98 cores |
| 30 W | Python | 348 / 548 ms | 932 | Estimated 464 / 467 | 2.30 cores |
| 30 W | C++ | 321 / 421 ms | 934 | 463 / 467 | 1.76 cores |

The Python run estimates processed scans from detector callback timing.
The C++ run counts distinct processed scan stamps. Scan-to-command age
uses the processed scan that supplied the cone map for each traced command.
Each cell describes one replay. This test does not establish repeatability.

### Sensor callbacks

| Subscriber and input | Sent per run | MAXN Python | MAXN C++ | 30 W Python | 30 W C++ |
| --- | ---: | ---: | ---: | ---: | ---: |
| Detector point clouds | 467 | 459 | 467 | 467 | 467 |
| Fusion left images | 1,402 | 749 | 1,352 | 627 | 888 |
| Fusion camera calibration | 1,402 | 792 | 1,402 | 648 | 1,402 |

Callback counts include one second for pending deliveries after playback.
Subtract the callback count from the sent count to find the delivery shortfall.
They do not identify the cause or show how many images fusion used.

### Process CPU

Each value is the mean CPU time in cores over the replay window.

| Process | MAXN Python | MAXN C++ | 30 W Python | 30 W C++ |
| --- | ---: | ---: | ---: | ---: |
| LiDAR detector | 0.456 | 0.054 | 0.467 | 0.053 |
| Camera fusion | 1.021 | 0.917 | 1.039 | 0.714 |
| State estimator | 0.049 | 0.061 | 0.051 | 0.065 |
| Track builder | 0.475 | 0.579 | 0.445 | 0.556 |
| Pursuit | 0.184 | 0.236 | 0.187 | 0.240 |
| Mission manager | 0.029 | 0.036 | 0.031 | 0.037 |
| Safety node | 0.071 | 0.090 | 0.073 | 0.090 |
| Static transforms | 0.006 | 0.006 | 0.005 | 0.007 |

### Repeat the replays

Build a revision that includes [#549](https://github.com/LonghornRacingElectric/lhre/pull/549)
and the C++ fusion port
([#534](https://github.com/LonghornRacingElectric/lhre/pull/534)) before you use
this recipe. `trace_replay_lineage` requires #549, and `fusion_impl:=cpp`
requires #534. Use a revision from before
[#382](https://github.com/LonghornRacingElectric/lhre/issues/382), which
removed the Python nodes. From the repository root, print the matched commands.

```sh
tools=autonomy/testing/tools/perception_zero_copy
python3 "$tools/whole_stack.py" --run-dir "$recorded_run" --out "$results" \
    --mode MAXN --python-arg detector_impl:=python --cpp-arg detector_impl:=cpp \
    --python-arg fusion_impl:=python --cpp-arg fusion_impl:=cpp \
    --python-arg track_builder_impl:=python --cpp-arg track_builder_impl:=python \
    --python-arg pursuit_impl:=python --cpp-arg pursuit_impl:=python \
    --python-arg trace_replay_lineage:=true --cpp-arg trace_replay_lineage:=true \
    --expect-executable lidar_cone_detector,lidar_cone_detector_cpp \
    --expect-executable camera_lidar_fusion,camera_lidar_fusion_cpp
```

1. Run the printed commands with the trace argument shown above.
2. Check the player exit status, the sent counts, the selected processes, and the launch log.
3. Repeat with `--mode 30W` and a fresh results directory.

The player completed every replay. The harness terminated the remaining
launch processes after playback. The safety node reported stale LiDAR
after the player stopped sending points in all four runs.

The campaign archive contains the commands, logs, traces, CSV files, and
validation summaries for both power modes.
