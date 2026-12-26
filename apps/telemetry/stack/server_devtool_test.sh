#!/usr/bin/env bash

set -euo pipefail

source "$(dirname "$0")/server_devtool.sh"

OS="Darwin"
HOME="/Users/test"

df() {
    printf '%s\n' \
        "Filesystem 1024-blocks Used Available Capacity Mounted on" \
        "/dev/disk 20971520 8388608 12582912 40% /System/Volumes/Data"
}

[[ "$(docker_root)" == "$HOME" ]]
[[ "$(free_gb)" == "12" ]]

fixture="$(mktemp -d "${TEST_TMPDIR:-${TMPDIR:-/tmp}}/schema path.XXXXXX")"
trap 'rm -rf "$fixture"' EXIT
REPO_ROOT="$fixture/repo"
ingest_dir="$REPO_ROOT/ingest"
generated="$REPO_ROOT/bazel-bin/lib/codegen/telemetry/orion_db_init.sql"
build_log="$fixture/builds"
mkdir -p "$ingest_dir" "$(dirname "$generated")" "$fixture/bin"
touch "$ingest_dir/docker-compose.yml" "$build_log"
printf 'stale\n' > "$generated"
printf 'first edit\n' > "$REPO_ROOT/spec"

bazel() {
    if [[ "$*" == "build --config=local //apps/telemetry:new_car_schema_sql" ]]; then
        [[ "${fail_build:-0}" == 0 ]] || return 9
        cat "$REPO_ROOT/spec" > "$REPO_ROOT/bazel-bin/lib/codegen/telemetry/artemis_db_init.sql"
        return
    fi
    [[ "$*" == "build --config=local //apps/telemetry:current_schema_sql" ]] || return 1
    printf 'build\n' >> "$build_log"
    [[ "${fail_build:-0}" == 0 ]] || return 9
    cat "$REPO_ROOT/spec" > "$generated"
}

cat > "$fixture/bin/docker" <<'DOCKER'
#!/usr/bin/env bash
set -euo pipefail
[[ "$1" == compose ]]
shift
[[ "$1" == --env-file ]]
if [[ -n "${EXPECTED_ENV_FILE:-}" ]]; then
    [[ "$2" == "${EXPECTED_ENV_FILE:?}" && -f "$2" ]]
    # Model the same values Compose interpolates from this file.
    source "$2"
    [[ "$ANALYSIS_PWD" == 'fixture database password' ]]
else
    [[ "$2" == /dev/null ]]
fi
shift 2
case "$*" in
    up|create|run) [[ -f "$ORION_DB_INIT_SQL" && -f "$ARTEMIS_DB_INIT_SQL" ]] ;;
    down|logs|ps|config|restart|start) ;;
    *) exit 1 ;;
