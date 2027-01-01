"""Names of containers, from the Docker socket."""

import json
import sys
import time
import urllib.parse

from lhr_machines.sample.files import ask


class Containers:
    """Asks Docker once for each container."""

    def __init__(self, root="/", clock=time.monotonic):
        self._socket = f"{root.rstrip('/')}/run/docker.sock"
        self._clock = clock
        self._known = {}
        self._silent_until = 0

    def get(self, key):
        """`name`, `image` and `folder` (on this machine) of a container. `key` starts its id."""
        if key in self._known:
            return self._known[key]
        unknown = {"name": key, "image": None, "folder": None}
        if self._clock() < self._silent_until:
            return unknown
        # The list and not `/containers/{id}/json`, because that answer has the environment variables.
        query = urllib.parse.quote(json.dumps({"id": [key]}))
        try:
            answer = ask(self._socket, "docker", f"/containers/json?filters={query}")
        except OSError as error:
            # A Docker that hangs must not hold the collector for 2 s at each container.
            self._silent_until = self._clock() + 60
            print(f"no container names for 60 s: {self._socket}: {error}", file=sys.stderr)
            return unknown
        if not answer:  # it just ended
            return unknown
        mounts = [mount.get("Source", "") for mount in answer[0]["Mounts"]]
        self._known[key] = {"name": answer[0]["Names"][0].lstrip("/"), "image": answer[0]["Image"],
                            "folder": next((path for path in mounts if path.startswith("/home/")), None)}
        return self._known[key]

    def keep(self, keys):
        """Forget all containers but these."""
        self._known = {key: value for key, value in self._known.items() if key in keys}
