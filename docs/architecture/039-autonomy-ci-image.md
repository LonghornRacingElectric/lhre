# ADR-039: The autonomy CI jobs run in a prebuilt image from GHCR

- **Status:** Accepted
- **Date:** 2026-12

## Context

After #496, five autonomy jobs run on each autonomy change: Autonomy
(colcon), two sanitizer jobs, Autonomy BobSim tests and Autonomy clang-tidy.
Each one started from the plain `ros:jazzy-ros-base` image, pinned by
digest, and installed the workspace's `rosdep` dependencies, about 270 MB.
That step took 1.6 to 2.4 minutes. About one job in three got a slow Ubuntu
mirror, at about 800 kB/s. Then the step took 4 to 5 minutes longer, and
someone had to run the job again. The critical path of an autonomy change
was about 8 minutes.

hil already ran Autonomy (colcon) in an image with the dependencies
installed ([ADR-035](035-hil-ci-runner.md)). `setup.sh` built that image on
hil, at whatever time someone ran it, into a registry that only hil could
reach. So hil's image could differ from GitHub's, and only hil could use it.

## Decision

1. `tools/ci/autonomy_image/Dockerfile` builds one image: the pinned
   `ros:jazzy-ros-base`, the dependencies of every `package.xml` under
   `autonomy/ros2/src`, and `ccache`. Its build context is only the install
   script and the `package.xml` files.
2. A separate workflow, `autonomy-image.yml`, builds the image. On a PR it
   only builds and checks it. On a push to `main` that changes its inputs,
   every week and by hand, it pushes the image to
   `ghcr.io/longhornracingelectric/autonomy-ci`. It pushes with
   `GITHUB_TOKEN` and `packages: write`, as the `publish` job in `ci.yml`
   does.
3. Every autonomy job, on hil and on GitHub's runner, pins the image by
   digest in `ci.yml`. A PR moves the pin. The workflow's run summary gives
   the `sed` command for that PR.
4. Every job still runs its install step, through the same script as the
   image build. `rosdep check` against the image's cache finds nothing to
   do and uses no network. A dependency that a PR adds before the image is
   rebuilt is installed at run time.

This replaces the hil-only image and registry that ADR-035 describes. The
rest of ADR-035 does not change.

## Alternatives considered

- **A job in `ci.yml`.** AGENTS.md keeps every merge gate in `ci.yml`. But
  the image is a cache of the dependencies, not a check of a PR's code.
  The jobs pin a digest and keep the install step, so an old image or a
  failed build costs time and never gives a wrong result. In `ci.yml`,
  every PR that changes `ci.yml` would rebuild the image, and a manual
  rebuild would run every job. `workflow_dispatch` from a branch
  also lets a PR push its own image.
- **Pin a tag, such as `main`.** A push to GHCR would then change the
  result of a PR with no commit. That breaks the rule that pinned inputs
  make CI reproducible.
- **Let the workflow open the PR that moves the pin.** `GITHUB_TOKEN` cannot
  change a workflow file, and a PR that it opens does not start CI. A
  GitHub App or a personal token could do both. That is a new credential
  for a one-line change.
- **Keep the pin outside `ci.yml`, in a file that a job reads.** The bot
  could change that file. But the image would be an output of the
  `Changes` job, and a failed `Changes` would leave every autonomy job with
  no image.
- **Cache the `.deb` files with `actions/cache`.** It removes the download,
  but not `apt-get update` or the time that apt takes to unpack and
  configure the packages. GitHub can also evict the cache.
- **Remove the install step from the jobs.** It saves a few seconds. Then a
  PR that adds a dependency fails until someone rebuilds the image and
  moves the pin.

## Consequences

- An autonomy job downloads about 1,120 MB from GHCR in place of the
  plain image and the install. In the first run (#497), pulling and
  starting the image took 38 to 51 s, against 10 to 15 s for the plain
  image. The install step took 0 to 1 s, against 98 to 145 s. The slowest
  autonomy job took 5.7 minutes, against 8.0. That is one run, and
  GitHub's runners vary.
- A new dependency costs install time in each job until a PR moves the pin.
  The weekly run keeps the image near what a fresh install gives.
- GitHub makes the package private when a workflow first pushes it. The
  jobs pull it with their own `GITHUB_TOKEN`, and `ci.yml` grants
  `packages: read` for that. An admin of the package can make it public in
  its settings. Then it uses none of the organization's package storage,
  and anyone can pull it.
- hil pulls the image from GHCR, not from its own registry. `setup.sh host`
  removes the old registry, and the firewall no longer opens its port.
  hil's cleanup hook tags the newest image, so that the next job finds it
  on hil. We did not test this on hil. Until the GitHub App from ADR-035
  exists, every run goes to GitHub's runner unless `AUTONOMY_RUNNER` is
  `hil`.
