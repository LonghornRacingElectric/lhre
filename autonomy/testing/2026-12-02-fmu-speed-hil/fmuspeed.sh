#!/usr/bin/env bash
# FMU gate speed: one gate run (autocross seed 1, the gate stack) per setting,
# all in one container, on a scratch worktree of COMMIT:
#   base     Gazebo paced at real_time_factor 1.0, CVODE tolerance 1e-6 (as shipped)
#   rtf0     Gazebo unpaced (real_time_factor 0 in the worlds)
#   tol5     tolerance 1e-5 (#364's value)
#   both     rtf0 + tol5
#   base2    as shipped again, as a drift check
# The settings are edits to the scratch worktree only (the world SDFs and
# lhr_sim_fmu/plant.py); git puts them back on any exit. lhr_sim_fmu's
# timing_report records every FMU step of each run beside the scored gate.
# Then: python3 fmuspeed_report.py $WT/autonomy/ros2/data/fmuspeed [--csv]
#
# Defaults are hil's (12/2): a clone with COMMIT, a BobSim checkout at its
# pin, an FMU artifact built from that pin, the autonomy dev image with fmpy.
# Run detached; progress in $LOG:
#   setsid nohup ./fmuspeed.sh > /dev/null 2>&1 < /dev/null &
set -o pipefail
REPO=${REPO:-$HOME/lhre-bench}
COMMIT=${COMMIT:-1bda4219}
BOBSIM_SRC=${BOBSIM_SRC:-$HOME/v2-final/simulation/bobsim}
FMU_DIR=${FMU_DIR:-$HOME/fmu-artifacts/2026-11-29-335}
IMAGE=${IMAGE:-lhr-autonomy-dev}
WT=${WT:-$HOME/fmuspeed}
LOG=${LOG:-$HOME/fmuspeed.log}
C=fmuspeed; DOM=77
D=/home/ubuntu/autonomy/ros2/data/fmuspeed
H=$WT/autonomy/ros2/data/fmuspeed
say() { echo "$(date -Is) $*" | tee -a "$LOG"; }

# run_gate.sh's cleanup kills every gz sim it can see, so never share the box.
if pgrep -af '[g]z sim|[r]os2 launch|[r]un_gate|[r]un_faults'; then say "busy, not starting"; exit 1; fi
cd "$REPO" || exit 1
[ -d "$WT" ] || git worktree add -q --detach "$WT" "$COMMIT"
cd "$WT" && git checkout -q --detach -f "$COMMIT"
if [ ! -d simulation/bobsim/.git ]; then
    git submodule deinit -f simulation/bobsim > /dev/null 2>&1 || true
    rm -rf simulation/bobsim && cp -a "$BOBSIM_SRC" simulation/bobsim
fi
mkdir -p simulation/out/fmu
cp "$FMU_DIR/OrionFMI.fmu" "$FMU_DIR/provenance.json" simulation/out/fmu/
say "worktree $(git log -1 --format=%h) bobsim $(git -C simulation/bobsim rev-parse --short=8 HEAD) fmu $(sha256sum simulation/out/fmu/OrionFMI.fmu | cut -c1-12)"

docker rm -f $C > /dev/null 2>&1
docker run -d --name $C --gpus all -e NVIDIA_DRIVER_CAPABILITIES=all --shm-size 2g --network none \
    -e ROS_DOMAIN_ID=$DOM -e GZ_PARTITION=$C -e ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST \
    -v "$WT/autonomy":/home/ubuntu/autonomy -v "$WT":/opt/lhr:ro "$IMAGE" > /dev/null
sleep 3
docker exec -u ubuntu $C bash -lc 'cd ~/autonomy/ros2 && ./scripts/build.sh > /tmp/build.log 2>&1' \
    || { say "BUILD FAILED"; docker exec $C tail -30 /tmp/build.log | tee -a "$LOG"; exit 1; }
# --symlink-install: the plant must load from the source tree, or the
# tolerance edit below would not reach it.
say "built; plant module: $(docker exec -u ubuntu $C bash -lc 'cd ~/autonomy/ros2 && source scripts/_ros_env.sh && source install/setup.bash && python3 -c "import lhr_sim_fmu.plant as p, os; print(os.path.realpath(p.__file__))"')"

PLANT=$WT/autonomy/ros2/src/lhr_sim_fmu/lhr_sim_fmu/plant.py
WORLDS=$WT/autonomy/ros2/src/lhr_gazebo/worlds
# The worktree outlives this script, so a failed or killed run must not leave
# the next one (stock runs included) on an edited setting.
restore() {
    git -C "$WT" checkout -q -- autonomy/ros2/src/lhr_gazebo/worlds \
        autonomy/ros2/src/lhr_sim_fmu/lhr_sim_fmu/plant.py
    docker rm -f $C > /dev/null 2>&1
}
trap restore EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
set_cfg() {  # $1 real_time_factor, $2 tolerance
    sed -i "s#<real_time_factor>[0-9.]*</real_time_factor>#<real_time_factor>$1</real_time_factor>#" "$WORLDS"/*.sdf
    sed -i "s/tolerance=1e-[0-9]/tolerance=$2/" "$PLANT"
}
run_cfg() {  # $1 name, $2 real_time_factor, $3 tolerance
    set_cfg "$2" "$3"
    say "start $1: $(grep -o 'tolerance=1e-[0-9]' "$PLANT") $(grep -o '<real_time_factor>[^<]*' "$WORLDS/autocross_seed1.sdf" | sed 's/<//')"
    # set -m: a background job in a non-interactive shell ignores SIGINT,
    # and timing_report writes its report on SIGINT.
    docker exec -u ubuntu $C bash -lc "cd ~/autonomy/ros2 && source scripts/_ros_env.sh && source install/setup.bash && mkdir -p $D/$1 && set -m
        \$(ros2 pkg prefix lhr_sim_fmu)/lib/lhr_sim_fmu/timing_report --seconds 3600 --stereo --lidar-source mid360 --output $D/$1/timing.json > $D/$1/timing.log 2>&1 &
        tp=\$!
        SEEDS=1 REPEATS=1 ACCEL_REPEATS=0 SKIDPAD_REPEATS=0 REAL_REPEATS=0 EXTREME_REPEATS=0 OUT=$D/$1/gate ../testing/tools/gate/run_gate.sh > $D/$1/gate.log 2>&1
        echo gate-exit=\$?
        kill -INT \$tp; wait \$tp" >> "$LOG" 2>&1
    say "done $1: $(sed -n 1p "$H/$1/gate/summary.md" 2>/dev/null) | $(grep -h 'Sim speed' "$H/$1/gate/summary.md" 2>/dev/null)"
}
run_cfg base 1.0 1e-6
run_cfg rtf0 0 1e-6
run_cfg tol5 1.0 1e-5
run_cfg both 0 1e-5
run_cfg base2 1.0 1e-6
restore
say "FMUSPEED-DONE; settings restored, container removed"
