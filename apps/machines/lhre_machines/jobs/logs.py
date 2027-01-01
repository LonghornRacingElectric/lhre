"""Reads the log of a job, in parts. One job can print faster than we read, so each call has a limit."""

import codecs

from lhre_machines.jobs import untrusted
from lhre_machines.jobs.progress import LINE

PART = 2**20  # bytes that one look for progress reads
ANSWER = 2**18  # bytes in one answer of the call `log`


def text(path, uid, offset):
    """(text, the next offset). A negative offset counts from the end of the log.

    A letter that is not complete stays for the next call. A log in memory begins again when it is
    full, and then an offset can be after its end.
    """
    size = untrusted.size(path)
    offset = max(0, size + offset) if offset < 0 else offset if offset <= size else 0
    data = untrusted.read(path, uid, offset, ANSWER)
    decoder = codecs.getincrementaldecoder("utf-8")("replace")
    found = decoder.decode(data)
    return found, offset + len(data) - len(decoder.getstate()[0])


def progress(path, uid, offset, most):
    """(at most `most` lines that start with `=== `, the next offset, True if there is more to read now)"""
    data = untrusted.read(path, uid, offset, PART)
    end = data.rfind(b"\n") + 1
    if not end:
        # A line that is not complete waits. One that fills the whole part says nothing about progress.
        return ([], offset + PART, True) if len(data) == PART else ([], offset, False)
    found, at = [], 0  # `at` is always the start of a line
    while len(found) < most and at < end:
        if not data.startswith(b"=== ", at):
            at = data.find(b"\n=== ", at, end) + 1 or end
            continue
        stop = data.index(b"\n", at)
        found.append(data[at:min(stop, at + 4 * LINE)].decode(errors="replace"))  # a letter has at most 4 bytes
        at = stop + 1
    return found, offset + at, at < end or len(data) == PART


def last_progress(path, uid, most):
    """The last `most` of these lines in the last part of a log. The last one can have no line end."""
    found = [line for line in untrusted.read(path, uid, -PART, PART).split(b"\n") if line.startswith(b"=== ")]
    return [line[:4 * LINE].decode(errors="replace") for line in found[-most:]]


def tail(path, uid, length):
    return untrusted.read(path, uid, -length, length).decode(errors="replace")
