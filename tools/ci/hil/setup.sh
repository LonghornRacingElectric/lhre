#!/usr/bin/env bash
# Sets up and runs hil's self-hosted GitHub Actions runner, which runs the
# Autonomy (colcon) CI job. Run on hil from a checkout of this repo, as a
# sudoer; README.md next to this file is the runbook.
#
#   sudo tools/ci/hil/setup.sh host       user, packages, slice, firewall,
#                                         rootless Docker, registry, runner
#   sudo tools/ci/hil/setup.sh register   register with GitHub; reads a
#                                         registration token on stdin
#   sudo tools/ci/hil/setup.sh image      build the CI image, push it to
#                                         hil's local registry
#   sudo tools/ci/hil/setup.sh start|stop|status
#   sudo tools/ci/hil/setup.sh remove     unregister; reads a removal token
#                                         on stdin
#
# Every command is safe to re-run. Tokens come on stdin so they never show
# in ps or shell history.
set -euo pipefail

here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
repo=$(cd "$here/../../.." && pwd)
user=gha-runner
runner_version=2.338.2
runner_sha256=baebf204307bac6193480852732f0aba2ae97b6c5597c244f4d5558390147c40
registry_image=registry:3@sha256:29172d09b5bc18e830ee72cb587f969766f6305b479daacab52575e1bbc27469
# The job's image on hil. ci.yml names the same tag (hil_test checks).
ci_image=localhost:5000/lhr-autonomy-ci:3
repo_url=https://github.com/LonghornRacingElectric/lhre

if [ "$(id -u)" -ne 0 ]; then
  echo "setup.sh: run it with sudo" >&2
  exit 1
fi

uid() { id -u "$user"; }

# Runs a command as the runner user, with what systemctl --user and rootless
# Docker need, from its home directory.
as_user() {
  local u
  u=$(uid)
  sudo -u "$user" -H env XDG_RUNTIME_DIR="/run/user/$u" \
    DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/$u/bus" \
    DOCKER_HOST="unix:///run/user/$u/docker.sock" \
    PATH=/usr/local/bin:/usr/bin:/bin \
    bash -c 'cd ~ && exec "$@"' bash "$@"
}

host() {
  local docker_version u home
  # Rootless Docker's helpers, at the installed docker-ce's version so
  # nothing else on hil moves.
  docker_version=$(dpkg-query -W -f='${Version}' docker-ce)
  apt-get install -y --no-install-recommends uidmap slirp4netns \
    "docker-ce-rootless-extras=$docker_version"

  # Its own user, never electric (passwordless sudo) and never in the docker
  # group (root-equivalent). No password, so nobody logs in as it.
  if ! id -u "$user" > /dev/null 2>&1; then
    useradd --create-home --shell /bin/bash --comment "GitHub Actions runner" "$user"
  fi
  passwd -l "$user" > /dev/null
  if ! grep -q "^$user:" /etc/subuid || ! grep -q "^$user:" /etc/subgid; then
    echo "setup.sh: $user has no subordinate uid/gid range for rootless Docker" >&2
    exit 1
  fi
  u=$(uid)
  home=$(getent passwd "$user" | cut -d: -f6)

  install -d -m 755 /etc/gha-runner
  sed "s/@UID@/$u/g" "$here/egress.nft" > /etc/gha-runner/egress.nft
  install -m 644 "$here/gha-runner-egress.service" /etc/systemd/system/
  install -m 644 "$here/ci.slice" /etc/systemd/system/
  install -D -m 644 "$here/runner-manager.conf" "/etc/systemd/system/user@$u.service.d/ci.conf"
  install -m 755 "$here/hil_mode.py" /usr/local/bin/hil-mode
  systemctl daemon-reload
  systemctl enable --now gha-runner-egress.service
  systemctl reload gha-runner-egress.service

  # Linger starts the user's manager at boot, without a login.
  loginctl enable-linger "$user"
  systemctl start "user@$u.service"
  if [ "$(systemctl show -P Slice "user@$u.service")" != ci.slice ]; then
    # Started before the drop-in existed: restart it into ci.slice.
    systemctl restart "user@$u.service"
  fi

  if ! as_user systemctl --user is-enabled docker.service > /dev/null 2>&1; then
    # --force: the system Docker keeps running beside it, untouched.
    as_user dockerd-rootless-setuptool.sh install --force
  fi
  # daemon.json: cgroupfs, not systemd, because runc's systemd driver asks
  # the user manager for a scope per container, and systemd only lets a user
  # do that from inside user-<uid>.slice, which ci.slice replaces. Containers
  # stay in docker.service's cgroup instead, still inside ci.slice; nothing
  # here sets per-container limits. DNS goes to slirp4netns's forwarder
  # (10.0.2.3), which asks systemd-resolved; Docker's default would copy
  # resolved's upstreams, the LAN router and the tailnet's resolver, which
  # the egress firewall blocks.
  if ! cmp -s "$here/daemon.json" "$home/.config/docker/daemon.json"; then
    install -D -o "$user" -g "$user" -m 644 "$here/daemon.json" "$home/.config/docker/daemon.json"
    chown -R "$user:$user" "$home/.config"
    as_user systemctl --user restart docker.service
  fi
  as_user systemctl --user enable --now docker.service

  # Job containers are pulled every time (the runner always pulls), so the CI
  # image lives in a registry only this host can reach.
  if ! as_user docker container inspect ci-registry > /dev/null 2>&1; then
    as_user docker run -d --name ci-registry --restart always --label lhr.keep=1 \
      -p 127.0.0.1:5000:5000 -v ci-registry:/var/lib/registry "$registry_image" > /dev/null
  fi
  as_user docker start ci-registry > /dev/null

  if [ ! -x "$home/actions-runner/config.sh" ]; then
    as_user bash -c "mkdir -p actions-runner && cd actions-runner &&
      curl -fsSL -o runner.tgz https://github.com/actions/runner/releases/download/v$runner_version/actions-runner-linux-x64-$runner_version.tar.gz &&
      echo '$runner_sha256  runner.tgz' | sha256sum -c - && tar xzf runner.tgz && rm runner.tgz"
  fi
  install -D -o "$user" -g "$user" -m 755 "$here/job-completed.sh" "$home/hooks/job-completed.sh"
  install -D -o "$user" -g "$user" -m 644 "$here/actions-runner.service" \
    "$home/.config/systemd/user/actions-runner.service"
  chown -R "$user:$user" "$home/.config"
  as_user systemctl --user daemon-reload
  if [ -f "$home/actions-runner/.runner" ]; then
    as_user systemctl --user enable --now actions-runner.service
  else
    echo "setup.sh: host is ready; register the runner next (README.md)"
  fi
}

