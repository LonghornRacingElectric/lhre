#!/usr/bin/env bash
# The runner runs this after every job (ACTIONS_RUNNER_HOOK_JOB_COMPLETED in
# ~/actions-runner/.env). The runner is persistent, so nothing one job leaves
# behind may reach the next: wipe the checkout, then drop stopped containers,
# unused networks, dangling images and anonymous volumes. Named volumes stay,
# which keeps ccache (lhr-autonomy-ccache), and so does any container labeled
# lhr.keep.
# no set -e: each cleanup step runs even if the one before it failed.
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
# The job pulls the autonomy CI image from GHCR by digest, so the image has
# no tag, and Docker's classic image store prunes such an image as dangling.
# So tag the newest one: the next job most likely pins the same digest, and
# then it downloads nothing. The tag moves to each newer image, so the older
# ones go.
newest=$(docker images --format '{{.ID}}' ghcr.io/longhornracingelectric/autonomy-ci | head -n 1)
if [ -n "$newest" ]; then
  docker tag "$newest" ghcr.io/longhornracingelectric/autonomy-ci:kept-on-hil
fi
docker image prune -f > /dev/null
docker volume prune -f > /dev/null
echo "job-completed: wiped $workspace and pruned Docker"
