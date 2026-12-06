#!/usr/bin/env bash
set -euo pipefail

SCRIPT_ROOT="$(cd "$(dirname "$0")" && pwd)"
BEVO_ROOT="$(cd "$SCRIPT_ROOT/.." && pwd)"
BIN_DIR="${BEVO_BIN_DIR:-$BEVO_ROOT/bin}"
CORE_BIN_DIR="$BIN_DIR"
CORE_RELEASE="${BEVO_CORE_RELEASE:-}"
if [[ -z "$CORE_RELEASE" && -n "${BEVO_CORE_ROOT:-}" ]]; then
  CORE_RELEASE="$BEVO_CORE_ROOT/current"
fi
if [[ -z "$CORE_RELEASE" ]]; then
  echo "Set BEVO_CORE_ROOT or BEVO_CORE_RELEASE to an updater-installed release with reconciliation.json." >&2
  exit 1
fi
if [[ -n "$CORE_RELEASE" ]]; then
  CORE_RELEASE="$(cd "$CORE_RELEASE" && pwd -P)"
  CORE_BIN_DIR="$CORE_RELEASE/bin"
  export BEVO_CORE_RELEASE_ROOT="$CORE_RELEASE"
fi

CAN_IFACE_0="${CAND_CAN_INTERFACE_0:-can0}"
CAN_IFACE_1="${CAND_CAN_INTERFACE_1:-can1}"
LOGGERD_ENABLED="${LOGGERD_ENABLED:-1}"
DASHD_ENABLED="${DASHD_ENABLED:-1}"

export LOGGERD_LOG_DIR="${LOGGERD_LOG_DIR:-$BEVO_ROOT/loggerd/logs}"

pids=()
cleanup() {
  trap - EXIT INT TERM
  for pid in "${pids[@]}"; do
    [[ -z "$pid" ]] || kill "$pid" 2>/dev/null || true
  done
  for pid in "${pids[@]}"; do
    [[ -z "$pid" ]] || wait "$pid" 2>/dev/null || true
  done
  rm -f /tmp/BEVO_cand.sock /tmp/BEVO_cand_publishd.sock /tmp/BEVO_cand_loggerd.sock
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

bins=("$CORE_BIN_DIR/cand" "$CORE_BIN_DIR/publishd")
[[ "$LOGGERD_ENABLED" != 1 ]] || bins+=("$CORE_BIN_DIR/loggerd")
[[ "$DASHD_ENABLED" != 1 ]] || bins+=("$BIN_DIR/dashd")
for bin in "${bins[@]}"; do
  if [[ ! -x "$bin" ]]; then
    echo "Missing binary: $bin" >&2
    echo "Install the Bazel-built executables in $BIN_DIR first." >&2
    exit 1
  fi
done

# All restarts use the physical activation selected above. A publisher or
# dashboard failure must not interrupt acquisition or local logging.
export CAND_USE_MOCK=0 CAND_CAN_INTERFACE_0="$CAN_IFACE_0" CAND_CAN_INTERFACE_1="$CAN_IFACE_1"
restart_at=()
for bin in "${bins[@]}"; do
  "$bin" &
  pids+=("$!")
  restart_at+=(0)
done
while :; do
  for (( i=0; i<${#bins[@]}; i++ )); do
    if [[ -n "${pids[i]}" ]] && ! kill -0 "${pids[i]}" 2>/dev/null; then
      status=0
      wait "${pids[i]}" || status=$?
      echo "$(basename "${bins[i]}") exited ($status); restarting in 5 seconds." >&2
      pids[i]=""
      restart_at[i]=$((SECONDS + 5))
    fi
    if [[ -z "${pids[i]}" ]] && (( SECONDS >= restart_at[i] )); then
      "${bins[i]}" &
      pids[i]=$!
    fi
  done
  sleep .2
done
