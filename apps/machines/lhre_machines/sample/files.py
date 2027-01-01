"""Small reads: kernel files, files that a user can change, and JSON from a service on this machine."""

import errno
import json
import os
import re
import socket
import stat
import time

# A process or a control group can end between two reads, and a sensor can be off. A user can make a
# control group that lists no processes (`threaded`), or one with a path that is too long to open.
_NO_VALUE = {errno.ENOENT, errno.ESRCH, errno.ENODEV, errno.ENODATA, errno.EAGAIN, errno.EINVAL, errno.EIO,
             errno.ETIMEDOUT, errno.EOPNOTSUPP, errno.ENAMETOOLONG}
LARGEST = 2**20  # bytes of a file. No file that we need is longer
LARGEST_ANSWER = 16 * 2**20
ANSWER_TIME = 2  # seconds
SILENCE = 60


def read(path, most=LARGEST):
    """The text of a kernel file, or None when it is gone or has no value now."""
    # os.read costs less than open(), and one look at the work reads hundreds of files.
    try:
        file = os.open(path, os.O_RDONLY)
        try:
            return _all(file, most)
        finally:
            os.close(file)
    except OSError as error:
        if error.errno in _NO_VALUE:
            return None
        raise


def read_of_user(path, uid, most):
    """The text of a file in a folder that a user can change, or None.

    We are root there. So we follow no link, never wait for a pipe, and take only a real file that
    belongs to this user or to root.
    """
    try:
        file = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return None
    try:
        about = os.fstat(file)
        return _all(file, most) if stat.S_ISREG(about.st_mode) and about.st_uid in (uid, 0) else None
    finally:
        os.close(file)


def _all(file, most):
    parts, left = [], most
    while left and (part := os.read(file, min(left, 65536))):
        parts.append(part)
        left -= len(part)
    return b"".join(parts).decode(errors="replace")


def number(path):
    """The number in a file, or None."""
    text = read(path)
    return None if text is None else int(text)


def table(text):
    """A dict from lines such as `anon 12` or `MemTotal:  12 kB`."""
    rows = (line.split() for line in text.splitlines())
    return {row[0].rstrip(":"): int(row[1]) for row in rows}


def folders(path, most=100_000):
    """The names of the folders in a folder, at most `most`. Empty when it is gone."""
    found = []
    try:
        with os.scandir(path) as entries:
            for entry in entries:
                if len(found) >= most:
                    break
                if entry.is_dir(follow_symlinks=False):
                    found.append(entry.name)
    except OSError as error:
        if error.errno not in _NO_VALUE:
            raise
    return found


def plain(text, most):
    """One line of somebody else's text. The name of a file or a process can hold line ends and escape codes."""
    return "".join(sign if sign.isprintable() else " " for sign in text[:most])


def ask(path, host, url):
    """The JSON answer of a service on a Unix socket. Raises OSError when there is none."""
    # A space or a line end would end the address, and the rest would be a request of its own.
    if not re.fullmatch(r"[!-~]+", url):
        raise ValueError(f"not an address: {url!r}")
    # HTTP 1.0, so the answer is one piece and ends with the connection. The library for HTTP would
    # cost the collector 3 MB for these lines.
    until = time.monotonic() + ANSWER_TIME
    with socket.socket(socket.AF_UNIX) as connection:
        connection.settimeout(ANSWER_TIME)
        connection.connect(path)
        connection.sendall(f"GET {url} HTTP/1.0\r\nHost: {host}\r\n\r\n".encode())
        parts, size = [], 0
        while part := connection.recv(65536):
            parts.append(part)
            size += len(part)
            if size > LARGEST_ANSWER:
                raise OSError(f"{path} sends more than {LARGEST_ANSWER} bytes")
            if (left := until - time.monotonic()) <= 0:
                raise TimeoutError(f"{path} needs more than {ANSWER_TIME} s")
            connection.settimeout(left)
    head, _, body = b"".join(parts).partition(b"\r\n\r\n")
    if head.split()[1:2] != [b"200"]:
        raise OSError(f"{path} answers {head.partition(b'\r')[0].decode(errors='replace')!r}")
    try:
        return json.loads(body)
    except ValueError as error:
        raise OSError(f"{path} sends no JSON: {error}") from error


class Service:
    """A service on a Unix socket. When it does not answer, nobody asks it again for a minute.

    Without that, a Docker that hangs would hold the collector for 2 s at each container.
    """

    def __init__(self, path, host, clock=time.monotonic):
        self._path, self._host, self._clock = path, host, clock
        self._silent_until = 0

    def ask(self, url):
        if self._clock() < self._silent_until:
            raise OSError(f"{self._path} does not answer")
        try:
            return ask(self._path, self._host, url)
        except (TimeoutError, ConnectionError, FileNotFoundError) as error:
            self._silent_until = self._clock() + SILENCE
            raise OSError(f"{self._path} does not answer") from error
