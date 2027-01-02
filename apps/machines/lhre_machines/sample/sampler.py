"""The load, the work and the events of a machine, in the form of CONTRACT.md.

Each user of the machine decides what we read here: names of processes, folders, control groups. So
each look has a limit, and a fault in one reading costs only that value (`_part`).
"""

import json
import logging
import os
import re
import time
from collections import deque
from fnmatch import fnmatchcase

from lhre_machines.contract import OWNERS, PROCESSES, SCHEMA
from lhre_machines.sample import cgroups, graphics, hardware
from lhre_machines.sample.about import threads
from lhre_machines.sample.containers import Containers
from lhre_machines.sample.files import number, plain, read, table
from lhre_machines.sample.large_folders import LargeFolders
from lhre_machines.sample.logins import Logins
from lhre_machines.sample.processes import MOST_PROCESSES, TICKS, Commands, held, processes, user

# A service below both limits goes into one group with the kernel.
SMALL_CPU, SMALL_MEMORY = 0.05, 500e6
# The groups with the most load get a line of their own. The server takes 60 lines and 512 kB.
MOST_LINES, MOST_COMMANDS, LARGEST_RECORD = 50, 200, 400_000
MOST_LOOKED_AT = 4000  # processes in one look, for all groups together
LONGEST_PATH = 200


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
        self._commands = Commands(proc)
        self._events, self._faults = [], {}  # a part that fails: the last text, so that one fault is one event
        self._graphics = self._part("GPU", lambda: graphics.Graphics(proc, sys, self._root, clock))
        self._large = LargeFolders(config.get("folders", []), clock())
        self._people = {}  # folder: the last person who worked in it
        self._moved = {}  # path of a job: bytes of it that the kernel counts for a login
        self._loads = deque()  # of the last minute: (end, length, unfiled threads)
        self._missing = set()
        self._waited = self._part("pressure", self._waiting)
        self._sampled = self._worked = self._read({})
        found = self._part("processes", lambda: self._look(self._worked, {}), {})
        self._ticks = {(one.pid, one.started): one.ticks for members in found.values() for one in members}
        self._running = self._services(self._worked)
        self._part("mounts", self._check_mounts)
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
        before, self._waited = self._waited, self._part("pressure", self._waiting)
        waited = None if None in (before, self._waited) else round((self._waited - before) / 1e4 / seconds, 1)
        self._loads.append((new.seconds, seconds, owners["unfiled"]))
        while self._loads[0][0] <= new.seconds - 60:
            self._loads.popleft()
        total, used = self._memory()
        gpu, missing = self._part("GPU", lambda: self._graphics.read(), ([], {}))
        temps = self._part("temperatures", lambda: hardware.temperatures(self._sys, gpu), {"cpu": None, "gpu": None})
        if temps["cpu"] is None:
            missing["temps.cpu"] = "no sensor"
        if waited is None:
            missing["cpu.pressure"] = "this kernel does not count it"
        if any(path not in self._moved for path, _ in _adopted(new)):  # `work` counts them each time
            self._moved = self._part("adopted memory", lambda: self._count_moved(new), {})
        moved = sum(part for path, part in self._moved.items() if path in new.groups)
        return {
            "schema": SCHEMA, "kind": "sample", "machine": self._config["name"], "at": int(self._clock()),
            "boot_id": self._part("boot id", lambda: read(f"{self._proc}/sys/kernel/random/boot_id").strip()),
            "interval": round(seconds, 1),
            "cpu": {
                "threads": new.threads, "busy": round(sum(owners.values()), 2), "by_owner": owners, "by_job": jobs,
                "pressure": waited,
                "load1": self._part("load average", lambda: float(read(f"{self._proc}/loadavg").split()[0])),
            },
            "memory": {
                "total": total, "used": used,
                "by_owner": self._part("memory", lambda: self._tree.memory_by_owner(new, used, moved), dict.fromkeys(OWNERS)),
            },
            "gpu": gpu, "missing": missing,
            "disks": self._part("disks", lambda: hardware.disks(hardware.mounts(self._proc), self._root), []),
            "temps": temps,
            "power": self._part("power", lambda: hardware.power(self._sys, self._root)),
        }

    def work(self, active):
        """What runs, in groups, as a `work` record."""
        old, new = self._worked, self._read(active)
        self._worked = new
        owners, cpu = cgroups.load(old, new)
        found = self._part("processes", lambda: self._look(new, cpu), {})
        ticks = {(one.pid, one.started): one.ticks for members in found.values() for one in members}
        share = {key: self._share(key, now, old, new) for key, now in ticks.items()}
        self._ticks = ticks
        for members in found.values():
            members.sort(key=lambda one: (-(share[one.pid, one.started] or 0), -one.memory))
        users = self._part("users", self._users, {})
        self._moved = self._part("adopted memory", lambda: self._count_moved(new), {})
        # A group without processes just ended.
        paths = [path for path, members in found.items() if members]
        lines = {path: new.groups[path] for path in paths[:MOST_LINES]}
        more = [group for path, group in new.groups.items() if group.owner == "unfiled" and path not in lines
                and found.get(path) != [] and not group.key.startswith("service:")]
        groups = self._describe_all(lines, found, cpu, share, users)
        self._give_back(lines, found, groups)
        groups += self._rest(more, cpu, sum(owners.values()), groups)
        groups.sort(key=lambda group: -group["cpu"])
        self._part("mounts", self._check_mounts)
        self._check_services(new)
        record = {"schema": SCHEMA, "kind": "work", "machine": self._config["name"],
                  "at": int(self._clock()), "groups": groups}
        if folders := self._part("large folders", lambda: self._large.take(self._clock())):
            record["folders"] = [self._with_person(folder, users) for folder in folders]
        return record

    def _part(self, name, call, instead=None):
        """The answer of `call`, or `instead` if it fails. The first time, an event says so."""
        try:
            answer = call()
        except Exception as error:
            text = f"{name} failed: {plain(repr(error), 300)}"
            if self._faults.get(name) != text:
                self._faults[name] = text
                logging.exception("no %s", name)
                self._event("collector", text)
            return instead
        self._faults.pop(name, None)
        return answer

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

    def _count_moved(self, reading):
        """{path of an adopted job: bytes that it holds and that the kernel counts for a login}.

        `lhre adopt` moves processes into the job. Their memory from before stays with the old group, also
        after that login has ended.
        """
        jobs = _adopted(reading)
        if not jobs:
            return {}
        logins = f"{self._tree.root}/user.slice"
        # What the kernel counts for the logins, and none of their processes has.
        left = sum(cgroups.held(logins)) - sum(held(self._proc, processes(self._proc, logins)))
        moved = {}
        for path, _ in jobs:
            part = sum(held(self._proc, processes(self._proc, path))) - sum(cgroups.held(path))
            moved[path] = max(min(part, left), 0)
            left -= moved[path]
        return moved

    def _give_back(self, lines, found, groups):
        """Take the memory of adopted jobs away from the lines of the logins that they came from."""
        left = sum(part for path, part in self._moved.items() if path in lines)
        for (path, group), record in zip(lines.items(), groups, strict=True):
            if left and group.key.startswith("login:"):
                # Own memory that none of the processes here has. It belongs to those that moved away.
                part = min(max(cgroups.held(path)[0] - held(self._proc, found[path])[0], 0), left, record["memory"])
                record["memory"] -= part
                left -= part

    def _waiting(self):
        """Microseconds that a task waited for CPU since the start. None without that counter (Orin)."""
        text = read(f"{self._proc}/pressure/cpu")
        return text and int(re.search(r"^some .*total=(\d+)", text, re.M)[1])

    def _is_service(self, name):
        return any(fnmatchcase(name, pattern) for pattern in self._services_named)

    def _look(self, reading, cpu):
        """The processes of each group that can get a line, by path. Jobs first, then the most load."""
        found, left = {}, MOST_LOOKED_AT
        for path, group in sorted(reading.groups.items(), key=lambda item: (not item[1].job, -cpu.get(item[0], 0))):
            login = group.key.startswith("login:")
            screen = login and group.owner == "system" and path not in self._tree.service_logins
            if (screen or group.key.startswith("service:")) and not self._is_large(group, cpu.get(path, 0)):
                continue
            if left <= 0:
                break
            found[path] = members = processes(self._proc, path, min(left, MOST_PROCESSES))
            left -= len(members)
            if login and members:
                self._check_login(group, members)
        self._logins.keep({group.key.partition(":")[2] for group in reading.groups.values()})
        self._containers.keep({group.key.partition(":")[2] for group in reading.groups.values()})
        self._tree.service_logins = {path: name for path, name in self._tree.service_logins.items() if path in reading.groups}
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

    def _describe_all(self, lines, found, cpu, share, users):
        """The records of these groups, without the processes of the last ones if they get too long."""
        shown = {path: found[path][:PROCESSES] for path in lines}
        members = [one for path in lines for one in shown[path]][:MOST_COMMANDS]
        commands = {}
        if not self._config.get("short_commands"):
            commands = self._part("commands", lambda: self._commands.read(members), {})
        groups, size = [], 0
        for path, group in lines.items():
            record = self._describe(group, cpu[path], found[path], shown[path], commands, share, users)
            size += len(json.dumps(record))
            if size > LARGEST_RECORD:
                record["processes"] = []
            groups.append(record)
        return groups

    def _describe(self, group, cpu, members, shown, commands, share, users):
        names = {number: name for number, (name, _) in users.items()}
        job, container, login = group.job, group.container, None
        title, folder = group.name, None
        if job:
            title, folder, login = job["title"], job["folder"], job["login"]
        elif container:
            folder = container["folder"] and self._short(container["folder"], users)
        elif group.owner == "unfiled":
            title, folder = self._place(group.name, shown, commands, users)
            if group.key.startswith("login:"):
                login = self._logins.of_session(group.key.removeprefix("login:"))
        person = job["person"] if job else login and login["person"]
        if folder and person:
            # The newest folders, because a user can make a new one each minute.
            self._people.pop(folder, None)
            self._people[folder] = person
            if len(self._people) > 1000:
                del self._people[next(iter(self._people))]
        return {
            "key": group.key, "owner": group.owner, "job": job and job["id"], "title": title,
            "cpu": round(cpu, 2), "memory": cgroups.memory(group.path) + self._moved.get(group.path, 0), "cpu_seconds": round(group.usage / 1e6, 1),
            "started_at": job["started_at"] if job else self._booted + min(one.started for one in members) // TICKS,
            "nice": members[0].nice, "folder": folder, "login": login,
            "container": container and {"name": container["name"], "image": container["image"]},
            "processes": [{
                "pid": one.pid, "command": commands.get(one.pid, one.name),
                "cpu": share[one.pid, one.started] and round(share[one.pid, one.started], 2), "memory": one.memory,
                "started_at": int(self._booted + one.started / TICKS), "user": user(self._proc, one.pid, names),
            } for one in shown],
        }

    def _rest(self, more, cpu, busy, groups):
        """The lines for all that has none of its own, so that the lines add up to the machine."""
        rest = []
        if more:
            rest.append(_line("service:more", "unfiled", f"{len(more)} more logins and containers",
                              sum(cpu[group.path] for group in more), sum(cgroups.memory(group.path) for group in more[:MOST_LINES])))
        used = self._memory()[1]
        known = [*groups, *rest]
        rest.append(_line("service:other", "system", "Kernel and small services",
                          max(busy - sum(group["cpu"] for group in known), 0),
                          max(used - sum(group["memory"] for group in known), 0)))
        return rest

    def _place(self, name, shown, commands, users):
        """A title and the work folder of a login. `shown` has its processes, the busiest first."""
        homes = {home for _, home in users.values()}
        folders = []
        for one in shown:
            try:
                folders.append(os.readlink(f"{self._proc}/{one.pid}/cwd").removesuffix(" (deleted)"))
            except OSError:  # it just ended, or its path is too long
                continue
        if inside := next((folder for folder in folders if folder not in homes | {"/"}), None):
            return _top(self._short(inside, users)), self._short(inside, users)
        # Started in the home folder: `nohup python ~/sweep/run.py` still names its folder.
        for one in shown:
            for path in re.findall(r"(?<![\w.])(?:~|/home/[\w.-]+)/(?!\.)[\w./-]+", commands.get(one.pid, "")):
                return _top(self._short(path, users)), "~"
        return (self._short(folders[0], users),) * 2 if folders else (name, None)

    def _users(self):
        """Name and home of each person on this machine, by number."""
        rows = (line.split(":") for line in read(f"{self._root}/etc/passwd").split("\n"))
        return {int(row[2]): (row[0], row[5]) for row in rows if len(row) == 7 and row[2].isdigit()}

    @staticmethod
    def _short(path, users):
        for _, home in users.values():
            if home.startswith("/home/") and (path == home or path.startswith(f"{home}/")):
                path = "~" + path[len(home):]
        return plain(path, LONGEST_PATH)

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


def _adopted(reading):
    """(path, group) of each job whose processes came from a login."""
    # A container or a service stays in its own group, and its memory too.
    return [(path, group) for path, group in reading.groups.items()
            if group.job and "adopted" in group.job["notes"] and group.top.startswith("lhre")]


def _line(key, owner, title, cpu, memory):
    """A line for many groups together."""
    return {"key": key, "owner": owner, "job": None, "title": title, "cpu": round(cpu, 2), "memory": memory,
            "cpu_seconds": None, "started_at": None, "nice": None, "folder": None, "login": None,
            "container": None, "processes": []}


def _top(folder):
    """The folder that names the work: `~/sweep/out/1` gives `~/sweep`."""
    parts = folder.split("/")
    # In ~/agents, each agent has its own folder.
    return "/".join(parts[:3 if parts[:2] == ["~", "agents"] or not parts[0] else 2])
