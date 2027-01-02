#!/usr/bin/env bash
#
# Telemetry Server Devtool — the one tool for running the stack on the deploy box.
#
# Highlights:
#   * Detached-by-default: every "up" runs with -d, so closing the logs NEVER
#     kills the stack. Re-attach any time with `logs`; Ctrl-C just detaches.
#   * Disk-aware: the box has very little Docker headroom (~30 GB) and the build
#     cache silently fills it until the whole stack dies with no error. This tool
#     checks free space before every build, auto-trims the build cache when low,
#     and gives you prunes that NEVER touch the data volumes.
#   * No needless rebuilds: `up` reuses existing images (fast, no cache churn).
#     Rebuild only when you ask for it (`build`).
#   * Correct & idempotent: creates the external `telemetry_network` and the
#     external volumes if missing, so a fresh box just works. Uses compose
#     project labels for health/logs, so it never goes stale on renames.
#   * No sudo guessing: auto-detects whether docker needs sudo (root's
#     cli-plugins dir often lacks the compose plugin → bogus "v2 required").
#
# Usage:
#   ./server_devtool.sh                 interactive menu
#   ./server_devtool.sh <command> ...   run a command directly (scriptable)
#
# Commands:
#   status | ps        health of every component + disk usage
#   disk               docker disk usage + free space on the docker data dir
#   up                 start the core stack detached (reuses images, no rebuild)
#   build [comp...]    rebuild + start (core, or named components)
#   schema-serve       serve the running ingest/bridge schema (foreground; --config /absolute/releases.json)
#   schema-sync        discover verified release metadata (--config /absolute/releases.json)
#   schema-prepare     apply additive storage for a pinned release before deployment
#   logs [comp...]     follow logs (Ctrl-C detaches; containers keep running)
#   attach             alias for `logs` on the core stack
#   restart [comp...]  restart component(s) (default: core)
#   stop               stop EVERYTHING (compose down; keeps volumes/data)
#   enable <comp...>   build + start optional processor(s)
#   apps               build + start the apps tier (viewer + logsync + sign-in proxy)
#   prune              safe prune: build cache + dangling images (keeps volumes)
#   prune-deep         remove ALL unused images too (still keeps volumes)
#   reset-db           recreate telemetry_db volume  (DESTROYS telemetry data)
#   reset-all          recreate telemetry_db + grafana (DESTROYS dashboards too)
#   help               this text
#
# Core      : kafka ingest field_enricher
# Optional  : gps_classifier lap_timer track_mapper kafka_test gg_plot car_status board_health events_faults
# Apps      : viewer (pm2)  logsync (docker)  oauth2_proxy (docker)

# no set -e: the menu must survive a failed command, so each step handles its own.
set -uo pipefail

# ----------------------------------------------------------------------------- config
MIN_FREE_GB="${MIN_FREE_GB:-10}"   # warn / auto-trim build cache below this
CRIT_FREE_GB="${CRIT_FREE_GB:-5}"  # hard-warn + prompt below this

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "$SCRIPT_DIR/orion_schema.sh"
DASHBOARD_SOURCE_DIR="$SCRIPT_DIR/../analysis/database/dashboards"

NETWORK="telemetry_network"        # external in every compose file → we own it
EXTERNAL_VOLUMES="telemetry_db grafana_storage kafka_data"

# Docker-managed named volumes are the portable default. The production server
# opts into SSD-backed bind volumes by exporting TELEMETRY_STORAGE_ROOT; the
# per-service variables remain available when the disks use different roots.
TELEMETRY_STORAGE_ROOT="${TELEMETRY_STORAGE_ROOT:-}"
TELEMETRY_DB_DIR="${TELEMETRY_DB_DIR:-}"
KAFKA_DATA_DIR="${KAFKA_DATA_DIR:-}"
LOGSYNC_DATA_DIR="${LOGSYNC_DATA_DIR:-}"
if [[ -n "$TELEMETRY_STORAGE_ROOT" ]]; then
    TELEMETRY_DB_DIR="${TELEMETRY_DB_DIR:-$TELEMETRY_STORAGE_ROOT/app_data/telemetry_db}"
    KAFKA_DATA_DIR="${KAFKA_DATA_DIR:-$TELEMETRY_STORAGE_ROOT/kafka-data}"
    LOGSYNC_DATA_DIR="${LOGSYNC_DATA_DIR:-$TELEMETRY_STORAGE_ROOT/logsync}"
fi

# component registry: name | directory | type | pm2-app | Bazel load targets
# type defaults to "docker" (compose-managed). "pm2" components are Node apps
# managed via pm2 (4th field = pm2 process name).
# (gg_plot is optional; kafka_base is a base image and grafana-kafka-datasource
#  is a plugin build helper — neither is a runtime service, so both are omitted.)
STACK_COMPONENTS="
kafka|kafka|docker||//apps/telemetry:kafka_load,//apps/telemetry/stack/kafka:kafka_bridge_load
ingest|ingest|docker||//apps/telemetry:mqtt_load,//apps/telemetry:postgres_load,//apps/telemetry:grafana_load,//apps/telemetry/stack/ingest:ingest_load,//apps/telemetry/stack/processors/db_writer:db_writer_load,//apps/telemetry/stack/kafka:query_gateway_load
field_enricher|processors/field_enricher|docker||//apps/telemetry/stack/processors/field_enricher:field_enricher_load
gps_classifier|processors/gps_classifier|docker||//apps/telemetry/stack/processors/gps_classifier:gps_classifier_load
lap_timer|processors/lap_timer|docker||//apps/telemetry/stack/processors/lap_timer:lap_timer_load
track_mapper|processors/track_mapper|docker||//apps/telemetry/stack/processors/track_mapper:track_mapper_load
kafka_test|processors/kafka_test|docker||//apps/telemetry/stack/processors/kafka_test:kafka_test_load
gg_plot|processors/gg_plot|docker||//apps/telemetry/stack/processors/gg_plot:gg_plot_load
car_status|processors/car_status|docker||//apps/telemetry/stack/processors/car_status:car_status_load
board_health|processors/board_health|docker||//apps/telemetry/stack/processors/board_health:board_health_load
events_faults|processors/events_faults|docker||//apps/telemetry/stack/processors/events_faults:events_faults_load
logsync|logsync|docker
viewer|../analysis/database/viewer_tool|pm2|viewer_tool
oauth2_proxy|oauth2_proxy|docker
"

