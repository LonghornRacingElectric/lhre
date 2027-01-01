"""Reads the log of a job, in parts."""

import codecs

from lhr_machines.jobs import untrusted

PART = 2**20


def text(path, uid, offset):
    """(text, the next offset). A letter that is not complete stays for the next call."""
    data = untrusted.read(path, uid, offset, PART)
    decoder = codecs.getincrementaldecoder("utf-8")("replace")
    found = decoder.decode(data)
    return found, offset + len(data) - len(decoder.getstate()[0])


def lines(path, uid, offset):
    """(the complete lines after `offset`, the next offset). At most one part of the log."""
    data = untrusted.read(path, uid, offset, PART)
    end = data.rfind(b"\n") + 1
    if not end and len(data) == PART:
        end = PART  # One very long line says nothing about progress.
    return data[:end].decode(errors="replace").splitlines(), offset + end


def tail(path, uid, length):
    return untrusted.read(path, uid, -length, length).decode(errors="replace")
