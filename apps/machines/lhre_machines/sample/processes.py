"""Processes of a control group."""

import mmap
import re
import threading
from collections import deque
from dataclasses import dataclass

from lhre_machines.contract import COMMAND, hide_secrets
from lhre_machines.sample.files import folders, plain, read

TICKS = 100  # of the kernel clock in one second, on each Linux that we have
# A user can start many processes, and make control groups below control groups without an end. The
# load of a group comes from its counter, so a limit here costs only names.
MOST_GROUPS, MOST_PROCESSES = 200, 1000
LONGEST_INPUT = 2048  # bytes of a command line, of which the record shows 400
PATIENCE = 1  # seconds for all command lines of one look
MOST_STUCK = 8
_RSS = re.compile(r"^(RssAnon|RssShmem):\s+(\d+) kB$", re.M)


@dataclass(slots=True)
class Process:
    pid: int
    name: str
    ticks: int  # of CPU since it started
    started: int  # ticks after the start of the machine
    nice: int
    memory: int


def processes(proc, path, most=MOST_PROCESSES):
    """The processes in a control group and in the groups below it, at most `most`."""
    found, todo, seen = [], deque([path]), 0
    while todo and len(found) < most:
        path = todo.popleft()
        seen += 1
        pids = (read(f"{path}/cgroup.procs") or "").split()[:most - len(found)]
        found += filter(None, (process(proc, pid) for pid in pids))
        todo += [f"{path}/{name}" for name in folders(path, MOST_GROUPS - seen - len(todo))]
    return found


def process(proc, pid):
    text = read(f"{proc}/{pid}/stat")
    if not text:
        return None
    # The name is in parentheses and can hold spaces and parentheses.
    start, end = text.index("("), text.rindex(")")
    rest = text[end + 2:].split()
    return Process(int(pid), plain(text[start + 1:end], 64), int(rest[11]) + int(rest[12]), int(rest[19]),
                   int(rest[16]), int(rest[21]) * mmap.PAGESIZE)


def held(proc, members):
    """Bytes of memory that are really in these processes: their own, and shared with others.

    Two processes that began as one can share a part, and then it counts twice. The exact number would
    cost a hundred times more.
    """
    own = shared = 0
    for one in members:
        sizes = dict(_RSS.findall(read(f"{proc}/{one.pid}/status") or ""))
        own += int(sizes.get("RssAnon", 0)) * 1024
        shared += int(sizes.get("RssShmem", 0)) * 1024
    return own, shared


class Commands:
    """Reads the command lines of processes, without secrets.

    For a command line, the kernel takes the lock on the memory of that process. A process can hold
    the lock for long, and then the reader waits. So a thread reads, and nobody waits for it longer
    than a second. A process that held a reader shows only its name from then on.
    """

    def __init__(self, proc):
        self._proc = proc
        self._stuck = {}  # (pid, start of the process): the thread that waits for it

    def read(self, members):
        """{pid: command} of the processes that answered in time."""
        self._stuck = {key: thread for key, thread in self._stuck.items() if thread.is_alive()}
        todo = [one for one in members if (one.pid, one.started) not in self._stuck]
        if len(self._stuck) >= MOST_STUCK or not todo:
            return {}
        texts, now, stop = {}, [todo[0]], threading.Event()

        def work():
            for one in todo:
                if stop.is_set():
                    break
                now[0] = one
                texts[one.pid] = read(f"{self._proc}/{one.pid}/cmdline", LONGEST_INPUT)

        thread = threading.Thread(target=work, name="commands", daemon=True)
        thread.start()
        thread.join(PATIENCE)
        if thread.is_alive():
            stop.set()
            self._stuck[now[0].pid, now[0].started] = thread
        # A kernel thread has no command line, and the one of a process that just ended is empty.
        commands = {pid: _clean(text or "") for pid, text in texts.copy().items()}
        return {pid: command for pid, command in commands.items() if command.strip()}


def _clean(text):
    words = text.rstrip("\0").split("\0")
    # A program that renames itself (postgres, PM2) leaves one text, not a list of words.
    return plain(hide_secrets(words if len(words) > 1 else words[0]), COMMAND)


def user(proc, pid, names):
    """The Linux user of a process. `names` maps the number to the name."""
    found = re.search(r"^Uid:\t(\d+)", read(f"{proc}/{pid}/status") or "", re.M)
    return found and names.get(int(found[1]), found[1])
