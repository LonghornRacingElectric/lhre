"""Prints how many bytes a job downloads to pull an image: the sum of its
compressed layers, from the registry's manifest.

    python3 compressed_size.py ghcr.io/longhornracingelectric/autonomy-ci@sha256:...

autonomy-image.yml runs it after the push, with the registry login still in
place, for the run's summary.
"""

import json
import subprocess
import sys


def inspect(ref):
    return json.loads(subprocess.check_output(["docker", "manifest", "inspect", ref]))


def layer_bytes(manifest, fetch):
    """The compressed size of an image manifest, or of the linux/amd64 image
    in an index. `fetch` reads a manifest by its digest."""
    if "manifests" in manifest:
        image = next(
            m
            for m in manifest["manifests"]
            if m.get("platform", {}).get("os") == "linux"
            and m["platform"].get("architecture") == "amd64"
        )
        manifest = fetch(image["digest"])
    return sum(layer["size"] for layer in manifest["layers"])


def main(argv):
    (ref,) = argv
    repo = ref.split("@", 1)[0]
    print(layer_bytes(inspect(ref), lambda digest: inspect(f"{repo}@{digest}")))


if __name__ == "__main__":
    main(sys.argv[1:])
