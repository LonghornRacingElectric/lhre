"""The load, the work and the events of a machine, in the form of CONTRACT.md."""

import os
import re
import time
from collections import deque
from fnmatch import fnmatchcase

from lhr_machines.contract import PROCESSES, SCHEMA
from lhr_machines.sample import cgroups, hardware
from lhr_machines.sample.about import threads
from lhr_machines.sample.containers import Containers
from lhr_machines.sample.files import number, read, table
from lhr_machines.sample.large_folders import LargeFolders
from lhr_machines.sample.logins import Logins
from lhr_machines.sample.processes import TICKS, command, processes, user

# A service below both limits goes into one group with the kernel.
SMALL_CPU, SMALL_MEMORY = 0.05, 500e6


class Sampler:
    """Reads the load of this machine.

    Each call of `sample` and of `work` gives the mean since the last call of the same function.
    The first call gives the mean since the Sampler began, so wait one interval before it.
    """

    def __init__(self, config, clock=time.time, proc="/proc", sys="/sys", root="/", journal=None):
        self._config, self._clock = config, clock
        self._proc, self._sys, self._root = proc, sys, root.rstrip("/")
        # `kafka` is a unit or a container. `login:PM2*` is a program that somebody left in a login.
        self._services_named = config.get("services", [])
        self._service_programs = [name.removeprefix("login:") for name in self._services_named
                                  if name.startswith("login:")]
        self._logins = Logins(config, proc, root, journal)
        self._containers = Containers(root)
        self._tree = cgroups.Tree(f"{sys}/fs/cgroup", self._containers.get, self._is_service)
        self._nvidia = hardware.Nvidia(sys)
        self._large = LargeFolders(config.get("folders", []), clock())
        self._people = {}  # folder: the last person who worked in it
        self._loads = deque()  # of the last minute: (end, length, unfiled threads)
        self._events = []
        self._missing = set()
        self._waited = self._waiting()
        self._worked = self._read({})
        self._ticks = {(one.pid, one.started): one.ticks
                       for found in self._look(self._worked, {}).values() for one in found}
        self._sampled = self._worked
        self._running = self._services(self._worked)
        self._check_mounts()
        if self._worked.seconds < 600:
            self._event("boot", f"{config['name']} started", self._booted)

    def sample(self, active):
        """The load, as a `sample` record."""
        old, new = self._sampled, self._read(active)
        self._sampled = new
        seconds = cgroups.between(old, new)
        owners, groups = cgroups.load(old, new)
        owners = {owner: round(part, 2) for owner, part in owners.items()}
        jobs = {}
        for path, group in new.groups.items():
            if group.job:
                jobs[group.job["id"]] = round(jobs.get(group.job["id"], 0) + groups[path], 2)
        before, self._waited = self._waited, self._waiting()
        self._loads.append((new.seconds, seconds, owners["unfiled"]))
        while self._loads[0][0] <= new.seconds - 60:
            self._loads.popleft()
        total, used = self._memory()
        gpu = self._nvidia.read() + hardware.jetson_gpu(self._proc, self._sys)
        return {
            "schema": SCHEMA, "kind": "sample", "machine": self._config["name"], "at": int(self._clock()),
            "boot_id": read(f"{self._proc}/sys/kernel/random/boot_id").strip(),
            "interval": round(seconds, 1),
            "cpu": {
                "threads": new.threads, "busy": round(sum(owners.values()), 2), "by_owner": owners, "by_job": jobs,
                "pressure": None if before is None else round((self._waited - before) / 1e4 / seconds, 1),
                "load1": float(read(f"{self._proc}/loadavg").split()[0]),
            },
            "memory": {
                "total": total, "used": used,
                "by_owner": {owner: int(part) for owner, part in self._tree.memory_by_owner(new, used).items()},
            },
            "gpu": gpu,
            "disks": hardware.disks(hardware.mounts(self._proc), self._root),
            "temps": hardware.temperatures(self._sys, gpu),
            "power": hardware.power(self._sys, self._root),
        }

    def work(self, active):
        """What runs, in groups, as a `work` record."""
        old, new = self._worked, self._read(active)
        self._worked = new
        owners, cpu = cgroups.load(old, new)
        found = self._look(new, cpu)
        ticks = {(one.pid, one.started): one.ticks for group in found.values() for one in group}
        share = {key: self._share(key, now, old, new) for key, now in ticks.items()}
        self._ticks = ticks
        users = self._users()
        groups = []
        for path, members in found.items():
            members.sort(key=lambda one: (-(share[one.pid, one.started] or 0), -one.memory))
            groups.append(self._describe(new.groups[path], cpu[path], members, share, users))
        groups.append(self._others(sum(owners.values()), groups))
        groups.sort(key=lambda group: -group["cpu"])
        self._check_mounts()
        self._check_services(new)
        record = {"schema": SCHEMA, "kind": "work", "machine": self._config["name"],
                  "at": int(self._clock()), "groups": groups}
        if folders := self._large.take(self._clock()):
            record["folders"] = [self._with_person(folder, users) for folder in folders]
        return record

    def login_of(self, pid):
        """Who started a process: `at`, `from`, `person` and `key`. None for a service."""
        return self._logins.of_process(pid)

    def events(self):
        """The event records since the last call."""
        events, self._events = self._events, []
        return events

    def unfiled(self):
        """The mean threads of unfiled load in the last minute. None before the first sample."""
        length = sum(seconds for _, seconds, _ in self._loads)
        return sum(seconds * part for _, seconds, part in self._loads) / length if length else None

    def _read(self, active):
        uptime, stat = read(f"{self._proc}/uptime"), read(f"{self._proc}/stat")
        user_, nice, system, _, _, irq, softirq = map(int, stat.split(maxsplit=8)[1:8])
        busy = (user_ + nice + system + irq + softirq) / TICKS
        self._booted = int(re.search(r"^btime (\d+)", stat, re.M)[1])
        reading = cgroups.Reading(float(uptime.split()[0]), busy, threads(stat))
        self._tree.fill(reading, active)
        return reading

    def _memory(self):
        """Total and used bytes. `used` leaves out the file cache."""
        memory = table(read(f"{self._proc}/meminfo"))
        return memory["MemTotal"] * 1024, (memory["MemTotal"] - memory["MemAvailable"]) * 1024

    def _waiting(self):
        """Microseconds that a task waited for CPU since the start. None without that counter (Orin)."""
        text = read(f"{self._proc}/pressure/cpu")
        return text and int(re.search(r"^some .*total=(\d+)", text, re.M)[1])

    def _is_service(self, name):
        return any(fnmatchcase(name, pattern) for pattern in self._services_named)

    def _look(self, reading, cpu):
        """The processes of each group that gets its own line, by path."""
        found = {}
        for path, group in reading.groups.items():
            login = group.key.startswith("login:")
            screen = login and group.owner == "system" and path not in self._tree.service_logins
            if (screen or group.key.startswith("service:")) and not self._is_large(group, cpu.get(path, 0)):
                continue
            if members := processes(self._proc, path):
                found[path] = members
                if login:
                    self._check_login(group, members)
        self._logins.keep({cgroups.session_of(path) for path in found})
        self._containers.keep({group.key.partition(":")[2] for group in reading.groups.values()})
        return found

    def _is_large(self, group, cpu):
        if group.owner == "filed" or cpu >= SMALL_CPU:
            return True
        # The first number includes the file cache. It is one small file, and most services end here.
        held = number(f"{group.path}/memory.current") or 0
        return held >= SMALL_MEMORY and cgroups.memory(group.path) >= SMALL_MEMORY

    def _check_login(self, group, members):
        """A login that runs a program such as PM2 holds a service, and not somebody's work."""
        for pattern in self._service_programs:
            if any(fnmatchcase(one.name, pattern) for one in members):
                group.owner, group.name = "system", pattern.rstrip("*")
                self._tree.service_logins[group.path] = group.name
                return
        self._tree.service_logins.pop(group.path, None)

    def _share(self, key, now, old, new):
        """Threads that a process used since the last look. None when we did not look at it then."""
        before = self._ticks.get(key)
        if before is None:
            if key[1] / TICKS < old.seconds:
                return None
            before = 0
        return (now - before) / TICKS / cgroups.between(old, new)

    def _describe(self, group, cpu, members, share, users):
        names = {number: name for number, (name, _) in users.items()}
        shown = [{
            "pid": one.pid,
            "command": command(self._proc, one, self._config.get("short_commands", False)),
            "cpu": share[one.pid, one.started] and round(share[one.pid, one.started], 2),
            "memory": one.memory,
            "started_at": int(self._booted + one.started / TICKS),
            "user": user(self._proc, one.pid, names),
        } for one in members[:PROCESSES]]
        job, container, login = group.job, group.container, None
        title, folder = group.name, None
        if job:
            title, folder, login = job["title"], job["folder"], job["login"]
        elif container:
            folder = container["folder"] and self._short(container["folder"], users)
        elif group.owner == "unfiled":
            title, folder = self._place(group.name, shown, users)
            session = cgroups.session_of(group.path)
            login = session and self._logins.of_session(session)
        person = job["person"] if job else login and login["person"]
        if folder and person:
            self._people[folder] = person
        return {
            "key": group.key, "owner": group.owner, "job": job and job["id"], "title": title,
            "cpu": round(cpu, 2), "memory": cgroups.memory(group.path), "cpu_seconds": round(group.usage / 1e6, 1),
            "started_at": job["started_at"] if job else self._booted + min(one.started for one in members) // TICKS,
            "nice": members[0].nice, "folder": folder, "login": login,
            "container": container and {"name": container["name"], "image": container["image"]},
            "processes": shown,
        }

    def _others(self, busy, groups):
        """The kernel and the small services, so that the groups add up to the machine."""
        used = self._memory()[1]
        return {
            "key": "service:other", "owner": "system", "job": None, "title": "Kernel and small services",
            "cpu": round(max(busy - sum(group["cpu"] for group in groups), 0), 2),
            "memory": max(used - sum(group["memory"] for group in groups), 0),
            "cpu_seconds": None, "started_at": None, "nice": None, "folder": None, "login": None,
            "container": None, "processes": [],
        }

    def _place(self, name, shown, users):
        """A title and the work folder of a login. `shown` has its processes, the busiest first."""
        homes = {home for _, home in users.values()}
        folders = []
        for one in shown:
            try:
                folders.append(os.readlink(f"{self._proc}/{one['pid']}/cwd").removesuffix(" (deleted)"))
            except (FileNotFoundError, ProcessLookupError, PermissionError):  # it just ended, or is not ours
                continue
        if inside := next((folder for folder in folders if folder not in homes | {"/"}), None):
            return _top(self._short(inside, users)), self._short(inside, users)
        # Started in the home folder: `nohup python ~/sweep/run.py` still names its folder.
        for one in shown:
            for path in re.findall(r"(?<![\w.])(?:~|/home/[\w.-]+)/(?!\.)[\w./-]+", one["command"]):
                return _top(self._short(path, users)), "~"
        return (self._short(folders[0], users),) * 2 if folders else (name, None)

    def _users(self):
        """Name and home of each person on this machine, by number."""
        rows = (line.split(":") for line in read(f"{self._root}/etc/passwd").splitlines())
        return {int(row[2]): (row[0], row[5]) for row in rows}

    @staticmethod
    def _short(path, users):
        for _, home in users.values():
            if home.startswith("/home/") and (path == home or path.startswith(f"{home}/")):
                return "~" + path[len(home):]
        return path

    def _with_person(self, folder, users):
        path = self._short(folder["path"], users)
        people = (person for place, person in self._people.items() if f"{place}/".startswith(f"{path}/"))
        return {**folder, "path": path, "person": next(people, None)}

    def _check_mounts(self):
        missing = set(hardware.missing_mounts(self._proc, self._root))
        for mount in sorted(missing - self._missing):
            self._event("disk", f"Disk {mount} failed to mount")
        for mount in sorted(self._missing - missing):
            self._event("disk", f"Disk {mount} is mounted again")
        self._missing = missing

    def _services(self, reading):
        """The names from the config list `services` that run now."""
        return {group.name for group in reading.groups.values() if group.owner == "system"
                and (group.container or group.path in self._tree.service_logins or self._is_service(group.name))}

    def _check_services(self, reading):
        running = self._services(reading)
        for name in sorted(self._running - running):
            self._event("service", f"{name} stopped")
        for name in sorted(running - self._running):
            self._event("service", f"{name} runs")
        self._running = running

    def _event(self, kind, text, at=None):
        self._events.append({"schema": SCHEMA, "machine": self._config["name"],
                             "at": int(at or self._clock()), "kind": kind, "text": text})


def _top(folder):
    """The folder that names the work: `~/sweep/out/1` gives `~/sweep`."""
    parts = folder.split("/")
    # In ~/agents, each agent has its own folder.
    return "/".join(parts[:3 if parts[:2] == ["~", "agents"] or not parts[0] else 2])
