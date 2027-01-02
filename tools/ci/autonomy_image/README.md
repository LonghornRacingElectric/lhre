# Autonomy CI image

The image that every autonomy job in
[`ci.yml`](https://github.com/LonghornRacingElectric/lhre/blob/main/.github/workflows/ci.yml)
runs in. It is `ros:jazzy-ros-base` with every `rosdep` dependency of the
packages under `autonomy/ros2/src` already installed. The
[`autonomy-image.yml`](https://github.com/LonghornRacingElectric/lhre/blob/main/.github/workflows/autonomy-image.yml)
workflow builds it and pushes it to
`ghcr.io/longhornracingelectric/autonomy-ci`. `ci.yml` pins it by digest.
[ADR-039](../../../docs/architecture/039-autonomy-ci-image.md) records why.

Until December 2026 each of the five autonomy jobs started from the plain
ROS image and installed about 270 MB of packages. That install step took
1.6 to 2.4 minutes. About one job in three got a slow Ubuntu mirror, at
about 800 kB/s. Then the step took 4 to 5 minutes longer, and someone ran
the job again by hand.

| File | What it does |
| ---- | ------------ |
| [`Dockerfile`](https://github.com/LonghornRacingElectric/lhre/blob/main/tools/ci/autonomy_image/Dockerfile) | Builds the image from the pinned base |
| [`Dockerfile.dockerignore`](https://github.com/LonghornRacingElectric/lhre/blob/main/tools/ci/autonomy_image/Dockerfile.dockerignore) | Cuts the build context to the install script and the `package.xml` files |
| [`install_deps.sh`](https://github.com/LonghornRacingElectric/lhre/blob/main/tools/ci/autonomy_image/install_deps.sh) | Installs the dependencies with `rosdep`. The image build and every job run it. |
| [`compressed_size.py`](https://github.com/LonghornRacingElectric/lhre/blob/main/tools/ci/autonomy_image/compressed_size.py) | Gives the download size for the workflow's summary |
| [`image_test.py`](https://github.com/LonghornRacingElectric/lhre/blob/main/tools/ci/autonomy_image/image_test.py) | `bazel test //tools/ci/autonomy_image:image_test`. Pins all of the rules below. |

## What is in it

- The base image `ros:jazzy-ros-base@sha256:00b8d47a6e6384a2834e3d01fa87ae767876543baa574f2d64a75c04ea33c698`.
  The test checks that this digest is the one in the `Dockerfile`.
- The dependencies of every `package.xml` under `autonomy/ros2/src`, from
  `install_deps.sh`. It skips `ros_gz_sim` and `ros_gz_bridge`, because CI
  starts no simulator.
- `ccache`, which every autonomy job compiles through
  ([how](../README.md#the-autonomy-compiler-cache)).
- `python3-pytest-rerunfailures`, with which `colcon test` runs a failed
  pytest test again ([why](../../../docs/testing.md#flaky-tests)). `rosdep`
  has no key for it, so no `package.xml` can name it.
- `rosdep`'s cache, in `/root/.ros/rosdep`. `ROS_HOME` points there,
  because GitHub sets `HOME` to `/github/home` in a job container.
- The label `org.opencontainers.image.revision`, with the commit that the
  image was built from.

It does not have BobSim, which each job fetches, or the workspace's source
code. The build context has only the install script and the `package.xml`
files, so no other file in the repo changes the image.

The first image, built on 2026-12-09, is 1,120 MB to download and
3,530 MB unpacked. A job took 38 to 51 s to pull it and start it, against
10 to 15 s for the plain ROS image (one run, in #497).

## How the jobs use it

Each job's `Install dependencies` step runs `install_deps.sh src`. The
script first runs `rosdep check` against the cache in the image:

- If nothing is missing, it stops. It uses no network. `rosdep check`
  took 0.24 s, and the whole step 0 to 1 s.
- If a `package.xml` names a dependency that the image does not have, it
  runs `apt-get update` and `rosdep update`, and installs only what is
  missing. This is the safety net for a dependency that a PR adds before
  the image is rebuilt.

Each job pulls the image with its own `GITHUB_TOKEN`, so the pull works
while the package is private. The workflow-level `packages: read`
permission in `ci.yml` gives the token that access. hil's runner pulls the
same image ([runbook](../hil/README.md#whats-on-hil)).

## How it is rebuilt

`autonomy-image.yml` gates no merge. The jobs pin a digest and still run
`rosdep`, so an old image or a failed build costs time, not a wrong result.

| Run | Builds and checks | Pushes | Tags |
| --- | ----------------- | ------ | ---- |
| PR that changes this folder, a `package.xml` under `autonomy/ros2/src` or the workflow | yes | no | none |
| Push to `main` that changes the same files | yes | yes | `sha-<commit>`, `main` |
| Weekly, Monday 06:17 UTC | yes | yes | `sha-<commit>`, `main` |
| Manual (`workflow_dispatch`), from any branch | yes | yes | `sha-<commit>`, and `main` from `main` only |

A PR run needs no secret, so it works for fork and Dependabot PRs. Every
run checks the built image as a job sees it: `install_deps.sh --check`
with `HOME=/github/home` fails if anything is missing. A run takes about
4 minutes. The weekly run picks up Ubuntu's and ROS's package updates and
new `rosdep` keys.

## Moving the pin

`GITHUB_TOKEN` cannot change a workflow file, so the workflow cannot open
the PR that moves the pin. Its run summary gives the new digest and a
`sed` command instead. To move the pin:

1. Open the summary of the workflow run that pushed the image.
2. On a new branch, run the `sed` command from the repo root. It replaces
   every `autonomy-ci@sha256:` in `ci.yml`.
3. Open a PR with only that change. Its CI runs every job, in the new
   image.

Land a new image alone, so that a break points at the image.

## When a new dependency lands

Declare it in the package's `package.xml`, as before. Then do one of these:

- Merge the PR as it is. Its jobs install the dependency at run time. The
  push to `main` pushes a new image, and a later PR moves the pin.
- Push an image from the PR's branch, and pin it in the same PR:

  ```bash
  gh workflow run autonomy-image.yml --ref <your-branch>
  ```

  Then follow [Moving the pin](#moving-the-pin) on your branch.

Either way, the PR's own run of the workflow builds the image with the new
dependency, so a dependency that `rosdep` cannot install shows there.

## Changing the base image

1. Take the current digest of the `jazzy-ros-base` tag on
   [Docker Hub](https://hub.docker.com/_/ros/tags?name=jazzy-ros-base).
2. Replace the digest in the `Dockerfile` and in
   [What is in it](#what-is-in-it).
3. Push an image from the branch, and move the pin in the same PR.

## Gotchas

- **GitHub created the package as private.** That is GitHub's default for
  a new package. An admin of the package can make it public: open its
  **Package settings**, then select **Change visibility** in
  **Danger Zone**. A public package uses none of the organization's
  package storage, and anyone can pull it without a login. The jobs work
  either way.
- **The digest is an index.** GitHub's runner builds with containerd's
  image store, so the push makes an index with the image and an
  attestation. Pin the index digest that the summary gives. Docker picks
  the `linux/amd64` image from it.
- **The `sha-<commit>` tag can move.** When the weekly run builds a
  commit that already has an image, it moves that tag to the new image.
  Only the digest is fixed.
- **A branch image names a branch commit.** Its revision label is a commit
  that may never reach `main`. After a squash merge, the PR still shows
  that commit.
