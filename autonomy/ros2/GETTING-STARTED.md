# Getting Started

Goal: fresh machine to a simulated car lapping in Foxglove, in about 30 minutes.

## Supported platform

**Ubuntu 24.04, native install only.** ROS 2 Jazzy + Gazebo Harmonic.

No WSL. We tried it, hit graphics and stability issues, and dropped it. No native macOS, no other distros. If you only have a Windows machine, dual-boot or use a team machine.

On a Mac (Apple Silicon or Intel), use the Docker setup instead: see [docker/README.md](docker/README.md). Full stack including the Gazebo demo works, at ~0.7–0.8x real time.

## 1. Get the code

```bash
git clone https://github.com/LonghornRacingElectric/lhre.git
cd lhre/autonomy/ros2
```

## 2. Install ROS 2 Jazzy

```bash
# Prerequisites + ROS apt source
sudo apt update && sudo apt install -y software-properties-common curl
sudo curl -sSL https://raw.githubusercontent.com/ros/rosdistro/master/ros.key \
  -o /usr/share/keyrings/ros-archive-keyring.gpg
echo "deb [arch=$(dpkg --print-architecture) signed-by=/usr/share/keyrings/ros-archive-keyring.gpg] \
  http://packages.ros.org/ros2/ubuntu $(. /etc/os-release && echo $UBUNTU_CODENAME) main" \
  | sudo tee /etc/apt/sources.list.d/ros2.list > /dev/null
sudo apt update

# ROS 2 + build tools
sudo apt install -y ros-jazzy-desktop ros-jazzy-ackermann-msgs ros-jazzy-tf2-ros \
  python3-colcon-common-extensions

# Gazebo Harmonic
sudo apt install -y ros-jazzy-ros-gz

# Optional: signal plotting
sudo apt install -y ros-jazzy-plotjuggler-ros

# Foxglove bridge: how the Foxglove viewer connects to a run (foxglove:=true)
sudo apt install -y ros-jazzy-foxglove-bridge
```

Then install each package's own dependencies (scipy, `foxglove_bridge` and the rest) from its `package.xml`, the same way CI does, so a dependency a package adds reaches you without this guide changing:

```bash
sudo apt install -y python3-rosdep
sudo rosdep init    # once per machine; "already initialized" is fine
rosdep update
rosdep install --from-paths src --ignore-src -y --rosdistro jazzy
```

## 3. Build

```bash
./scripts/build.sh
```

## 4. Install Foxglove

Foxglove is the stack's only viewer. Install the desktop app, sign in with your utexas.edu email (Foxglove's Academic plan is free with it, with no limit on users), and import the team's master layout, `foxglove/lhr_master.json`. The steps are in [Viewing a run](foxglove/README.md#viewing-a-run).

## 5. Run the demo

```bash
# Full autonomy stack (kinematic sim), serving Foxglove on ws://localhost:8765
./scripts/run_demo.sh foxglove:=true enable_metrics:=false keep_lapping:=true
```

In Foxglove, click **Open connection**, select **Foxglove WebSocket**, enter `ws://localhost:8765`, then select the master layout, `lhr_master.json`. The kinematic demo feeds its Drive and Perception tabs. Panels for sources that only Gazebo has, such as the camera images, stay empty here ([details](foxglove/README.md#the-kinematic-demo)).

These two arguments keep the car lapping until you press Ctrl-C, which gives you time to connect. Without `keep_lapping:=true`, the car stops after one lap. Without `enable_metrics:=false`, metrics ends the run on the first lap, writes its row to `data/metrics.csv`, and its exit stops the rest of the launch. That is the run ending, not a crash.

## You are done when

Foxglove's Drive tab shows the car driving itself along the cones, lap after lap, and the Perception tab shows the cones it detects. That is the whole pipeline working: track generation, simulated perception, path building, control, mission management.

If you see that, your setup is correct.

## Next steps

1. **Gazebo physics demo**, same upper stack but real physics and LiDAR perception. It opens the Gazebo window and serves Foxglove on the same port (`gui:=false` for no window); the same master layout shows it:
   ```bash
   ./scripts/run_gazebo_demo.sh track_style:=oval perception:=lidar
   ```
2. **Read the [reference README](README.md)**: packages, data flow, topics, parameters.
3. **Pick a lane**: see the [lane map](../README.md) and talk to the autonomy lead.
   Lane ownership, the live plan, and hardware decisions live in Notion
   (VMS / Autonomous) — if you don't have access yet, ask the lead for an invite.
