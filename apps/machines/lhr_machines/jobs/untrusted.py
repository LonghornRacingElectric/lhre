"""Reads files that somebody else can change, while agentd is root.

The person of a job owns its log and its private folder, and `push`, which has the network, owns
the answer of the server. Each could put a link there, or a pipe that never ends. So we open only a
real file, never follow a link, never wait, and read no more than we asked for.
"""

import json
import os
import stat

from lhr_machines import contract
from lhr_machines.jobs import marks

LARGEST_STATUS = 8 * 2**20
LONGEST_TEXT = 200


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


def status(path):
    """The last answer of the server: `machines` and `jobs`, or None if it is not one.

    It changes two things only: the mark of a machine, and what `lhr free` shows.
    """
    data = read(path, None, 0, LARGEST_STATUS + 1)
    if len(data) > LARGEST_STATUS:
        return None
    try:
        found = json.loads(data)
        machines, jobs = list(found["machines"]), list(found["jobs"])
    except (ValueError, TypeError, KeyError, RecursionError):
        return None
    machines = [{**m, "mark": mark(m.get("mark"), m["name"])} for m in machines if _is_record(m, "name")]
    return {"machines": machines, "jobs": [job for job in jobs if _is_record(job, "id", "machine", "state")]}


def _is_record(found, *names):
    return isinstance(found, dict) and all(isinstance(found.get(name), str) for name in names)


def mark(found, machine):
    """A mark with only the fields and the types that a mark has, or an open one without a time."""
    if not isinstance(found, dict) or found.get("state") not in contract.MARKS:
        return marks.new(machine)
    texts = {name: found[name][:LONGEST_TEXT] for name in ("person", "reason", "job") if isinstance(found.get(name), str)}
    times = {name: found[name] for name in ("from_at", "until_at")
             if type(found.get(name)) in (int, float) and abs(found[name]) < 1e11}
    kind = found.get("until_kind")
    if kind not in contract.END_KINDS or (kind == "declared" and "until_at" not in times):
        kind = None
    via = found.get("via") if found.get("via") in contract.VIA else None
    return marks.new(machine, found["state"], **texts, **times, until_kind=kind, via=via)
