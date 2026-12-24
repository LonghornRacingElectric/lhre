---
campaign:
  question: >-
    What do the C++ nodes and the zero-copy hand-offs save on the Orin, at
    MAXN and 30 W, compared with the Python nodes on the same input?
  status: >-
    All C++ nodes together use 1.3 cores, against 3.3 for the Python nodes at MAXN,
    and 1.2 against 3.2 at 30 W. They about halve the median delay from scan to
    command on autocross. Two processes need a 32 MB Fast DDS segment for the images.
    The replays used simulated sensor data
  data: "[SharePoint](https://utexas.sharepoint.com/sites/ENGR-LonghornRacing/LHR%20Electric/Design/_VMS_/Autonomous/Test%20Data/2026-12-23-orin-cpp-stack)"
---
# Orin C++ stack against the Python stack, 2026-12-23

## Question

How much CPU time, power and delay do the C++ nodes save on Orion's computer,
jet-sone (Jetson AGX Orin 64 GB)? What does the zero-copy hand-off from each
sensor driver add to that?
([#381](https://github.com/LonghornRacingElectric/lhre/issues/381))

## Answer

- **The C++ nodes use about 60% less CPU time.** On autocross, the car-side
  stack takes 1.35 cores in C++ and 3.26 cores in Python at MAXN. At 30 W it
  takes 1.23 and 3.17 cores. The power of the module drops from 11.4 W to 7.2 W
  at MAXN, and from 9.6 W to 7.1 W at 30 W.
- **On autocross, a command uses a newer scan.** The median age of the scan
  behind a command is 202 ms in C++ and 407 ms in Python at MAXN, and 212 and
  373 ms at 30 W. The 95th percentile is 302 and 576 ms at MAXN, and 312 and
  571 ms at 30 W. On the skidpad, the two stacks are about equal.
- **The C++ fusion node keeps up, and the Python node does not.** With a shared
  memory segment of 32 MB, C++ took every image. Python took 52% of them at
  MAXN and 42% at 30 W on autocross, because its one thread is full. It also
  lost 12% to 23% of the cone maps.
- **The zero-copy hand-off saves about 3 ms for each image and 0.7 to 0.9 ms
  for each cloud**, compared with two processes. It also saves about 4 ms of
  CPU time for each image. That is 6% of one core at 15 images each second.
  Intra-process communication alone gives 0.5 ms for an image, because one
  process already avoids most of the cost.
- **Do not send images between processes with the default Fast DDS segment.**
  It is 0.5 MB and one image is 2.76 MB. The C++ fusion node then lost 2% to
  45% of the images in a replay, and 3% live.
- **OpenCV uses too many threads for these images.** With one OpenCV thread in
  each camera node, the C++ stack with the color classifier needs 1.5 cores and
  not 3.5 at MAXN. It loses no image. The power does not drop.

## What #381 asks, and what this covers

| Item of #381 | Covered | Notes |
| --- | --- | --- |
| Livox driver and C++ detector in one container, ZED wrapper and C++ fusion in another, with intra-process communication | Yes | `livox_ros_driver2` loads as a component. [`perception_components.launch.py`](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/ros2/src/lhr_perception/launch/perception_components.launch.py) starts both containers. No launch file starts them together with the rest of the car stack yet |
| Delay and CPU of each hand-off, with intra-process communication on and off | Yes | Live, with the real Mid-360 and the real ZED 2i, at MAXN and 30 W |
| The whole car-side stack, Python and C++, on the same recorded input: CPU of each node, scan-to-command delay and lost messages, at MAXN and 30 W | Yes | The recordings come from Gazebo, not from the real sensors. Each node had its own process, so these numbers do not include the zero-copy hand-off |
| Results and the steps to repeat them | Yes | This folder |

Not measured:

- The whole stack with live sensors, or with a recording of the real sensors.
- The whole stack with the drivers and the perception nodes in containers.
- The delay inside the sensors and the drivers, before the publication.
- The depth output of the ZED 2i, which was off.

## Live hand-offs

The Mid-360 published 10 clouds each second, and the ZED 2i published 15 left
images of 2.76 MB each second. Each row is the median of three captures of 30
s, with the range in parentheses. The delay is the time from the publication to
the start of the callback in the C++ node. The CPU time is that of the driver
and the node together, for each message. So it includes the work of the driver
and of the node, not only the hand-off.

| Edge | Path | Mode | Median delay, ms | 95th percentile, ms | Lost messages | CPU time, ms |
| --- | --- | --- | ---: | ---: | ---: | ---: |
| Mid-360 to detector | One process, intra-process on | MAXN | 0.41 (0.41 to 0.43) | 0.48 (0.47 to 0.48) | 0 of 900 | 19.8 (19.0 to 20.2) |
| Mid-360 to detector | One process, intra-process on | 30 W | 0.44 (0.23 to 0.49) | 0.49 (0.49 to 0.54) | 0 of 900 | 19.9 (19.2 to 19.9) |
| Mid-360 to detector | One process, intra-process off | MAXN | 0.78 (0.62 to 0.86) | 0.89 (0.86 to 0.90) | 0 of 900 | 20.7 (20.0 to 20.9) |
| Mid-360 to detector | One process, intra-process off | 30 W | 0.80 (0.59 to 0.81) | 0.85 (0.83 to 0.91) | 0 of 900 | 20.5 (20.5 to 20.6) |
| Mid-360 to detector | Two processes, 0.5 MB segment | MAXN | 1.43 (1.39 to 1.43) | 1.81 (1.45 to 1.86) | 7 of 900 | 20.6 (20.4 to 20.8) |
| Mid-360 to detector | Two processes, 0.5 MB segment | 30 W | 1.03 (1.03 to 1.04) | 1.41 (1.30 to 1.47) | 8 of 900 | 20.6 (20.4 to 21.1) |
| Mid-360 to detector | Two processes, 32 MB segment | MAXN | 1.30 (1.28 to 1.30) | 1.63 (1.38 to 1.65) | 0 of 900 | 20.6 (20.2 to 20.6) |
| Mid-360 to detector | Two processes, 32 MB segment | 30 W | 1.13 (1.12 to 1.20) | 1.47 (1.45 to 1.53) | 0 of 900 | 20.4 (20.2 to 20.7) |
| ZED 2i to fusion | One process, intra-process on | MAXN | 1.45 (1.45 to 1.48) | 1.71 (1.67 to 1.74) | 0 of 1,348 | 12.5 (12.2 to 12.6) |
| ZED 2i to fusion | One process, intra-process on | 30 W | 1.49 (1.48 to 1.49) | 1.58 (1.57 to 2.01) | 0 of 1,349 | 12.6 (12.6 to 12.7) |
| ZED 2i to fusion | One process, intra-process off | MAXN | 1.94 (1.93 to 1.95) | 3.42 (2.35 to 3.45) | 0 of 1,347 | 13.5 (13.4 to 13.6) |
| ZED 2i to fusion | One process, intra-process off | 30 W | 1.96 (1.95 to 2.12) | 3.57 (3.48 to 3.61) | 0 of 1,348 | 14.0 (13.8 to 14.1) |
| ZED 2i to fusion | Two processes, 0.5 MB segment | MAXN | 4.41 (4.37 to 4.43) | 4.72 (4.72 to 4.82) | 49 of 1,349 | 16.3 (16.3 to 17.5) |
| ZED 2i to fusion | Two processes, 0.5 MB segment | 30 W | 4.39 (4.39 to 4.46) | 4.79 (4.66 to 4.80) | 34 of 1,349 | 16.6 (16.3 to 17.1) |
| ZED 2i to fusion | Two processes, 32 MB segment | MAXN | 4.45 (4.43 to 4.46) | 4.83 (4.77 to 4.85) | 0 of 1,347 | 16.1 (16.0 to 16.3) |
| ZED 2i to fusion | Two processes, 32 MB segment | 30 W | 4.43 (4.41 to 4.44) | 4.81 (4.79 to 4.82) | 0 of 1,347 | 16.4 (16.3 to 16.5) |

- With the option `intra_process:=false`, a driver and a node in one process
  still do not use shared memory. Fast DDS gives the message to the subscriber
  directly. Only the two-process rows test the segment.
- The default shared memory segment of Fast DDS is 0.5 MB, and one image is
  2.76 MB. With that segment, two processes lose messages. With the 32 MB
  segment of
  [`shm_32mb.xml`](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/testing/2026-12-23-orin-cpp-stack/shm_32mb.xml)
  they lost none.

### Both sensors together

These captures ran both containers and both sensors at the same time, as on the
car.

| Edge | Path | Mode | Median delay, ms | 95th percentile, ms | Lost messages |
| --- | --- | --- | ---: | ---: | ---: |
| Mid-360 to detector | One process, intra-process on | MAXN | 0.30 (0.30 to 0.31) | 0.54 (0.54 to 0.57) | 0 of 901 |
| Mid-360 to detector | One process, intra-process on | 30 W | 0.34 (0.27 to 0.34) | 0.41 (0.40 to 0.53) | 0 of 900 |
| Mid-360 to detector | One process, intra-process off | MAXN | 0.64 (0.60 to 0.65) | 0.91 (0.83 to 0.93) | 0 of 900 |
| Mid-360 to detector | One process, intra-process off | 30 W | 0.71 (0.70 to 0.78) | 0.96 (0.75 to 1.02) | 0 of 900 |
| ZED 2i to fusion | One process, intra-process on | MAXN | 1.48 (1.47 to 1.50) | 1.88 (1.76 to 1.91) | 0 of 1,348 |
| ZED 2i to fusion | One process, intra-process on | 30 W | 1.53 (1.50 to 1.54) | 1.90 (1.70 to 2.01) | 0 of 1,349 |
| ZED 2i to fusion | One process, intra-process off | MAXN | 1.96 (1.94 to 2.01) | 2.28 (2.24 to 3.48) | 0 of 1,348 |
| ZED 2i to fusion | One process, intra-process off | 30 W | 1.94 (1.94 to 1.96) | 2.03 (2.02 to 2.27) | 0 of 1,349 |

## Whole stack on recorded input

Each replay sends the same recorded messages to the car-side nodes at their
recorded rate. `autocross_s1_r1` is 46.9 s long and `skidpad_r1` is 65.1 s
long. Each row is the median of three replays, with the range in parentheses.
These rows use the 32 MB segment.

| Mode | Recording | Nodes | Stack CPU, cores | Load, core GHz | Power, W | Median age, ms | 95th percentile, ms | Scans, % | Images, % | Other, % |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| MAXN | Autocross | Python | 3.26 | 5.0 | 11.4 | 407 (400 to 408) | 576 (558 to 599) | 99.6 (99.4 to 99.6) | 52 (52 to 53) | 95.1 |
| MAXN | Autocross | C++ | 1.35 | 1.7 | 7.2 | 202 (196 to 248) | 302 (296 to 318) | 100.0 (99.8 to 100.0) | 100 | 100.0 |
| MAXN | Skidpad | Python | 3.43 | 6.0 | 11.7 | 179 (159 to 229) | 2928 (2909 to 3028) | 99.7 (99.5 to 99.7) | 55 (54 to 55) | 95.4 |
| MAXN | Skidpad | C++ | 1.32 | 1.4 | 7.4 | 162 (135 to 192) | 2985 (2912 to 2992) | 100.0 | 100 | 100.0 |
| 30 W | Autocross | Python | 3.17 | 5.2 | 9.6 | 373 (367 to 438) | 571 (567 to 588) | 95.5 (95.5 to 99.6) | 42 (41 to 43) | 94.2 |
| 30 W | Autocross | C++ | 1.23 | 1.3 | 7.1 | 212 (190 to 271) | 312 (260 to 341) | 100.0 (99.1 to 100.0) | 100 | 100.0 |
| 30 W | Skidpad | Python | 3.28 | 5.2 | 9.8 | 184 (162 to 211) | 2962 (2961 to 2984) | 99.7 (90.3 to 99.8) | 43 (41 to 48) | 94.2 |
| 30 W | Skidpad | C++ | 1.27 | 1.3 | 7.1 | 219 (175 to 243) | 3019 (2925 to 3043) | 100.0 | 100 | 100.0 |

- **Stack CPU** is the CPU time of the car-side nodes.
- **Load** is the sum over all cores of load times clock, for the whole
  machine. It includes the player and the trace. The governor lowers the clock
  of a core that has little work. So a second of CPU time in a C++ replay is
  less work than a second in a Python replay, and Stack CPU alone hides part of
  the saving.
- **Age** is the time from the stamp of the scan to the drive command that used
  it. It does not include the delay of the LiDAR driver.
- **Images** is the share of the 30 Hz images that the fusion node took.
  **Other** is the same share for all other messages to all nodes.

The 95th-percentile age on the skidpad does not measure the computer. The
skidpad planner keeps its last layout when a new cone map does not fit. In the
six replays that we examined, it kept one layout for about 3.5 s, four times,
at the same places of the recording. The [12/5
campaign](../2026-12-05-orin-headroom/README.md) gives about 250 ms, because
its report counted the newest map and not the layout in use.
[#549](https://github.com/LonghornRacingElectric/lhre/pull/549) changed that.

### CPU time of each node

Mean cores, median of three replays, 32 MB segment. The skidpad replays give
the row of `skidpad_planner`, and the replays with the debug node give the row
of `camera_color_classifier`. The autocross replays give the other rows.

| Node | MAXN, Python | MAXN, C++ | 30 W, Python | 30 W, C++ |
| --- | ---: | ---: | ---: | ---: |
| `lidar_cone_detector` | 0.48 | 0.06 | 0.48 | 0.07 |
| `camera_lidar_fusion` | 1.04 | 0.99 | 1.04 | 0.85 |
| `camera_color_classifier` | 1.06 | 2.19 | 0.84 | 1.70 |
| `ekf_node` | 0.32 | 0.07 | 0.30 | 0.07 |
| `track_builder` | 0.46 | 0.05 | 0.42 | 0.05 |
| `skidpad_planner` | 0.57 | 0.06 | 0.56 | 0.06 |
| `pure_pursuit` | 0.19 | 0.04 | 0.18 | 0.04 |
| `mission_manager` | 0.18 | 0.04 | 0.17 | 0.04 |
| `safety_node` | 0.62 | 0.10 | 0.57 | 0.10 |

The C++ fusion node takes almost as much CPU time as the Python node, but it
does about twice the work: it handles every image, and Python handles about
half of them. OpenCV also uses more CPU time than it needs
([below](#color-classifier-and-the-opencv-threads)).

### Lost messages

With the 32 MB segment, over nine replays of each stack and mode:

| Subscriber and message | Python, MAXN | Python, 30 W | C++, both modes |
| --- | ---: | ---: | ---: |
| Fusion, images | 47% | 58% | 0% |
| Fusion, camera calibration | 47% | 58% | 0% |
| Fusion, cone maps | 12% | 23% | 0% |
| Fusion, transforms | 54% | 63% | 0% |

- The C++ nodes lost 9 of 805,421 other messages. All 9 were cone maps from the
  fusion node, in two replays.
- The Python fusion node runs on one thread, and that thread was busy for 91%
  to 95% of the time at MAXN. Its queues then fill, and a full queue loses
  messages. Each other Python node took more than 99% of its messages.

### Default segment of 0.5 MB

The same replays with the default segment of Fast DDS:

| Mode | Recording | Nodes | Stack CPU, cores | Median age, ms | 95th percentile, ms | Scans, % | Images, % | Other, % |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| MAXN | Autocross | Python | 3.27 | 404 (369 to 410) | 554 (510 to 568) | 99.6 (99.6 to 99.8) | 50 (49 to 50) | 95.4 |
| MAXN | Autocross | C++ | 1.25 | 186 (167 to 209) | 286 (268 to 309) | 100.0 (99.6 to 100.0) | 97 (78 to 98) | 100.0 |
| MAXN | Skidpad | Python | 3.44 | 206 (141 to 215) | 3006 (2991 to 3065) | 90.3 (87.2 to 99.8) | 64 (58 to 68) | 98.5 |
| MAXN | Skidpad | C++ | 1.33 | 183 (155 to 194) | 2944 (2933 to 2955) | 100.0 | 97 (96 to 98) | 100.0 |
| 30 W | Autocross | Python | 3.14 | 400 (375 to 412) | 599 (525 to 612) | 95.5 (95.3 to 96.8) | 39 (36 to 40) | 94.7 |
| 30 W | Autocross | C++ | 1.20 | 156 (148 to 312) | 218 (206 to 382) | 99.4 (96.1 to 99.8) | 92 (88 to 92) | 100.0 |
| 30 W | Skidpad | Python | 3.27 | 223 (178 to 226) | 3024 (2978 to 3026) | 100.0 (99.5 to 100.0) | 38 (37 to 43) | 94.5 |
| 30 W | Skidpad | C++ | 1.24 | 217 (151 to 242) | 2992 (2901 to 3017) | 100.0 | 85 (59 to 89) | 100.0 |

## Color classifier and the OpenCV threads

`camera_color_classifier` is a debug node and is off by default, so the tables
above leave it out. These autocross replays add it, with the 32 MB segment.

OpenCV divides each image over all cores, and that costs more CPU time than it
saves. The third column gives the OpenCV threads in the two camera nodes.

| Mode | Nodes | OpenCV threads | Stack CPU, cores | Fusion, cores | Classifier, cores | Load, core GHz | Power, W | Median age, ms | Images, % |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| MAXN | Python | All cores | 4.34 | 1.03 | 1.06 | 7.4 | 13.1 | 375 (319 to 399) | 51 (50 to 52) |
| MAXN | Python | One | 3.75 | 0.97 | 0.72 | 7.4 | 13.2 | 409 (346 to 435) | 49 (47 to 50) |
| MAXN | C++ | All cores | 3.52 | 0.93 | 2.19 | 3.2 | 8.2 | 192 (181 to 287) | 100 |
| MAXN | C++ | One | 1.51 | 0.51 | 0.70 | 2.5 | 8.6 | 274 (211 to 274) | 100 |
| 30 W | Python | All cores | 3.92 | 1.04 | 0.84 | 7.6 | 10.8 | 428 (393 to 464) | 40 (39 to 41) |
| 30 W | Python | One | 3.94 | 1.02 | 0.88 | 7.5 | 11.1 | 443 (384 to 475) | 35 (33 to 36) |
| 30 W | C++ | All cores | 2.74 | 0.74 | 1.70 | 3.3 | 8.2 | 240 (237 to 264) | 100 |
| 30 W | C++ | One | 1.51 | 0.45 | 0.74 | 2.5 | 8.7 | 181 (177 to 185) | 100 |

- With one thread, the C++ stack loses no image and its delay stays in the same
  range. So the camera nodes do not need the thread pool at 30 images each
  second.
- With all cores, the C++ classifier takes about twice the CPU time of the
  Python classifier. The C++ nodes use JetPack's OpenCV 4.8 and the Python
  nodes use Ubuntu's 4.6, so this compares two OpenCV builds and not only two
  nodes. The [classifier
  notes](../../ros2/src/lhr_camera_color_classifier/README.md) have the time of
  single calls.
- One thread does not save power. The work runs on fewer cores at a higher
  clock. It leaves more free cores, which matters most at 30 W.
- The variable `OPENCV_FOR_THREADS_NUM` had no effect here. A node must call
  `cv::setNumThreads`, which changes its whole process.

## Scans that the detector skipped

The C++ detector processed at least 99% of the scans in all but 4 of the 42
replays. In those 4, it skipped 18, 18, 18 and 60 of 467 scans. The scans did
arrive. The detector skipped them because of the time of its timer:

- The detector looks for a new scan every 100 ms, and the LiDAR also sends one
  every 100 ms. So the time from a scan to the next look stays almost the same
  for a whole replay. It depends only on the start of the node.
- In those 4 replays, the look came about 20 to 30 ms after the scan. The pose
  for a scan arrives at about the same time. In the recording, 18 scans also
  come 20 ms late.
- If the pose is not there yet, the scan waits for the next look. By then the
  next scan can be ready, and the detector uses only the newest scan.

All 4 replays used the default segment. That is probably chance, because the
start time of the node sets the timer. We did not test it.

The Python detector works in the same way. A detector that starts on the
arrival of the pose would not have this problem. The effect on the car depends
on the start time of the node, so it may change from one start to the next.

## Method

- **Code:**
  [`6f6992c2`](https://github.com/LonghornRacingElectric/lhre/commit/6f6992c2ee6114d3bdb2683a680560bca32e9c90),
  a `RelWithDebInfo` build (`-O2`), for every number on this page. Its files
  are the same as those of
  [`c3b4911e`](https://github.com/LonghornRacingElectric/lhre/commit/c3b4911e)
  on `main`, the merge of the last C++ node.
- **Machine:** jet-sone alone, with stock clocks. MAXN has 12 cores and 30 W
  has 8 cores. We rebooted it into each mode, and checked the mode with
  `nvpmodel -q --verbose`. The MAXN captures with both sensors and the MAXN
  replays with one OpenCV thread come from a second MAXN session, after the 30
  W session. `MODE-before.txt` and `MODE-after.txt` hold `jetperf status` for
  each part.
- **Live hand-offs:** the real Mid-360 on Ethernet, and the real ZED 2i on USB
  with depth off. Both stood still on the bench. The [bench
  session](../2026-12-06-bench-session/README.md) connected the Mid-360 through
  the switch. We worked remotely and did not check the cables again.
- **Replays:** the Gazebo recordings of the [12/5
  campaign](../2026-12-05-orin-headroom/README.md#data), so the sensor data is
  simulated. The SHA-256 digests of the two `bag_0.mcap` files are:
    - `autocross_s1_r1`:
      `95824769361704faf786b44cdcae692c8982f788041d6b0b6dbc06fc72db8857`
    - `skidpad_r1`:
      `ac0965712cec15cf46383b83d9b1ebf0cba7213372ca2f40f8c150a701cea4ca`
- **Order:** each pair replays Python and then C++. The two segment sizes and
  the two recordings alternate, and three rounds follow each other.
- **Message counts:** an LTTng trace records each publication and each message
  that a node takes, with the time of its publication. It works in the same way
  for Python and C++. The count starts 3 s after the first message, because a
  Python node found the player only after 0.8 to 1.4 s.
- **Checks:** `whole_stack.py` stops if a run used the wrong node, if the
  player sent different counts, or if a node died during a replay.
- **Spread:** in each group of three replays, the CPU time of the stack stays
  within 11% and the power within 5%. The age varies much more, up to a factor
  of 2, because it depends on when the timers of the nodes start.
- **Heat:** the highest junction temperature was 50.5 °C, so the module did not
  throttle.
- **Player:** in 9 of the 84 replays, the player itself stopped once for about
  330 ms, in Python and in C++ replays. The detector then skipped up to 4
  scans. We kept these replays.
- **Livox driver:** its container ends with signal 11 at each stop, also when
  the detector runs in another process. The captures end before the stop.

## Repeat the campaign

1. Build the commit under test on jet-sone with `ros2/scripts/build.sh`. Use a
   commit from before
   [#382](https://github.com/LonghornRacingElectric/lhre/issues/382), because
   the scripts pass the `*_impl` arguments that it removed.
2. Check that no teammate uses jet-sone.
3. Set the power mode, reboot, and check it with `nvpmodel -q --verbose`. See
   the [power-mode
   notes](../2026-12-02-jetson-orin-benchmark/README.md#power-modes).
4. Connect the Mid-360 and the ZED 2i as in the [bench
   session](../2026-12-06-bench-session/README.md).
5. Run the live hand-offs, then the replays. `RUNS` is the folder with the two
   recordings, each with its `bag/` and `args.txt`.

    ```sh
    cd autonomy/testing/2026-12-23-orin-cpp-stack
    export ROOT=<the checkout> RUNS=<the recordings> OUT=<a new folder>
    ./edges.sh MAXN "$OUT/edges"
    ./stack.sh MAXN "$OUT/stack"
    CLASSIFIER=true BAGS=autocross_s1_r1 ./stack.sh MAXN "$OUT/classifier"
    ```

6. Make the reports. `takes.py` and `handoff.py` need the system Python with
   `python3-bt2`.

    ```sh
    /usr/bin/python3 handoff.py handoffs.csv "$OUT"/edges/*-r[0-9]
    for pair in "$OUT"/{stack,classifier}/*-r[0-9]; do
        /usr/bin/python3 takes.py "$pair.takes.csv" "$pair.trace" "$pair"/*-{python,cpp}
    done
    python3 summary.py results.csv "$OUT/stack" "$OUT/classifier"
    ```

7. Repeat steps 3 to 6 with `30W`.
8. Set MAXN again and reboot.

One mode takes about 75 minutes. `REPEATS`, `SEGMENTS`, `BAGS`, `EDGES` and
`PATHS` select a part of the campaign.

For the OpenCV test, build
[`opencv_one_thread.cpp`](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/testing/2026-12-23-orin-cpp-stack/opencv_one_thread.cpp).
Its header has the commands.

## Files

- `results.csv`: one row for each replay. `summary.py` prints its medians.
- `handoffs.csv`: one row for each edge of each live capture.
- `opencv_one_thread.cpp`: the library for the OpenCV test.
- `test_reports.py`: tests of the reports with small traces. CI runs them.

The raw data is about 0.7 GB: traces, process samples, `tegrastats` logs,
launch logs and the state of the machine before and after each part. It is not
in git. It is packed on [SharePoint](https://utexas.sharepoint.com/sites/ENGR-LonghornRacing/LHR%20Electric/Design/_VMS_/Autonomous/Test%20Data/2026-12-23-orin-cpp-stack), and its
`README.txt` tells you how to unpack and check it. The folder `discarded/` holds two sets of OpenCV replays that did not
test one thread correctly, with the reason in each name.
