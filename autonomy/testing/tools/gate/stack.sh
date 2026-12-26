# Sourced by run_gate.sh and run_faults.sh, so both read the gate stack, and
# their own plan, the same way. GATE_STACK_FILE overrides the file, for tests
# and the README's Gazebo-plant diagnostic, which is never acceptance.

checked_plan() {  # print the caller's plan(), or refuse: never half of one
    # plan() runs in a subshell, where set -u ends it at the first unset
    # variable (a stale name after a merge) and keeps what it printed so far.
    # Read straight into the run loop, that half plan ran and could score
    # PASS on the runs it kept, so it is read in full and checked first. An
    # unset name inside a $(...) in plan() only kills that inner subshell and
    # plan() carries on, so anything it writes to stderr is a refusal too.
    local lines status err
    err=$(mktemp) || return 2
    lines=$(plan 2>"$err")
    status=$?
    if [ "$status" != 0 ] || [ -s "$err" ] || [ -z "$lines" ]; then
        cat "$err" >&2
        rm -f "$err"
        echo "plan failed or is empty, so nothing was run" >&2
        return 2
    fi
    rm -f "$err"
    printf '%s\n' "$lines"
}

recorded_topics() {  # print the runner's topics ($1) plus RECORD_TOPICS, once each
    # RECORD_TOPICS adds topics to every bag, such as a C++ port's inputs for
    # the parity harness (lhr_cpp's README). It only adds to the recording,
    # so the campaign still counts. A name without its leading slash would
    # record nothing and say nothing, so it is refused.
    local topic out=''
    for topic in $1 ${RECORD_TOPICS:-}; do
        if ! [[ $topic =~ ^/[A-Za-z0-9_/]+$ ]]; then
            echo "RECORD_TOPICS: '$topic' is not an absolute topic name" >&2
            return 2
        fi
        [[ " $out " == *" $topic "* ]] || out="$out${out:+ }$topic"
    done
    printf '%s\n' "$out"
}

record_qos() {  # print the QoS overrides file both runners give ros2 bag record
    # It pins the latched car scene to transient local rather than leaving
    # the recorder to infer it (the file says when inferring loses it).
    # lhr_vehicle owns it, beside the publisher it must match; mvs_demo
    # reads the installed copy.
    local dir
    if ! dir=$(cd "$(dirname "${BASH_SOURCE[0]}")/../../../ros2/src/lhr_vehicle/config" \
            2>/dev/null && pwd) || ! [ -r "$dir/record_qos.yaml" ]; then
        echo "record_qos: cannot read lhr_vehicle's config/record_qos.yaml" >&2
        return 2
    fi
    printf '%s\n' "$dir/record_qos.yaml"
}

clean_shm() {  # delete what the killed nodes of the last run left in /dev/shm
    # One run leaves 0.5 GB. In a container with 2 GB, the nodes of the fourth
    # run then get no shared memory, and some topics may not connect at all.
    python3 "$(dirname "${BASH_SOURCE[0]}")/../../../ros2/src/lhr_jetson/lhr_jetson/shm_clean.py"
}

# The phone of a run with phone_estop:=true. In a run without it, PHONE_ARGS is
# empty and no phone starts.
PHONE='' PHONE_KEYS='' PHONE_PORT='' PHONE_LOG='' PHONE_ARGS=()

new_phone() {  # start of the names of its logs, then the run's launch arguments
    local logs=$1
    shift
    PHONE_ARGS=()
    [[ " $* " == *" phone_estop:=true "* ]] || return 0
    # A key for this run only. Each run on a machine has its own ROS domain, so
    # the domain gives each phone its own port too.
    PHONE_PORT=$((47396 + ${ROS_DOMAIN_ID:-0}))
    PHONE_LOG=${logs}phone.log
    PHONE_KEYS=$(mktemp -d) || return 1
    ros2 run lhr_phone_estop phone_estop_sender new-key "$PHONE_KEYS" gate > "$PHONE_LOG" 2>&1
    PHONE_ARGS=("phone_estop_keys:=$PHONE_KEYS/phones.txt" "phone_estop_port:=$PHONE_PORT"
        "phone_estop_log:=${logs}phone_estop.jsonl")
}

start_phone() {
    [ "${#PHONE_ARGS[@]}" = 0 ] && return
    python3 "$(dirname "${BASH_SOURCE[0]}")/phone_go.py" "$PHONE_KEYS" gate "$PHONE_PORT" \
        >> "$PHONE_LOG" 2>&1 &
    PHONE=$!
}

