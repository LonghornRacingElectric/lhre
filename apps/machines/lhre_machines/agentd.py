"""The one process with rights on a machine: it measures the load and runs the queue.

It has no network, only two Unix sockets and files. systemd owns the jobs, so a stop, a crash or an
update of this process changes nothing for them. CONTRACT.md has the calls and the files.

Any user of the machine can open a socket. So each line goes through `jobs/door.py` first, and no
caller gets more than its share: of connections, of memory and of time.

    python3 -m lhre_machines.agentd [--config /etc/lhre/machine.toml]
"""

import argparse
import collections
import glob
import json
import logging
import os
import pathlib
import pwd
import resource
import selectors
import signal
import socket
import struct
import sys
import time
import tomllib
from typing import NamedTuple

from lhre_machines import contract, sample
from lhre_machines.jobs import Queue, Systemd, door
from lhre_machines.jobs.store import write
from lhre_machines.sample.logins import Logins

LONGEST_REQUEST = 4 * 2**20  # bytes. Linux starts no command with more than 2 MB of words and variables
LONGEST_WAIT = 3600
CI_WAIT = 60
CALLERS, CALLERS_OF_ONE = 600, 200  # open connections, of all users and of one
HELD_FOR_ONE = 48 * 2**20  # bytes of requests and answers that we keep for one user
SLOW = 30  # seconds for a request to come in, and for an answer to go out
BACKLOG = 1024  # connections that wait outside. With a short line, a client in a burst gets an error at once
LOOK_FOR_UNIT = 10  # seconds
# Where the runner of GitHub has its unit: as its own installer makes it, or as tools/ci/hil does.
RUNNERS = ("etc/systemd/system/actions.runner*.service", "etc/systemd/*/actions-runner.service",
           "home/*/.config/systemd/user/actions-runner.service")


class Peer(NamedTuple):
    """The process at the other end of a socket. The kernel says who it is."""
    pid: int
    uid: int
    gid: int


class Caller:
    """One connection: one line in, one line out."""

    def __init__(self, link, ci):
        self.link, self.ci = link, ci
        self.peer = Peer(*struct.unpack("3i", link.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12)))
        self.heard, self.answer = bytearray(), b""
        self.said = False  # its one line is complete
        self.request = None
        self.until = None  # set while it waits for a job or for the machine
        self.too_slow_at = time.monotonic() + SLOW  # None while it waits


class Outbox:
    """The files that `push` sends. Samples may get lost on a full disk, and records of jobs may not."""

    def __init__(self, folder, clock):
        self._folder, self._clock = folder, clock
        folder.mkdir(parents=True, exist_ok=True)
        self._last = 0
        self._kept = {}

    def add(self, kind, record):
        # A newer record of the same job takes the place of the one that waits.
        self._kept[kind, record.get("id") or self._time()] = record
        self.write()

    def _time(self):
        self._last = max(self._clock(), self._last + 1e-6)  # the order of the names is the order of the records
        return f"{self._last:.6f}"

    def has(self, kind):
        """True while a record of this kind is not on the server, also if the server refused it."""
        return any(kept == kind for kept, _ in self._kept) or any(self._folder.glob(f"*-{kind}.*"))

    def write(self):
        for (kind, key), record in list(self._kept.items()):
            # With the job in the name, `push` can drop an old record of a job without reading it.
            name = f"{self._time()}-{key}-job.json" if kind == "job" else f"{self._time()}-{kind}.json"
            try:
                # `push` owns the folder, so the new file starts beside it.
                write(self._folder / name, json.dumps(record), beside=self._folder.parent)
            except OSError as error:
                logging.warning("outbox: %s", error)
                self._kept = {k: v for k, v in self._kept.items() if k[0] not in ("sample", "work")}
                return
            del self._kept[kind, key]


