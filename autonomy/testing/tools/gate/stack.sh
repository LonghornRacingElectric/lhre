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
