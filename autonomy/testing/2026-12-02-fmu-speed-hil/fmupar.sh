#!/usr/bin/env bash
# Parallel FMU gate runs on hil: N identical gate runs (autocross seed 1, the
# gate stack, settings as shipped) at once, one container each, for N in
# $BATCHES. Uses the ~/fmuspeed worktree (1bda4219, already built). Each
# container has its own ROS domain, Gazebo partition and no network. A
# sampler logs host CPU, memory, load and GPU every 15 s per batch.
# Progress: ~/fmupar.log. Data: ~/fmuspeed/autonomy/ros2/data/fmupar/n<N>/
set -o pipefail
WT=$HOME/fmuspeed
IMAGE=${IMAGE:-lhr-autonomy-dev}
BATCHES=${BATCHES:-4 8 12}
LOG=$HOME/fmupar.log
H=$WT/autonomy/ros2/data/fmupar
D=/home/ubuntu/autonomy/ros2/data/fmupar
say() { echo "$(date -Is) $*" | tee -a "$LOG"; }

if pgrep -af '[g]z sim|[r]os2 launch|[r]un_gate|[r]un_faults'; then say "busy, not starting"; exit 1; fi
[ -d "$WT/autonomy/ros2/install" ] || { say "no built worktree at $WT"; exit 1; }
grep -q 'tolerance=1e-6' "$WT/autonomy/ros2/src/lhr_sim_fmu/lhr_sim_fmu/plant.py" || { say "plant tolerance not stock"; exit 1; }
grep -q '<real_time_factor>1.0<' "$WT/autonomy/ros2/src/lhr_gazebo/worlds/autocross_seed1.sdf" || { say "world not stock"; exit 1; }

# Set only after the busy check, so a refused start leaves another batch's
# containers alone. A killed batch must not leave gates running: the next
# start would refuse, and a host run_gate.sh would kill their Gazebo.
sp=
cleanup() {
    [ -n "$sp" ] && kill "$sp" 2> /dev/null
    docker ps -aq --filter name=fmupar- | xargs -r docker rm -f > /dev/null 2>&1
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

sample() {  # $1 output file; runs until killed
    while true; do
        cpu=$(top -bn1 | awk '/^%Cpu/{print 100 - $8}')
        mem=$(free -m | awk '/Mem/{print $3}')
        gpu=$(nvidia-smi --query-gpu=utilization.gpu,memory.used --format=csv,noheader,nounits | tr -d ' ')
        echo "$(date +%s),$cpu,$mem,$(cut -d' ' -f1 /proc/loadavg),$gpu" >> "$1"
        sleep 15
    done
}

for N in $BATCHES; do
    mkdir -p "$H/n$N"
    echo "epoch,cpu_busy_pct,mem_used_mb,load1,gpu_util_pct,gpu_mem_mb" > "$H/n$N/host.csv"
    sample "$H/n$N/host.csv" &
    sp=$!
    say "batch n=$N start"
    t0=$(date +%s)
    for i in $(seq 1 "$N"); do
        c=fmupar-$i
        docker rm -f "$c" > /dev/null 2>&1
        docker run -d --name "$c" --gpus all -e NVIDIA_DRIVER_CAPABILITIES=all --shm-size 2g --network none \
            -e ROS_DOMAIN_ID=$((80 + i)) -e GZ_PARTITION="$c" -e ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST \
            -v "$WT/autonomy":/home/ubuntu/autonomy -v "$WT":/opt/lhr:ro "$IMAGE" > /dev/null
    done
    sleep 3
    for i in $(seq 1 "$N"); do
        docker exec -u ubuntu "fmupar-$i" bash -lc "cd ~/autonomy/ros2 && source scripts/_ros_env.sh && source install/setup.bash && \
            SEEDS=1 REPEATS=1 ACCEL_REPEATS=0 SKIDPAD_REPEATS=0 REAL_REPEATS=0 EXTREME_REPEATS=0 \
            OUT=$D/n$N/c$i ../testing/tools/gate/run_gate.sh > $D/n$N/c$i.log 2>&1; echo c$i gate-exit=\$?" >> "$LOG" 2>&1 &
    done
    wait $(jobs -p | grep -v "^$sp$")
    t1=$(date +%s)
    kill "$sp" 2> /dev/null
    for i in $(seq 1 "$N"); do docker rm -f "fmupar-$i" > /dev/null 2>&1; done
    pass=$(cat "$H/n$N"/c*/summary.md 2>/dev/null | grep -c '^# Gate: PASS')
    say "batch n=$N done in $((t1 - t0)) s: $pass of $N gates pass"
done
say "FMUPAR-DONE"
