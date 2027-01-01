"""Sends the records of this machine to the server. This part has the network and no rights.

`agentd` writes one file for each record to the outbox. This program sends them in order, and
deletes a file only after the server took it. CONTRACT.md has the form of a batch.

    python3 -m lhre_machines.push /etc/lhre/machine.toml
"""

import argparse
import gzip
import http.client
import json
import os
import pathlib
import re
import sys
import time
import tomllib
import urllib.parse
from typing import NamedTuple

STATE = "/var/lib/lhre"
TOKEN = "/etc/lhre/token"
ASK = 60  # seconds without a record until we ask the server for its news
SAMPLES = 50_000_000  # bytes of load and work that may wait, about a day on hil
BATCH = 2_000_000  # bytes of records in one call. The server takes 8 MB
MOST = 1000  # records in one call. The server takes 2000
LARGEST = 4_000_000  # bytes of one record. The server takes 2 MB
LARGEST_ANSWER = 8_000_000
LOAD = ("sample", "work")
ASIDE = 100  # files that nobody could send, kept for the person who looks for the fault
LONGEST_WAIT = 300  # seconds between two tries while the server is down
NAME = re.compile(r"(\d+(?:\.\d+)?)-(?:(.+)-)?([a-z]+)\.json")  # 1798483436.25-hil-430-job.json


class Refused(Exception):
    """The server is up and does not take the batch. The text says why."""

    def __init__(self, status, text):
        super().__init__(f"{status}: {text}")
        # The fault is in the batch, and not in the token or in the server.
        self.in_batch = status in (400, 413)


class File(NamedTuple):
    """A record that waits. The name starts with the time, so a list of files sorts by time."""
    at: float
    path: pathlib.Path
    job: str | None
    kind: str
    size: int


def waiting(outbox):
    """The records that wait, the oldest first."""
    with os.scandir(outbox) as entries:
        found = ((NAME.fullmatch(entry.name), entry) for entry in entries)
        return sorted(File(float(name[1]), outbox / entry.name, name[2], name[3], entry.stat().st_size)
                      for name, entry in found if name)


def aside(path, end, why):
    """Put a record away that cannot go, so that the others can."""
    path.replace(path.with_suffix(f".{end}"))
    print(f"{path.name} stays as .{end}: {why}", file=sys.stderr)


def readable(file):
    """If a record can go to the server, as far as we can see here."""
    try:
        return file.size <= LARGEST and bool(json.loads(file.path.read_text(encoding="utf-8", errors="replace")))
    except (ValueError, RecursionError):
        return False


def trim(outbox, limit):
    """Delete what nobody needs, and return the rest: the records that wait.

    Of each job, only the newest record that we can read counts. Of load and work, the newest `limit`
    bytes stay. Marks and events always stay.
    """
    kept, newest, sure, held = [], {}, set(), 0
    for file in reversed(waiting(outbox)):
        if file.kind == "job" and file.job:
            # We read a record only when it would cost an older one its place.
            if file.job not in sure and file.job in newest and readable(newest[file.job]):
                sure.add(file.job)
            old = file.job in sure
            newest[file.job] = file
        else:
            held += file.size if file.kind in LOAD else 0
            old = file.kind in LOAD and held > limit
        if old:
            file.path.unlink()
        else:
            kept.append(file)
    strange = sorted((path for path in outbox.iterdir() if path.suffix in (".broken", ".refused")), key=os.path.getmtime)
    for path in strange[:-ASIDE]:
        path.unlink()
    return kept[::-1]


def batches(files):
    """The files and their entries for one call after the other: first jobs, marks and events, then the newest load.

    After a long time without the server, the site shows the present first, and then fills the gap.
    """
    files = [file for file in files if file.kind not in LOAD] + [file for file in files[::-1] if file.kind in LOAD]
    taken, size = [], 0
    for file in files:
        if file.size > LARGEST:
            aside(file.path, "refused", f"it has {file.size} bytes")
            continue
        text = file.path.read_text(encoding="utf-8", errors="replace")
        try:
            json.loads(text)
        except (ValueError, RecursionError) as error:
            # In a batch, it would stop all others for ever.
            aside(file.path, "broken", f"it is not JSON: {error}")
            continue
        if taken and (size + file.size > BATCH or len(taken) == MOST):
            yield sorted(taken)
            taken, size = [], 0
        taken.append((file, f'{{"kind": "{file.kind}", "record": {text}}}'))
        size += file.size
    if taken:
        yield sorted(taken)


