"""Read the last published union without hiding registry failures."""

import argparse
import json
from pathlib import Path
import re
import subprocess
import tarfile
import tempfile

REPOSITORY = "ghcr.io/longhornracingelectric/telemetry-union"


def read_previous(destination, initialize=False):
    result = subprocess.run(["oras", "resolve", REPOSITORY + ":deployment"],
                            capture_output=True, text=True, check=False)
    if result.returncode:
        missing = re.search(r"\b(?:manifest|name)[_ ]unknown\b", result.stderr, re.IGNORECASE)
        denied = re.search(r"unauthorized|forbidden|denied|\b40[13]\b", result.stderr, re.IGNORECASE)
        if initialize and missing and not denied:
            tags = subprocess.run(["oras", "repo", "tags", REPOSITORY], capture_output=True, text=True, check=False)
            if tags.returncode:
                absent = re.search(r"\bname[_ ]unknown\b", tags.stderr, re.IGNORECASE)
                denied = re.search(r"unauthorized|forbidden|denied|\b40[13]\b", tags.stderr, re.IGNORECASE)
                if not absent or denied:
                    raise RuntimeError("Cannot verify an empty union repository. " + tags.stderr.strip())
            elif tags.stdout.strip():
                raise ValueError("The union repository contains releases but has no deployment tag")
            destination.write_text("null\n")
            return
        raise RuntimeError("Cannot read the published union. " + result.stderr.strip())
    digest = result.stdout.strip()
    if not re.fullmatch(r"sha256:[0-9a-f]{64}", digest):
        raise ValueError("The registry returned an invalid union digest")
    reference = REPOSITORY + "@" + digest
    with tempfile.TemporaryDirectory() as temporary:
        subprocess.run(["oras", "pull", reference, "--output", temporary], check=True)
        with tarfile.open(Path(temporary) / "union.tar.gz", "r:gz") as archive:
            source = archive.extractfile("union.json")
            if source is None:
                raise ValueError("The published archive has no union document")
            with source:
                previous = json.load(source)
    previous["reference"] = reference
    destination.write_text(json.dumps(previous, sort_keys=True) + "\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path)
    parser.add_argument("--initialize", action="store_true")
    args = parser.parse_args()
    read_previous(args.destination, args.initialize)


if __name__ == "__main__":
    main()