esac
[[ "$ORION_DB_INIT_SQL" == /* && "$ARTEMIS_DB_INIT_SQL" == /* ]]
printf '%s\n' "$ORION_DB_INIT_SQL"
DOCKER
chmod +x "$fixture/bin/docker"
export PATH="$fixture/bin:$PATH"

sudo() {
    command env -i "PATH=$PATH" "EXPECTED_ENV_FILE=${EXPECTED_ENV_FILE:-}" "$@"
}

unset ORION_DB_INIT_SQL ARTEMIS_DB_INIT_SQL
prepare_orion_schema "$REPO_ROOT" up
[[ "$(cat "$generated")" == "first edit" ]]
printf 'second edit\n' > "$REPO_ROOT/spec"
prepare_orion_schema "$REPO_ROOT" up
[[ "$(cat "$generated")" == "second edit" ]]
[[ "$(wc -l < "$build_log" | tr -d ' ')" == 2 ]]

for SUDO in "" sudo; do
    [[ "$(compose_in "$ingest_dir" up)" == "$generated" ]]
done

printf "ANALYSIS_PWD='fixture database password'\n" > "$REPO_ROOT/.env"
for SUDO in "" sudo; do
    export EXPECTED_ENV_FILE="$REPO_ROOT/.env"
    # sudo drops shell variables, but the explicit file must still reach Compose.
    [[ "$(compose_in "$ingest_dir" up)" == "$generated" ]]
done
unset EXPECTED_ENV_FILE
rm "$REPO_ROOT/.env"

fail_build=1
if compose_in "$ingest_dir" up; then
    echo 'A failed schema build must prevent Compose from running' >&2
    exit 1
fi
fail_build=0

build_count="$(wc -l < "$build_log")"
missing_repo="$fixture/no build output"
mkdir -p "$missing_repo"
for SUDO in "" sudo; do
    for compose_command in down logs ps config restart start; do
        (
            REPO_ROOT="$missing_repo"
            unset ORION_DB_INIT_SQL ARTEMIS_DB_INIT_SQL
            fail_build=1
            [[ "$(compose_in "$ingest_dir" "$compose_command")" == "$REPO_ROOT/bazel-bin/lib/codegen/telemetry/orion_db_init.sql" ]]
        )
    done
done
[[ "$(wc -l < "$build_log")" == "$build_count" ]]

(
    source "$(dirname "$0")/tests/run_integration_test.sh"
    REPO_ROOT="$missing_repo"
    unset ORION_DB_INIT_SQL ARTEMIS_DB_INIT_SQL
    fail_build=1
    docker-compose() {
        [[ -n "$ORION_DB_INIT_SQL" ]]
        [[ "$ORION_DB_INIT_SQL" == "$REPO_ROOT/bazel-bin/lib/codegen/telemetry/orion_db_init.sql" ]]
        printf '%s\n' "$2" >> "$fixture/cleanup"
    }
    cleanup
    [[ "$(cat "$fixture/cleanup")" == "$(printf '%s\n' "$GPS_COMPOSE" "$LAP_TIMER_COMPOSE" "$KAFKA_BASE_COMPOSE" "$INGEST_COMPOSE" "$KAFKA_COMPOSE")" ]]
)
[[ "$(wc -l < "$build_log")" == "$build_count" ]]

override="$fixture/manual schema.sql"
printf 'admin override\n' > "$override"
printf 'bazel schema\n' > "$fixture/bazel schema.sql"
for selected_schema in "" "$override"; do
    (
        export TEST_SRCDIR="$fixture"
        ORION_DB_INIT_SQL="$selected_schema"
        ARTEMIS_DB_INIT_SQL="$fixture/bazel schema.sql"
        source "$(dirname "$0")/tests/run_integration_test.sh" "bazel schema.sql" "bazel schema.sql"
        fail_build=1
        prepare_orion_schema "$REPO_ROOT" up
        [[ "$ORION_DB_INIT_SQL" == "${selected_schema:-$fixture/bazel schema.sql}" ]]
    )
done
build_count="$(wc -l < "$build_log")"
# shellcheck disable=SC2034 # read by compose_in, from server_devtool.sh
for SUDO in "" sudo; do
    unset ORION_DB_INIT_SQL ARTEMIS_DB_INIT_SQL
    ORION_DB_INIT_SQL="$override"
    ARTEMIS_DB_INIT_SQL="$override"
    [[ "$(compose_in "$ingest_dir" up)" == "$override" ]]
done
[[ "$(wc -l < "$build_log")" == "$build_count" ]]

ORION_DB_INIT_SQL="$fixture/missing.sql"
if compose_in "$ingest_dir" up; then
    echo 'A missing override must fail without falling back' >&2
    exit 1
fi

# shellcheck disable=SC2034 # read by server_devtool.sh's functions
OS="Linux"
docker_root() {
    printf '/var/lib/docker\n'
}
[[ "$(free_gb)" == "12" ]]

require_docker() { :; }
bazel() { printf '%s\n' "$@"; }
for SUDO in "" sudo; do
    expected="$(printf '%s\n' run --config=local //apps/telemetry/schema_registry:deployed_registry_binary --)"
    if [[ -n "$SUDO" ]]; then expected="$expected"$'\n''--docker-sudo'; fi
    expected="$expected"$'\n'"$(printf '%s\n' --config "$override")"
    [[ "$(run_command schema-serve --config "$override")" == "$expected" ]]
done

# ensure_env: a fresh checkout gets a private .env copied from the template.
env_repo="$fixture/env repo"
mkdir -p "$env_repo"
printf '# comment\nPOSTGRES_USER=electric\nQUERY_API_TOKEN=local_token\n# OPTIONAL=1\n' > "$env_repo/.env.example"
(
    REPO_ROOT="$env_repo"
    ensure_env >/dev/null
    cmp -s "$env_repo/.env" "$env_repo/.env.example"
    [[ "$(stat -c %a "$env_repo/.env" 2>/dev/null || stat -f %Lp "$env_repo/.env")" == 600 ]]
)

# An older .env gets only the keys it lacks. Its own values stay.
printf 'export POSTGRES_USER=mine\n' > "$env_repo/.env"
(
    REPO_ROOT="$env_repo"
    unset TELEMETRY_STORAGE_ROOT
    [[ "$(ensure_env)" == *"QUERY_API_TOKEN"* ]]
    grep -qx 'export POSTGRES_USER=mine' "$env_repo/.env"
    grep -qx 'QUERY_API_TOKEN=local_token' "$env_repo/.env"
    # set -e ignores a negated command, so compare the count instead.
    [[ "$(grep -c -e '^POSTGRES_USER=electric' -e 'OPTIONAL' "$env_repo/.env")" == 0 ]]
    before="$(cat "$env_repo/.env")"
    [[ -z "$(ensure_env)" ]]
    [[ "$(cat "$env_repo/.env")" == "$before" ]]
)

# The production box gets a warning, not local placeholder secrets.
rm "$env_repo/.env"
(
    REPO_ROOT="$env_repo"
    export TELEMETRY_STORAGE_ROOT=/mnt/server_ssd
    # Warn and continue as before this check, but never copy the template.
    [[ "$(ensure_env)" == *"does not exist"* ]]
    [[ ! -e "$env_repo/.env" ]]
)
printf 'POSTGRES_USER=prod\n' > "$env_repo/.env"
(
    REPO_ROOT="$env_repo"
    export TELEMETRY_STORAGE_ROOT=/mnt/server_ssd
    [[ "$(ensure_env)" == *"does not set: QUERY_API_TOKEN"* ]]
    [[ "$(cat "$env_repo/.env")" == "POSTGRES_USER=prod" ]]
)

# A component that fails must fail `up` and `build`, with no success line.
(
    REPO_ROOT="$env_repo"
    # A release config in the caller's shell would change what `build` runs.
    unset TELEMETRY_RELEASE_CONFIG TELEMETRY_RELEASE_REFERENCE
    up_component() { [[ "$1" != ingest && "$1" != oauth2_proxy ]]; }
    for command in up build apps; do
        if output="$(run_command "$command" 2>&1)"; then
            echo "$command must fail when a component fails" >&2
            exit 1
        fi
        [[ "$output" != *"✓ Built"* && "$output" != *"✓ Core stack up"* && "$output" != *"✓ Apps"* ]]
    done
    up_component() { :; }
    [[ "$(run_command build 2>&1)" == *"Built + started"* ]]
)

# Compose cannot read the sign-in proxy's file without its settings. `stop` must
# not call Compose for a component that has no containers on this computer.
(
    comp_reldir() { echo "$fixture/$1"; }
    compose_in() { echo "compose $*"; }
    dk() { echo "${containers:-}"; return "${ps_status:-0}"; }
    [[ "$(down_component oauth2_proxy)" != *compose* ]]
    [[ "$(containers=abc down_component oauth2_proxy)" == *"compose $fixture/oauth2_proxy down"* ]]
    [[ "$(ps_status=1 down_component oauth2_proxy)" == *"compose $fixture/oauth2_proxy down"* ]]
)

# If .env cannot be prepared, `up` and `build` start nothing and fail.
(
    REPO_ROOT="$env_repo"
    unset TELEMETRY_RELEASE_CONFIG TELEMETRY_RELEASE_REFERENCE
    ensure_env() { return 1; }
    started="$fixture/started"
    up_component() { echo "$1" >> "$started"; }
    for command in up build; do
        if output="$(run_command "$command" 2>&1)"; then
            echo "$command must fail when ensure_env fails" >&2
            exit 1
        fi
        [[ "$output" != *"✓"* && ! -e "$started" ]]
    done
)

# A real copy failure in ensure_env also stops `up` and `build`.
(
    copy_repo="$fixture/copy repo"
    mkdir -p "$copy_repo"
    command cp "$env_repo/.env.example" "$copy_repo/.env.example"
    REPO_ROOT="$copy_repo"
    unset TELEMETRY_STORAGE_ROOT TELEMETRY_RELEASE_CONFIG TELEMETRY_RELEASE_REFERENCE
    cp() { return 1; }
    started="$fixture/started after copy"
    up_component() { echo "$1" >> "$started"; }
    for command in up build; do
        if output="$(run_command "$command" 2>&1)"; then
            echo "$command must fail when .env cannot be created" >&2
            exit 1
        fi
        [[ "$output" == *"Cannot create"* && "$output" != *"✓"* && ! -e "$started" ]]
    done
)

# The viewer build checks lint and types before `next build` deletes the
# live build, and puts the old build back if the build itself fails.
(
    viewer_dir="$fixture/viewer"
    calls="$fixture/viewer calls"
    installed="$viewer_dir/node_modules/.installed-package-lock.json"
    mkdir -p "$viewer_dir/node_modules"
    echo 'next 1' > "$viewer_dir/package-lock.json"
    echo 'next 1' > "$installed"
    ensure_viewer_schema() { :; }
    ensure_node() { :; }
    tsc_check="exec -- tsc --noEmit --incremental false -p tsconfig.deploy-check.json"
    npm() {
        echo "npm $*" >> "$calls"
        case "${fail_step:-none}" in
            lint) [[ "$*" != "run lint" ]] ;;
            types) [[ "$*" != "$tsc_check" ]] ;;
        esac
    }
    pm2() { echo "pm2 $1" >> "$calls"; }

    up_pm2_component viewer "$viewer_dir" 1
    [[ "$(cat "$calls")" == $'npm run lint\nnpm exec -- tsc --noEmit --incremental false -p tsconfig.deploy-check.json\nnpm run build\npm2 startOrReload\npm2 save' ]]

    for fail_step in lint types; do
        rm -f "$calls"
        if output="$(up_pm2_component viewer "$viewer_dir" 1 2>&1)"; then
            echo "a failed $fail_step must stop the viewer build" >&2
            exit 1
        fi
        [[ "$output" == *"running viewer is unchanged"* ]]
        if grep -q -e "run build" -e "pm2" "$calls"; then
            echo "a failed $fail_step must not build or reload" >&2
            exit 1
        fi
    done

    # The packages must match package-lock.json. An old node_modules folder is
    # not enough: the build then keeps an old Next.js with no warning.
    full_build=$'npm run lint\nnpm exec -- tsc --noEmit --incremental false -p tsconfig.deploy-check.json\nnpm run build\npm2 startOrReload\npm2 save'
    packages() { cat "$viewer_dir/node_modules/packages"; }
    # Postinstall generates the Prisma clients, so they belong to an install.
    clients() { cat "$viewer_dir/.prisma/clients"; }
    no_leftovers() { ! ls -d "$viewer_dir"/.*.prev "$viewer_dir"/.*.trash >/dev/null 2>&1; }
    npm() {
        echo "npm $*" >> "$calls"
        if [[ "$*" == ci ]]; then
            rm -rf node_modules && mkdir node_modules && cp package-lock.json node_modules/packages
            mkdir -p .prisma && cp package-lock.json .prisma/clients
            until [[ -z "${pipe_closed:-}" || -e "$pipe_closed" ]]; do sleep 0.01; done
            if [[ -n "${install_signal:-}" ]]; then
                local install_shell=$BASHPID
                kill -s "$install_signal" "$(ps -o ppid= -p "$install_shell" | tr -d ' ')"
            fi
        fi
        case "${fail_step:-none} $*" in "install ci" | "lint run lint") return 1 ;; esac
    }
    fail_step=none
    for state in "a changed lock file" "packages of unknown age" "no packages"; do
        rm -rf "$calls" "$viewer_dir/node_modules" && mkdir "$viewer_dir/node_modules"
        echo old > "$viewer_dir/node_modules/packages"
        echo 'next 2' > "$viewer_dir/package-lock.json"
        case "$state" in
            "a changed lock file") echo 'next 1' > "$installed" ;;
            "no packages") rm -rf "$viewer_dir/node_modules" ;;
        esac
        up_pm2_component viewer "$viewer_dir" 1
        [[ "$(cat "$calls")" == $'npm ci\n'"$full_build" && "$(packages)" == 'next 2' && "$(clients)" == 'next 2' ]]
        no_leftovers
        rm "$calls"
        up_pm2_component viewer "$viewer_dir" 1
        [[ "$(cat "$calls")" == "$full_build" ]]
    done

    # A failed install or check puts the old packages and Prisma clients back.
    # It never tries `npm install`, which can change the lock file. The next
    # build installs again.
    for fail_step in install lint; do
        rm -f "$calls"
        echo "next for $fail_step" > "$viewer_dir/package-lock.json"
        if output="$(up_pm2_component viewer "$viewer_dir" 1 2>&1)"; then
            echo "a failed $fail_step after a lock change must stop the viewer build" >&2
            exit 1
        fi
        [[ "$output" == *"Restored the previous packages"* && "$(packages)" == 'next 2' && "$(clients)" == 'next 2' ]]
        no_leftovers
        if grep -q -e "npm install" -e "run build" -e "pm2" "$calls"; then
            echo "a failed $fail_step must not run npm install, build or reload" >&2
            exit 1
        fi
    done

    # So does a signal during the install.
    fail_step=none
    for install_signal in INT TERM HUP; do
        rm -f "$calls"
        if output="$(up_pm2_component viewer "$viewer_dir" 1 2>&1)"; then
            echo "a $install_signal during the install must fail the viewer deploy" >&2
            exit 1
        fi
        [[ "$output" == *"Restored the previous packages"* && "$(packages)" == 'next 2' && "$(clients)" == 'next 2' ]]
        no_leftovers
        if grep -q -e "run build" -e "pm2" "$calls"; then
            echo "a $install_signal during the install must not build or reload" >&2
            exit 1
        fi
    done
    unset install_signal

    # The model rm sends a signal each time that the deploy shell deletes one of
    # the .trash folders. As with Ctrl-C, the shell and rm both get it.
    signal_bin="$fixture/signal bin"
    mkdir -p "$signal_bin"
    cat > "$signal_bin/rm" <<FAKE_RM
#!/usr/bin/env bash
sends=0
for path in "\$@"; do
    [[ "\$path" != *.trash || ! -e "\$path" ]] || sends=1
done
$(command -v rm) "\$@"
[[ "\$sends" == 0 ]] || kill -s "\$DELETE_SIGNAL" "\$PPID" "\$\$"
FAKE_RM
    chmod +x "$signal_bin/rm"

    # More signals while the old packages go back do not stop the restore,
    # after a failed install or after a first signal.
    for signal in INT TERM HUP; do
        for stop in failure signal; do
            fail_step=none install_signal=""
            if [[ "$stop" == failure ]]; then fail_step=install; else install_signal="$signal"; fi
            if output="$(PATH="$signal_bin:$PATH" DELETE_SIGNAL="$signal" \
                    up_pm2_component viewer "$viewer_dir" 1 2>&1)"; then
                echo "a $signal during the restore after a $stop must fail the viewer deploy" >&2
                exit 1
            fi
            [[ "$(packages)" == 'next 2' && "$(clients)" == 'next 2' ]]
            no_leftovers
        done
    done

    # Nor does a closed pipe. With `| tee`, Ctrl-C also stops tee, so the
    # messages of the restore have no reader. The devtool has no `set -e`, so
    # a message that fails does not stop it.
    install_signal=TERM fail_step=none
    pipe_closed="$fixture/pipe closed"
    { set +e; up_pm2_component viewer "$viewer_dir" 1 2>&1; } | {
        sed '/Installing/q' >/dev/null
        exec <&-
        touch "$pipe_closed"
    } || true
    [[ "$(packages)" == 'next 2' && "$(clients)" == 'next 2' ]]
    no_leftovers
    unset install_signal pipe_closed

    # A stop while a good deploy deletes the old packages does not bring the
    # old Prisma clients back in the next build. No trap is set at this point,
    # so one signal is enough here. INT and HUP would also stop this test.
    echo 'next 3' > "$viewer_dir/package-lock.json"
    if output="$(PATH="$signal_bin:$PATH" DELETE_SIGNAL=TERM \
            up_pm2_component viewer "$viewer_dir" 1 2>&1)"; then
        echo "a signal during the delete must stop the viewer deploy" >&2
        exit 1
    fi
    rm "$calls"
    up_pm2_component viewer "$viewer_dir" 1
    [[ "$(cat "$calls")" == "$full_build" && "$(packages)" == 'next 3' && "$(clients)" == 'next 3' ]]
    no_leftovers
    echo 'next 2' > "$viewer_dir/package-lock.json"
    up_pm2_component viewer "$viewer_dir" 1
    echo 'next for lint' > "$viewer_dir/package-lock.json"

    # A `kill -9` leaves the old packages aside. The next build starts from them.
    mv "$viewer_dir/node_modules" "$viewer_dir/.node_modules.prev"
    mkdir "$viewer_dir/node_modules" && echo partial > "$viewer_dir/node_modules/packages"
    mv "$viewer_dir/.prisma" "$viewer_dir/.prisma.prev"
    fail_step=lint
    if up_pm2_component viewer "$viewer_dir" 1 >/dev/null 2>&1; then exit 1; fi
    [[ "$(packages)" == 'next 2' && "$(clients)" == 'next 2' ]]
    no_leftovers
    fail_step=none
    up_pm2_component viewer "$viewer_dir" 1
    [[ "$(packages)" == 'next for lint' ]]

    # Model next build: delete all of .next but its cache, write part of a
    # new build, then succeed or fail.
    next_dir="$viewer_dir/.next"
    npm() {
        [[ "$*" == "run build" ]] || return 0
        find "$next_dir" -mindepth 1 -maxdepth 1 ! -name cache -exec rm -rf {} +
        mkdir -p "$next_dir/cache" "$next_dir/server"
        echo new > "$next_dir/BUILD_ID"
        echo new > "$next_dir/cache/entry"
        [[ "${fail_step:-none}" != build ]]
    }
    rm -rf "$next_dir"
    mkdir -p "$next_dir/static" "$next_dir/cache"
    echo old > "$next_dir/BUILD_ID"
    echo old > "$next_dir/static/chunk.js"
    echo old > "$next_dir/cache/entry"

    fail_step=build
    if output="$(up_pm2_component viewer "$viewer_dir" 1 2>&1)"; then
        echo "a failed build must fail the viewer deploy" >&2
        exit 1
    fi
    [[ "$output" == *"Restored the previous viewer build"* ]]
    [[ "$(cat "$next_dir/BUILD_ID")" == old && "$(cat "$next_dir/static/chunk.js")" == old ]]
    [[ ! -e "$next_dir/server" && ! -e "$viewer_dir/.next.prev" ]]

    fail_step=none
    up_pm2_component viewer "$viewer_dir" 1
    [[ "$(cat "$next_dir/BUILD_ID")" == new && ! -e "$next_dir/static" && ! -e "$viewer_dir/.next.prev" ]]

    # A signal during the build (Ctrl-C, a dropped SSH session) also puts the
    # old build back. The model build deletes .next, then signals the shell
    # that runs the deploy, the parent of the build's subshell. A model mv
    # sends a second signal during the restore. The shell runs find, and
    # find runs mv, so the deploy shell is the parent of mv's parent.
    fake_bin="$fixture/fake bin"
    mkdir -p "$fake_bin"
    cat > "$fake_bin/mv" <<FAKE_MV
#!/usr/bin/env bash
if [[ ! -e "\$SECOND_SIGNAL_SENT" ]]; then
    touch "\$SECOND_SIGNAL_SENT"
    kill -s "\$SECOND_SIGNAL" "\$(ps -o ppid= -p "\$PPID" | tr -d ' ')"
fi
exec $(command -v mv) "\$@"
FAKE_MV
    chmod +x "$fake_bin/mv"
    for signal in INT TERM HUP; do
        rm -rf "$next_dir" "$viewer_dir/.next.prev" "$fixture/second signal sent"
        mkdir -p "$next_dir/static"
        echo old > "$next_dir/BUILD_ID" && echo old > "$next_dir/static/chunk.js"
        calls="$fixture/viewer calls after $signal"
        npm() {
            [[ "$*" == "run build" ]] || return 0
            find "$next_dir" -mindepth 1 -maxdepth 1 ! -name cache -exec rm -rf {} +
            echo new > "$next_dir/BUILD_ID"
            local build_shell=$BASHPID
            kill -s "$signal" "$(ps -o ppid= -p "$build_shell" | tr -d ' ')"
            # The build itself succeeds, so only the trap can restore.
            return 0
        }
        pm2() { echo "pm2 $1" >> "$calls"; }
        if output="$(PATH="$fake_bin:$PATH" SECOND_SIGNAL="$signal" \
                SECOND_SIGNAL_SENT="$fixture/second signal sent" \
                up_pm2_component viewer "$viewer_dir" 1 2>&1)"; then
            echo "a $signal during the build must fail the viewer deploy" >&2
            exit 1
        fi
        [[ -e "$fixture/second signal sent" ]]
        [[ "$output" == *"Restored the previous viewer build"* && "$output" != *"build failed"* ]]
        [[ "$(cat "$next_dir/BUILD_ID")" == old && "$(cat "$next_dir/static/chunk.js")" == old ]]
        [[ ! -e "$viewer_dir/.next.prev" && ! -e "$calls" ]]
    done
    pm2() { echo "pm2 $1" >> "$calls"; }

    # A signal during the restore after a failed build does not stop it.
    rm -rf "$next_dir" "$viewer_dir/.next.prev" "$fixture/second signal sent"
    mkdir -p "$next_dir/static"
    echo old > "$next_dir/BUILD_ID" && echo old > "$next_dir/static/chunk.js"
    npm() {
        [[ "$*" == "run build" ]] || return 0
        find "$next_dir" -mindepth 1 -maxdepth 1 ! -name cache -exec rm -rf {} +
        return 1
    }
    if output="$(PATH="$fake_bin:$PATH" SECOND_SIGNAL=TERM \
            SECOND_SIGNAL_SENT="$fixture/second signal sent" \
            up_pm2_component viewer "$viewer_dir" 1 2>&1)"; then
        echo "a failed build must fail the viewer deploy" >&2
        exit 1
    fi
    [[ -e "$fixture/second signal sent" && "$output" == *"Restored the previous viewer build"* ]]
    [[ "$(cat "$next_dir/BUILD_ID")" == old && "$(cat "$next_dir/static/chunk.js")" == old ]]
    [[ ! -e "$viewer_dir/.next.prev" ]]
    echo new > "$next_dir/BUILD_ID"

    # A signal during the backup copy removes the partial backup and leaves
    # .next as it was, so the next build is not blocked.
    for signal in INT TERM HUP; do
        calls="$fixture/viewer calls after copy $signal"
        npm() { echo "npm $*" >> "$calls"; }
        cp() { command cp "$@"; kill -s "$signal" "$BASHPID"; }
        if output="$(up_pm2_component viewer "$viewer_dir" 1 2>&1)"; then
            echo "a $signal during the backup must fail the viewer deploy" >&2
            exit 1
        fi
        unset -f cp
        [[ ! -e "$viewer_dir/.next.prev" && "$(cat "$next_dir/BUILD_ID")" == new ]]
        [[ "$(cat "$next_dir/static/chunk.js")" == old ]]
        if grep -q -e "run build" -e "pm2" "$calls"; then
            echo "a $signal during the backup must not build or reload" >&2
            exit 1
        fi
    done

    # A failed backup copy stops before the build and leaves .next as it was.
    calls="$fixture/viewer calls after copy"
    npm() { echo "npm $*" >> "$calls"; }
    copies=0
    cp() { copies=$((copies + 1)); [[ $copies -lt 2 ]] && command cp "$@"; }
    mkdir -p "$next_dir/static" && echo live > "$next_dir/static/chunk.js"
    if output="$(up_pm2_component viewer "$viewer_dir" 1 2>&1)"; then
        echo "a failed backup must stop the viewer build" >&2
        exit 1
    fi
    unset -f cp
    [[ "$output" == *"Cannot back up"* && ! -e "$viewer_dir/.next.prev" ]]
    [[ "$(cat "$next_dir/BUILD_ID")" == new && "$(cat "$next_dir/static/chunk.js")" == live ]]
    if grep -q -e "run build" -e "pm2" "$calls"; then
        echo "a failed backup must not build or reload" >&2
        exit 1
    fi

    # A leftover backup from an interrupted build is kept, and nothing runs.
    calls="$fixture/viewer calls after interrupt"
    mkdir -p "$viewer_dir/.next.prev" && echo good > "$viewer_dir/.next.prev/BUILD_ID"
    if output="$(up_pm2_component viewer "$viewer_dir" 1 2>&1)"; then
        echo "a leftover backup must stop the viewer build" >&2
        exit 1
    fi
    [[ "$output" == *"interrupted viewer build"* && "$(cat "$viewer_dir/.next.prev/BUILD_ID")" == good ]]
    if grep -q -e "run build" -e "pm2" "$calls" 2>/dev/null; then
        echo "a leftover backup must not build or reload" >&2
        exit 1
    fi
)
