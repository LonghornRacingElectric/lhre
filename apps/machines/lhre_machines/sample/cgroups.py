"""Who uses the CPU and the memory, from the counters of the control groups.

The kernel counts each process in its control group, also one that lives for 1 ms. A list of
processes misses those. The place in the tree says whose work it is:

| Place in the tree       | Owner                                                              |
| ----------------------- | ------------------------------------------------------------------ |
| `lhre*.slice`            | filed: one slice for each job                                      |
| `ci.slice`              | ci                                                                 |
| `user.slice`            | unfiled: the logins. The login screen is system                    |
| `system.slice`          | system: the services                                               |
| `system.slice/docker-*` | unfiled: a container outside a job, if `services` does not name it |
| all others              | unfiled: somebody made them                                        |

Two counters do not agree exactly. `/proc/stat` gives the total, and the control groups give the
parts. The time of the kernel itself is in no control group. So `system` gets what is left of the
total. On a full machine the parts can be about 1% more than the total. Then each part shrinks by
the same factor, and the sum is the total again.
"""

import re
from dataclasses import dataclass, field

from lhre_machines.contract import OWNERS
from lhre_machines.sample.files import folders, read

_CONTAINER = re.compile(r"docker-([0-9a-f]{12})[0-9a-f]*\.scope")
_CACHE = re.compile(r"^(?:active_file|inactive_file|slab_reclaimable) (\d+)$", re.M)
_HELD = re.compile(r"^(anon|shmem) (\d+)$", re.M)
_SESSION = re.compile(r"session-(\w+)\.scope")
_LOGIN = re.compile(r"/user\.slice/user-\d+\.slice/session-(\w+)\.scope(?:/|$)")
_USER = re.compile(r"user-(\d+)\.slice")


@dataclass(slots=True)
class Group:
    key: str
    owner: str
    path: str
    name: str
    top: str  # the folder at the top of the tree that holds it
    usage: int  # microseconds of CPU since it started
    job: dict | None = None
    container: dict | None = None


@dataclass(slots=True)
class Reading:
    """All counters at one moment."""
    seconds: float  # since the start of the machine
    busy: float  # thread-seconds
    threads: int
    tops: dict = field(default_factory=dict)  # name: microseconds of CPU
    groups: dict = field(default_factory=dict)  # path: Group


def session_of(group):
    """The login session of a control group such as `/user.slice/user-1000.slice/session-5.scope`, or None."""
    # Only at this place. Below `user@1000.service`, a user can give a group each name, also that of
    # somebody else's session.
    found = _LOGIN.match(group)
    return found and found[1]


def _usage(path):
    text = read(f"{path}/cpu.stat")
    return None if text is None else int(text.split(maxsplit=2)[1])


def memory(path):
    """The bytes that a control group holds, without the file cache that the kernel can drop."""
    now, parts = read(f"{path}/memory.current"), read(f"{path}/memory.stat")
    if now is None or parts is None:
        return 0
    return max(int(now) - sum(map(int, _CACHE.findall(parts))), 0)


def held(path):
    """Bytes of memory of processes that the kernel counts for a group: their own, and shared with others."""
    sizes = dict(_HELD.findall(read(f"{path}/memory.stat") or ""))
    return int(sizes.get("anon", 0)), int(sizes.get("shmem", 0))


def _top_owner(top):
    if top.startswith("lhre"):
        return "filed"
    return {"ci.slice": "ci", "system.slice": "system", "init.scope": "system"}.get(top, "unfiled")


def _is_person(user_slice):
    # The login screen runs as a system user, or as a user from the range of systemd above 60000.
    found = _USER.fullmatch(user_slice)
    return not found or int(found[1]) == 0 or 1000 <= int(found[1]) < 60000


