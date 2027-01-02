"""Reads files that somebody else can change, while agentd is root.

The person of a job owns its log and its private folder, and `push`, which has the network, owns
the answer of the server. Each could put a link there, or a pipe that never ends. So we open only a
real file, never follow a link, never wait, and read no more than we asked for.
"""

import json
import os
import stat

from lhre_machines import contract
from lhre_machines.jobs import marks
from lhre_machines.jobs.door import FAR, plain

LARGEST_STATUS = 3 * 10**6  # bytes. With its Python objects, and the one before it, this takes up to 20 MB
LONGEST_TEXT = 400  # letters


def read(path, uid, offset=0, length=2**20):
    """Bytes of a file of this user, or of any user if `uid` is None. Empty if it is not such a file.

    A negative offset counts from the end.
    """
    try:
        file = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    except OSError:
        return b""
    try:
        about = os.fstat(file)
        if not stat.S_ISREG(about.st_mode) or uid not in (None, about.st_uid):
            return b""
        return os.pread(file, length, max(0, about.st_size + offset) if offset < 0 else offset)
    finally:
        os.close(file)


def size(path):
    """The bytes of a file, or 0 if there is none. It says nothing about what `read` gives."""
    try:
        return os.lstat(path).st_size
    except OSError:
        return 0


def status(path, now):
    """The last answer of the server: `machines` and `jobs`, or None if it is not one.

    It changes two things only: the mark of a machine, and what `lhre free` shows.
    """
    data = read(path, None, 0, LARGEST_STATUS + 1)
    if len(data) > LARGEST_STATUS:
        return None
    try:
        found = json.loads(data)
        machines, jobs = list(found["machines"]), list(found["jobs"])
    except (ValueError, TypeError, KeyError, RecursionError):
        return None
    machines = [{**m, "mark": mark(m.get("mark"), m["name"], now)} for m in machines if _is_record(m, "name")]
    return {"machines": machines, "jobs": [job for job in jobs if _is_record(job, "id", "machine", "state")]}


def _is_record(found, *names):
    return isinstance(found, dict) and all(isinstance(found.get(name), str) for name in names)


def mark(found, machine, now):
    """A mark with only the fields and the types that a mark has, or an open one without a time."""
    if not isinstance(found, dict) or not _is_one_of(found.get("state"), contract.MARKS):
        return marks.new(machine)
    texts = {name: plain(found[name], LONGEST_TEXT) for name in ("person", "reason", "job") if isinstance(found.get(name), str)}
    times = {name: found[name] for name in ("from_at", "until_at")
             if type(found.get(name)) in (int, float) and abs(found[name] - now) < FAR}
    kind = found.get("until_kind") if _is_one_of(found.get("until_kind"), contract.END_KINDS) else None
    if kind == "declared" and "until_at" not in times:
        kind = None
    via = found.get("via") if _is_one_of(found.get("via"), contract.VIA) else None
    return marks.new(machine, found["state"], **texts, **times, until_kind=kind, via=via)


def _is_one_of(value, names):
    return isinstance(value, str) and value in names