# kafka broker first, then ingest (mosquitto/db/grafana), then the derived-field enricher
CORE_ORDER="kafka ingest field_enricher"
# user-facing apps (pulled logs worker, the Next.js viewer, GitHub sign-in)
APP_ORDER="logsync viewer oauth2_proxy"
ALL_ORDER="kafka ingest field_enricher gps_classifier lap_timer track_mapper kafka_test gg_plot car_status board_health events_faults logsync viewer oauth2_proxy"

# With no storage override, Docker owns the database/Kafka volumes and logsync
# uses its local data directory.

# ----------------------------------------------------------------------------- colors
if [[ -t 1 ]]; then
    C_RESET=$'\033[0m'; C_BOLD=$'\033[1m'; C_DIM=$'\033[2m'
    C_RED=$'\033[31m'; C_GRN=$'\033[32m'; C_YLW=$'\033[33m'; C_CYN=$'\033[36m'
else
    C_RESET=""; C_BOLD=""; C_DIM=""; C_RED=""; C_GRN=""; C_YLW=""; C_CYN=""
fi
say()  { printf '%s\n' "$*"; }
info() { printf '%s==>%s %s\n' "$C_CYN$C_BOLD" "$C_RESET" "$*"; }
ok()   { printf '%s✓%s %s\n'  "$C_GRN" "$C_RESET" "$*"; }
warn() { printf '%s⚠ %s%s\n'  "$C_YLW" "$*" "$C_RESET"; }
err()  { printf '%s✗ %s%s\n'  "$C_RED" "$*" "$C_RESET" >&2; }

# ----------------------------------------------------------------------------- docker plumbing
OS="$(uname)"
SUDO=""   # auto-detected in require_docker: only use sudo if docker needs it

require_docker() {
    if ! command -v docker >/dev/null 2>&1; then
        err "docker is not installed / not on PATH."; exit 1
    fi
    # `docker compose version` only checks the client plugin, so it succeeds on
    # macOS even when Docker Desktop is stopped. Verify the daemon separately
    # before disk checks or image loads produce misleading follow-on errors.
    if docker info >/dev/null 2>&1; then
        SUDO=""
    elif [[ "$OS" == "Linux" ]] && command -v sudo >/dev/null 2>&1 && sudo docker info >/dev/null 2>&1; then
        SUDO="sudo"
    else
        if [[ "$OS" == "Darwin" ]]; then
            err "cannot talk to the docker daemon. Start Docker Desktop and try again."
        else
            err "cannot talk to the docker daemon (is it running? are you in the 'docker' group?)."
        fi
        exit 1
    fi
    if ! $SUDO docker compose version >/dev/null 2>&1; then
        err "docker is reachable but the compose v2 plugin is missing. Install docker-compose-plugin."
        exit 1
    fi
}
dk() { $SUDO docker "$@"; }

compose_in() {  # compose_in <dir> <args...>
    local dir="$1"; shift
    local env_file="$REPO_ROOT/.env"
    # Service env_file does not supply Compose's ${...} interpolation values.
    # Keep teardown available when the local dotenv has been removed.
    [[ -f "$env_file" ]] || env_file=/dev/null
    if [[ ! -f "$dir/docker-compose.yml" && ! -f "$dir/docker-compose.yaml" ]]; then
        warn "no docker-compose.(yml|yaml) in $dir — skipping"; return 1
    fi
    if [[ "$(basename "$dir")" == "ingest" ]]; then
        prepare_orion_schema "$REPO_ROOT" "${1:-}" || return 1
        ( cd "$dir" && $SUDO env "ORION_DB_INIT_SQL=$ORION_DB_INIT_SQL" "ARTEMIS_DB_INIT_SQL=$ARTEMIS_DB_INIT_SQL" docker compose --env-file "$env_file" "$@" )
        return
    fi
    ( cd "$dir" && $SUDO docker compose --env-file "$env_file" "$@" )
}

