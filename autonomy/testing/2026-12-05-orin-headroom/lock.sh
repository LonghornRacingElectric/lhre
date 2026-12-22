# shellcheck shell=bash
# Sourced by headroom.sh and record.sh: take the shared bench locks or exit.
#
# BENCH_LOCK is a colon-separated list of lock files, all held for the
# caller's lifetime (on fd 9 and up). The default is the 12/2 benchmark's
# lock (run_pending.sh: $BENCH/.bench.lock, BENCH default ~/bench) plus
# /home/car/jetson-bench.lock, which the C++ port timing runs on jet-sone
# use, so this harness excludes both. Waits up to LOCK_WAIT_S (default
# 3600) for each, then fails loudly rather than run alongside someone else.
take_bench_locks() {
    local list=${BENCH_LOCK:-${BENCH:-$HOME/bench}/.bench.lock:/home/car/jetson-bench.lock}
    local fd=9 lock
    local IFS=:
    for lock in $list; do
        [ -n "$lock" ] || continue
        mkdir -p "$(dirname "$lock")" 2> /dev/null
        if ! eval "exec $fd>> \"\$lock\""; then
            echo "cannot open the bench lock $lock" >&2
            exit 2
        fi
        if ! flock -n "$fd"; then
            echo "waiting for $lock (held by someone else)"
            if ! flock -w "${LOCK_WAIT_S:-3600}" "$fd"; then
                echo "gave up on $lock after ${LOCK_WAIT_S:-3600} s; not running" >&2
                exit 2
            fi
        fi
        BENCH_LOCK_FDS="${BENCH_LOCK_FDS:-} $fd"
        fd=$((fd + 1))
    done
    [ -n "${BENCH_LOCK_FDS:-}" ] || { echo "BENCH_LOCK names no lock file" >&2; exit 2; }
}
