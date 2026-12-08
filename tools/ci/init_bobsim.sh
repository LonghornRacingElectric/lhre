#!/usr/bin/env bash
# Fetch the BobSim submodule, and BobLib inside it, for a CI job.
#
# On 2026-12-08 GitHub hid the BobDyn organization from signed-out users, so
# an anonymous clone of github.com/BobDyn fails. When BOBDYN_READ_TOKEN is set,
# git uses it for github.com/BobDyn URLs only, and only for this command:
# nothing is written to a git config file. When it is not set (pull requests
# from forks get no secrets), the clone is anonymous, as before.
set -euo pipefail

root=$(git rev-parse --show-toplevel)
auth=()
if [[ -n "${BOBDYN_READ_TOKEN:-}" ]]; then
  # The empty extraheader drops the workflow token that actions/checkout
  # stores for github.com, so the BobDyn token is the only credential sent.
  auth=(
    -c "http.https://github.com/.extraheader="
    -c "url.https://x-access-token:${BOBDYN_READ_TOKEN}@github.com/BobDyn/.insteadOf=https://github.com/BobDyn/"
  )
  echo "Fetching BobSim with BOBDYN_READ_TOKEN"
else
  echo "Fetching BobSim anonymously (BOBDYN_READ_TOKEN is not set)"
fi
git -C "$root" "${auth[@]}" submodule update --init --recursive simulation/bobsim