# The gateway, Grafana and the viewer read one repo-root .env. A missing file
# or a missing key does not stop Compose. Instead, the gateway exits in a
# restart loop and the viewer fails later with an unclear error. So `up` and
# `build` make .env complete before they start a container.
ensure_env() {
    local env_file="$REPO_ROOT/.env" example="$REPO_ROOT/.env.example" key line
    [[ -f "$example" ]] || return 0
    if [[ ! -f "$env_file" ]]; then
        # Do not give the production box the template's known secrets. It may
        # take its values from the shell, so warn and continue as before.
        if [[ -n "${TELEMETRY_STORAGE_ROOT:-}" ]]; then
            warn "$env_file does not exist. Compose gets only shell values. See .env.example for the keys."
            return 0
        fi
        ( umask 077 && cp "$example" "$env_file" ) || { err "Cannot create $env_file"; return 1; }
        ok "Created .env from .env.example. Its values are for local use only."
        return 0
    fi
    local missing=()
    while IFS= read -r line; do
        [[ "$line" =~ ^([A-Za-z_][A-Za-z0-9_]*)= ]] || continue
        key="${BASH_REMATCH[1]}"
        grep -Eq "^[[:space:]]*(export[[:space:]]+)?${key}=" "$env_file" || missing+=("$line")
    done < "$example"
    (( ${#missing[@]} )) || return 0
    # Do not add local placeholder secrets to the production box.
    if [[ -n "${TELEMETRY_STORAGE_ROOT:-}" ]]; then
        warn ".env does not set: ${missing[*]%%=*}. Add them with deployment values (see .env.example)."
        return 0
    fi
    {
        printf '\n# Added by server_devtool.sh from .env.example.\n'
        printf '%s\n' "${missing[@]}"
    } >> "$env_file" || { err "Cannot update $env_file"; return 1; }
    ok "Added missing .env keys from .env.example: ${missing[*]%%=*}"
}

# registry lookups -----------------------------------------------------------
comp_field() {  # comp_field <name> <fieldnum>  -> Nth '|'-separated field
    local name="$1" num="$2" line
    while IFS= read -r line; do
        [[ -z "$line" ]] && continue
        [[ "${line%%|*}" == "$name" ]] || continue
        printf '%s' "$line" | cut -d'|' -f"$num"; return 0
    done <<< "$STACK_COMPONENTS"
    return 1
}
comp_reldir()  { local d; d="$(comp_field "$1" 2)" || return 1; printf '%s/%s' "$SCRIPT_DIR" "$d"; }
comp_type()    { local t; t="$(comp_field "$1" 3)" || return 1; printf '%s' "${t:-docker}"; }
comp_pm2name() { comp_field "$1" 4; }
comp_bazel_targets() { comp_field "$1" 5; }

REPO_ROOT="$(cd "$SCRIPT_DIR/../../.." && pwd)"

ensure_viewer_schema() {
    command -v bazel >/dev/null 2>&1 || { err "bazel is required to generate the viewer schema"; return 1; }
    ( cd "$REPO_ROOT" && bazel build --config=local //lib/codegen/telemetry:server_schema ) || return 1
    ORION_PROTO_PATH="${ORION_PROTO_PATH:-$REPO_ROOT/bazel-bin/lib/codegen/telemetry/can_packets.proto}"
    [[ -f "$ORION_PROTO_PATH" ]] || { err "Selected viewer protobuf does not exist: $ORION_PROTO_PATH"; return 1; }
    ARTEMIS_PROTO_PATH="${ARTEMIS_PROTO_PATH:-$REPO_ROOT/bazel-bin/lib/codegen/telemetry/artemis.proto}"
    [[ -f "$ARTEMIS_PROTO_PATH" ]] || { err "Selected Artemis protobuf does not exist: $ARTEMIS_PROTO_PATH"; return 1; }
    export ORION_PROTO_PATH ARTEMIS_PROTO_PATH
}

bazel_load_component() {
    local name="$1" targets target
    targets="$(comp_bazel_targets "$name")" || return 1
    [[ -n "$targets" ]] || return 1
    command -v bazel >/dev/null 2>&1 || { err "bazel is required to rebuild $name"; return 1; }
    targets="${targets//,/ }"
    for target in $targets; do
        ( cd "$REPO_ROOT" && bazel run --config=local "$target" ) || return 1
    done
}

# ensure node/pm2 are reachable (pm2 components); source nvm if needed
ensure_node() {
    command -v pm2 >/dev/null 2>&1 && command -v npm >/dev/null 2>&1 && return 0
    export NVM_DIR="${NVM_DIR:-$HOME/.nvm}"
    [[ -s "$NVM_DIR/nvm.sh" ]] && . "$NVM_DIR/nvm.sh" >/dev/null 2>&1
    command -v pm2 >/dev/null 2>&1 && command -v npm >/dev/null 2>&1 && return 0
    err "node/npm/pm2 not found on PATH (needed for pm2-managed components like the viewer)."
    return 1
}
# logsync data defaults to its local Compose directory.
ensure_logsync_dirs() {
    if [[ -z "${LOGSYNC_DATA_DIR:-}" ]]; then
        LOGSYNC_DATA_DIR="$SCRIPT_DIR/logsync/data"
    fi
    # Pre-create as the current user so docker doesn't make them root-owned.
    export LOGSYNC_DATA_DIR
    mkdir -p "$LOGSYNC_DATA_DIR/staging" "$LOGSYNC_DATA_DIR/state" 2>/dev/null || true
}
# Ensure the external kafka_data volume exists before bringing Kafka up.
ensure_kafka_dirs() {
    dk volume inspect kafka_data >/dev/null 2>&1 || create_external_volume kafka_data
}
# compose's default project name is the lowercased dir basename with [^a-z0-9_-] stripped
comp_project() {
    local dir; dir="$(comp_reldir "$1")" || return 1
    basename "$dir" | tr '[:upper:]' '[:lower:]' | tr -cd 'a-z0-9_-'
}

# ----------------------------------------------------------------------------- disk safety
docker_root() {
    if [[ "$OS" == "Darwin" ]]; then
        # DockerRootDir is inside Docker Desktop's Linux VM and does not exist
        # on the host. Its sparse disk image ultimately consumes host storage.
        printf '%s\n' "$HOME"
        return
    fi
    local root
    root="$(dk info -f '{{.DockerRootDir}}' 2>/dev/null)"
    [[ -n "$root" && -d "$root" ]] || root="/"
    printf '%s\n' "$root"
}
free_gb() {
    local root available_kb
    root="$(docker_root)"
    available_kb="$(df -Pk "$root" 2>/dev/null | awk 'NR == 2 { print $4 }')"
    [[ "$available_kb" =~ ^[0-9]+$ ]] || return 1
    printf '%s\n' "$((available_kb / 1024 / 1024))"
}

disk_summary() {
    local root free; root="$(docker_root)"
    info "Docker disk usage  ($([[ "$OS" == "Darwin" ]] && printf 'host filesystem' || printf 'root'): $root)"
    dk system df 2>/dev/null || true
    echo
    if ! free="$(free_gb)"; then
        warn "Unable to determine free disk space for $root."
        return
    fi
    if (( ${free:-0} < CRIT_FREE_GB )); then
        err "Only ${free} GB free — CRITICAL. The stack can fail silently. Run: $0 prune-deep"
    elif (( ${free:-0} < MIN_FREE_GB )); then
        warn "Only ${free} GB free (warn threshold ${MIN_FREE_GB} GB). Consider: $0 prune"
    else
        ok "${free} GB free on $root"
    fi
}

# Run before any build. Auto-trims build cache when low; prompts if critical.
preflight_disk() {
    local free
    if ! free="$(free_gb)"; then
        warn "Unable to determine free disk space; continuing without automatic pruning."
        return 0
    fi
    (( ${free:-0} >= MIN_FREE_GB )) && return 0
    warn "Low disk before build: ${free} GB free (< ${MIN_FREE_GB} GB)."
    info "Auto-trimming docker build cache + dangling images..."
    dk builder prune -f >/dev/null 2>&1 || true
    dk image prune -f   >/dev/null 2>&1 || true
    if ! free="$(free_gb)"; then
        warn "Unable to determine free disk space after pruning; continuing."
        return 0
    fi
    ok "After trim: ${free} GB free"
    if (( ${free:-0} < CRIT_FREE_GB )); then
        err "Still only ${free} GB free."
        if confirm "Run a deep prune (remove ALL unused images, keep volumes) now?"; then
            prune_deep
            free="$(free_gb)" || return 0
        fi
    fi
    (( ${free:-0} < CRIT_FREE_GB )) && warn "Disk still critical (${free} GB). Build may fail; continuing."
    return 0
}

prune_safe() {
    info "Safe prune: build cache + dangling images (volumes untouched)"
    dk builder prune -f || true
    dk image prune -f   || true
    ok "Done."; disk_summary
}
prune_deep() {
    info "Deep prune: ALL unused images + build cache (data volumes are protected)"
    dk system prune -af || true   # deliberately NOT --volumes
    ok "Done."; disk_summary
}

# ----------------------------------------------------------------------------- preconditions
ensure_network() {
    dk network inspect "$NETWORK" >/dev/null 2>&1 && return 0
    info "Creating missing external network: $NETWORK"
    dk network create "$NETWORK" >/dev/null
}
# Bind a volume only when its directory was explicitly configured. Otherwise
# use a normal Docker-managed volume, which is portable to laptops and CI.
create_external_volume() {
    local v="$1"
    if [[ "$v" == "telemetry_db" && -n "$TELEMETRY_DB_DIR" ]]; then
        $SUDO mkdir -p "$TELEMETRY_DB_DIR"
        dk volume create --driver local \
            --opt type=none --opt o=bind --opt device="$TELEMETRY_DB_DIR" "$v" >/dev/null
    elif [[ "$v" == "kafka_data" && -n "$KAFKA_DATA_DIR" ]]; then
        if ! mkdir -p "$KAFKA_DATA_DIR" 2>/dev/null; then
            warn "could not create $KAFKA_DATA_DIR — make it writable by uid 1000, or kafka will fail to start"
        fi
        dk volume create --driver local \
            --opt type=none --opt o=bind --opt device="$KAFKA_DATA_DIR" "$v" >/dev/null
    else
        # A plain kafka_data volume inherits the image's appuser ownership.
        dk volume create "$v" >/dev/null
    fi
}
ensure_volumes() {
    local v
    for v in $EXTERNAL_VOLUMES; do
        if ! dk volume inspect "$v" >/dev/null 2>&1; then
            info "Creating missing external volume: $v"
            create_external_volume "$v"
        fi
    done
}
ensure_dashboards() {
    [[ -d "$DASHBOARD_SOURCE_DIR" ]] || \
        warn "Dashboard source not found: $DASHBOARD_SOURCE_DIR (grafana may start empty)"
}
# ingest publishes 5432; a host postgres steals that port. Only relevant before ingest.
free_db_port() {
    if [[ "$OS" == "Linux" ]]; then
        if id postgres >/dev/null 2>&1 && pgrep -u postgres >/dev/null 2>&1; then
            info "Stopping host postgres to free port 5432..."
            $SUDO pkill -u postgres 2>/dev/null || true
        fi
    else
        command -v brew >/dev/null 2>&1 && brew services stop postgresql >/dev/null 2>&1 || true
    fi
}

# ----------------------------------------------------------------------------- lifecycle
# `next build` deletes .next (all but .next/cache) before it compiles, while
# pm2 still serves from it. Copy the old build aside and put it back if the
# build fails, so a failed deploy leaves the running viewer as it was.
# .next/cache is not copied: it is large, and next build keeps it.
build_keeping_previous() {  # build_keeping_previous <dir>
    local dir="$1" next="$1/.next" prev="$1/.next.prev" entry
    # A leftover backup means an earlier build or restore stopped part way.
    # It may hold the only good build, so never delete it here.
    if [[ -e "$prev" ]]; then
        err "$prev exists from an interrupted viewer build. It may hold the last good build."
        err "Check it. Move its contents back into .next, or delete it, then run the build again."
        return 1
    fi
    if [[ -d "$next" ]]; then
        # .next is still whole during the copy. A stop here must remove the
        # partial backup, or the leftover guard blocks every later build.
        trap 'rm -rf "$prev"; exit 130' INT
        trap 'rm -rf "$prev"; exit 143' TERM
        trap 'rm -rf "$prev"; exit 129' HUP
        mkdir -p "$prev" || { trap - INT TERM HUP; return 1; }
        while IFS= read -r -d '' entry; do
            cp -a "$entry" "$prev/" || { err "Cannot back up the viewer build"; rm -rf "$prev"; trap - INT TERM HUP; return 1; }
        done < <(find "$next" -mindepth 1 -maxdepth 1 ! -name cache -print0)
    fi
    # Ctrl-C or a dropped SSH session stops this script before the failure
    # branch below. `next build` has then already deleted the live build, so
    # restore it from the trap too. The traps run while this function waits
    # for the build, so they can read its local variables. A second signal
    # during the restore would start it again and delete the files that it
    # already moved back, so the restore ignores more signals.
    trap 'trap "" INT TERM HUP; restore_previous_build "$next" "$prev"; exit 130' INT
    trap 'trap "" INT TERM HUP; restore_previous_build "$next" "$prev"; exit 143' TERM
    trap 'trap "" INT TERM HUP; restore_previous_build "$next" "$prev"; exit 129' HUP
    if ( cd "$dir" && npm run build ); then
        trap - INT TERM HUP
        rm -rf "$prev"
        return 0
    fi
    # A signal during the restore would leave files in .next.prev, so
    # ignore signals until it is done.
    trap '' INT TERM HUP
    err "viewer build failed"
    restore_previous_build "$next" "$prev"
    trap - INT TERM HUP
    return 1
}

restore_previous_build() {  # restore_previous_build <.next> <.next.prev>
    local next="$1" prev="$2"
    [[ -d "$prev" ]] || return 0
    find "$next" -mindepth 1 -maxdepth 1 ! -name cache -exec rm -rf {} + 2>/dev/null
    mkdir -p "$next"
    find "$prev" -mindepth 1 -maxdepth 1 -exec mv {} "$next/" \; && rmdir "$prev" \
        && warn "Restored the previous viewer build. The running viewer is unchanged."
}

# `npm ci` deletes node_modules first, while pm2 still serves from it. Its
# postinstall then generates the Prisma clients in .prisma again, for the new
# Prisma version. The old copy of each folder stays in .<folder>.prev until the
# new build is complete.
# Rename a folder before the delete. After a stop, a folder and its .prev copy
# are then each complete or gone, never half deleted.
keep_previous_packages() {  # keep_previous_packages <dir>
    local folder
    for folder in node_modules .prisma; do
        [[ -d "$1/$folder" ]] || continue
        mv "$1/$folder" "$1/.${folder#.}.prev" || return 1
    done
}
restore_previous_packages() {  # restore_previous_packages <dir>
    local folder current prev trash
    for folder in node_modules .prisma; do
        current="$1/$folder" prev="$1/.${folder#.}.prev" trash="$1/.${folder#.}.trash"
        [[ -d "$prev" ]] || continue
        rm -rf "$trash"
        if [[ -e "$current" ]]; then mv "$current" "$trash" || return 1; fi
        mv "$prev" "$current" && warn "Restored the previous packages ($folder)."
        rm -rf "$trash"
    done
}
# A stop here must not leave old Prisma clients for the next build to put over
# the new ones. So first rename both folders, then do the slow delete. .prisma
# is first: if only node_modules is left, the next build installs again.
delete_previous_packages() {  # delete_previous_packages <dir>
    local folder
    rm -rf "$1/.prisma.trash" "$1/.node_modules.trash"
    for folder in prisma node_modules; do
        [[ -d "$1/.$folder.prev" ]] || continue
        mv "$1/.$folder.prev" "$1/.$folder.trash"
    done
    rm -rf "$1/.prisma.trash" "$1/.node_modules.trash"
}

build_pm2_component() {  # build_pm2_component <name> <dir>
    local name="$1" dir="$2" lock="$2/package-lock.json" installed="$2/node_modules/.installed-package-lock.json"
    # node_modules must match the lock file, or the build uses old packages
    # without a warning. `installed` is a copy of the lock file from the install.
    if ! cmp -s "$lock" "$installed"; then
        info "Installing $name dependencies (npm ci). The running $name can fail until the build ends ..."
        keep_previous_packages "$dir" || { err "Cannot keep the previous $name packages"; return 1; }
        # No `npm install` as a fallback: it can change the lock file, and then
        # the server runs versions that CI never tested.
        ( cd "$dir" && npm ci ) && cp "$lock" "$installed" \
            || { err "$name dependency install failed"; return 1; }
    fi
    # `next build` deletes the live build before it runs lint and the type
    # check. A failure there would leave the running viewer with no files.
    # So run both checks first, while the old build is still in place.
    if [[ "$name" == "viewer" ]]; then
        # tsc, not `npm run typecheck`: that script regenerates the Prisma
        # clients that the running viewer loads. The build uses the same
        # clients, so check types against them as they are.
        # tsconfig.deploy-check.json leaves out the live build's
        # .next/types, which may name routes that this change removed.
        info "Checking $name (npm run lint, tsc --noEmit) ..."
        ( cd "$dir" && npm run lint \
            && npm exec -- tsc --noEmit --incremental false -p tsconfig.deploy-check.json ) \
            || { err "$name checks failed. The running $name is unchanged."; return 1; }
    fi
    info "Building $name (npm run build) ..."
    if [[ "$name" == "viewer" ]]; then
        build_keeping_previous "$dir" || return 1
    else
        ( cd "$dir" && npm run build ) || { err "$name build failed"; return 1; }
    fi
}

up_pm2_component() {  # up_pm2_component <name> <dir> <build>
    local name="$1" dir="$2" build="$3" app
    app="$(comp_pm2name "$name")"; app="${app:-$name}"
    if [[ "$name" == "viewer" ]]; then ensure_viewer_schema || return 1; fi
    ensure_node || return 1
    if [[ "$build" == "1" ]]; then
        # A `kill -9` during an earlier build leaves the .prev folders there.
        restore_previous_packages "$dir"
        # Ctrl-C or a dropped SSH session also puts the old packages back. The
        # EXIT trap can run outside this function, so its variable is global.
        PACKAGES_DIR="$dir"
        # A second signal would stop the restore between the two folders, so
        # this trap ignores more signals. With `| tee`, Ctrl-C also stops tee,
        # and then each message sends PIPE. This trap also completes the
        # restore below.
        trap 'trap "" INT TERM HUP PIPE; restore_previous_packages "$PACKAGES_DIR"' EXIT
        trap 'exit 130' INT; trap 'exit 143' TERM; trap 'exit 129' HUP
        if ! build_pm2_component "$name" "$dir"; then
            restore_previous_packages "$dir"
            trap - EXIT INT TERM HUP
            return 1
        fi
        trap - EXIT INT TERM HUP
        delete_previous_packages "$dir"
    fi
    info "Starting/reloading $name (pm2: $app) ..."
    ( cd "$dir" && pm2 startOrReload ecosystem.config.js --update-env ) || return 1
    pm2 save >/dev/null 2>&1 || true
}
up_component() {  # up_component <name> <build:1|0>
    local name="$1" build="${2:-0}" dir
    dir="$(comp_reldir "$name")" || { err "unknown component: $name"; return 1; }
    if [[ "$(comp_type "$name")" == "pm2" ]]; then
        up_pm2_component "$name" "$dir" "$build"; return $?
    fi
    ensure_network
    if [[ "$name" == "ingest" ]]; then
        ensure_volumes; ensure_dashboards; free_db_port
    fi
    [[ "$name" == "logsync" ]] && ensure_logsync_dirs
    [[ "$name" == "kafka" ]] && ensure_kafka_dirs
    if [[ "$build" == "1" ]]; then
        preflight_disk
        if [[ -n "$(comp_bazel_targets "$name" 2>/dev/null)" ]]; then
            info "Building + loading $name with Bazel ..."
            bazel_load_component "$name" || return 1
            compose_in "$dir" up --no-build -d
        else
            info "Building + starting $name with its legacy Compose build ..."
            compose_in "$dir" up --build -d
        fi
    else
        info "Starting $name ..."
        compose_in "$dir" up --no-build -d
    fi
}
down_component() {
    local name="$1" dir; dir="$(comp_reldir "$name")" || return 1
    info "Stopping $name ..."
    if [[ "$(comp_type "$name")" == "pm2" ]]; then
        local app; app="$(comp_pm2name "$name")"; app="${app:-$name}"
        # delete (not stop) so it leaves pm2's list entirely, mirroring `compose down`
        ensure_node && pm2 delete "$app" >/dev/null 2>&1 || true
        return 0
    fi
    # Compose cannot read the sign-in proxy's file until its settings are in .env.
    # So do not call Compose for a component that has no containers here.
    local containers
    if containers="$(dk ps -aq --filter "label=com.docker.compose.project=$(comp_project "$name")")" \
        && [[ -z "$containers" ]]; then return 0; fi
    compose_in "$dir" down
}
up_set() {  # up_set <build:1|0> <name...>
    local build="$1"; shift; local n
    if [[ "$build" == "1" && -n "${TELEMETRY_RELEASE_CONFIG:-}" ]]; then
        [[ -n "${TELEMETRY_RELEASE_REFERENCE:-}" ]] || { err "Set TELEMETRY_RELEASE_REFERENCE to the pinned deployment bundle"; return 1; }
        local rollback=()
        [[ "${TELEMETRY_RELEASE_ROLLBACK:-0}" == "1" ]] && rollback=(--rollback)
        run_command schema-prepare --config "$TELEMETRY_RELEASE_CONFIG" --reference "$TELEMETRY_RELEASE_REFERENCE" "${rollback[@]}" || return 1
    fi
    for n in "$@"; do up_component "$n" "$build" || return 1; done
}
stop_all() {
    local rev="" n
    for n in $ALL_ORDER; do rev="$n $rev"; done   # reverse order
    for n in $rev; do
        local dir; dir="$(comp_reldir "$n")"
        if [[ "$(comp_type "$n")" == "pm2" ]]; then
            down_component "$n"
        elif [[ -f "$dir/docker-compose.yml" || -f "$dir/docker-compose.yaml" ]]; then
            down_component "$n"
        fi
    done
    ok "All telemetry stack services stopped (volumes/data kept)."
}
restart_set() {
    local n
    for n in "$@"; do
        local dir; dir="$(comp_reldir "$n")" || continue
        info "Restarting $n ..."
        if [[ "$(comp_type "$n")" == "pm2" ]]; then
            local app; app="$(comp_pm2name "$n")"; app="${app:-$n}"
            if [[ "$n" == "viewer" ]]; then ensure_viewer_schema || return 1; fi
            ensure_node && pm2 reload "$app" --update-env || up_component "$n" 0
        else
            compose_in "$dir" restart 2>/dev/null || up_component "$n" 0
        fi
    done
}

_logs_one() {  # _logs_one <name> <tail> <prefix>   (prefix empty = no fan-out)
    local name="$1" tail="$2" prefix="$3" dir app
    if [[ "$(comp_type "$name")" == "pm2" ]]; then
        ensure_node || return 1
        app="$(comp_pm2name "$name")"; app="${app:-$name}"
        if [[ -n "$prefix" ]]; then pm2 logs "$app" --lines "$tail" 2>&1 | sed "s/^/$prefix/"
        else pm2 logs "$app" --lines "$tail"; fi
    else
        dir="$(comp_reldir "$name")" || return 1
        if [[ -n "$prefix" ]]; then compose_in "$dir" logs -f --tail "$tail" 2>&1 | sed "s/^/$prefix/"
        else compose_in "$dir" logs -f --tail "$tail"; fi
    fi
}
logs_for() {  # logs_for <name...>  (default core); Ctrl-C detaches
    local names=("$@")
    [[ ${#names[@]} -eq 0 ]] && read -ra names <<< "$CORE_ORDER"
    warn "Following logs — press Ctrl-C to DETACH (containers keep running)."; echo
    if [[ ${#names[@]} -eq 1 ]]; then
        _logs_one "${names[0]}" 100 ""
        return
    fi
    # multiple sources → fan out, prefix each. On Ctrl-C kill ONLY our
    # own child tails (never `kill 0`, which could signal the parent shell).
    local pids=() n
    # shellcheck disable=SC2064
    trap 'kill "${pids[@]}" 2>/dev/null; trap - INT TERM' INT TERM
    for n in "${names[@]}"; do
        _logs_one "$n" 50 "${C_DIM}[$n]${C_RESET} " &
        pids+=($!)
    done
    wait
    trap - INT TERM
}

# ----------------------------------------------------------------------------- status / health
status() {
    require_docker
    info "Telemetry stack health"; echo
    printf '%s%-16s %-26s %-12s %s%s\n' "$C_BOLD" "COMPONENT" "CONTAINER" "STATE" "STATUS" "$C_RESET"
    local degraded=0 name proj rows cname state st color rc
    for name in $ALL_ORDER; do
        if [[ "$(comp_type "$name")" == "pm2" ]]; then
            local app pstate pcolor
            app="$(comp_pm2name "$name")"; app="${app:-$name}"
            if ensure_node 2>/dev/null; then
                pstate="$(pm2 jlist 2>/dev/null | python3 -c "import sys,json
try: d=json.load(sys.stdin)
except Exception: d=[]
print(next((p.get('pm2_env',{}).get('status','?') for p in d if p.get('name')=='$app'),'not started'))" 2>/dev/null)"
            else pstate="node/pm2 n/a"; fi
            [[ -z "$pstate" ]] && pstate="unknown"
            case "$pstate" in
                online)          pcolor="$C_GRN" ;;
                stopped|errored) pcolor="$C_RED"; degraded=1 ;;
                "not started")   pcolor="$C_DIM" ;;   # absent, like docker "not created"
                *)               pcolor="$C_YLW" ;;
            esac
            printf '%-16s %-26s %s%-12s%s\n' "$name" "$app (pm2)" "$pcolor" "$pstate" "$C_RESET"
            continue
        fi
        proj="$(comp_project "$name")"
        rows="$(dk ps -a --filter "label=com.docker.compose.project=$proj" \
                  --format '{{.Names}}|{{.State}}|{{.Status}}' 2>/dev/null)"
        if [[ -z "$rows" ]]; then
            printf '%-16s %-26s %s%-12s%s\n' "$name" "-" "$C_DIM" "not created" "$C_RESET"
            continue
        fi
        local first=1
        while IFS='|' read -r cname state st; do
            [[ -z "$cname" ]] && continue
            case "$state" in
                running)
                    if [[ "$st" == *unhealthy* ]]; then color="$C_YLW"; degraded=1; else color="$C_GRN"; fi ;;
                restarting)
                    color="$C_RED"; degraded=1
                    rc="$(dk inspect -f '{{.RestartCount}}' "$cname" 2>/dev/null || echo '?')"
                    st="$st (crash-loop, restarts=$rc)" ;;
                exited|dead) color="$C_RED"; degraded=1 ;;
                *)           color="$C_YLW" ;;
            esac
            local label=""; [[ $first == 1 ]] && label="$name"; first=0
            printf '%-16s %-26s %s%-12s %s%s\n' "$label" "$cname" "$color" "$state" "$st" "$C_RESET"
        done <<< "$rows"
    done
    echo
    if dk network inspect "$NETWORK" >/dev/null 2>&1; then ok "network '$NETWORK' present"
    else warn "network '$NETWORK' MISSING (created automatically on next start)"; fi
    local v
    for v in $EXTERNAL_VOLUMES; do
        if dk volume inspect "$v" >/dev/null 2>&1; then ok "volume '$v' present"
        else warn "volume '$v' MISSING (created automatically on next start)"; fi
    done
    echo
    if (( degraded )); then
        err "Something is unhealthy / crash-looping. If disk is full this is the cause — see below."
    else
        ok "All present containers healthy."
    fi
    echo; disk_summary
}

# ----------------------------------------------------------------------------- helpers
confirm() {
    local q="$1" ans
    printf '%s%s [y/N]%s ' "$C_YLW" "$q" "$C_RESET"; read -r ans
    [[ "$ans" =~ ^[Yy]$ ]]
}
reset_volume() {
    local v="$1"
    dk volume rm "$v" >/dev/null 2>&1 || true
    if [[ "$v" == "telemetry_db" && -n "$TELEMETRY_DB_DIR" ]]; then
        # Bind-mounted on the SSD: `docker volume rm` leaves the data dir, so wipe it explicitly.
        $SUDO rm -rf "$TELEMETRY_DB_DIR"
    fi
    create_external_volume "$v"
    ok "recreated volume $v"
}
cmd_reset_db() {
    require_docker
    warn "This DESTROYS all telemetry timeseries data (telemetry_db)."
    confirm "Proceed?" || { say "Aborted."; return 0; }
    down_component ingest
    reset_volume telemetry_db
    up_set 1 $CORE_ORDER; status
}
cmd_reset_all() {
    require_docker
    err "This DESTROYS telemetry data AND all Grafana dashboards/settings."
    confirm "Are you absolutely sure?" || { say "Crisis averted!"; return 0; }
    down_component ingest
    reset_volume telemetry_db
    reset_volume grafana_storage
    up_set 1 $CORE_ORDER; status
}
usage() { sed -n '3,/^set -uo pipefail/p' "${BASH_SOURCE[0]}" | sed 's/^#\{1,\} \{0,1\}//; /^set -uo pipefail/d'; }

# ----------------------------------------------------------------------------- command dispatch
run_command() {
    local cmd="$1"; shift || true
    case "$cmd" in
        status|ps)   status ;;
        disk|df)     require_docker; disk_summary ;;
        # A failed component must fail the command. Do not report success.
        up|start)
            require_docker; ensure_env || return 1
            up_set 0 $CORE_ORDER || { err "Core stack did not start. See the errors above."; return 1; }
            echo; ok "Core stack up (detached). Logs: $0 logs" ;;
        build|rebuild)
            require_docker; ensure_env || return 1
            if [[ $# -gt 0 ]]; then up_set 1 "$@"; else up_set 1 $CORE_ORDER; fi \
                || { err "Build or start failed. See the errors above."; return 1; }
            echo; ok "Built + started (detached). Logs: $0 logs" ;;
        schema-serve)
            require_docker
            if [[ -n "$SUDO" ]]; then set -- --docker-sudo "$@"; fi
            ( cd "$REPO_ROOT" && bazel run --config=local //apps/telemetry/schema_registry:deployed_registry_binary -- "$@" ) ;;
        schema-sync)
            ( cd "$REPO_ROOT" && bazel run --config=local //apps/telemetry/schema_registry:catalog_binary -- sync "$@" ) ;;
        schema-prepare)
            require_docker
            ( cd "$REPO_ROOT" && bazel build --config=local //lib/codegen/telemetry:artemis_schema //lib/codegen/telemetry:can_json ) || return 1
            if [[ -n "$SUDO" ]]; then set -- --docker-sudo "$@"; fi
            ( cd "$REPO_ROOT" && bazel run --config=local //apps/telemetry/schema_registry:catalog_binary -- prepare \
                --built-schema-directory "$REPO_ROOT/bazel-bin/lib/codegen/telemetry" "$@" ) ;;
        logs|attach) require_docker; logs_for "$@" ;;
        restart)     require_docker; if [[ $# -gt 0 ]]; then restart_set "$@"; else restart_set $CORE_ORDER; fi ;;
        stop|down)   require_docker; stop_all ;;
        enable)      require_docker; [[ $# -gt 0 ]] || { err "usage: $0 enable <component...>"; return 1; }; up_set 1 "$@" ;;
        apps)        require_docker; up_set 1 $APP_ORDER && { echo; ok "Apps (viewer + logsync + sign-in proxy) built + started."; } ;;
        prune)       require_docker; prune_safe ;;
        prune-deep)  require_docker; prune_deep ;;
        reset-db)    cmd_reset_db ;;
        reset-all)   cmd_reset_all ;;
        help|-h|--help) usage ;;
        *)           err "unknown command: $cmd"; echo; usage; return 1 ;;
    esac
}

