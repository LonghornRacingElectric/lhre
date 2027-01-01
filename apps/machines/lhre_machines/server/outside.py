"""What the server asks others: Tailscale for who is online, GitHub for the CI runs."""

import datetime
import json
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request

RUNS = "https://api.github.com/repos/LonghornRacingElectric/lhre/actions/workflows/ci.yml/runs?per_page=30"
# Without a token, GitHub answers 60 calls in an hour for each address. All of the server shares them.
CI_EVERY = 120
TAILNET_EVERY = 60
# An answer that is older says nothing about now.
TAILNET_KEPT = 300


def _time(text):
    """Seconds since 1970. Tailscale writes the year 1 for a time that it does not know."""
    at = datetime.datetime.fromisoformat(text).timestamp() if text and not text.startswith("0001-") else None
    return at


def _failed(what, error):
    print(f"{what}: {error}", file=sys.stderr, flush=True)


def _ask_tailscale():
    return subprocess.run(["tailscale", "status", "--json"], capture_output=True, timeout=20, check=True).stdout


class Tailnet:
    def __init__(self, ask=_ask_tailscale, clock=time.time):
        self.ask, self.clock = ask, clock
        self.peers, self.at = {}, None

    def update(self):
        """Ask Tailscale. True if it answered."""
        try:
            status, now = json.loads(self.ask()), self.clock()
            peers = {}
            for peer in [status["Self"], *(status["Peer"] or {}).values()]:
                # Two computers can have the same host name. The first part of the DNS name is the
                # one that `tailscale status` shows, and it is unique.
                name = peer["DNSName"].split(".")[0]
                # While a computer is online, LastSeen is empty or old.
                peers[name] = (peer["Online"], now if peer["Online"] else _time(peer.get("LastSeen")))
            self.peers, self.at = peers, now
            return True
        except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError) as error:
            _failed("cannot read the Tailscale status", error)
            return False

    def state(self, name):
        """(online, last seen) of a computer, each None if unknown."""
        if self.at is None or self.clock() - self.at > TAILNET_KEPT:
            return None, None
        return self.peers.get(name, (None, None))


def read_runs(answer, people):
    """The CI status from the answer of GitHub, which has the newest runs first."""
    runs, titles = answer["workflow_runs"], {}

    def number(run):
        if run["pull_requests"]:
            return run["pull_requests"][0]["number"]
        # A run in the merge queue names its pull request only in the branch.
        queued = re.match(r"gh-readonly-queue/.+/pr-(\d+)-", run["head_branch"] or "")
        return int(queued[1]) if queued else None

    for run in runs:
        if run["pull_requests"]:
            titles.setdefault(number(run), run["display_title"])

    def short(run):
        actor = (run["triggering_actor"] or run["actor"])["login"]
        return {"name": run["name"], "title": titles.get(number(run), run["display_title"]),
                "ref": f"#{number(run)}" if number(run) else run["head_branch"], "actor": people.get(actor, actor),
                "started_at": _time(run["run_started_at"]), "url": run["html_url"]}

    last = next((run for run in runs if run["head_branch"] == "main" and run["event"] == "push"
                 and run["status"] == "completed"), None)
    return {
        "running": [short(run) for run in runs if run["status"] == "in_progress"],
        "queued": [short(run) for run in runs if run["status"] not in ("in_progress", "completed")],
        "last": last and {"conclusion": last["conclusion"], "at": _time(last["updated_at"]),
                          "title": last["display_title"], "url": last["html_url"]},
    }


class Ci:
    def __init__(self, people, opener=urllib.request.urlopen, clock=time.time):
        self.people, self.open, self.clock = people, opener, clock
        self.at, self.etag, self.wait_until = None, None, 0
        self.found = {"running": [], "queued": [], "last": None}

    def update(self):
        if self.clock() < self.wait_until:
            return
        headers = {"Accept": "application/vnd.github+json", "User-Agent": "lhre-machines"}
        if self.etag:
            headers["If-None-Match"] = self.etag
        try:
            with self.open(urllib.request.Request(RUNS, headers=headers), timeout=20) as answer:
                found = read_runs(json.loads(answer.read(8 << 20)), self.people)
                # Many pull requests can push the last run on main out of the answer.
                self.found = {**found, "last": found["last"] or self.found["last"]}
                self.etag = answer.headers["ETag"]
            self.at = self.clock()
        except urllib.error.HTTPError as error:
            error.close()
            if error.code == 304:
                self.at = self.clock()
                return
            if error.code in (403, 429):
                self.wait_until = float(error.headers.get("X-RateLimit-Reset") or self.clock() + 3600)
            _failed("cannot read the CI runs", error)
        except (OSError, ValueError, KeyError, TypeError) as error:
            _failed("cannot read the CI runs", error)

    def state(self):
        """`at` is when GitHub last answered, or null. `waiting` counts the runs in `queued`."""
        return {"at": self.at, "waiting": len(self.found["queued"]), **self.found}
