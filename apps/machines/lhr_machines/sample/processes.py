"""Processes of a control group."""

import mmap
import re
from dataclasses import dataclass

from lhr_machines.contract import COMMAND, hide_secrets
from lhr_machines.sample.files import folders, read

TICKS = 100  # of the kernel clock in one second, on each Linux that we have


@dataclass(slots=True)
class Process:
    pid: int
    name: str
    ticks: int  # of CPU since it started
    started: int  # ticks after the start of the machine
    nice: int
    memory: int


def processes(proc, path):
    """All processes in a control group and in the groups below it."""
    found = [process(proc, pid) for pid in (read(f"{path}/cgroup.procs") or "").split()]
    for name in folders(path):
        found += processes(proc, f"{path}/{name}")
    return [one for one in found if one]


def process(proc, pid):
    text = read(f"{proc}/{pid}/stat")
    if not text:
        return None
    # The name is in parentheses and can hold spaces and parentheses.
    start, end = text.index("("), text.rindex(")")
    rest = text[end + 2:].split()
    return Process(int(pid), text[start + 1:end], int(rest[11]) + int(rest[12]), int(rest[19]),
                   int(rest[16]), int(rest[21]) * mmap.PAGESIZE)


def command(proc, one, short):
    """The command line without secrets, or only the name of the program."""
    # To read a command line, the kernel locks the memory of that process. On the Orin that can
    # delay a real-time node, so `short` leaves the file alone.
    words = [] if short else (read(f"{proc}/{one.pid}/cmdline") or "").rstrip("\0").split("\0")
    if not any(words):  # a kernel thread, or a process that just ended
        return one.name
    # A program that renames itself (postgres, PM2) leaves one text, not a list of words.
    return hide_secrets(words if len(words) > 1 else words[0])[:COMMAND]


def user(proc, pid, names):
    """The Linux user of a process. `names` maps the number to the name."""
    found = re.search(r"^Uid:\t(\d+)", read(f"{proc}/{pid}/status") or "", re.M)
    return found and names.get(int(found[1]), found[1])
