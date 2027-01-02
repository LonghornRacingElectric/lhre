"""The only code that touches systemd, the control groups and the processes of a job.

systemd owns the jobs. agentd can stop, crash or change at any time, and no job notices. systemd
also keeps the exit code of a job until we have read it.

Never let systemd start something in the control group of a job, for example with ExecStopPost. It
waits until the new process runs. In a frozen group that is never, and then systemd of the whole
machine hangs. We saw this on hil.
"""

import contextlib
import errno
import grp
import importlib.resources
import json
import logging
import os
import pathlib
import pwd
import queue
import re
import shutil
import signal
import socket
import subprocess
import threading
import time
import urllib.parse

from lhre_machines.jobs import untrusted
from lhre_machines.jobs.store import write
from lhre_machines.sample.cgroups import memory
from lhre_machines.sample.containers import Containers
from lhre_machines.sample.files import ask, folders, read

KILL_AFTER = 30  # seconds from TERM to KILL
LINGER = "/var/lib/systemd/linger"
PROCESSES = 5000  # that one job can take over
DOCKER_STARTS = 1  # second that Docker gets to take an order. It does the work without us
UPDATES = 10  # tries

# What differs between a service and a shell over ssh, and matters for a campaign.
LIKE_A_SHELL = [
    "IgnoreSIGPIPE=no",  # `yes | head -1` must end
    "OOMPolicy=continue",  # one process without memory does not end the others
    "LimitNOFILE=65536:524288",
    "LimitCORE=0:infinity",  # no core files from kill tests
    "TasksMax=infinity",
]


class SystemdError(Exception):
    """systemd said no. The text is its own."""