# ----------------------------------------------------------------------------- interactive menu
menu() {
    require_docker
    while :; do
        echo
        printf '%s===== Telemetry Server Devtool =====%s\n' "$C_BOLD$C_CYN" "$C_RESET"
        printf '  %sRun & inspect%s\n' "$C_BOLD" "$C_RESET"
        echo  "   1) Status / health + disk"
        echo  "   2) Start core stack          (detached, no rebuild — fast)"
        echo  "   3) Rebuild + start core      (disk-checked build)"
        echo  "   4) Follow logs / attach      (Ctrl-C detaches, keeps running)"
        echo  "   5) Restart core"
        echo  "   6) Stop EVERYTHING           (keeps data)"
        printf '  %sOptional processors%s\n' "$C_BOLD" "$C_RESET"
        echo  "   7) Enable gps_classifier        8) Enable lap_timer"
        echo  "   9) Enable track_mapper          0) Enable kafka_test"
        echo  "   m) Enable gg_plot"
        printf '  %sApps%s\n' "$C_BOLD" "$C_RESET"
        echo  "   v) Rebuild + restart viewer     x) Rebuild + (re)start logsync"
        printf '  %sDisk%s\n' "$C_BOLD" "$C_RESET"
        echo  "   p) Prune (safe: cache + dangling)   P) Prune DEEP (all unused images)"
        printf '  %sDanger zone%s\n' "$C_BOLD" "$C_RESET"
        echo  "   d) Reset telemetry_db (DESTROYS data)   D) Reset db + grafana (DESTROYS dashboards)"
        echo
        echo  "   q) Quit (leaves the stack running)"
        printf '%sSelect: %s' "$C_BOLD" "$C_RESET"
        local opt; read -r opt; echo
        case "$opt" in
            1) status ;;
            2) ensure_env && up_set 0 $CORE_ORDER && ok "Core stack up (detached)." ;;
            3) ensure_env && up_set 1 $CORE_ORDER && ok "Rebuilt + started (detached)." ;;
            4) logs_for $CORE_ORDER ;;
            5) restart_set $CORE_ORDER ;;
            6) stop_all ;;
            7) up_set 1 gps_classifier ;;
            8) up_set 1 lap_timer ;;
            9) up_set 1 track_mapper ;;
            0) up_set 1 kafka_test ;;
            m|M) up_set 1 gg_plot ;;
            v|V) up_set 1 viewer ;;
            x|X) up_set 1 logsync ;;
            p) prune_safe ;;
            P) prune_deep ;;
            d) cmd_reset_db ;;
            D) cmd_reset_all ;;
            q|Q) say "Bye — stack left running. Re-attach with: $0 logs"; break ;;
            "") ;;
            *) warn "Invalid selection." ;;
        esac
    done
}

# ----------------------------------------------------------------------------- entrypoint
if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
    if [[ $# -gt 0 ]]; then
        require_docker
        run_command "$@"
    else
        menu
    fi
fi