def send(server, token, machine, about, entries):
    """Send one batch and return the answer. Raises OSError, HTTPException, ValueError or Refused."""
    body = f'{{"machine": {json.dumps(machine)}, "about": {json.dumps(about)}, "records": [{", ".join(entries)}]}}'
    address = urllib.parse.urlsplit(server)
    # Not urllib.request: it would follow a redirect and give the token to another server.
    connection = http.client.HTTPConnection(address.hostname, address.port, timeout=30)
    try:
        # Level 1, because this program may use only a tenth of a thread.
        connection.request("POST", "/ingest", gzip.compress(body.encode(), 1), {
            "Authorization": f"Bearer {token}", "Content-Type": "application/json", "Content-Encoding": "gzip"})
        answer = connection.getresponse()
        text = answer.read(LARGEST_ANSWER + 1)
    finally:
        connection.close()
    if answer.status != 200:
        raise Refused(answer.status, text[:300].decode(errors="replace"))
    if len(text) > LARGEST_ANSWER:
        raise ValueError(f"the answer has more than {LARGEST_ANSWER} bytes")
    return json.loads(text)


def write(path, value):
    """Replace a file in one step, so that a reader never sees half of it."""
    new = path.with_name(f".{path.name}")
    new.write_text(json.dumps(value), encoding="utf-8")
    os.replace(new, path)


class Push:
    """Sends from the folder `state` to the server of the config."""

    def __init__(self, config, state, token):
        self._config, self._state, self._token = config, state, token
        self._full = False
        self._heard_at = None

    def push(self):
        """Send all that waits now. Returns False when nothing did."""
        files = trim(self._state / "outbox", SAMPLES)
        for taken in batches(files):
            self._deliver(taken)
        # On the Beam machine, agentd has no samples. But it needs what the server knows about the others.
        if not files and (self._heard_at is None or time.monotonic() - self._heard_at >= ASK):
            self._keep(self._send([])["status"])
        return bool(files)

    def _deliver(self, taken):
        """Send these records. If the server refuses the call, find the bad record and send the others."""
        try:
            answer = self._send([entry for _, entry in taken])
        except Refused as error:
            if not error.in_batch:
                raise
            if len(taken) > 1:
                middle = len(taken) // 2
                self._deliver(taken[:middle])
                self._deliver(taken[middle:])
                return
            # If the server refuses also an empty call, the fault is in our config, and the record stays.
            self._send([])
            aside(taken[0][0].path, "refused", error)
            return
        self._done([file for file, _ in taken], answer)
        self._keep(answer["status"])

    def _send(self, entries):
        about = self._state / "about.json"
        about = json.loads(about.read_text(encoding="utf-8")) if about.exists() else None
        return send(self._config["server"], self._token, self._config["name"], about, entries)

    @staticmethod
    def _done(files, answer):
        """Delete what the server took. `record 3: why` is one that it read and did not take."""
        refused = {}
        for text in answer.get("refused", []):
            if found := re.match(r"record (\d+)\b", text):
                refused[int(found[1])] = text
            else:
                print(f"the server did not keep a part: {text}", file=sys.stderr)
        for number, file in enumerate(files):
            if number in refused:
                aside(file.path, "refused", refused[number])
            else:
                file.path.unlink()

    def _keep(self, status):
        """Write the answer for agentd. On a full disk the old one stays, and the records still go."""
        self._heard_at = time.monotonic()
        try:
            write(self._state / "inbox" / "status.json", status)
            self._full = False
        except OSError as error:
            if not self._full:
                print(f"cannot write the answer of the server: {error}", file=sys.stderr)
            self._full = True


def run(config, state, token, sleep):
    """Send until the program is stopped."""
    poll, wait, sender = config.get("interval", 10) / 2, 0, Push(config, state, token)
    while True:
        try:
            more = sender.push()
        except (OSError, http.client.HTTPException, Refused, ValueError, LookupError, TypeError) as error:
            if not wait:
                print(f"cannot send, and keep all records until it works: {error!r}", file=sys.stderr)
            wait = min(max(2 * wait, poll), LONGEST_WAIT)
            sleep(wait)
            continue
        if wait:
            print("the server answers again", file=sys.stderr)
            wait = 0
        if not more:
            sleep(poll)


def main(words=None):
    parser = argparse.ArgumentParser(prog="lhre-push", description="Send the records of this machine to the server.")
    parser.add_argument("config", help="machine.toml")
    parser.add_argument("--state", default=STATE, type=pathlib.Path, help="the folder with the outbox")
    args = parser.parse_args(words)
    config = tomllib.loads(pathlib.Path(args.config).read_text(encoding="utf-8"))
    token = pathlib.Path(config.get("token_file", TOKEN)).read_text(encoding="utf-8").strip()
    run(config, args.state, token, time.sleep)


if __name__ == "__main__":
    main()