class Agentd:
    def __init__(self, config, root="/", prefix="lhre", clock=time.time):
        root = pathlib.Path(root)
        self._config, self._clock = config, clock
        self._run, self._state = root / "run/lhre", root / "var/lib/lhre"
        self._run.mkdir(parents=True, exist_ok=True)
        self._outbox = Outbox(self._state / "outbox", clock)
        self._problems = {}  # what broke: the last text, so that one fault is one event
        # People sit at a machine with `yields`. A program on its screens says when jobs may run (`host`),
        # and sends its load. Here is only an environment for jobs, so agentd writes only their records.
        self._only_jobs = config.get("yields", False)
        systemd = Systemd(self._run, self._state, prefix, together=self._only_jobs)
        if config.get("takes_jobs"):
            # On a full disk, the programs from before still work.
            self._guard("prepare", lambda: systemd.prepare(config.get("caps", {})))
        # The queue must run also when the collector or the disk does not.
        self._sampler, self._logins = None, Logins(config)
        if not self._only_jobs:
            self._guard("sample", self._start_sampler)
            self._guard("about", self._write_about)
        self._queue = Queue(root, config, systemd, self._login_of, self._unfiled, clock)
        self._ci_uid = self._find_ci_user(root)
        self._selector = selectors.DefaultSelector()
        self._callers = set()
        self._asks = {}  # Linux user: its callers with a complete request, in order
        self._stopping = self._gives_way = False
        interval = config.get("interval", 10)
        now = time.monotonic()
        # (seconds between two, when next, what)
        self._timers = [[1, now, self._tick]]
        if not self._only_jobs:
            self._timers += [[interval, now + interval, self._sample], [max(30, interval), now + interval + 0.5, self._work]]
        if config.get("stop_when_unit"):
            self._timers.append([1, now, self._look_for_unit])

    def _start_sampler(self):
        self._sampler = sample.Sampler(self._config, self._clock)

    def _login_of(self, pid):
        return self._sampler.login_of(pid) if self._sampler else self._logins.of_process(pid)

    def _unfiled(self):
        return self._sampler and self._sampler.unfiled()

    def _write_about(self):
        write(self._state / "about.json", json.dumps(sample.about(self._config)))

    def _find_ci_user(self, root):
        """The Linux user of CI, or None. It may use only ci.sock, and no other user may use that."""
        name, danger = self._config.get("ci_user"), "So a CI job of any pull request can file and stop jobs here"
        if not name:
            if runner := next((file for place in RUNNERS for file in glob.glob(place, root_dir=root)), None):
                logging.error("DANGER: /%s runs CI on this machine, and the config has no `ci_user`. %s", runner, danger)
            return None
        try:
            return pwd.getpwnam(name).pw_uid
        except KeyError:
            logging.error("DANGER: `ci_user` in the config is %s, and there is no such Linux user. %s", name, danger)
            return None

    # The loop

    def run(self):
        """Answer and measure until a signal says stop. Returns True if another unit needs the computer."""
        self._listen(self._run / "agentd.sock", ci=False)
        if self._ci_uid is not None:
            self._listen(self._run / "ci.sock", ci=True)
        for number in (signal.SIGTERM, signal.SIGINT):
            signal.signal(number, self._stop)
        while not self._stopping:
            pause = 0 if self._asks else min(at for _, at, _ in self._timers) - time.monotonic()
            for key, _ in self._selector.select(max(0, pause)):
                key.data()
            self._run_timers()
            # One request of each Linux user, and then a look at who came. So nobody waits for all requests of another.
            for uid in list(self._asks):
                self._serve_next(uid)
                self._run_timers()
        for caller in [caller for caller in self._callers if caller.until]:
            self._serve(caller, lambda one: self._answer_wait(one, last=True))
        for key in list(self._selector.get_map().values()):
            key.fileobj.close()
        self._selector.close()
        for name in ("agentd.sock", "ci.sock"):
            (self._run / name).unlink(missing_ok=True)
        self._queue.close()
        return self._gives_way

    def _stop(self, *_):
        self._stopping = True

    def _run_timers(self):
        for timer in self._timers:
            every, at, do = timer
            if time.monotonic() >= at:
                self._guard(do.__name__.strip("_"), do)
                timer[1] = max(at + every, time.monotonic())

    def _guard(self, name, do):
        """A fault in one part must not end the others: the queue goes on without a collector."""
        try:
            do()
            self._problems.pop(name, None)
        except Exception as error:
            text = f"{name} failed: {error!r}"
            if self._problems.get(name) != text:
                logging.exception("%s failed", name)
                self._problems[name] = text
                self._event(text)

    def _event(self, text):
        if self._only_jobs:
            return  # The journal has it.
        self._outbox.add("event", {"schema": contract.SCHEMA, "machine": self._config["name"], "at": self._clock(),
                                   "kind": "collector", "text": text[:1000]})

    def _tick(self):
        self._queue.tick()
        self._send()
        self._outbox.write()
        now = time.monotonic()
        for caller in [caller for caller in self._callers if caller.too_slow_at and now >= caller.too_slow_at]:
            self._close(caller)

    def _send(self):
        """Put what changed into the outbox, and answer those who waited for it."""
        for kind, record in self._queue.changed():
            if kind == "job" or not self._only_jobs:
                self._outbox.add(kind, record)
        for text in self._queue.news():
            logging.warning(text)
            self._event(text)
        for caller in [caller for caller in self._callers if caller.until]:
            self._serve(caller, self._answer_wait)

    def _sample(self):
        if self._sampler is None:
            self._start_sampler()
            return
        self._queue.sample = self._sampler.sample(self._queue.active())
        self._outbox.add("sample", self._queue.sample)
        for event in self._sampler.events():
            self._outbox.add("event", event)

    def _work(self):
        if self._sampler:
            self._outbox.add("work", self._sampler.work(self._queue.active()))

    def _look_for_unit(self):
        """The car comes first. deploy/clear.sh holds its service until the jobs are gone, for 10 s at most."""
        unit = self._config["stop_when_unit"]
        if not is_active(unit):
            return
        if not self._gives_way:
            self._gives_way = True
            self._queue.clear(unit, f"{unit} started, and it needs {self._config['name']} for itself")
        # agentd stays until they are gone, so that each job says why it ended.
        if self._queue.is_clear():
            self._stopping = True

    # The sockets

    def _listen(self, path, ci):
        path.unlink(missing_ok=True)
        listener = socket.socket(socket.AF_UNIX)
        listener.bind(str(path))
        path.chmod(0o666)  # `_accept` looks at the user
        listener.listen(BACKLOG)
        listener.setblocking(False)
        self._selector.register(listener, selectors.EVENT_READ,
                                lambda: self._guard("accept", lambda: self._accept(listener, ci)))

    def _accept(self, listener, ci):
        """Let all in who wait. With one at a time, a user with many connections holds the others up outside."""
        for _ in range(BACKLOG):
            try:
                link, _ = listener.accept()
            except BlockingIOError:
                return
            self._let_in(link, ci)

    def _let_in(self, link, ci):
        try:
            link.setblocking(False)
            caller = Caller(link, ci)
            if len(self._callers) >= CALLERS or sum(one.peer.uid == caller.peer.uid for one in self._callers) >= CALLERS_OF_ONE:
                link.close()
                return
        except OSError:
            link.close()
            raise
        self._callers.add(caller)
        self._selector.register(link, selectors.EVENT_READ, lambda: self._serve(caller, self._hear))
        if caller.peer.uid != 0 and (caller.peer.uid == self._ci_uid) != ci:
            self._answer(caller, door.refusal(door.Refused("This socket is not for your Linux user.")))

    def _serve(self, caller, do):
        """A fault with one caller ends only its connection."""
        try:
            do(caller)
        except Exception:
            logging.exception("a fault with a caller (uid %s)", caller.peer.uid)
            self._close(caller)

    def _hear(self, caller):
        try:
            data = caller.link.recv(65536)
        except OSError:
            data = b""
        # It is gone, or it goes on after its one line.
        if not data or caller.said or b"\n" in data[:-1]:
            self._close(caller)
            return
        caller.heard += data
        if data.endswith(b"\n"):
            caller.said, caller.too_slow_at = True, None
            self._asks.setdefault(caller.peer.uid, collections.deque()).append(caller)
        elif len(caller.heard) > LONGEST_REQUEST:
            self._answer(caller, door.refusal(door.Refused("The request is too long.")))
        if self._held_for(caller) > HELD_FOR_ONE:
            self._close(caller)

    def _held_for(self, caller):
        """Bytes that we keep for all callers of the same user."""
        return sum(len(one.heard) + len(one.answer) for one in self._callers if one.peer.uid == caller.peer.uid)

    def _serve_next(self, uid):
        callers = self._asks[uid]
        caller = callers.popleft()
        if not callers:
            del self._asks[uid]
        if caller in self._callers:  # and not gone by now
            self._serve(caller, self._do)

    def _do(self, caller):
        answer, line, caller.heard = None, bytes(caller.heard), b""
        try:
            caller.request = request = door.check(line)
            if caller.ci != request.op.startswith("ci_"):
                raise door.Refused("This socket takes only ci_start and ci_end." if caller.ci else "This call is for ci.sock.")
            if request.op == "ci_start":
                if self._queue.ci_start(request.args):
                    answer = {"go": True}
                else:
                    caller.until = time.monotonic() + CI_WAIT
            elif request.op == "ci_end":
                self._queue.ci_end()
                answer = {"ok": True, "result": None}
            elif request.op == "wait":
                job = self._queue.job(request.args["id"])
                if job["state"] in contract.ACTIVE:
                    longest = LONGEST_WAIT if request.args["timeout"] is None else min(request.args["timeout"], LONGEST_WAIT)
                    caller.until = time.monotonic() + longest
                else:
                    answer = {"ok": True, "result": job}
            else:
                answer = self._queue.handle(request, caller.peer)
                if request.op == "leave" and answer["ok"]:
                    self._send()
                    answer["result"]["told"] = answer["result"]["left"] and not self._outbox.has("leave")
        except door.Refused as error:
            answer = door.refusal(error)
        except Exception as error:  # A fault of ours. The caller must hear of it, and agentd goes on.
            logging.exception("a request failed")
            answer = door.refusal(door.Refused(f"agentd could not do this: {repr(error)[:300]}", "Its journal has more."))
        self._send()  # first, so that what we answer is on its way to the team
        if answer is not None:
            self._answer(caller, answer)

    def _answer_wait(self, caller, last=False):
        """Answer a caller that waits, if its job ended or its time is over. `last`: agentd stops.

        A job that did not end means "ask again", after a timeout and before a restart alike.
        """
        over = last or time.monotonic() >= caller.until
        if caller.ci:
            go = self._queue.ci_start(caller.request.args)
            if go or over:
                self._answer(caller, {"go": go})
            return
        record = self._queue.job(caller.request.args["id"])
        if over or record["state"] in contract.ENDED:
            self._answer(caller, {"ok": True, "result": record})

    def _answer(self, caller, answer):
        caller.until = None
        caller.answer = json.dumps(answer).encode() + b"\n"
        self._write(caller)

    def _write(self, caller):
        """Send what the caller can take now. A slow caller must not hold the others."""
        try:
            while caller.answer:
                caller.answer = caller.answer[caller.link.send(caller.answer):]
                caller.too_slow_at = time.monotonic() + SLOW
        except BlockingIOError:
            if self._held_for(caller) <= HELD_FOR_ONE:
                caller.too_slow_at = caller.too_slow_at or time.monotonic() + SLOW
                self._selector.modify(caller.link, selectors.EVENT_WRITE, lambda: self._serve(caller, self._write))
                return
        except OSError:
            pass  # The caller is gone.
        self._close(caller)

    def _close(self, caller):
        if caller in self._callers:
            self._callers.discard(caller)
            self._selector.unregister(caller.link)
            caller.link.close()
            caller.heard = caller.answer = b""  # It can still be in `_asks`.


