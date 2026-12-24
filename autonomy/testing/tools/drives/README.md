# Tools for labelled drives

A labelled drive is a short recording of Orion with the true cones beside
it. It has the topics of the real sensors in a ROS 2 bag, a label for each
cone in each image, and the place of each cone. Use it to score the
perception code against the truth and to compare lights.

The first drives come from a game. The
[BeamNG drive recorder](../../../../simulation/beamng/drives/README.md)
records them in BeamNG.tech and has the list of
[differences from the real sensors](../../../../simulation/beamng/drives/README.md#differences-from-the-real-sensors).
The recorder has the GPL-3.0 licence and uses the files here. The files here
have the MIT licence and never import the recorder
([ADR-040](../../../../docs/architecture/040-gpl-beamng-folder.md)).

Drives never go in git. The first eight are on SharePoint, in
`LHR Electric/Design/_VMS_/Autonomous/Test Data/2026-12-23-beamng-drives`.
Put a new set beside them, as the [testing README](../../README.md) describes
for recordings.

| File | What it does |
| ---- | ------------ |
| `ros_bag.py` | Writes and reads ROS 2 bags (MCAP) with NumPy and no ROS |
| `labels.py` | Writes, reads and checks the label files |
| `drive_data.py` | Reads the transforms, points and images of a drive |
| `check.py` | Proves that the images, the points and the labels agree |
| `score.py` | Scores the color classifier and the cones of the nodes |
| `replay.launch.py` | Plays a drive through the real perception nodes |

## Install

The scripts need Python 3.12, NumPy, OpenCV and `zstandard`. They do not
need ROS, except [`score.py colors`](#score-the-color-classifier).
With [uv](https://docs.astral.sh/uv/), start each command with:

```bash
uv run --no-project --with numpy --with opencv-python-headless --with zstandard python score.py ...
```

## What a drive has

```text
<drive>/bag/metadata.yaml   the ROS 2 bag
<drive>/bag/bag_0.mcap
<drive>/labels.jsonl        one line for each image
<drive>/cones.json          every cone of the course in the map frame
<drive>/drive.json          the scenario, the light and how it was recorded
```

The bag has these topics. The stamps count from 2027-01-01 00:00 UTC.

| Topic | Rate | What it is |
| ----- | ---- | ---------- |
| `/lhr/sensor/zed2i/{left,right}/image_rect` | 25 Hz | 1280 x 720 `bgra8`, both sides with one stamp |
| `/lhr/sensor/zed2i/{left,right}/camera_info` | 25 Hz | The calibration of the image with the same stamp |
| `/lhr/lidar/points` | 10 Hz | Mid-360 cloud with the fields of `livox_ros_driver2` and a time for each point |
| `/livox/imu` | 200 Hz | The Mid-360's IMU in `livox_frame`, force in g |
| `/lhr/imu/data` | 100 Hz | The car's IMU in `imu`, force in m/s² |
| `/lhr/sensor/wheel_speeds` | 50 Hz | FL, FR, RL and RR in rad/s |
| `/lhr/vehicle/odom`, `/lhr/vehicle/odom_truth` | 50 Hz | The true pose of `base_link` in `map`, without noise |
| `/lhr/sim/body_pose` | 50 Hz | The true pose of the body with roll, pitch and heave |
| `/tf`, `/tf_static` | 50 Hz, once | `map` to `base_link` to `body`, and the sensor mounts |

`base_link` does not roll or pitch, as in the rest of the stack. The sensors
are on the body, so use `body` for the exact place of a sensor.

### Labels

Each line of `labels.jsonl` is a JSON object for one image:

| Key | Meaning |
| --- | ------- |
| `stamp_ns`, `topic` | The header stamp of the image and its topic |
| `sun_bearing_deg` | The sun from the camera's view direction. 0 is ahead, 90 is left, 180 is behind |
| `sun_elevation_deg` | The sun above the horizon |
| `cones` | The cones that at least one pixel of the image shows, up to 40 m |

Each cone has:

| Key | Meaning |
| --- | ------- |
| `id` | The same number in all images and in `cones.json` |
| `class` | `blue`, `yellow`, `orange_small` or `orange_large` |
| `box` | `[x, y, width, height]` in pixels, around the visible pixels only |
| `visible_px` | How many pixels show the cone |
| `distance_m` | From the camera to the middle of the cone |
| `occlusion` | The part of the cone that something else hides, from 0 to 1 |
| `truncated` | `true` when the edge of the image cuts the cone |

`cones.json` has the `id`, the `class` and `x`, `y`, `z` of the centre of
each base in m, in the `map` frame.

## Check a drive

Run this on each new drive before you use it:

```bash
python check.py <drive> --pictures <folder>
```

It projects the true cones into the left image with the transforms of the
bag. It compares them with the label boxes. It also places each LiDAR point
at its own time and measures the distance to the side of the nearest cone.
It prints:

- `box_error_px_body`: the largest edge error of each whole cone to 15 m.
  A median below 1 px is good. Far cones can have 4 px, because the 10 mm
  high base is thinner than a pixel there.
- `box_error_px_base_link`: the same with `base_link` in place of `body`.
  This is the error of code that ignores the roll and pitch of the car.
- `lidar_to_cone_mm_deskewed`: the standard deviation (`sd`) must be close
  to the range noise of the LiDAR, 20 mm.
- `lidar_to_cone_mm_one_pose`: the same with one pose for each cloud. It
  shows how much a cloud smears without deskew.

`--pictures` draws the boxes and the points on some frames, on the frame
with the largest error, and on close-ups of 12 cones. Look at them at full
size. Numbers alone do not show every fault.

## Score the color classifier

This part runs the C++ classifier of the car, so it needs a computer with the
[workspace built](../../../ros2/GETTING-STARTED.md). Source the workspace first:

```bash
source ../../../ros2/install/setup.bash
python3 score.py colors <drive>... [--every 5]
```

It calls the core in
[`cone_color.cpp`](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/ros2/src/lhr_perception_common/src/cone_color.cpp)
with its default thresholds on the left images. A region belongs to a cone
when more than half of it is in the box of the cone. The color with the most
pixels is the answer for that cone. The table shows right and wrong answers
in percent by color, distance and light. The rest had no region.

A region that runs from the cone into a shadow or into the grass is not on
the cone, so it counts as no region.

The score leaves out cones with fewer than 25 visible pixels, which is the
smallest region of the classifier. It also leaves out cones that are more
than half hidden. The last column counts regions that are on no cone.

## Score the nodes

Play a drive on a computer with the workspace built:

```bash
ros2 launch ./replay.launch.py drive:=<drive> out:=<new folder>
```

It starts the LiDAR cone detector, the color classifier and the fusion node
from `gazebo_demo.launch.py` with the arguments of the
[gate](../gate/README.md), so they have the default implementations. Then
score the bag that it recorded:

```bash
python score.py cones <drive> <new folder>
```

For each output topic it prints the distance from each found cone to its
true cone and the recall within 10 m ahead of the car. It splits the false
cones at 3 m from the nearest true cone, because walls and barriers beside
the paddock also look like cones to the detector. It also counts the names
that the last map gives to the cones that the camera saw from less than
15 m.

## Tests

[`test_labelled_drives.py`](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/ros2/src/lhr_gazebo/test/test_labelled_drives.py)
runs in `colcon test`. It makes its own small drives. It compares
`ros_bag.py` with `rosbag2_py` in both directions, for every message type
and field.
