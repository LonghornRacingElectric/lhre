"""A machine in memory for the tests of the queue. Nothing here runs a program."""

import itertools
import json
import os
import pathlib
import tempfile
import unittest

from lhre_machines import contract
from lhre_machines.agentd import Peer
from lhre_machines.jobs import door
from lhre_machines.jobs.queue import Queue
from lhre_machines.jobs.store import write
from lhre_machines.jobs.systemd import SystemdError

NOON = 1798480800  # Dec 28, 2026, 12:00 in Austin
GB = contract.GB
ROOT = Peer(1, 0, 0)
SERVICE, BOX = "render.service", f"docker-{'ab' * 32}.scope"  # work that runs already


def ask(queue, request, peer):
    """One request, through the door and to the queue, as agentd does it."""
    try:
        request = door.check(json.dumps(request))
    except door.Refused as error:
        return door.refusal(error)
    return queue.handle(request, peer)


class Clock:
    def __init__(self, at=NOON):
        self.at = at

    def __call__(self):
        return self.at


class Unit:
    """The processes of one job."""

    instances = itertools.count(1)

    def __init__(self):
        self.instance = next(self.instances)
        self.stopped_while_frozen = False  # If this is a service with ExecStop, systemd of the machine hangs now.
        self.alive, self.frozen = True, False
        self.terms = self.kills = 0
        self.hard_to_stop = False
        self.cpu = 0.0
        self.memory_peak = 0
        self.out_of_memory = 0
        self.main_gone = False


