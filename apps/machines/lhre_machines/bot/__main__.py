"""The bot: `python -m lhre_machines.bot /etc/lhre/bot.toml`. It runs beside the server.

It is a client of the server like a machine, with the name and the token `bot`. So it needs no
other access, and a stop of the bot or of Slack changes nothing for the jobs.
"""

import http.client
import json
import os
import pathlib
import sys
import time
import tomllib
import urllib.request

from . import beam, jobs_log
from .slack import Slack, SlackError

EVERY = 10
PEOPLE_EVERY = 3600


def ask(config, records):
    """Send [(kind, record)] to the server. The answer is its status."""
    records = [{"kind": kind, "record": record} for kind, record in records]
    request = urllib.request.Request(
        config["server"] + "/ingest",
        data=json.dumps({"machine": "bot", "records": records}).encode(),
        headers={"Authorization": f"Bearer {config['token']}", "Content-Type": "application/json"})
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
    # Names in jobs can differ from the names in Slack. The config says who is who.
    known = options.get("people", {})
    people, people_at, to_send = None, 0, []
    memory_file = pathlib.Path(options["memory"])
    memory = json.loads(memory_file.read_text(encoding="utf-8")) if memory_file.exists() else {"since": time.time()}
    quiet, messages, claim, read_at, marks = Quiet(), [], None, 0, []
    while True:
        now = time.time()
        try:
            if now - people_at > PEOPLE_EVERY:
                people, people_at = slack.members(), now
                to_send = [("people", {"schema": 1, "machine": "bot", "at": now, "people": people})]
                names = {**{p["id"]: p["name"] for p in people}, **{user: name for name, user in known.items()}}
                mention = beam.mentions([{"id": user, "name": name} for user, name in names.items()])
            # A mark that the server did not take is made again from its next answer.
            status, marks = ask(config, [*to_send, *(("mark", mark) for mark in marks)]), []
            to_send = []
            if now - read_at > 30:
                messages, read_at = slack("conversations.history", channel=claims, limit=30)["messages"], now
                claim = beam.claim_of(messages, options.get("beam_account"))
                if claim and claim.get("reply_count"):
                    # The first one is the claim itself.
                    replies = slack("conversations.replies", channel=claims, ts=claim["ts"], limit=200)["messages"][1:]
                    messages = sorted([*replies, *messages], key=lambda message: float(message["ts"]), reverse=True)
            machine = next((m for m in status["machines"] if m["yields"]), None)
            try:
                if machine:
                    word = beam.last_word(messages, options.get("beam_account"), claim)
                    person = " and ".join(names.get(user, user) for user in word["users"]) if word else None
                    marks = beam.marks(machine, word, person, quiet.update(machine["sample"], now), now, options.get("beam_posts"))
                    text = beam.post(machine["mark"], memory.get("beam"), mention)
                    if text and options.get("beam_posts"):
                        thread = {"thread_ts": claim["ts"]} if claim and machine["mark"]["state"] == "open" else {}
                        slack("chat.postMessage", channel=claims, text=text, **thread)
                    memory["beam"] = {key: machine["mark"].get(key) for key in ("state", "person", "from_at")}
                jobs_log.sync(status["jobs"], memory, now, options["site"], slack, log, known)
            finally:
                # Also after an error in the middle, or the bot would post a job two times.
                temporary = memory_file.with_suffix(".new")
                temporary.write_text(json.dumps(memory), encoding="utf-8")
                os.replace(temporary, memory_file)
        except (OSError, http.client.HTTPException, ValueError, SlackError) as error:
            print(f"{error}. Next try in {EVERY} s.", file=sys.stderr, flush=True)
        time.sleep(EVERY)


if __name__ == "__main__":
    main(sys.argv[1])
