# CI runner on hil

The `Autonomy (colcon)` job runs on a self-hosted GitHub Actions runner on
hil, the team's 48-thread HIL box, instead of GitHub's 4-vCPU runner. The
job took 8 to 20 minutes there and grows with every C++ port. Everything
here sets up and runs that runner
([ADR-021](../../../docs/architecture/021-hil-ci-runner.md) records why).

## Where the job runs

`Changes` decides, in its `autonomy_hil` output, and the job's `runs-on` and
image follow it:

| Run | Runner | Image |
| --- | ------ | ----- |
| Push to `main`, weekly, manual, PR from a branch of this repo | hil (`self-hosted`, `hil`) | `localhost:5000/lhr-autonomy-ci:1`, dependencies baked in |
| PR from a fork | `ubuntu-latest` | `ros:jazzy-ros-base`, pinned by digest |
| Anything while the repo variable `AUTONOMY_RUNNER` is `github` | `ubuntu-latest` | the same |

Fork PRs never reach hil: their workflow file is the fork's own, so a fork
could change what runs. The repo also requires approval before any outside
contributor's workflow runs at all (Settings > Actions > General, "Require
approval for all external contributors"). Read a fork PR's changes to
`.github/` before approving its run.

The runner takes one job at a time. GitHub is the queue: a second push waits
for the first job, and a newer push to the same PR cancels the older run.

## What's on hil

`setup.sh host` installs all of it, idempotently, from the checkout at
`~/lhre` on hil. The files here are the source of truth; don't edit the
installed copies.

