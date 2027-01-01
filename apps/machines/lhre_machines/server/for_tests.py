"""Records, a clock and a running server for the tests of this folder."""

import copy
import gzip
import http.client
import json
import pathlib
import tempfile
import threading

from . import listen, outside
from .store import Store
from .view import View

HERE = pathlib.Path(__file__).parent
EXAMPLES = HERE.parents[1] / "testdata"
NOW = 1798483440  # Dec 28, 2026, 12:44 PM in Austin. The time of testdata/now.json.
TOKENS = {"hil": "token-of-hil", "jet-sone": "token-of-jet", "bot": "token-of-bot", "beam-machine": "token-of-beam"}
SITE = "https://jobs.example.org"
CONFIG = {
    "people": {"ada@example.org": "Ada Park", "ada-gh": "Ada Park"},
    "machine": [{"name": "red-mesa", "role": "Simulation", "os": "Ubuntu 24.04", "takes_jobs": True},
                {"name": "bevo-orion", "role": "On a car", "os": "Linux", "tailscale": "raspberrypi"}],
}
ABOUT = {"role": "Simulation and CI", "os": "Ubuntu 26.04", "cpu": "2x Xeon", "threads": 48, "memory": 60 * 10**9,
         "gpu": "Quadro M4000", "takes_jobs": True, "yields": False, "caps": {"max_threads": 40}, "version": "abc123"}


def example(name):
    return json.loads((EXAMPLES / name).read_text(encoding="utf-8"))


def sent(name):
    """An example of a sample or of work, as the server shows it. `kind` in the files has no meaning."""
    record = example(name)
    del record["kind"]
    return {**record, **({"idle_for": None, "missing": {}} if name == "sample.json" else {})}


class Clock:
    def __init__(self, now=NOW):
        self.now = now

    def __call__(self):
        return self.now


def sample(at, filed=0.0, ci=0.0, unfiled=0.0, system=0.5, machine="hil", jobs=None, **parts):
    """A sample of example size, with other load. `parts` replaces whole parts such as `disks`."""
    record = sent("sample.json")
    record.update(machine=machine, at=at)
    record["cpu"].update(busy=filed + ci + unfiled + system, by_job=jobs or {}, pressure=0.0, load1=1.0,
                         by_owner={"filed": filed, "ci": ci, "unfiled": unfiled, "system": system})
    record["memory"]["used"] = 20 * 10**9
    record.update(parts)
    return record


def job(number=430, **fields):
    """The running job of the examples, with other fields."""
    record = copy.deepcopy(example("job.json"))
    record.update(id=f"hil-{number}", units=None, **fields)
    return record


def mark(machine="hil", state="closed", from_at=NOW - 60, **fields):
    return {"machine": machine, "state": state, "person": "Ben Ortiz", "reason": "timing run", "from_at": from_at,
            "until_at": None, "until_kind": None, "job": None, "via": None, **fields}


def entries(kind, records):
    return [{"kind": kind, "record": record} for record in records]


class Running:
    """Both servers on loopback, with a store in a temporary folder."""

    def __init__(self, test, config=CONFIG, who=lambda headers: headers.get("Test-Email"), files=None, peers=None):
        folder = tempfile.TemporaryDirectory()
        test.addCleanup(folder.cleanup)
        self.path = pathlib.Path(folder.name) / "machines.sqlite"
        self.clock, self.ticks = Clock(), Clock(0)
        self.store = Store(self.path)
        test.addCleanup(self.store.close)
        self.tailnet = outside.Tailnet(clock=self.clock)
        self.tailnet.peers, self.tailnet.at = peers or {}, NOW
        self.ci = outside.Ci({}, clock=self.clock)
        self.view = View(self.store, config, self.tailnet, self.ci, self.clock)
        test.addCleanup(self.view.close)
        overview = listen.overview_of(self.view)
        overview.seconds = 0  # Each call sees the newest data. One test checks the real time.
        known = {"hil": False, "jet-sone": False, **{m["name"]: m.get("yields", False) for m in config["machine"]}}
        self.site = listen.site(("127.0.0.1", 0), who, self.view, overview, files or {}, {SITE})
        self.door = listen.machines(("127.0.0.1", 0), TOKENS, known, self.store, overview, self.clock)
        for server in (self.site, self.door):
            threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True).start()
            test.addCleanup(server.server_close)
            test.addCleanup(server.shutdown)

    @staticmethod
    def ask(server, method, path, body=None, headers=None):
        """(status, headers, body) of one call."""
        connection = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=10)
        try:
            connection.putrequest(method, path, skip_accept_encoding=True)
            for name, value in (headers or {}).items():
                connection.putheader(name, value)
            if body is not None and "Content-Length" not in (headers or {}):
                connection.putheader("Content-Length", str(len(body)))
            connection.endheaders(body)
            answer = connection.getresponse()
            return answer.status, answer.headers, answer.read()
        finally:
            connection.close()

    def get(self, path, **headers):
        status, _, body = self.ask(self.site, "GET", path, headers={k.replace("_", "-"): v for k, v in headers.items()})
        return status, json.loads(body)

    def post(self, body, token="token-of-hil", pack=gzip.compress):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        status, _, answer = self.ask(self.door, "POST", "/ingest", pack(data), {"Authorization": f"Bearer {token}"})
        return status, json.loads(answer)

    def send(self, kind, *records, sender="hil"):
        """Send records as a machine. The server must take all of them."""
        about = None if sender == "bot" else ABOUT
        status, answer = self.post({"machine": sender, "about": about, "records": entries(kind, records)}, TOKENS[sender])
        assert (status, answer["refused"]) == (200, []), answer
        return answer["status"]
