#!/usr/bin/env bash
# Fetch the BobSim submodule, and BobLib inside it, for a CI job.
#
#   init_bobsim.sh                 fetch simulation/bobsim at its pin
#   init_bobsim.sh CMD [ARG...]    run CMD with the same access to BobDyn,
#                                  for example `make bump-bobsim REF=...`
#
# On 2026-12-08 GitHub hid the BobDyn organization from signed-out users, so
# an anonymous clone of github.com/BobDyn fails. When BOBDYN_READ_TOKEN is set,
# git uses it for github.com/BobDyn URLs only. The settings go in environment
# variables for this one process tree, not in a git config file, so the token
# does not stay on the runner. When it is not set (pull requests from forks
# get no secrets), git fetches anonymously, as before.
set -euo pipefail

if [[ -n "${BOBDYN_READ_TOKEN:-}" ]]; then
  # The empty extraheader drops the workflow token that actions/checkout
  # stores for github.com, so the BobDyn token is the only credential sent.
  export GIT_CONFIG_COUNT=2
  export GIT_CONFIG_KEY_0=http.https://github.com/.extraheader
  export GIT_CONFIG_VALUE_0=
  export GIT_CONFIG_KEY_1="url.https://x-access-token:${BOBDYN_READ_TOKEN}@github.com/BobDyn/.insteadOf"
  export GIT_CONFIG_VALUE_1=https://github.com/BobDyn/
  echo "Reaching BobDyn with BOBDYN_READ_TOKEN" >&2
else
  echo "Reaching BobDyn anonymously (BOBDYN_READ_TOKEN is not set)" >&2
fi

if (( $# == 0 )); then
  set -- git -C "$(git rev-parse --show-toplevel)" submodule update --init --recursive simulation/bobsim
fi
exec "$@"
