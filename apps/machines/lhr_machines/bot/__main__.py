"""The bot: `python -m lhr_machines.bot /etc/lhr/server.toml`. It runs beside the server.

It is a client of the server like a machine, with the name and the token `bot`. So it needs no
other access, and a stop of the bot or of Slack changes nothing for the jobs.
"""

import json
import os
import pathlib
import sys
import time
import tomllib
import urllib.error
import urllib.request

from . import beam, jobs_log
from .slack import Slack, SlackError

EVERY = 10


def ask(config, marks):
    """Send marks to the server. The answer is its status."""
    records = [{"kind": "mark", "record": mark} for mark in marks]
    request = urllib.request.Request(
        config["bot"]["server"] + "/ingest",
        data=json.dumps({"machine": "bot", "records": records}).encode(),
        headers={"Authorization": f"Bearer {config['tokens']['bot']}", "Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=20) as reply:
        return json.load(reply)["status"]


class Quiet:
    """Since when the Beam machine has no other load. None while it is busy or unknown."""

    def __init__(self):
        self.since = None

    def update(self, sample, now):
        other = sample["cpu"]["by_owner"]["unfiled"] if sample else None
        self.since = None if other is None or other >= 2 else (self.since or now)
        return self.since


def main(path):
    config = tomllib.loads(pathlib.Path(path).read_text(encoding="utf-8"))
    options = config["slack"]
    slack = Slack(pathlib.Path(options["token_file"]).read_text(encoding="utf-8").strip())
    log, claims = slack.channel(options["channel"]), slack.channel(options["beam_channel"])
    people = options.get("people", {})
    names = {user: person for person, user in people.items()}

    def name_of(user):
        if user not in names:
            names[user] = slack("users.info", user=user)["user"]["real_name"]
        return names[user]

    memory_file = pathlib.Path(options["memory"])
    memory = json.loads(memory_file.read_text(encoding="utf-8")) if memory_file.exists() else {"since": time.time()}
    quiet, messages, read_at, records = Quiet(), [], 0, []
    while True:
        now = time.time()
        try:
            status = ask(config, records)
            if now - read_at > 30:
                messages, read_at = slack("conversations.history", channel=claims, limit=30)["messages"], now
            machine = next(m for m in status["machines"] if m["name"] == "beam-machine")
            held = beam.claim(messages)
            if held and not beam.still_held(held["at"], now, quiet.update(machine["sample"], now),
                                            (machine["sample"] or {}).get("idle_for")):
                held = None
            person = " and ".join(map(name_of, held["users"])) if held else None
            records = beam.marks(machine, held, person, now)
            try:
                jobs_log.sync(status["jobs"], memory, now, options["site"], slack, log, people)
            finally:
                # Also after an error in the middle, or the bot would post a job two times.
                temporary = memory_file.with_suffix(".new")
                temporary.write_text(json.dumps(memory), encoding="utf-8")
                os.replace(temporary, memory_file)
        except (urllib.error.URLError, TimeoutError, SlackError) as error:
            print(f"{error}. Next try in {EVERY} s.", file=sys.stderr, flush=True)
        time.sleep(EVERY)


if __name__ == "__main__":
    main(sys.argv[1])
