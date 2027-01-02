"""The socket of agentd on this machine (CONTRACT.md, "Socket calls")."""

import json
import os
import pathlib
import socket
import sys
import time

from lhre_machines.cli.text import plain
from lhre_machines.cli.words import Refused

CONFIG = "/etc/lhre/machine.toml"
# Tests and a second agentd set LHRE_SOCKET. An empty value means: this is not a team machine.
SOCKET = os.environ.get("LHRE_SOCKET", "/run/lhre/agentd.sock")

ANSWER = 30  # seconds that agentd may take for a normal call
RESTART = 600  # seconds that a wait goes on without agentd, for an update or a restart


class NoContact(Exception):
    """agentd or the machine does not answer. Jobs there go on."""


def on_machine():
    return bool(SOCKET) and ("LHRE_SOCKET" in os.environ or pathlib.Path(CONFIG).exists())


def ask(op, args=None, person=None, why=None, seconds=ANSWER):
    """One call to agentd. Returns the result, or raises Refused with its error."""
    request = {"op": op, "args": args or {}, "person": person, "why": why}
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as link:
            link.settimeout(seconds)
            link.connect(SOCKET)
            try:
                link.sendall(json.dumps(request).encode() + b"\n")
            except BrokenPipeError:
                pass  # agentd refused this user before it read the request. Its answer says why.
            line = link.makefile("rb").readline()
    except OSError as error:
        raise NoContact(f"lhre-agentd does not answer on this machine ({error.strerror or 'no answer in time'}).") from None
    if not line.endswith(b"\n"):
        raise NoContact("lhre-agentd stopped before it answered.")
    answer = json.loads(line)
    if not answer["ok"]:
        raise Refused(answer["error"], hint=answer.get("hint"))
    if answer.get("warning"):  # It worked, but the person must know something.
        print(plain(answer["warning"]), file=sys.stderr)
    return answer["result"]


def wait(job_id, longest=None):
    """The job when it has ended, or as it is after `longest` seconds.

    Short calls in a loop, so that a restart of agentd in the middle does no harm.
    """
    start = contact = time.monotonic()
    while True:
        left = 300 if longest is None else min(300, max(1, start + longest - time.monotonic()))
        try:
            job = ask("wait", {"id": job_id, "timeout": left}, seconds=left + ANSWER)
        except NoContact:
            if time.monotonic() - contact > RESTART:
                raise
            time.sleep(1)
            continue
        contact = time.monotonic()
        if job["ended_at"] is not None or (longest is not None and contact - start >= longest):
            return job