class Systemd:
    def __init__(self, run, state, prefix="lhre", cgroups="/sys/fs/cgroup", proc="/proc", docker="/run/docker.sock",
                 together=False):
        # `prefix` is the one place for the names of units and slices.
        self.run, self.prefix, self._together = pathlib.Path(run), prefix, together
        # The programs for jobs are on the disk, because Ubuntu 24.04 starts nothing from /run.
        self.bin, self._lib = f"{state}/bin", f"{state}/lib"
        self._cgroups, self._proc, self._docker = cgroups, proc, docker
        self._containers = Containers()
        self._orders = None  # ids of jobs whose containers must stop
        self.threads = os.cpu_count()
        self.memory = os.sysconf("SC_PHYS_PAGES") * os.sysconf("SC_PAGE_SIZE")
        self.boot_id = read(f"{proc}/sys/kernel/random/boot_id").strip()
        if together:
            # WSL keeps its kernel for a minute after an environment ends. So an environment that comes back soon
            # has the same id, and only its first process is new.
            self.boot_id += f"-{_start(read(f'{proc}/1/stat'))}"

    # Names

    def _first(self, spare):
        """The first part of the names of slices.

        A spare job has its own slice at the top, because a weight counts only between neighbors. In an
        environment that has only our jobs, all are `together`, so that one limit holds for all.
        """
        if not spare:
            return self.prefix
        if self._together:
            return f"{self.prefix}-spare"
        first, dash, rest = self.prefix.partition("-")
        return f"{first}spare{dash}{rest}"

    def _low_slice(self):
        """The slice with the low weight."""
        name = self._first(True)
        return f"{name if self._together else name.partition('-')[0]}.slice"

    def slice(self, number, spare):
        return f"{self._first(spare)}-j{number}.slice"

    def cgroup(self, number, spare):
        return self._path(self.slice(number, spare))

    def _path(self, slice_):
        """The folder of a slice. systemd puts a-b-c.slice into a-b.slice, and that into a.slice."""
        parts = slice_.removesuffix(".slice").split("-")
        return "/".join([self._cgroups, *(f"{'-'.join(parts[:n])}.slice" for n in range(1, len(parts) + 1))])

    def _main(self, number, kind):
        return f"{self.prefix}-j{number}-main.{kind}"

    # Start

    def prepare(self, caps):
        """Set the weights and the caps, and write the small programs that jobs use."""
        (self.run / "start").mkdir(exist_ok=True)
        limits = []
        if caps.get("max_threads"):
            limits.append(f"CPUQuota={caps['max_threads'] * 100}%")
        if caps.get("max_memory"):
            limits += [f"MemoryMax={caps['max_memory']}", "MemorySwapMax=0"]
        self._call("systemctl", "set-property", "--runtime", self._low_slice(), "CPUWeight=idle", "IOWeight=1", *limits)
        if limits:
            self._call("systemctl", "set-property", "--runtime", f"{self.prefix}.slice", *limits)
        source = importlib.resources.files("lhre_machines.jobs")
        for name, place in (("docker_wrapper.py", f"{self.bin}/docker"), ("job_start.py", f"{self._lib}/job-start")):
            text, file = source.joinpath(name).read_text(encoding="utf-8"), pathlib.Path(place)
            # Only if it is new: on a full disk, the one from before still works.
            if not file.exists() or file.read_text(encoding="utf-8") != text:
                file.parent.mkdir(parents=True, exist_ok=True)
                write(file, text, 0o755)

    def limit_all(self, memory):
        """The most memory for all jobs, when they are `together`."""
        self._call("systemctl", "set-property", "--runtime", f"{self.prefix}.slice", f"MemoryMax={int(memory)}", "MemorySwapMax=0")

    def file(self, number, uid, gid, start):
        """Keep what a job needs for its start: in memory, and only its person can read it."""
        set_ = {**start["set"], "LHRE_RUN": f"{self.run}/start/{number}"}
        self.folder(number, uid, gid, json.dumps({**start, "bin": self.bin, "set": set_}))

    def folder(self, number, uid, gid, start=None):
        """A folder in memory for one job. Only its person can read it."""
        folder = self.run / "start" / str(number)
        shutil.rmtree(folder, ignore_errors=True)
        folder.mkdir(mode=0o700)
        if start:
            with os.fdopen(os.open(folder / "start.json", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as file:
                file.write(start)
                os.fchown(file.fileno(), uid, gid)
        # The last step. From here on, the person can put a link in place of any name in it.
        os.chown(folder, uid, gid)

    def log_in_memory(self, number):
        """Where a job writes its log when the disk is full."""
        return f"{self.run}/start/{number}/log.txt"

    def can_start(self, number):
        """False when the job took its start file, so it ran already."""
        return (self.run / "start" / str(number) / "start.json").exists()

    def start(self, number, uid, gid, spare, title):
        """Start the main process of a job. It returns when the process runs."""
        properties = [*LIKE_A_SHELL, "RemainAfterExit=yes", "IOAccounting=yes", f"TimeoutStopSec={KILL_AFTER}"]
        if spare:
            properties += ["IOSchedulingClass=idle", "OOMScoreAdjust=500"]
        self._call("systemd-run", "--quiet", "--no-ask-password", "--service-type=exec",
                   f"--unit={self._main(number, 'service')}", f"--slice={self.slice(number, spare)}",
                   f"--uid={uid}", f"--gid={gid}", f"--description={title}",
                   *(f"--property={p}" for p in properties),
                   f"{self._lib}/job-start", str(self.run / "start" / str(number)))
        self._low_disk(spare)

    def hold(self, number, spare, pids, title):
        """Let systemd move running processes into a job. It does that a moment later: `moved` says when.

        Returns their new control group.
        """
        scope = self._main(number, "scope")
        self._call("busctl", "call", "org.freedesktop.systemd1", "/org/freedesktop/systemd1",
                   "org.freedesktop.systemd1.Manager", "StartTransientUnit", "ssa(sv)a(sa(sv))", scope, "fail",
                   "6", "Slice", "s", self.slice(number, spare), "PIDs", "au", str(len(pids)), *map(str, pids),
                   "Description", "s", title, "CollectMode", "s", "inactive-or-failed", "IOAccounting", "b", "true",
                   "TimeoutStopUSec", "t", str(KILL_AFTER * 10**6), "0")
        self._low_disk(spare)
        return f"{self.cgroup(number, spare)}/{scope}"

    def moved(self, pids, cgroup):
        """The uids of all processes in `cgroup`, or None while one of `pids` runs outside it."""
        owners = [owner for pid in pids if (owner := self._owner(pid))]
        if any(owner["cgroup"] != cgroup for owner in owners):
            return None
        return self.users_in(cgroup)

    def let_go(self, number, cgroup):
        """After a move that failed: systemd keeps a scope for ever if nothing was ever in it.

        With a process in it, it stays. To stop it, systemd would end that process, and it can belong
        to somebody else.
        """
        if not self.alive(cgroup):
            self.stop(self._main(number, "scope"))

    def _low_disk(self, spare):
        # The disks of hil ignore the weight, and obey this. Older kernels do not have it.
        file = f"{self._path(self._low_slice())}/io.prio.class"
        if spare and os.path.exists(file):
            pathlib.Path(file).write_text("idle")

    def _call(self, *command):
        done = subprocess.run(command, check=False, text=True, stdin=subprocess.DEVNULL, capture_output=True)
        if done.returncode:
            raise SystemdError(done.stderr.strip() or f"{command[0]} exit {done.returncode}")
        return done.stdout

    # While it runs

    def alive(self, cgroup):
        """True while a process is in it, also in a container."""
        return "populated 1" in (read(f"{cgroup}/cgroup.events") or "")

    def instance(self, cgroup):
        """A number for this start of a service or a container. The next one can have the same name, and has
        another number. None when it is gone.
        """
        try:
            return os.stat(cgroup).st_ino
        except OSError:
            return None

    def usage(self, cgroup):
        """What a control group used until now, or None when it is gone."""
        parts = [read(f"{cgroup}/{name}") for name in ("cpu.stat", "memory.events", "io.stat")]
        # A kernel before 5.19, for example in WSL, has no memory.peak.
        peak = read(f"{cgroup}/memory.peak") or read(f"{cgroup}/memory.current")
        return _usage("\n".join([*(part or "" for part in parts), f"memory_peak {peak}"])) if parts[0] and peak else None

    def now(self, cgroup):
        """(thread-seconds until now, bytes now without the file cache)"""
        found = re.search(r"^usage_usec (\d+)", read(f"{cgroup}/cpu.stat") or "usage_usec 0", re.MULTILINE)
        return int(found[1]) / 1e6, memory(cgroup)

    def builds(self):
        """{group: thread-seconds until now} of Docker's service and of the steps of each `docker build`.

        A build runs there and not in the job that asked for it. Nobody can tell whose build it is.
        """
        system = f"{self._cgroups}/system.slice"
        names = [name for name in folders(system) if name == "docker.service" or name.startswith("system.slice:docker:")]
        return {name: self.now(f"{system}/{name}")[0] for name in names}

    def memory_of_all(self):
        """Bytes that all jobs use, when they are `together`."""
        return memory(self._path(f"{self.prefix}.slice"))

    def image(self, cgroup):
        """The image of the first container in it, or None."""
        found = next((name for name in folders(cgroup) if name.startswith("docker-")), None)
        return self._containers.get(found[7:19])["image"] if found else None

    def commit(self, number, uid):
        text = untrusted.read(f"{self.run}/start/{number}/commit", uid, 0, 99).decode(errors="replace")
        return text if re.fullmatch(r"[0-9a-f]{8,40}", text) else None

    # The end

    def main_is_gone(self, number, uid):
        """True when the main process ended. Its children and containers can still run."""
        pid = untrusted.read(f"{self.run}/start/{number}/pid", uid, 0, 99).decode(errors="replace")
        # The number can belong to another process by now, and that one is not in our slice.
        return pid.isdecimal() and f"-j{number}.slice/" not in (read(f"{self._proc}/{pid}/cgroup") or "")

    def docker_called_at(self, number):
        """When the job asked for its last container, or 0."""
        try:
            return os.lstat(f"{self.run}/start/{number}/docker").st_mtime
        except FileNotFoundError:
            return 0

    def docker_has(self, job_id):
        """True while Docker is not done with the containers of a job that is gone. Their names are busy so long."""
        query = urllib.parse.quote(json.dumps({
            "label": [f"lhre.job={job_id}"], "status": ["running", "restarting", "paused", "removing", "created"]}))
        try:
            found = ask(self._docker, "docker", f"/containers/json?all=1&filters={query}")
            busy = [one for one in found if one["State"] != "created"]
            for one in found:
                # The job ended between the create and the start of `docker run --rm`. Nobody else removes this one.
                if one not in busy and ask(self._docker, "docker", f"/containers/{one['Id']}/json")["HostConfig"]["AutoRemove"]:
                    self._call("docker", "rm", one["Id"])
                    busy.append(one)
        except OSError:
            return False
        return bool(busy)

    def end_containers(self, job_id):
        """`docker stop` for the containers of a job, and no new start for them, also after a restart of Docker.

        Without it, Docker starts a container with a restart policy again after each end. A Docker that
        hangs must not hold the loop, so a thread does this, one job after the other.
        """
        if self._orders is None:
            self._orders = queue.SimpleQueue()
            threading.Thread(target=self._obey_orders, daemon=True).start()
        # A job of the Beam machine can start again with its number before we are there. So only what is there now.
        self._orders.put((job_id, time.time()))

    def _obey_orders(self):
        while True:
            job_id, now = self._orders.get()
            query = urllib.parse.quote(json.dumps({"label": [f"lhre.job={job_id}"], "status": ["running", "restarting", "paused"]}))
            try:
                found = [one["Id"] for one in ask(self._docker, "docker", f"/containers/json?filters={query}") if one["Created"] <= now]
                for one in found:
                    self._order(f"/containers/{one}/stop?t={KILL_AFTER}", {})
                for one in found:
                    # `always` also means: after the next start of Docker. Docker answers 500, and changes nothing, if
                    # the container ends in the same moment.
                    for _ in range(UPDATES):
                        if self._order(f"/containers/{one}/update", {"RestartPolicy": {"Name": "no"}}) != 500:
                            break
                        time.sleep(0.2)
            except OSError:
                pass  # There is no Docker, or it hangs. The KILL after 30 s ends its containers too.
            except Exception:
                logging.exception("the containers of %s", job_id)

    def _order(self, url, body):
        """Send an order to Docker. Returns the status, or None: it goes on, and we do not wait for the end."""
        body = json.dumps(body)
        with socket.socket(socket.AF_UNIX) as link:
            link.settimeout(DOCKER_STARTS)
            link.connect(self._docker)
            link.sendall(f"POST {url} HTTP/1.0\r\nHost: docker\r\nContent-Type: application/json\r\n"
                         f"Content-Length: {len(body)}\r\n\r\n{body}".encode())
            with contextlib.suppress(TimeoutError):
                head = link.recv(1000).split()
                return int(head[1]) if len(head) > 1 else None
        return None

    def ended(self, number):
        """How the main process ended, or None while it runs or when systemd does not know it."""
        text = self._call("systemctl", "show", "--timestamp=unix", self._main(number, "service"),
                          "--property=ExecMainCode,ExecMainStatus,ExecMainExitTimestamp")
        found = dict(line.split("=", 1) for line in text.splitlines())
        if not found["ExecMainExitTimestamp"]:
            return None
        at, status = float(found["ExecMainExitTimestamp"].lstrip("@")), int(found["ExecMainStatus"])
        if int(found["ExecMainCode"]) == os.CLD_EXITED:
            return {"at": at, "exit_code": status, "signal": None}
        name = next((known.name for known in signal.Signals if known == status), f"signal {status}")
        return {"at": at, "exit_code": 128 + status, "signal": name}

    def stop(self, unit):
        """TERM to all in it. systemd does the rest, and this returns at once."""
        self._call_if_loaded("--no-block", "stop", unit)

    def _call_if_loaded(self, *words):
        try:
            self._call("systemctl", *words)
        except SystemdError as error:
            if "not loaded" not in str(error):  # It is gone already.
                raise

    def kill(self, cgroup):
        """KILL to all in it, containers too."""
        self._write(cgroup, "cgroup.kill", "1")

    def freeze(self, cgroup, on):
        # Our own jobs are slices. To stop the service of somebody else, systemd can start its ExecStop in this
        # group, and wait for it. In a frozen group that is for ever, and systemd of the whole machine hangs.
        if on and cgroup.endswith(".service"):
            raise SystemdError("lhre never freezes a service")
        self._write(cgroup, "cgroup.freeze", "1" if on else "0")

    def _write(self, cgroup, name, text):
        try:
            # It never makes a file: in a folder that is not a control group, root would leave one behind.
            file = os.open(f"{cgroup}/{name}", os.O_WRONLY | os.O_NOFOLLOW)
            try:
                os.write(file, text.encode())
            finally:
                os.close(file)
        except OSError as error:
            # It ended a moment ago. The next tick sees that.
            if error.errno not in (errno.ENOENT, errno.ENODEV):
                raise

    def forget(self, number, ran=True):
        """After the end: the name of the unit and the folder in memory are free again."""
        if ran:
            self._call_if_loaded("reset-failed", self._main(number, "service"))
        shutil.rmtree(self.run / "start" / str(number), ignore_errors=True)

    # People and their processes

    def user(self, uid):
        """(name, home, shell), or None for a number without an account"""
        try:
            found = pwd.getpwuid(uid)
        except KeyError:
            return None
        return found.pw_name, found.pw_dir, found.pw_shell

    def keep_files_of(self, uid):
        """Else Ubuntu deletes the files of a user in /dev/shm at the last logout, also under a running job."""
        name = self.user(uid)[0]
        if uid >= 1000 and not os.path.exists(f"{LINGER}/{name}"):
            self._call("loginctl", "enable-linger", name)

    def is_stopping(self):
        """True while the machine shuts down. systemd ends all jobs then, and starts none."""
        done = subprocess.run(["systemctl", "is-system-running"], check=False, text=True, stdin=subprocess.DEVNULL,
                              capture_output=True)
        return done.stdout.strip() == "stopping"

    def may_use_docker(self, uid):
        try:
            account, group = pwd.getpwuid(uid), grp.getgrnam("docker")
        except KeyError:
            return uid == 0
        return uid == 0 or group.gr_gid in os.getgrouplist(account.pw_name, account.pw_gid)

    def umask(self, pid):
        found = re.search(r"^Umask:\s*(\d+)", read(f"{self._proc}/{pid}/status") or "", re.MULTILINE)
        return int(found[1], 8) if found else 0o022

    def _owner(self, pid):
        """`uid` and `cgroup` of a process that runs, or None. The uid is None if it has the rights of two users."""
        status, group = read(f"{self._proc}/{pid:d}/status"), read(f"{self._proc}/{pid:d}/cgroup")
        # One that ended and that nobody has asked about yet (Z) is still in the list, and never moves.
        if not status or not group or re.search(r"^State:\s+[ZX]", status, re.MULTILINE):
            return None
        uids = set(re.search(r"^Uid:((?:\s+\d+)+)$", status, re.MULTILINE)[1].split())
        # A user can name a control group. We write into this folder, so it must be one of the kernel.
        path = group.strip().rpartition("\n")[2].partition("::")[2]
        if not path.startswith("/") or ".." in path.split("/") or not os.path.isdir(f"{self._cgroups}{path}"):
            return None
        return {"uid": int(uids.pop()) if len(uids) == 1 else None, "cgroup": f"{self._cgroups}{path.rstrip('/')}"}

    def process(self, pid):
        """What a running process is, or None: uid, command, folder, start and control group."""
        owner, stat = self._owner(pid), read(f"{self._proc}/{pid:d}/stat")
        if owner is None or not stat:
            return None
        start = _start(stat)
        boot = int(re.search(r"^btime (\d+)", read(f"{self._proc}/stat"), re.MULTILINE)[1])
        try:
            folder = os.readlink(f"{self._proc}/{pid:d}/cwd")
        except OSError:
            folder = ""
        return {**owner, "command": (read(f"{self._proc}/{pid:d}/cmdline") or "").rstrip("\0").split("\0"),
                "folder": folder, "start": start, "started_at": boot + start / os.sysconf("SC_CLK_TCK")}

    def runs(self, pid, start):
        """True while this process runs, and not another one that got its number later."""
        stat = read(f"{self._proc}/{pid:d}/stat")
        return bool(stat) and _start(stat) == start and self._owner(pid) is not None

    def tree(self, pid):
        """A process and all its children, as pid -> `uid` and `cgroup`."""
        children = {}
        for name in folders(self._proc):
            stat = read(f"{self._proc}/{name}/stat") if name.isdecimal() else None
            if stat:
                children.setdefault(int(stat.rpartition(")")[2].split()[1]), []).append(int(name))
        found = [pid]
        for parent in found:
            found += children.get(parent, [])
            if len(found) > PROCESSES:
                raise SystemdError(f"it has more than {PROCESSES} processes")
        return {one: owner for one in found if (owner := self._owner(one))}

    def users_in(self, cgroup):
        """The uids of all processes in a control group."""
        owners = map(self._owner, map(int, (read(f"{cgroup}/cgroup.procs") or "").split()))
        return {owner["uid"] for owner in owners if owner}

    def in_a_login(self, cgroup, uid):
        """True if this control group belongs to a login of this user. For root, of any user."""
        place = f"{self._cgroups}/user.slice/user-"
        return cgroup.startswith(f"{place}{uid}.slice/" if uid else place)

    def container(self, name):
        """`id`, `image`, `command`, `process` and the exit code of a container, or None."""
        try:
            answer = ask(self._docker, "docker", f"/containers/{name}/json")
        except (OSError, ValueError):
            return None
        state = answer["State"]
        process = self.process(state["Pid"]) if state["Running"] else None
        return {"id": answer["Id"], "image": answer["Config"]["Image"], "command": [answer["Path"], *answer["Args"]],
                "running": state["Running"], "exit_code": state["ExitCode"], "process": process}


def _start(stat):
    """When a process started, from /proc/<pid>/stat: in ticks since the start of the machine."""
    return int(stat.rpartition(")")[2].split()[19])


def _usage(text):
    """cpu.stat, memory.events, io.stat and our line `memory_peak`, one after the other."""
    counters = dict(re.findall(r"^(\w+) (\d+)$", text, re.MULTILINE))
    return {"cpu_seconds": int(counters["usage_usec"]) / 1e6, "memory_peak": int(counters["memory_peak"]),
            "disk_written": sum(map(int, re.findall(r"\bwbytes=(\d+)", text))),
            "out_of_memory": int(counters.get("oom_kill", 0))}
