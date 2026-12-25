# CI runner on hil

The `Autonomy (colcon)` job runs on a self-hosted GitHub Actions runner on
hil, the team's 48-thread HIL box, instead of GitHub's 4-vCPU runner. The
job took 8 to 20 minutes there and grows with every C++ port. Everything
here sets up and runs that runner
([ADR-035](../../../docs/architecture/035-hil-ci-runner.md) records why).

## Where the job runs

`Changes` decides, in its `autonomy_hil` output, and the job's `runs-on`
follows it. [`route.py`](https://github.com/LonghornRacingElectric/lhre/blob/main/tools/ci/hil/route.py)
makes the decision:

| Run | Runner |
| --- | ------ |
| Push to `main`, weekly, manual, merge queue, PR from a branch of this repo, while hil's runner is online | hil (`self-hosted`, `hil`) |
| The same, while hil's runner is offline or `Changes` can't read its status | `ubuntu-latest` |
| PR from a fork | `ubuntu-latest` |
| Anything while the repo variable `AUTONOMY_RUNNER` is `github` | `ubuntu-latest` |
| Anything but a fork PR while `AUTONOMY_RUNNER` is `hil` | hil, without the status check |

On either runner the job runs in the same
[autonomy CI image](../autonomy_image/README.md), by the same digest.

Until the GitHub App below exists, `Changes` can't read the runner's
status, so every job runs on GitHub's runner unless `AUTONOMY_RUNNER` is
`hil`.

Fork PRs never reach hil: their workflow file is the fork's own, so a fork
could change what runs. The repo also requires approval before any outside
contributor's workflow runs at all (Settings > Actions > General, "Require
approval for all external contributors"). Read a fork PR's changes to
`.github/` before approving its run.

`route.py` picks a runner. It does not guard one. A person with write access
can push a branch whose workflow names the `hil` labels, and that job runs on
hil. The unprivileged user, rootless Docker and the egress firewall
([below](#whats-on-hil)) limit what it can reach. Only GitHub can refuse the
job, with an organization runner group that accepts selected workflows. hil's
runner is registered to this repo, so it is in no such group today.

A merge queue run is different
([ADR-037](../../../docs/architecture/037-merge-queue.md)). It comes from a
branch of this repo, and its PR has an approval, so it can run on hil. That
includes a fork PR's code and its `ci.yml`. Review every file that CI
builds or runs in a fork PR before you approve it.

The runner takes one job at a time. GitHub is the queue: a second push waits
for the first job, and a newer push to the same PR cancels the older run.
Merge queue runs wait in the same line as PR and push runs. Each run puts
one job in that line, because the sanitizer, BobSim and clang-tidy jobs
never use hil (below). A warm job took about 11.5 minutes with the
sanitizers and `lhr_sim_bobsim`'s tests in it. Without the sanitizers it
should take about 8.5 minutes, the 11.5 less the 183 s sanitizer step.
Without `lhr_sim_bobsim`'s tests and clang-tidy it may take less again. We
did not measure either. At 8.5 minutes, if more than about 14 autonomy
jobs wait ahead of a queue run, the queue's 120-minute timeout can remove
its PR.

### The sanitizer, BobSim and clang-tidy jobs never use hil

`Autonomy sanitizers (address,undefined)`, `Autonomy sanitizers (thread)`,
`Autonomy BobSim tests` and `Autonomy clang-tidy` always run on
`ubuntu-latest`, whatever `autonomy_hil` says. They use the same image as
the autonomy job.

- hil's runner takes one job at a time. If these jobs followed the
  autonomy job there, each run would put five jobs in hil's line. They
  would run one after the other, and each repeats the install and the
  build, so a run would take longer than the single job did.
- Queue runs would wait behind five jobs for each run ahead of them, not
  one.
- On GitHub's runner these jobs start at once, beside the autonomy job.
  They need no fork rule, since they never run on hil.

The cost is hil's ccache. Each of these jobs builds from nothing. On 12/7
the Sanitizers step, both modes, took 356 s on GitHub's runner and 183 s on
hil with a warm ccache.

## How long it takes

Measured 12/7, one run each, on idle hil and on GitHub's runner, with
`lhr_sim_bobsim`'s tests in parallel:

| Step | hil, empty ccache | hil, warm ccache | GitHub |
| ---- | ----------------- | ---------------- | ------ |
| Install dependencies | 8 s | 8 s | 97 s |
| Build | 127 s | 18 s | 99 s |
| Test | 454 s | 454 s | 293 s |
| Sanitizers | 495 s | 183 s | 356 s |
| Whole job | 18.6 min | 11.5 min | 14.6 min |

With those tests serial (12/5 and 12/6), the whole job took 22.9 min on hil
with an empty ccache, 15.5 min warm, and 16.3 to 18.1 min on GitHub.

These times are from before the sanitizers, `lhr_sim_bobsim`'s tests and
clang-tidy left the job. The Sanitizers row is now the two sanitizer jobs.
In the Test row, `lhr_sim_bobsim`'s part is now Autonomy BobSim tests, and
the clang-tidy part is now Autonomy clang-tidy. All four run on GitHub's
runner only ([above](#the-sanitizer-bobsim-and-clang-tidy-jobs-never-use-hil)).
They are also from before GitHub's runner used the prebuilt image. Now the
install step takes about 1 s there while the image is current. We did not
measure it on hil.

On hil, the prebuilt image and ccache took most of install, build and
sanitizers off the job, and ccache stays warm from job to job. The tests
are the rest.
`lhr_sim_bobsim` runs its three BobSim solver tests at once
([its README](../../../autonomy/ros2/src/lhr_sim_bobsim/README.md)): 293 s on
hil instead of 560 s, 178 s on GitHub instead of 339 s. The slowest of them
takes 271 s alone on hil, so more workers would not help. hil's 2016 cores
still run each test slower than GitHub's runner does. A warm job on hil is
about 3 minutes faster than on GitHub, and a cold one about 4 minutes slower.

## What's on hil

`setup.sh host` installs all of it, idempotently, from the checkout at
`~/lhre` on hil. The files here are the source of truth; don't edit the
installed copies.

| Piece | Where | Why |
| ----- | ----- | --- |
| `gha-runner` user | `/home/gha-runner` | Never `electric`, which has passwordless sudo. Not in the `docker` group, which is root on hil. No password. |
| Rootless Docker | the user's `docker.service` (systemd user unit), data in `~/.local/share/docker` | A job's root is `gha-runner`, not hil's root. The system Docker that campaigns use is untouched. |
| `ci.slice` | [`ci.slice`](https://github.com/LonghornRacingElectric/lhre/blob/main/tools/ci/hil/ci.slice), [`runner-manager.conf`](https://github.com/LonghornRacingElectric/lhre/blob/main/tools/ci/hil/runner-manager.conf) | The user's whole systemd manager (runner, Docker, job containers) runs here, beside `system.slice` where campaign containers run: CPU weight 12 against their 100, 16 GB memory cap, no swap. |
| Egress firewall | [`egress.nft`](https://github.com/LonghornRacingElectric/lhre/blob/main/tools/ci/hil/egress.nft) as `/etc/gha-runner/egress.nft`, loaded by `gha-runner-egress.service` | The user, and so every job, reaches the internet only: no tailnet, no LAN, no IPv6, no hil service but DNS. The runner's manager won't start without it. |
| CI image | pulled from GHCR, by the digest in `ci.yml` | The [autonomy CI image](../autonomy_image/README.md), with every rosdep dependency and ccache installed. The cleanup hook keeps the newest one ([below](#the-ci-image)). |
| ccache | Docker volume `lhr-autonomy-ccache`, mounted at `/ccache` | Warm compiles between jobs. |
| Runner | `~/actions-runner`, user unit `actions-runner.service` | Persistent, labels `self-hosted, Linux, X64, hil`, name `hil`. It updates itself. |
| Cleanup hook | [`job-completed.sh`](https://github.com/LonghornRacingElectric/lhre/blob/main/tools/ci/hil/job-completed.sh) | Wipes the checkout and prunes Docker after every job, so nothing reaches the next one. |
| `hil-mode` | [`hil_mode.py`](https://github.com/LonghornRacingElectric/lhre/blob/main/tools/ci/hil/hil_mode.py) as `/usr/local/bin/hil-mode` | Below. |

The runner is persistent, not ephemeral: re-registering after every job
would need a repo-admin credential stored on hil.

## Sharing hil with sims: `hil-mode`

CI never goes offline, and it never waits on a campaign: `ci.slice` has CPU
weight 12 against the campaign containers' default 100, so when a campaign
keeps every thread busy CI still gets about 11% of hil (roughly 5 threads),
and when it doesn't CI takes every idle thread. `hil-mode` changes where CI
may run. Run it as `electric` (it uses sudo):

```bash
hil-mode            # show the mode and ci.slice's limits
hil-mode idle       # default: all 48 threads at weight 12
hil-mode campaign   # the same limits, named for scripts that start a campaign
hil-mode quiet      # only NUMA node 1 (CPUs 12-23, 36-47), for official gate campaigns and timing runs pinned to node 0
```

The setting lasts until the next `hil-mode` or reboot (back to idle). Use
`quiet` for official gate campaigns and anything whose timing you'll report,
and go back to `idle` after. Ordinary campaigns need no switch.

What the share costs, measured 12/6 with the 8-run parallel gate batch
from the [FMU speed study](../../../autonomy/testing/2026-12-02-fmu-speed-hil/README.md)
(8 autocross runs at once, the most hil runs without changing results),
once alone and once with a warm CI job started 2.5 minutes in:

| Batch | Gates | Batch time | Sim speed (mean) | Lap | Max CTE | Max EKF error | Max pose lag |
| ----- | ----- | ---------- | ---------------- | --- | ------- | ------------- | ------------ |
| Alone | 8/8 | 1174 s | 0.0455x | 35.22 s | 0.198 to 0.208 m | 0.069 to 0.074 m | 38 ms |
| With a CI job | 8/8 | 1230 s (+5%) | 0.0436x (-4%) | 35.22 s | 0.197 to 0.206 m | 0.069 to 0.071 m | 38 ms |

CI averaged 2 threads over the batch. The batch ran 5% longer and its
driving didn't change. The CI job beside it took 24.3 minutes instead of
15.5, almost all of it in the serial tests. Official gate campaigns still
use `quiet`, which keeps CI off the cores they're pinned to.

Campaign mode once gave CI only idle cycles (`cpu.idle`). On 12/5, beside an
8-worker fault campaign (load about 120), that starved the job: its build
took 15 minutes and its tests hit the 40-minute timeout. The weight
replaced it.

## Running it

All on hil as `electric`, from the checkout at `~/lhre` (pull it first):

```bash
cd ~/lhre
sudo tools/ci/hil/setup.sh status   # firewall, slice, Docker, runner, mode
sudo tools/ci/hil/setup.sh stop     # stop taking jobs (one in progress is cancelled)
sudo tools/ci/hil/setup.sh start
sudo tools/ci/hil/setup.sh host     # (re)install everything after changing files here
```

While hil is down or stopped, new jobs go to GitHub's runner by themselves
([Automatic fallback](#automatic-fallback)). A job that was already waiting
for hil keeps waiting until hil returns, and fails after a day. Cancel it
and use "Re-run all jobs", so that `Changes` checks again. "Re-run failed
jobs" keeps the old decision.

To choose the runner by hand, set the repo variable `AUTONOMY_RUNNER`. This
needs repo admin:

```bash
gh variable set AUTONOMY_RUNNER --body github -R LonghornRacingElectric/lhre  # always GitHub's runner
gh variable set AUTONOMY_RUNNER --body hil -R LonghornRacingElectric/lhre     # always hil, no status check
gh variable delete AUTONOMY_RUNNER -R LonghornRacingElectric/lhre             # back to the status check
```

Use `github` when hil's runner is online but jobs fail or hang there. Use
`hil` when the status check is broken but hil is fine. Any other value means
GitHub's runner. Fork PRs never go to hil, whatever the variable says.

## Automatic fallback

A job sent to an offline runner waits in GitHub's queue for up to a day. So
`Changes` asks GitHub's API whether a runner with the `hil` label is
online, and sends the job to GitHub's runner if none is. That endpoint
needs the Administration (read) permission, and `GITHUB_TOKEN` can't have
it. A GitHub App mints the token instead: each run gets a one-hour token
with only that permission, revoked when the job ends.

Every doubt means GitHub's runner, which always works:

| Case | Runner |
| ---- | ------ |
| The app's variable or secret is missing: not created yet, a fork PR, a Dependabot PR | GitHub |
| The token, or the API call, fails or times out (10 s), or the answer is malformed | GitHub |
| No runner with the `hil` label is online | GitHub |
| A runner with the label is online, busy or not | hil |

When the job goes to GitHub's runner for any reason but a fork, `Changes`
adds a notice with the reason to the run's summary page. Neither failure
fails `Changes`, since a failed `Changes` runs every job and fails
`All checks passed`.

What the check can't see:

- **A runner that is online but broken.** GitHub still sees it online, so
  jobs go there. A hung job ends at the 40-minute timeout. If jobs keep
  failing on hil, set `AUTONOMY_RUNNER=github` and fix hil.
- **hil going offline after the check.** The job then waits for hil. Cancel
  it and re-run all jobs.
- **How fast GitHub notices.** `setup.sh stop` signs the runner off at once.
  After a power cut or a lost network, GitHub marks the runner offline only
  when its connection times out. We did not measure how long that takes.

### Creating the app

A repo admin does this once. Creating an app owned by the organization
also needs an organization owner or a GitHub App manager.

1. Open the organization's Settings > Developer settings > GitHub Apps, and
   select New GitHub App.
   - GitHub App name: `lhre-hil-runner-status`, or any free name.
   - Homepage URL: `https://github.com/LonghornRacingElectric/lhre`.
   - Webhook: clear Active.
   - Repository permissions: Administration, Read-only. Leave every other
     permission at No access. GitHub adds Metadata, Read-only, by itself.
   - Where can this GitHub App be installed: Only on this account.
2. On the new app's page, copy the Client ID. Under Private keys, select
   Generate a private key. A `.pem` file downloads.
3. Select Install App, then the organization, then Only select
   repositories, and pick `lhre`.
4. Store the Client ID as a variable and the key as a secret:

   ```bash
   gh variable set HIL_RUNNER_APP_CLIENT_ID --body '<Client ID>' -R LonghornRacingElectric/lhre
   gh secret set HIL_RUNNER_APP_KEY -R LonghornRacingElectric/lhre < <downloaded>.pem
   ```

5. Delete the downloaded `.pem`.
6. Re-run all jobs of a run. The `Changes` log must show
   `Autonomy (colcon) runs on hil: runner hil is online`.

Runs that Dependabot starts get only Dependabot secrets, not Actions
secrets, so its PRs use GitHub's runner.

Anyone with write access can read the key, as with every Actions secret, by
pushing a workflow that prints it. The key only mints tokens with
Administration (read) on `lhre`: they show the repo's settings, collaborators
and runners, and change nothing. To rotate it, generate a new key, update
the secret, then delete the old key on the app's page.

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

### The CI image

hil pulls the same [autonomy CI image](../autonomy_image/README.md) as
GitHub's runner, from GHCR, by the digest in `ci.yml`. That page says how
to rebuild the image and move the pin. hil has nothing to rebuild.

The runner pulls a job's image before every job. When the image is
already on hil, the pull only checks the digest with GHCR. An image pulled
by digest has no tag. With Docker's classic image store,
`docker image prune` deletes such an image. So the cleanup hook tags the
newest autonomy CI image as `kept-on-hil` before it prunes. The next job
most likely pins the same digest, and then it downloads nothing. The tag
moves to each newer image, so an older one goes at the next prune. We did
not measure a pull on hil.

Until December 2026, `setup.sh image` built hil's own image into a
registry on hil, at `127.0.0.1:5000`. After this change, run
`sudo tools/ci/hil/setup.sh host` once on hil. It removes that registry
and its volume, and it reloads the firewall without the registry's port.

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