class Tree:
    """The control groups of a machine."""

    def __init__(self, root, container, is_service):
        self.root = root
        self._container = container  # the first 12 characters of the id -> name, image, folder
        self._is_service = is_service  # a name -> yes or no
        self.service_logins = {}  # path of a login that only holds a service: the name to show

    def fill(self, reading, active):
        """Add all groups to a Reading. `active` maps the name of a control group to its job."""
        for top in folders(self.root):
            path = f"{self.root}/{top}"
            usage = None if top.endswith(".mount") else _usage(path)
            if usage is None:
                continue
            reading.tops[top] = usage
            if top == "ci.slice":
                reading.groups[path] = Group("ci", "ci", path, "CI", top, usage)
            elif top == "user.slice":
                for user in folders(path):
                    owner = "unfiled" if _is_person(user) else "system"
                    self._add(reading, f"{path}/{user}", top, owner, active)
            else:
                self._add(reading, path, top, _top_owner(top), active)
        return reading

    def _add(self, reading, folder, top, owner, active):
        for unit in folders(folder):
            path = f"{folder}/{unit}"
            # systemd puts a-b-c.slice into a-b.slice.
            if unit not in active and any(name.startswith(f"{unit[:-6]}-") for name in active):
                self._add(reading, path, top, owner, active)
                continue
            usage = _usage(path)
            if usage is None:
                continue
            name = unit.removesuffix(".service")
            group = Group(f"service:{name}", owner, path, name, top, usage)
            if unit in active:
                group.job = active[unit]
                group.key, group.owner = f"job:{group.job['id']}", "filed"
            elif found := _CONTAINER.fullmatch(unit):
                group.container = self._container(found[1])
                group.key, group.name = f"container:{found[1]}", group.container["name"]
                if owner != "filed":
                    names = (group.container["name"], group.container["image"] or "")
                    group.owner = "system" if any(map(self._is_service, names)) else "unfiled"
            elif found := _SESSION.fullmatch(unit):
                group.key, group.name = f"login:{found[1]}", f"Login {found[1]}"
                if path in self.service_logins:
                    group.owner, group.name = "system", self.service_logins[path]
            reading.groups[path] = group

    def memory_by_owner(self, reading, used, moved):
        """Bytes for each owner. They add up to `used`. `moved` is how many count for a login, but are in a job."""
        owners = dict.fromkeys(OWNERS, 0)
        for top in reading.tops:
            if _top_owner(top) != "system":
                owners[_top_owner(top)] += memory(f"{self.root}/{top}")
        for group in reading.groups.values():
            if group.owner != _top_owner(group.top):
                part = memory(group.path)
                owners[group.owner] += part
                owners[_top_owner(group.top)] -= part
        owners["filed"] += moved
        owners["unfiled"] -= moved
        # What is not in a login, a job or CI is system.
        owners = {owner: max(part, 0) for owner, part in owners.items()}
        return {owner: int(part) for owner, part in _fit({**owners, "system": 0}, used)[0].items()}


def between(old, new):
    """The seconds between two readings. The uptime has steps of 10 ms, so never less."""
    return max(new.seconds - old.seconds, 0.01)


def _since(now, before):
    # A service that starts again has a new counter.
    return (now - before if now >= before else now) / 1e6


def _rest_owner(top, old, new):
    """Whose load it is when a top folder used more than the groups in it that still live."""
    for path, group in old.groups.items():
        if group.top == top and group.container and group.owner == "unfiled" and path not in new.groups:
            return "unfiled"
    return _top_owner(top)


def load(old, new):
    """Threads in use between two readings: by owner, and by group path."""
    seconds = between(old, new)
    busy = min((new.busy - old.busy) / seconds, new.threads)
    groups = {path: _since(group.usage, old.groups[path].usage if path in old.groups else 0) / seconds
              for path, group in new.groups.items()}
    owners = dict.fromkeys(OWNERS, 0.0)
    for top, usage in new.tops.items():
        rest = _since(usage, old.tops.get(top, 0)) / seconds
        for path, group in new.groups.items():
            if group.top == top:
                owners[group.owner] += groups[path]
                rest -= groups[path]
        owners[_rest_owner(top, old, new)] += max(rest, 0)
    owners, factor = _fit(owners, busy)
    return owners, {path: part * factor for path, part in groups.items()}


def _fit(owners, total):
    """The parts so that they add up to the total, and the factor. The text at the top says how."""
    known = sum(owners.values())
    factor = total / known if known > total else 1
    owners = {owner: part * factor for owner, part in owners.items()}
    owners["system"] += total - sum(owners.values())
    return owners, factor