class FakeSystemd:
    """The same calls as jobs.Systemd. It outlives agentd, as the real one does."""

    threads, memory = 48, 60 * GB

    def __init__(self, folder):
        self.place, self.run = pathlib.Path(folder), pathlib.Path(folder) / "run/lhre"
        self.boot_id = "b1"
        self.units = {}  # control group: Unit
        self.starts = []  # each start of a main process, in order
        self.exits = {}  # number: what systemd says about the main process
        self.files = {}  # number: the start file, until the job takes it
        self.filed = {}  # the same, for ever
        self.limit = None  # the memory for all jobs
        self.fails = None  # what systemd answers to the next start
        self.containers = {}
        self.build_groups = {"docker.service": 90_000.0}  # thread-seconds of Docker's service and of the steps of builds
        self.asked = []  # names that went to Docker
        self.processes = {}
        self.late = 0  # so many looks until the processes of `hold` are in the job
        self.let_go_of = []
        self.docker = set()  # job ids that Docker still lists
        self.docker_calls = {}  # number: the time of the last `docker run`
        self.docker_stops = []  # job ids
        self.in_docker_group = True
        self.stopping = False  # the machine shuts down
        self.looks = 0  # how often somebody asked systemd about the machine
        self.bin = "/var/lib/lhre/bin"

    def slice(self, number, spare):
        return f"lhre{'spare' if spare else ''}-j{number}.slice"

    def cgroup(self, number, spare):
        return f"/cg/{self.slice(number, spare)}"

    def file(self, number, uid, gid, start):
        self.files[number] = self.filed[number] = json.loads(json.dumps(start))

    def folder(self, number, uid, gid):
        return self.run / "start" / str(number)

    def can_start(self, number):
        return number in self.files

    def start(self, number, uid, gid, spare, title):
        if self.fails:
            raise SystemdError(self.fails)
        del self.files[number]
        self.starts.append(number)
        self.units[self.cgroup(number, spare)] = Unit()

    def hold(self, number, spare, pids, title):
        self.units[self.cgroup(number, spare)] = self.units[f"{self.cgroup(number, spare)}/scope"] = Unit()
        self.held = pids
        return f"{self.cgroup(number, spare)}/scope"

    def moved(self, pids, cgroup):
        self.late -= 1
        if self.late >= 0:
            return None
        return self.moved_users if self.moved_users is not None else {self.processes[pid]["uid"] for pid in pids}

    def let_go(self, number, cgroup):
        self.let_go_of.append(cgroup)

    def instance(self, cgroup):
        return cgroup in self.units and self.units[cgroup].instance or None

    def alive(self, cgroup):
        return cgroup in self.units and self.units[cgroup].alive

    def usage(self, cgroup):
        unit = self.units.get(cgroup)
        return unit and {"cpu_seconds": unit.cpu, "memory_peak": unit.memory_peak, "disk_written": 0,
                         "out_of_memory": unit.out_of_memory}

    def now(self, cgroup):
        return self.units[cgroup].cpu, self.units[cgroup].memory_peak

    def builds(self):
        return dict(self.build_groups)

    def memory_of_all(self):
        return sum(unit.memory_peak for unit in self.units.values() if unit.alive)

    def limit_all(self, memory):
        self.limit = memory

    def image(self, cgroup):
        return None

    def commit(self, number, uid):
        return None

    def main_is_gone(self, number, uid):
        return any(unit.main_gone for name, unit in self.units.items() if name.endswith(f"-j{number}.slice"))

    def docker_called_at(self, number):
        return self.docker_calls.get(number, 0)

    def docker_has(self, job_id):
        return job_id in self.docker

    def end_containers(self, job_id):
        self.docker_stops.append(job_id)

    def runs(self, pid, start):
        return pid in self.processes and self.processes[pid]["start"] == start

    def ended(self, number):
        found = self.exits.get(number)
        return found and dict(found)

    def stop(self, unit):
        found = self.units.get(f"/cg/{unit}")
        if found:
            found.terms += 1
            found.stopped_while_frozen = found.stopped_while_frozen or found.frozen
            self.exits = {n: e for n, e in self.exits.items() if f"-j{n}.slice" not in unit}  # as the real one

    def kill(self, cgroup):
        self.units[cgroup].kills += 1

    def freeze(self, cgroup, on):
        self.writes = [*getattr(self, "writes", []), cgroup]
        if cgroup in self.units:
            self.units[cgroup].frozen = on

    def forget(self, number, ran=True):
        self.files.pop(number, None)
        self.exits.pop(number, None)

    def log_in_memory(self, number):
        return str(self.place / "memory" / str(number))

    def user(self, uid):
        return "ada", str(self.place / "home"), "/bin/bash"

    def umask(self, pid):
        return 0o002

    def process(self, pid):
        return self.processes.get(pid)

    def tree(self, pid):
        """A process and the one after it, if there is one."""
        self.trees += 1
        return {one: self.processes[one] for one in (pid, pid + 1) if one in self.processes}

    trees = 0  # how often somebody looked at all processes of the machine
    moved_users = None

    def in_a_login(self, cgroup, uid):
        return cgroup.startswith(f"/cg/user.slice/user-{uid}.slice/" if uid else "/cg/user.slice/user-")

    def may_use_docker(self, uid):
        return uid == 0 or self.in_docker_group

    def keep_files_of(self, uid):
        self.lingers = uid

    def is_stopping(self):
        self.looks += 1
        return self.stopping

    def container(self, name):
        self.asked.append(name)
        return self.containers.get(name)


