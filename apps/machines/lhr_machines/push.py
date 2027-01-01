"""Sends the records of this machine to the server. This part has the network and no rights.

`agentd` writes one file for each record to the outbox. This program sends them in order, and
deletes a file only after the server took it. CONTRACT.md has the form of a batch.

    python3 -m lhr_machines.push /etc/lhr/machine.toml
"""

import argparse
import gzip
import http.client
import json
import os
import pathlib
import sys
import time
import tomllib
import urllib.parse

STATE = "/var/lib/lhr"
TOKEN = "/etc/lhr/token"
SAMPLES = 50_000_000  # bytes of load and work that may wait, about a day on hil
BATCH = 2_000_000  # bytes of records in one call. The server takes 8 MB
LONGEST_WAIT = 300  # seconds between two tries while the server is down


class Refused(Exception):
    """The server is up and does not take the batch. The text says why."""


def waiting(outbox):
    """The records that wait, the oldest first. The name starts with the time: `1798483436.2-job.json`."""
    files = [path for path in outbox.glob("*.json") if not path.name.startswith(".")]
    return sorted(files, key=lambda path: (float(path.name.split("-")[0]), path.name))


def kind_of(path):
    return path.stem.rpartition("-")[2]


def trim(outbox, limit):
    """Delete the oldest load and work above `limit` bytes. Jobs, marks and events always stay."""
    held = 0
    for path in reversed(waiting(outbox)):
        if kind_of(path) in ("sample", "work"):
            held += path.stat().st_size
            if held > limit:
                path.unlink()


def next_batch(outbox):
    """The next files and their texts, for one call."""
    files, texts, size = [], [], 0
    for path in waiting(outbox):
        text = path.read_text(encoding="utf-8", errors="replace")
        try:
            json.loads(text)
        except ValueError:
            # A power cut can leave an empty file. In a batch it would stop all others for ever.
            path.rename(path.with_suffix(".broken"))
            print(f"{path.name} is not JSON. It stays as .broken", file=sys.stderr)
            continue
        if files and size + len(text) > BATCH:
            break
        files.append(path)
        texts.append(text)
        size += len(text)
    return files, texts


def send(server, token, machine, about, entries):
    """Send one batch and return the answer. Raises OSError, HTTPException or Refused."""
    body = f'{{"machine": {json.dumps(machine)}, "about": {json.dumps(about)}, "records": [{", ".join(entries)}]}}'
    address = urllib.parse.urlsplit(server)
    # Not urllib.request: it would follow a redirect and give the token to another server.
    connection = http.client.HTTPConnection(address.hostname, address.port, timeout=30)
    try:
        connection.request("POST", "/ingest", gzip.compress(body.encode(), 6), {
            "Authorization": f"Bearer {token}", "Content-Type": "application/json", "Content-Encoding": "gzip"})
        answer = connection.getresponse()
        text = answer.read()
    finally:
        connection.close()
    if answer.status != 200:
        raise Refused(f"{answer.status}: {text[:300].decode(errors='replace')}")
    return json.loads(text)


def write(path, value):
    """Replace a file in one step, so that a reader never sees half of it."""
    new = path.with_name(f".{path.name}")
    new.write_text(json.dumps(value), encoding="utf-8")
    os.replace(new, path)


def push(config, state, token):
    """Send one batch. Returns False when nothing waits."""
    outbox = state / "outbox"
    trim(outbox, SAMPLES)
    files, texts = next_batch(outbox)
    if not files:
        return False
    about = state / "about.json"
    entries = [f'{{"kind": "{kind_of(path)}", "record": {text}}}' for path, text in zip(files, texts, strict=True)]
    answer = send(config["server"], token, config["name"],
                  json.loads(about.read_text(encoding="utf-8")) if about.exists() else None, entries)
    for reason in answer.get("refused", []):  # It would refuse them again, so they go too.
        print(f"the server refused a record: {reason}", file=sys.stderr)
    for path in files:
        path.unlink()
    write(state / "inbox" / "status.json", answer["status"])
    return True


def run(config, state, token, sleep):
    """Send until the program is stopped."""
    poll, wait = config.get("interval", 10) / 2, 0
    while True:
        try:
            more = push(config, state, token)
        except (OSError, http.client.HTTPException, Refused, ValueError) as error:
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
    parser = argparse.ArgumentParser(prog="lhr-push", description="Send the records of this machine to the server.")
    parser.add_argument("config", help="machine.toml")
    parser.add_argument("--state", default=STATE, type=pathlib.Path, help="the folder with the outbox")
    args = parser.parse_args(words)
    config = tomllib.loads(pathlib.Path(args.config).read_text(encoding="utf-8"))
    token = pathlib.Path(config.get("token_file", TOKEN)).read_text(encoding="utf-8").strip()
    run(config, args.state, token, time.sleep)


if __name__ == "__main__":
    main()