| Piece | Where | Why |
| ----- | ----- | --- |
| `gha-runner` user | `/home/gha-runner` | Never `electric`, which has passwordless sudo. Not in the `docker` group, which is root on hil. No password. |
| Rootless Docker | the user's `docker.service` (systemd user unit), data in `~/.local/share/docker` | A job's root is `gha-runner`, not hil's root. The system Docker that campaigns use is untouched. |
| `ci.slice` | [`ci.slice`](https://github.com/LonghornRacingElectric/lhre/blob/main/tools/ci/hil/ci.slice), [`runner-manager.conf`](https://github.com/LonghornRacingElectric/lhre/blob/main/tools/ci/hil/runner-manager.conf) | The user's whole systemd manager (runner, Docker, job containers) runs here, beside `system.slice` where campaign containers run: CPU weight 10 against their 100, 16 GB memory cap, no swap. |
| Egress firewall | [`egress.nft`](https://github.com/LonghornRacingElectric/lhre/blob/main/tools/ci/hil/egress.nft) as `/etc/gha-runner/egress.nft`, loaded by `gha-runner-egress.service` | The user, and so every job, reaches the internet only: no tailnet, no LAN, no IPv6, no hil service but DNS. The runner's manager won't start without it. |
| Local registry | container `ci-registry`, `127.0.0.1:5000` | The runner always pulls a job's image, so hil's image has to come from a registry. |
| CI image | [`ci.Dockerfile`](https://github.com/LonghornRacingElectric/lhre/blob/main/tools/ci/hil/ci.Dockerfile) | The fallback's ROS image with every rosdep dependency and ccache installed. |
| ccache | Docker volume `lhr-autonomy-ccache`, mounted at `/ccache` | Warm compiles between jobs. |
| Runner | `~/actions-runner`, user unit `actions-runner.service` | Persistent, labels `self-hosted, Linux, X64, hil`, name `hil`. It updates itself. |
| Cleanup hook | [`job-completed.sh`](https://github.com/LonghornRacingElectric/lhre/blob/main/tools/ci/hil/job-completed.sh) | Wipes the checkout and prunes Docker after every job, so nothing reaches the next one. |
| `hil-mode` | [`hil_mode.py`](https://github.com/LonghornRacingElectric/lhre/blob/main/tools/ci/hil/hil_mode.py) as `/usr/local/bin/hil-mode` | Below. |

The runner is persistent, not ephemeral: re-registering after every job
would need a repo-admin credential stored on hil.

## Sharing hil with sims: `hil-mode`

CI never goes offline; `hil-mode` sets how much it may take. Run it as
`electric` (it uses sudo):

```bash
hil-mode            # show the mode and ci.slice's limits
hil-mode idle       # default: every idle core, a tenth of a sim's share under contention
hil-mode campaign   # only cycles nothing else wants (cpu.idle)
hil-mode quiet      # only NUMA node 1 (CPUs 12-23, 36-47), for timing runs pinned to node 0
```

The setting lasts until the next `hil-mode` or reboot (back to idle). Use
`campaign` for gate and fault campaigns, `quiet` for anything whose timing
you'll report, and go back to `idle` after.

`campaign` protects the campaign, not CI. A job gets only the cycles the
campaign leaves idle, and a campaign that keeps every thread busy leaves
almost none: on 12/5, beside an 8-worker fault campaign (load about 120),
the job's build took 15 minutes and its tests hit the 40-minute timeout.
For a campaign that long, send the job to GitHub for its duration with
`AUTONOMY_RUNNER` ([below](#running-it)) and delete the variable after.
`idle` instead lets a job finish beside a campaign, at the cost of about a
tenth of hil while the job runs.

## Running it

All on hil as `electric`, from the checkout at `~/lhre` (pull it first):

```bash
cd ~/lhre
sudo tools/ci/hil/setup.sh status   # firewall, slice, Docker, runner, mode
sudo tools/ci/hil/setup.sh stop     # stop taking jobs (one in progress is cancelled)
sudo tools/ci/hil/setup.sh start
sudo tools/ci/hil/setup.sh host     # (re)install everything after changing files here
```

While hil is down or stopped, send the job to GitHub's runner, or it queues
until hil returns (and fails after a day):

```bash
gh variable set AUTONOMY_RUNNER --body github -R LonghornRacingElectric/lhre
gh variable delete AUTONOMY_RUNNER -R LonghornRacingElectric/lhre   # back to hil
```

Then re-run the queued jobs. Setting variables needs repo admin.

### Registering or removing the runner

Registration needs a one-hour token from a repo admin. It goes in on stdin
so it never lands in `ps`, a log or shell history:

```bash
# on your machine, as a repo admin
gh api -X POST repos/LonghornRacingElectric/lhre/actions/runners/registration-token --jq .token |
  ssh hil 'sudo ~/lhre/tools/ci/hil/setup.sh register'
```

`register` replaces an existing runner named `hil`. To take it off GitHub
for good, do the same with `.../actions/runners/remove-token` and
`setup.sh remove`.

### Rebuilding the CI image

The job's install step still runs `rosdep install`, so a dependency added
since the image was built is installed at run time and only costs time.
Rebuild when that time adds up, or after changing `ci.Dockerfile`:

```bash
sudo tools/ci/hil/setup.sh image
```

It builds from this checkout's `package.xml` files and pushes to the local
registry under the tag in `setup.sh`. After changing `ci.Dockerfile`, bump
that tag and the one in `ci.yml` together, and push the new image before the
PR runs. `//tools/ci/hil:hil_test` checks the tags match, that the image
starts from the fallback's ROS digest and that both skip the same rosdep
keys.

## Gotchas

- **Rootless Docker uses the cgroupfs driver** ([`daemon.json`](https://github.com/LonghornRacingElectric/lhre/blob/main/tools/ci/hil/daemon.json)).
  runc's systemd driver asks the user's systemd for a scope per container,
  and systemd allows that only from inside `user-<uid>.slice`, which
  `ci.slice` replaces. Containers stay in `docker.service`'s cgroup, inside
  `ci.slice`; `docker run --cpus` and `--memory` do nothing here.
- **Container DNS goes through slirp4netns** (`10.0.2.3`), which asks
  systemd-resolved. Docker's default would hand containers resolved's
  upstreams, the LAN router and the tailnet's resolver, which the firewall
  blocks.
- **A blocked connection from a container times out** instead of failing
  fast: slirp4netns doesn't pass the reject back.
- **The job's container runs as root**, so files it writes belong to
  `gha-runner` on hil. The cleanup hook enters rootless Docker's user
  namespace to delete anything a container wrote as another user.
