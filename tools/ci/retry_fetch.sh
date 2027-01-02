#!/usr/bin/env bash
# Runs a command. If the command fails while Bazel fetches an external
# repository, or while Bazelisk downloads Bazel, waits and runs the command
# one more time. Any other failure keeps its exit status and is not run again.
#
# A network error on a fetch (for example a proxy.golang.org TLS timeout) is
# not a defect in the change, but it fails the job, and in the merge queue it
# removes the PR. Bazel does not keep a failed fetch, so the second run
# fetches again.
#
# Usage: tools/ci/retry_fetch.sh <command> [args...]
# RETRY_FETCH_DELAY sets the wait in seconds before the second run (15 s).
# no set -e: the script reads the exit code of the command and decides.
set -uo pipefail

if [ "$#" -eq 0 ]; then
  echo "usage: $0 <command> [args...]" >&2
  exit 2
fi

delay=${RETRY_FETCH_DELAY:-15}
# Bazel reports a failed fetch on a line that starts with "ERROR: ". Match
# only those lines. A retried download prints a WARNING line, and a failed
# test can print the same words. Neither may start a second run. The color
# codes are optional, for runs with --color=yes.
esc=$'\e'
pattern="^(${esc}\\[[0-9;]*m)*ERROR: .*(An error occurred during the fetch of repository|Error downloading \\[|fetch_repo: )"
# Bazelisk downloads Bazel itself, and its log line starts with the time.
pattern="$pattern|^[0-9/]+ [0-9:]+ could not download Bazel: "
log=$(mktemp)
trap 'rm -f "$log"' EXIT

for attempt in 1 2; do
  "$@" 2>&1 | tee "$log"
  status=${PIPESTATUS[0]}
  if [ "$status" -eq 0 ] || [ "$attempt" -eq 2 ] || ! grep -Eq "$pattern" "$log"; then
    exit "$status"
  fi
  echo "::warning::A fetch of Bazel or of an external repository failed. The command runs again in ${delay} s."
  sleep "$delay"
done