read_token() {
  local token
  IFS= read -r token || true
  token=${token%$'\r'}
  if [ -z "$token" ]; then
    echo "setup.sh: pass the token on stdin (README.md)" >&2
    exit 2
  fi
  printf '%s\n' "$token"
}

register() {
  local token u
  token=$(read_token)
  u=$(uid)
  as_user systemctl --user stop actions-runner.service || true
  # The token reaches config.sh through the environment, not argv.
  printf '%s\n' "$token" | as_user bash -c 'cd actions-runner && IFS= read -r t &&
    ACTIONS_RUNNER_INPUT_TOKEN=$t ./config.sh --unattended --replace \
      --url "$1" --name hil --labels hil --work _work' bash "$repo_url"
  as_user bash -c "cd actions-runner &&
    sed -i '/^DOCKER_HOST=/d; /^ACTIONS_RUNNER_HOOK_JOB_COMPLETED=/d' .env &&
    echo DOCKER_HOST=unix:///run/user/$u/docker.sock >> .env &&
    echo ACTIONS_RUNNER_HOOK_JOB_COMPLETED=\$HOME/hooks/job-completed.sh >> .env"
  as_user systemctl --user enable --now actions-runner.service
}

remove() {
  local token
  token=$(read_token)
  as_user systemctl --user disable --now actions-runner.service || true
  printf '%s\n' "$token" | as_user bash -c 'cd actions-runner && IFS= read -r t &&
    ACTIONS_RUNNER_INPUT_TOKEN=$t ./config.sh remove'
}

image() {
  # The context is the Dockerfile and the workspace's package.xml files (and
  # ignore markers, so rosdep sees the tree the job sees).
  (cd "$repo" && {
    printf '%s\0' tools/ci/hil/ci.Dockerfile
    find autonomy/ros2/src \( -name package.xml -o -name COLCON_IGNORE \
      -o -name AMENT_IGNORE -o -name CATKIN_IGNORE \) -print0
  } | tar --null -cf - -T -) |
    as_user docker build -f tools/ci/hil/ci.Dockerfile -t "$ci_image" -
  as_user docker push "$ci_image"
}

status() {
  local u
  u=$(uid)
  systemctl --no-pager status gha-runner-egress.service ci.slice "user@$u.service" | head -40 || true
  as_user systemctl --user --no-pager status docker.service actions-runner.service | head -30 || true
  as_user docker ps --format '{{.Names}} {{.Image}} {{.Status}}'
  /usr/local/bin/hil-mode
}

case "${1:-}" in
  host) host ;;
  register) register ;;
  remove) remove ;;
  image) image ;;
  start) as_user systemctl --user start actions-runner.service ;;
  stop) as_user systemctl --user stop actions-runner.service ;;
  status) status ;;
  *)
    sed -n '2,17p' "$0" >&2
    exit 2
    ;;
esac
