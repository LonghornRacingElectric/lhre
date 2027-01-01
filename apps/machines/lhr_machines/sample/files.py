"""Small reads: kernel files, and JSON from a service on this machine."""

import errno
import json
import os
import socket

# A process or a control group can end between two reads, and a sensor can be off.
_NO_VALUE = {errno.ENOENT, errno.ESRCH, errno.ENODEV, errno.ENODATA, errno.EAGAIN}


def read(path):
    """The text of a file, or None when it is gone or has no value now."""
    # os.read costs less than open(), and one look at the work reads hundreds of files.
    try:
        file = os.open(path, os.O_RDONLY)
        try:
            parts = []
            while part := os.read(file, 65536):
                parts.append(part)
        finally:
            os.close(file)
    except OSError as error:
        if error.errno in _NO_VALUE:
            return None
        raise
    return b"".join(parts).decode(errors="replace")


def number(path):
    """The number in a file, or None."""
    text = read(path)
    return None if text is None else int(text)


def table(text):
    """A dict from lines such as `anon 12` or `MemTotal:  12 kB`."""
    rows = (line.split() for line in text.splitlines())
    return {row[0].rstrip(":"): int(row[1]) for row in rows}


def folders(path):
    """The names of the folders in a folder. Empty when it is gone."""
    try:
        with os.scandir(path) as entries:
            return [entry.name for entry in entries if entry.is_dir(follow_symlinks=False)]
    except FileNotFoundError:
        return []


def ask(path, host, url):
    """The JSON answer of a service on a Unix socket. Raises OSError when there is none."""
    # HTTP 1.0, so the answer is one piece and ends with the connection. The library for HTTP would
    # cost the collector 3 MB for these lines.
    with socket.socket(socket.AF_UNIX) as connection:
        connection.settimeout(2)
        connection.connect(path)
        connection.sendall(f"GET {url} HTTP/1.0\r\nHost: {host}\r\n\r\n".encode())
        parts = []
        while part := connection.recv(65536):
            parts.append(part)
    head, _, body = b"".join(parts).partition(b"\r\n\r\n")
    if head.split()[1:2] != [b"200"]:
        raise OSError(f"{path} answers {head.partition(b'\r')[0].decode()!r}")
    return json.loads(body)