def is_active(unit, place="/sys/fs/cgroup/system.slice"):
    """True while a service has processes. This costs one look at a file."""
    try:
        with open(f"{place}/{unit}/cgroup.events", encoding="ascii") as file:
            return "populated 1" in file.read()
    except OSError:
        return False


def wait_for_end_of(unit):
    """On the Orin, the car needs the computer for itself. So do nothing until its service has ended."""
    if is_active(unit):
        logging.warning("%s runs, so agentd waits", unit)
        while is_active(unit):
            time.sleep(LOOK_FOR_UNIT)


def main():
    words = argparse.ArgumentParser(description="Measure this machine and run its queue.")
    words.add_argument("--config", default="/etc/lhre/machine.toml")
    words.add_argument("--root", default="/", help="the folder above run/lhre and var/lib/lhre, for a test")
    words.add_argument("--prefix", default="lhre", help="the first letters of all units and slices, for a test")
    args = words.parse_args()
    config = tomllib.loads(pathlib.Path(args.config).read_text(encoding="utf-8"))
    os.umask(0o022)
    if config.get("stop_when_unit"):
        wait_for_end_of(config["stop_when_unit"])
    hard = resource.getrlimit(resource.RLIMIT_NOFILE)[1]
    resource.setrlimit(resource.RLIMIT_NOFILE, (min(4096, hard), hard))  # for `CALLERS`, and files
    if Agentd(config, args.root, args.prefix).run():
        # All files and sockets are closed. A new process waits, and then starts with what it finds.
        os.execv(sys.executable, [sys.executable, "-m", "lhre_machines.agentd", *sys.argv[1:]])


if __name__ == "__main__":
    main()
