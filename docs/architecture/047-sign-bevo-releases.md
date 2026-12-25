# ADR-047: A team key signs BEVO releases, and the updater checks it

- **Status:** Accepted; extends [ADR-022](022-bevo-release-intersection.md)
- **Date:** 2026-12

## Context

The [BEVO updater](../../apps/BEVO/updater/README.md) on the car's Raspberry Pi
(the Pi) installs `cand`, `loggerd` and `publishd` from GHCR, the GitHub
container registry. The server profile names a release by its sha256. The
updater checks that sha256 and the sha256 of each file.

That proves that the bytes did not change. It does not prove who built them.
Any person or workflow that can write to GHCR and change the release list of
the server can run a program on the computer that reads the car's CAN buses.

A check on the Pi has these limits:

| Fact | Value |
| ---- | ----- |
| What the updater can use | Python 3.9 or newer, standard library only. No pip and no Docker. |
| What the standard library lacks | A check for public-key signatures. |
| How the updater gets to the Pi | `bazel run //apps/BEVO:deploy`, over SSH. It does not update itself. |
| Size of the Pi bundle | About 8 MB. |
| Network | The car's cellular modem. `startup` has 60 seconds by default for all of its work. |

## Decision

An Ed25519 key signs each release. GitHub keeps the private key in the
`release` environment, which permits only `main`. The public key is pinned in
the updater.

1. The signature covers the exact bytes of `pi_core_manifest.json`. That file
   already holds the sha256 of every other file in the release, and the updater
   already checks them. So one signature covers every byte that the updater
   installs.
2. The CI `publish` job signs the release after it pushes the core image, and
   before it offers the release to a server.
3. The signature has its own tag in the same GHCR repository. The release image
   and its digest do not change. An older updater can still install it.
4. `Updater.install()` checks the signature. Every automatic install and
   reconcile goes through that function. A refusal leaves the installed release
   active.
5. The updater keeps the signature on the Pi, so a later reconcile works with no
   registry.
6. No option skips the check. The admin `override` command does not check the
   signature. It needs a shell on the Pi, and a person with a shell can replace
   the updater.
7. `signature.py` verifies Ed25519 in about 90 lines of Python, from RFC 8032.
   It holds no secret. Its tests use the RFC 8032 vectors and an OpenSSL
   signature.

## Alternatives considered

- **Keyless Sigstore signatures (cosign, or GitHub artifact attestations).**
  This option has real advantages. No secret can leak, and a run from another
  branch gets another identity with no environment setting. We did not choose
  it, for these reasons:
  - The Pi needs a second program. cosign v3.1.6 for linux-arm64 is 138 MB,
    about 17 times the whole Pi bundle. The GitHub CLI can also verify an
    attestation, and its download is smaller (14 MB compressed, v2.107.0).
  - The Pi needs the Sigstore trust root, and Sigstore changes it on its own
    schedule. The last change was in 2025-09. An offline copy on the car can go
    out of date, and then the car refuses good releases. Our own key changes
    only when we change it.
  - The check must work at a track with bad internet. One pinned 32-byte key and
    one small registry request do that. We did not test either Sigstore program
    on a Pi or offline.
- **The `openssl` command on the Pi.** It is reviewed code, but the updater would
  then depend on a host program and its version. The hermetic tests would need
  it too.
- **A signature over the image digest.** The Pi does not keep the image after an
  install. A later reconcile could not check the signature without the registry.
- **A signature in the image, or in the server profile.** The first changes the
  two-layer format that the updater on the car requires. The second makes the
  server responsible for data that it does not need.
- **A check in `override` too.** It stops no attacker, and it removes the only
  way to run a branch build at the track.

## Consequences

- The `release` environment is now part of the security of the car. If its branch
  limit or its reviewers are missing, any person who can push a branch can read
  the key.
- A maintainer must keep a copy of the key and change it if it leaks. The updater
  accepts more than one key, so a change does not stop updates. Each change needs
  a bundle deploy to each Pi.
- A build from a branch cannot get a signature. It can run on the car only with
  `override`. Before this decision, the publish job could run on each branch.
- The signature proves that the publish job on `main` released the files. It does
  not prove that the source or the Bazel remote cache is good.
- A signature has no end date. A server can offer an older signed release, and the
  updater accepts it. A minimum release number can close that gap later.
- Releases from before this decision have no signature. They keep running, but the
  updater does not install them again. The updater README gives the order for the
  first use on a car.