class Machine(unittest.TestCase):
    """A queue on a fake machine named hil, with a clock that only the test moves."""

    config = {"name": "hil", "takes_jobs": True, "services": ["docker"]}

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = pathlib.Path(folder.name)
        # The time of day, which somebody can set, and the seconds since the start of the machine.
        self.clock, self.ticks, self.systemd = Clock(), Clock(5000), FakeSystemd(self.root)
        self.unfiled, self.login = 0.0, {"at": NOON - 60, "from": "ada-pc", "person": "Ada Park", "key": "ada (lhre)"}
        self.peer = Peer(100, os.getuid(), 1000)
        self.start_agentd()
        self.addCleanup(lambda: self.queue.close())

    def start_agentd(self, **config):
        """A new agentd on the same machine: after the first start, a crash or an update."""
        if hasattr(self, "queue"):
            self.queue.close()  # the kernel does this for a process that is gone
        self.config = {**self.config, **config}
        self.queue = Queue(self.root, self.config, self.systemd, lambda pid: self.login, lambda: self.unfiled,
                           self.clock, self.ticks)

    def call(self, op, args=None, person="Ben Ortiz", why="a reason", peer=None):
        return ask(self.queue, {"op": op, "args": args or {}, "person": person, "why": why}, peer or self.peer)

    def run_job(self, threads=1, memory=GB, title="Gate laps", command=("bash", "run.sh"), why=None, person=None, **args):
        """File a job and return its id."""
        needs = {"threads": threads, "memory": memory, **{k: args.pop(k) for k in ("exclusive", "spare") if k in args}}
        if needs.get("exclusive") or args.get("personal"):
            args.setdefault("end", {"kind": "declared", "low": self.clock.at + 3600, "high": self.clock.at + 3600})
        answer = self.call("submit", {"title": title, "command": list(command), "cwd": "/work", "env": {"SEED": "3"},
                                      "needs": needs, **args}, person, why)
        self.assertTrue(answer["ok"], answer)
        return answer["result"]["id"]

    def refused(self, answer, *words):
        """The answer says no, and its texts have these words."""
        self.assertFalse(answer["ok"], answer)
        text = f"{answer['error']} {answer['hint']}"
        for word in words:
            self.assertIn(word, text)

    def job(self, name):
        return self.call("get", {"id": name})["result"]

    def states(self, *names):
        return [self.job(name)["state"] for name in names]

    def unit(self, name):
        number = int(name.rpartition("-")[2])
        return next(unit for group, unit in self.systemd.units.items() if group.endswith(f"-j{number}.slice"))

    def finish(self, name, code=0, signal=None, gone=True):
        """The main process ends. With `gone`, its containers end too."""
        unit, number = self.unit(name), int(name.rpartition("-")[2])
        unit.main_gone, unit.alive = True, not gone
        self.systemd.exits[number] = {"at": self.clock.at, "exit_code": code, "signal": signal}

    def process(self, cgroup="session-5.scope", uid=None):
        if not cgroup.startswith("/"):
            cgroup = f"/cg/user.slice/user-{self.peer.uid}.slice/{cgroup}"
        return {"uid": self.peer.uid if uid is None else uid, "command": ["python", "sweep.py"], "folder": "/work",
                "started_at": NOON - 500, "start": 77, "cgroup": cgroup}

    def follow(self, name, **more):
        """File a service or a container that runs already, as root."""
        self.start_again(name)
        process = self.process(f"/cg/system.slice/{name}", uid=33)
        if name.startswith("docker-"):
            self.systemd.containers["ab" * 32] = {"id": "ab" * 32, "image": "x", "command": ["x"], "exit_code": 0, "running": True, "process": process}
            more = {"container": "ab" * 32, **more}
        else:
            self.systemd.processes[7] = process
            more = {"pid": 7, **more}
        answer = self.call("adopt", {"title": "x", **more}, peer=ROOT)
        self.assertTrue(answer["ok"], answer)
        return answer["result"]["id"]

    def start_again(self, name):
        """Docker or systemd starts it, one more time, in the same place."""
        self.systemd.units[f"/cg/{name}"] = self.systemd.units[f"/cg/system.slice/{name}"] = unit = Unit()
        return unit

    def jump(self, seconds):
        """Time goes on without agentd."""
        self.ticks.at += seconds
        self.clock.at += seconds

    def host(self, state, memory=None):
        """One line from the program on the screens of a machine where people sit."""
        return self.call("host", {"state": state, "max_memory": memory}, peer=ROOT)

    def pass_time(self, seconds, step=1):
        """Time goes on, with a tick of agentd each `step` seconds."""
        end = self.ticks.at + seconds
        while self.ticks.at < end:
            more = min(end - self.ticks.at, step)
            self.ticks.at += more
            self.clock.at += more
            self.queue.tick()

    def print(self, name, text):
        """The job prints this."""
        file = self.root / "home/lhre-jobs" / name.rpartition("-")[2] / "log.txt"
        file.parent.mkdir(parents=True, exist_ok=True)
        with open(file, "a", encoding="utf-8") as log:
            log.write(text)

    def server_says(self, **status):
        """push writes a new answer of the server."""
        file = self.root / "var/lib/lhre/inbox/status.json"
        file.parent.mkdir(exist_ok=True)
        write(file, json.dumps({"machines": [], "jobs": [], **status}))
