#!/usr/bin/env bash
# Runs a command. If the command fails while Bazel fetches an external
# repository, waits and runs the command one more time. Any other failure
# keeps its exit status and is not run again.
#
# A network error on a fetch (for example a proxy.golang.org TLS timeout) is
# not a defect in the change, but it fails the job, and in the merge queue it
# removes the PR. Bazel does not keep a failed fetch, so the second run
# fetches again.
#
# Usage: tools/ci/retry_fetch.sh <command> [args...]
# RETRY_FETCH_DELAY sets the wait in seconds before the second run (15 s).
set -uo pipefail

if [ "$#" -eq 0 ]; then
  echo "usage: $0 <command> [args...]" >&2
  exit 2
fi

delay=${RETRY_FETCH_DELAY:-15}
pattern='An error occurred during the fetch of repository|Error downloading \[|fetch_repo: '
log=$(mktemp)
trap 'rm -f "$log"' EXIT

for attempt in 1 2; do
  "$@" 2>&1 | tee "$log"
  status=${PIPESTATUS[0]}
  if [ "$status" -eq 0 ] || [ "$attempt" -eq 2 ] || ! grep -Eq "$pattern" "$log"; then
    exit "$status"
  fi
  echo "::warning::A fetch of an external repository failed. The command runs again in ${delay} s."
  sleep "$delay"
done
