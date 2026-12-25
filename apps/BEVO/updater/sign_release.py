"""Sign a pushed BEVO core release. Only the CI publish job runs this file.

The signature goes into an annotation of a small OCI index with its own tag.
The release image keeps its digest, so an older updater can still install it.
"""

import argparse
import json
import os
from pathlib import Path
import subprocess
import tempfile

from apps.BEVO.updater.oci import Registry
from apps.BEVO.updater.signature import ANNOTATION, tag, trusted
from apps.BEVO.updater.updater import METADATA_FILES, release_schema, unpack


def release_manifest(layout):
    """Read the image digest and the pi_core_manifest.json bytes that the image carries."""
    def blob(descriptor):
        return (layout / "blobs/sha256" / descriptor["digest"].removeprefix("sha256:")).read_bytes()
    image = json.loads((layout / "index.json").read_bytes())["manifests"][0]
    files = unpack(blob(json.loads(blob(image))["layers"][0]), METADATA_FILES, 2 * 1024 * 1024)
    release_schema(files)
    return image["digest"], files["pi_core_manifest.json"]


def sign(manifest, key):
    with tempfile.NamedTemporaryFile() as message:
        message.write(manifest)
        message.flush()
        # OpenSSL reads the key from stdin, so the key never goes to the disk.
        return subprocess.run(["openssl", "pkeyutl", "-sign", "-rawin", "-inkey", "/dev/stdin", "-in", message.name],
                              input=key.encode(), check=True, stdout=subprocess.PIPE).stdout.hex()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", type=Path, required=True, help="OCI layout of the pushed release")
    parser.add_argument("--repository", default="ghcr.io/longhornracingelectric/bevo-core")
    args = parser.parse_args()
    digest, manifest = release_manifest(args.image)
    value = sign(manifest, os.environ["BEVO_RELEASE_SIGNING_KEY"])
    if not trusted(manifest, value):
        raise SystemExit("BEVO_RELEASE_SIGNING_KEY does not match a key in TRUSTED_KEYS (apps/BEVO/updater/signature.py)")
    subprocess.run(["docker", "buildx", "imagetools", "create", "--annotation", f"index:{ANNOTATION}={value}",
                    "--tag", f"{args.repository}:{tag(manifest)}", f"{args.repository}@{digest}"], check=True)
    # Read it back with the code that runs on the Pi.
    registry = Registry(args.repository, os.environ["BEVO_REGISTRY_USER"], os.environ["BEVO_REGISTRY_TOKEN"])
    if not trusted(manifest, registry.signature(manifest)):
        raise SystemExit("the registry did not return the new signature")
    print(f"Signed {args.repository}@{digest} as {tag(manifest)}")


if __name__ == "__main__":
    main()
