# Running the stack in Docker

The container runs Ubuntu 24.04, ROS 2 Jazzy and Gazebo Harmonic. On macOS
you watch runs in Foxglove on the Mac ([below](#foxglove-which-needs-no-desktop)),
and the container's noVNC desktop is only for the Gazebo GUI. It runs
headless with NVIDIA rendering on the [HIL host](#headless-gpu-runs-on-hil).
For native Ubuntu 24.04, see [GETTING-STARTED](../GETTING-STARTED.md).

## One-time setup

Already running Docker Desktop or OrbStack? Skip to `docker compose up`: the
`colima` lines below are only for setting up a daemon you don't have.

```bash
brew install colima docker docker-compose
# let docker find the compose plugin:
mkdir -p ~/.docker && cat > ~/.docker/config.json <<'EOF'
{ "cliPluginsExtraDirs": ["/opt/homebrew/lib/docker/cli-plugins"] }
EOF
colima start --cpu 6 --memory 8 --disk 60
cd autonomy/ros2/docker
docker compose up -d --build
```

## Daily use

- Desktop in browser: **http://localhost:6080/vnc.html?autoconnect=true&resize=scale**
- Shell into the container: `docker exec -it -u ubuntu lhr-autonomy bash`
- The repo is bind-mounted at `~/autonomy` inside the container, so edit on the
  Mac with your normal editor and build/run inside the container:

```bash
cd ~/autonomy/ros2
./scripts/build.sh
./scripts/run_demo.sh foxglove:=true                   # kinematic demo
./scripts/run_gazebo_demo.sh track_style:=oval perception:=lidar
```

Both serve Foxglove on `ws://localhost:8765`, which the Mac reaches through
the published port. The Gazebo demo also opens the Gazebo GUI, which needs the
noVNC desktop: run it from a terminal opened inside that desktop, where
`DISPLAY` is already set, or pass `gui:=false`.

## Foxglove, which needs no desktop

Foxglove runs on the **Mac**, not in the container, so it needs neither noVNC
nor software OpenGL. That makes it the cheapest way to look at a run here, and
the only viewer that renders at native speed.

Once per Mac, import `foxglove/lhr_master.json` into Foxglove and save the
layout. It sets **Scene → Mesh up-axis → Z-up** for Orion's CAD. Copy the
`layoutId` from the layout's share link and create `foxglove.local.env`
beside `foxglove.sh`:

```bash
FOXGLOVE_LAYOUT_ID=your_saved_layout_id
```

This file is gitignored because the ID belongs to your Foxglove account.
An exported `FOXGLOVE_LAYOUT_ID` overrides it for a single run. The launcher
requires a saved layout so it cannot silently restore an older Y-up scene.

From the Mac, one command. It starts the container if it is stopped, builds,
opens Foxglove with that saved layout and the localhost connection,
and launches with the bridge on, running until Ctrl-C rather than ending at
the first completed lap (it defaults to `enable_metrics:=false` and
`keep_lapping:=true`, see
[lhr_demo](../src/lhr_demo/README.md#running-until-you-stop-it)). Extra
arguments go to the launch file:

```bash
cd autonomy/ros2/docker
./foxglove.sh                        # kinematic demo, lidar on
./foxglove.sh v_max:=12.0 seed:=7
```

Foxglove opens automatically at `ws://localhost:8765`; it retries while the
bridge starts. Port 8765 is published by `compose.yaml`, so there is no
container address to look up or mesh orientation to change each run. After
updating the repository layout, import and save it again (update the local
ID if the import creates a new layout).

To run the ROS stack by hand (without opening Foxglove automatically):

```bash
docker exec -it -u ubuntu lhr-autonomy bash
cd ~/autonomy/ros2 && ./scripts/build.sh
./scripts/run_demo.sh foxglove:=true lidar:=true
```

`build.sh` is not optional, which is why the script always runs it: it is what
installs `lhr_vehicle`'s mesh into `share/`, and that is what makes the car's
`package://` URI resolve. Skipping it gives a broken-asset error rather than
an older car.

After a reboot: `colima start && docker start lhr-autonomy`. If the
`Dockerfile` or `compose.yaml` changed since the image was built (e.g. after a
pull), `docker start` resumes the stale image, so run `docker compose up -d
--build` from this directory instead.

## Notes

- `ros2/build`, `ros2/install`, `ros2/log` are created by the container and are
  Linux-only artifacts; delete them if you ever switch this checkout to native Ubuntu.
- They are also bind-mounted, so they outlive the container. After recreating it
  the first build can fail with `[Errno 17] File exists` on a
  `resource_index/packages` symlink, because `--symlink-install` is pointing an
  existing link at a tree the old container made. `rm -rf build install log` and
  build again. Leave `ros2/data` alone, which is where bags and metrics live.
- Gazebo renders on CPU (llvmpipe), so expect 0.7-0.8x real-time factor. Fine for
  development; use a native Ubuntu box for anything performance-sensitive.
- The image layers compatible scipy and OpenCV wheels over the base image's
  pip NumPy. Apt's NumPy-1-built extensions cannot use the shadowing NumPy 2.x.
  OpenCV supplies the camera color classifier; rebuild with
  `docker compose up -d --build` after pulling this dependency change.

The container also mounts the repository read-only at `/opt/lhr`. The
`lhr_vehicle` build reads the car files and the loader from `/opt/lhr/vehicle/`
([lhr_vehicle](../src/lhr_vehicle/README.md)), and the optional
[BobSim plant](../src/lhr_sim_bobsim/README.md) reads BobSim from it.
Initialize the BobSim submodule before selecting `plant:=bobsim`. Recreate
an existing container to pick up these mounts. BobSim needs pandas alongside
the image's existing NumPy, SciPy and PyYAML runtime dependencies.

The image includes `fmpy==0.3.32` for the full-vehicle FMU plant, which the
gate and fault runners' stack selects.
Rebuild the image after taking that dependency change. Build the native
artifact with the simulation image, as described in the
[FMU plant README](../src/lhr_sim_fmu/README.md); OpenModelica is not needed
in the ROS runtime.

## Headless GPU runs on HIL

Use the HIL operator account with Docker access and coordinate GPU time
before starting a campaign. Use a fresh checkout at the intended revision
and a separate results directory. Initialize the pinned BobSim checkout
and stage the matching x86-64 FMU and `provenance.json` in
`simulation/out/fmu/`: every gate and fault run uses the FMU plant.

The #204 preflight built all 16 ROS packages with the Jazzy container and
verified NVIDIA OpenGL 4.5 on the Quadro M4000. To verify the GPU and open
an isolated session on HIL, set `checkout` and `results` to absolute paths:

```bash
image=$(docker image inspect lhr-autonomy-dev --format '{{.Id}}')
docker run --rm --gpus all --network none \
  -e NVIDIA_DRIVER_CAPABILITIES=graphics,utility \
  --entrypoint nvidia-smi "$image" -L
git -C "$checkout" rev-parse HEAD
docker run --rm --init -it --gpus all --network none \
  -e NVIDIA_DRIVER_CAPABILITIES=graphics,utility,compute \
  -e OPENBLAS_NUM_THREADS=1 -e OMP_NUM_THREADS=1 \
  -v "$checkout:/opt/lhr" -v "$results:/results" \
  -w /opt/lhr/autonomy/ros2 --entrypoint /bin/bash "$image"
```

Inside the container:

```bash
source /opt/ros/jazzy/setup.bash
colcon build --symlink-install --parallel-workers 4
source install/setup.bash
export GZ_SIM_RESOURCE_PATH="$PWD/src/lhr_gazebo/models"
timeout -s INT -k 4s 12s gz sim -s -r --headless-rendering \
  src/lhr_gazebo/worlds/autocross_seed1.sdf >/results/renderer.log 2>&1
grep -E 'GL_(VENDOR|RENDERER|VERSION)' "$HOME/.gz/rendering/ogre2.log"
```

The short renderer probe is expected to time out. The renderer log should
identify the NVIDIA GPU. Start longer runs in a persistent terminal session.
Use a dedicated container because both runners stop Gazebo and ROS
processes between trials.

### Sim v2 acceptance

Run acceptance from the committed tools in the session above, with the
checkout at the revision under test. Record `git -C "$checkout" rev-parse
HEAD` with the results. Every run reads its stack from
[`stack.args`](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/testing/tools/gate/stack.args):
`plant:=fmu`, stereo fusion, Mid-360, EKF and safety at the default 0.3 s
LiDAR timeout. The container runs with no network, so prepare the checkout
on the host first: BobSim at its pin with its submodules and the FMU artifact
built by `make -C simulation fmu`, as
[what a gated run needs](../../testing/tools/gate/README.md#what-a-gated-run-needs)
lists. The image already has fmpy.

The fault runner's defaults are the Sim v2 fault matrix, 77 runs. Leave
`EXTRA` unset: any setting of its own makes the campaign diagnostic, and
its summary cannot pass.

```bash
OUT=/results/faults ../testing/tools/fault_injection/run_faults.sh
```

It exits nonzero unless every planned row passes, and `/results/faults`
then holds `expected.txt`, `results.csv`, `summary.md` and the bags. The
driving gate's 35 rows are two runner campaigns, each with its own `OUT`
under `/results`; the [Sim v2 gate](../../testing/tools/gate/README.md#the-sim-v2-gate)
gives both commands. See the
[fault tool](../../testing/tools/fault_injection/README.md) for the scoring
rules, and archive the outputs according to the
[test-data policy](../../testing/README.md).

### Parallel and unattended runs

One run uses about seven cores, and the FMU holds one of them at 100%, so a
single campaign leaves HIL mostly idle. Run at most four containers at once.
The [final acceptance](../../testing/2026-11-30-sim-v2-final/README.md) ran
four at 0.050 to 0.071 times real time each, with HIL at a load average of
about 48 on its 48 threads. Six at once, in the
[first campaign](../../testing/2026-11-30-sim-v2-gate/README.md), drove the
load average to 81 to 107. Run nothing that joins the ROS graph while
campaigns run; see the gate tools' isolation rule.
Give each concurrent run its own container: both runners pkill every
`gz sim` they can see, and a container is its own PID namespace. Give each
one its own ROS domain and Gazebo partition as well:

```bash
i=1   # 1 to 4
docker run -d --name "sv2-$i" --gpus all -e NVIDIA_DRIVER_CAPABILITIES=all \
  --shm-size 2g --network none -e ROS_DOMAIN_ID=$((60 + i)) \
  -e GZ_PARTITION="sv2-$i" -e GZ_IP=127.0.0.1 \
  -e ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST \
  -v "$checkout/autonomy:/home/ubuntu/autonomy" -v "$checkout:/opt/lhr:ro" \
  lhr-autonomy-dev
```

Build once, in one container, before starting the others; they share
`autonomy/ros2/install`. Start each campaign with `docker exec -d` so an SSH
drop does not stop it, and write `OUT` under `/home/ubuntu/autonomy/ros2/data`
(the read-only `/opt/lhr` mount keeps the rest of the checkout as tested).
Use a full clone for `$checkout`, or clone BobSim standalone into
`simulation/bobsim`: a submodule in a Git worktree keeps its Git directory
outside the mount, and the FMU loader then cannot read the BobSim commit.
How to split the matrix so each run keeps its unsharded arguments, and how
to score the shards as one campaign, is in the
[Sim v2 gate](../../testing/tools/gate/README.md#the-sim-v2-gate).