stop_phone() {  # after the recorder: a car that loses its phone stops, and the bag would show it
    [ -n "$PHONE" ] && kill -TERM "$PHONE" 2>/dev/null && wait "$PHONE" 2>/dev/null
    [ -n "$PHONE_KEYS" ] && rm -rf "$PHONE_KEYS"
    PHONE='' PHONE_KEYS=''
}

gate_stack() {  # print stack.args as one line of launch arguments
    local file=${GATE_STACK_FILE:-$(dirname "${BASH_SOURCE[0]}")/stack.args}
    local line args=''
    [ -r "$file" ] || { echo "gate stack: cannot read $file" >&2; return 1; }
    while IFS= read -r line || [ -n "$line" ]; do
        line=${line%%#*}
        line="${line#"${line%%[![:space:]]*}"}"
        line="${line%"${line##*[![:space:]]}"}"
        [ -z "$line" ] && continue
        # The runners word-split the stack, so a value with a space would
        # silently become two arguments.
        case $line in
            *[[:space:]]*|*:=*:=*) ;;
            ?*:=?*) args="$args${args:+ }$line"; continue ;;
        esac
        echo "gate stack: not one launch argument: '$line' in $file" >&2
        return 1
    done < "$file"
    [ -n "$args" ] || { echo "gate stack: $file is empty" >&2; return 1; }
    printf '%s\n' "$args"
}

# Keep the caller's choices separate from the values exported for each row.
REQUESTED_DOMAIN=${ROS_DOMAIN_ID:-}
REQUESTED_PARTITION=${GZ_PARTITION:-}
NEXT_RUN_DOMAIN=$((1 + RANDOM % 101))

reserve_run_domain() {
    local lock_dir=${LHR_RUN_LOCK_DIR:-/tmp/lhr-run-domains}
    local domain=$NEXT_RUN_DOMAIN attempts=101 lock partition status
    if [ -n "$REQUESTED_DOMAIN" ]; then
        if ! [[ $REQUESTED_DOMAIN =~ ^[0-9]{1,3}$ ]] || (( 10#$REQUESTED_DOMAIN > 232 )); then
            echo "ROS_DOMAIN_ID must be an integer from 0 to 232." >&2
            return 2
        fi
        domain=$((10#$REQUESTED_DOMAIN))
        attempts=1
    fi
    if ! mkdir -m 1777 "$lock_dir" 2>/dev/null && ! [ -d "$lock_dir" ]; then
        echo "Cannot create the run lock directory: $lock_dir" >&2
        return 2
    fi

    while (( attempts > 0 )); do
        lock="$lock_dir/domain-$domain"
        # Keep the inode after release. Deleting a lock file can let two
        # runners lock different inodes for the same domain.
        if ! [ -f "$lock" ]; then
            if ! (umask 022; set -o noclobber; : > "$lock") 2>/dev/null && ! [ -f "$lock" ]; then
                echo "Cannot create the ROS domain lock: $lock" >&2
                return 2
            fi
        fi
        exec 9<"$lock" || return 2
        # The lock stays with the open descriptor in Bash after Python exits.
        partition=$(command python3 -c '
import fcntl
import sys
import uuid

try:
    fcntl.flock(int(sys.argv[1]), fcntl.LOCK_EX | fcntl.LOCK_NB)
except BlockingIOError:
    sys.exit(3)
print("lhr-" + uuid.uuid4().hex)
' 9)
        status=$?
        if [ "$status" = 0 ]; then
            NEXT_RUN_DOMAIN=$((domain % 101 + 1))
            export ROS_DOMAIN_ID=$domain
            export GZ_PARTITION=${REQUESTED_PARTITION:-$partition}
            # The setup file of ROS sets SUBNET when nobody chose a range. So
            # SUBNET here is not a choice of the caller.
            if [ "${ROS_AUTOMATIC_DISCOVERY_RANGE:-SUBNET}" = SUBNET ]; then
                export ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST
            fi
            export GZ_IP=${GZ_IP:-127.0.0.1}
            return 0
        fi
        release_run_domain
        [ "$status" = 3 ] || return 2
        domain=$((domain % 101 + 1))
        attempts=$((attempts - 1))
    done
    if [ -n "$REQUESTED_DOMAIN" ]; then
        echo "ROS_DOMAIN_ID $REQUESTED_DOMAIN is already in use by a gate or fault run." >&2
    else
        echo "All automatic ROS domains are in use by gate or fault runs." >&2
    fi
    return 2
}

release_run_domain() {
    exec 9<&-
}
