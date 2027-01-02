"""Names of containers, from the Docker socket."""

import json
import sys
import time
import urllib.parse

from lhre_machines.sample.files import Service, plain

LONGEST = 200


class Containers:
    """Asks Docker once for each container."""

    def __init__(self, root="/", clock=time.monotonic):
        self._docker = Service(f"{root.rstrip('/')}/run/docker.sock", "docker", clock)
        self._known = {}
        self._told = None

    def get(self, key):
        """`name`, `image` and `folder` (on this machine) of a container. `key` starts its id."""
        if key not in self._known:
            # The list and not `/containers/{id}/json`, because that answer has the environment variables.
            query = urllib.parse.quote(json.dumps({"id": [key]}))
            try:
                found = self._docker.ask(f"/containers/json?filters={query}")
                if found:
                    self._known[key] = self._describe(found[0])
            except (OSError, LookupError, TypeError, AttributeError) as error:
                if str(error) != self._told:
                    self._told = str(error)
                    print(f"containers have no names: {error!r}", file=sys.stderr)
        # Empty when it just ended.
        return self._known.get(key, {"name": key, "image": None, "folder": None})

    @staticmethod
    def _describe(found):
        folders = (mount.get("Source", "") for mount in found["Mounts"])
        folder = next((path for path in folders if path.startswith("/home/")), None)
        return {"name": plain(found["Names"][0].lstrip("/"), LONGEST), "image": plain(found["Image"], LONGEST),
                "folder": folder and plain(folder, LONGEST)}

    def keep(self, keys):
        """Forget all containers but these."""
        self._known = {key: value for key, value in self._known.items() if key in keys}
