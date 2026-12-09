#!/usr/bin/env bash
# The runner runs this after every job (ACTIONS_RUNNER_HOOK_JOB_COMPLETED in
# ~/actions-runner/.env). The runner is persistent, so nothing one job leaves
# behind may reach the next: wipe the checkout, then drop stopped containers,
# unused networks, dangling images and anonymous volumes. Named volumes stay,
# which keeps ccache (lhr-autonomy-ccache) and the registry's images, and so
# does anything labeled lhr.keep (the registry container).
set -uo pipefail

workspace=${GITHUB_WORKSPACE:-$HOME/actions-runner/_work/lhre/lhre}
if [ -d "$workspace" ]; then
  # A file a container wrote as a non-root user belongs to one of this user's
  # subordinate uids, which only rootless Docker's user namespace can delete.
  child=${XDG_RUNTIME_DIR:-/run/user/$(id -u)}/dockerd-rootless/child_pid
  if [ -r "$child" ]; then
    nsenter -U --preserve-credentials -t "$(cat "$child")" \
      find "$workspace" -mindepth 1 -delete
  else
    find "$workspace" -mindepth 1 -delete
  fi
fi

docker container prune -f --filter label!=lhr.keep > /dev/null
docker network prune -f > /dev/null
docker image prune -f > /dev/null
docker volume prune -f > /dev/null
echo "job-completed: wiped $workspace and pruned Docker"
