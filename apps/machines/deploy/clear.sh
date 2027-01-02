#!/bin/sh
# Runs before the service that needs this computer for itself (`stop_when_unit`, on the Orin the car).
# agentd sees that the service starts, and stops the jobs. This waits for them. After 10 s, or if agentd
# does not run, the kernel ends what is left, with all containers. Without jobs, this takes no time.
set -eu
groups=${LHRE_GROUPS:-/sys/fs/cgroup/lhre.slice /sys/fs/cgroup/lhrespare.slice}

busy() {
    for group in $groups; do
        grep -qs '^populated 1' "$group/cgroup.events" && return 0
    done
    return 1
}

left=${1:-100}
while busy && [ "$left" -gt 0 ]; do
    left=$((left - 1))
    sleep 0.1
done
busy || exit 0
for group in $groups; do
    if [ -e "$group/cgroup.kill" ]; then echo 1 > "$group/cgroup.kill"; fi
done
echo "lhre: the jobs did not end in time, so they were killed" >&2
