"""The one process with rights on a machine: it measures the load and runs the queue.

It has no network, only two Unix sockets and files. systemd owns the jobs, so a stop, a crash or an
update of this process changes nothing for them. CONTRACT.md has the calls and the files.

    python3 -m lhr_machines.agentd [--config /etc/lhr/machine.toml]
"""

import argparse
import json
import logging
import os
import pathlib
import pwd
import selectors
import signal
import socket
import struct
import time
import tomllib
from typing import NamedTuple

from lhr_machines import contract, sample
from lhr_machines.jobs import Queue, Systemd
from lhr_machines.jobs.store import write
from lhr_machines.sample.logins import Logins

LONGEST_REQUEST = 8 * 2**20  # the variables of a shell can be large
LONGEST_WAIT = 3600
CI_WAIT = 60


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
        self.heard, self.answer = b"", b""
        self.request = None
        self.until = None  # set while it waits for a job or for the machine


class Outbox:
    """The files that `push` sends. Samples may get lost on a full disk, and records of jobs may not."""

    def __init__(self, folder, clock):
        self._folder, self._clock = folder, clock
        folder.mkdir(parents=True, exist_ok=True)
        self._last = 0
        self._kept = {}

    def add(self, kind, record):
        # A newer record of the same job takes the place of the one that waits.
        self._kept[kind, record.get("id") or self._name(kind)] = record
        self.write()

    def _name(self, kind):
        self._last = max(self._clock(), self._last + 1e-6)  # the order of the names is the order of the records
        return f"{self._last:.6f}-{kind}.json"

    def write(self):
        for (kind, key), record in list(self._kept.items()):
            try:
                # `push` owns the folder, so the new file starts beside it.
                write(self._folder / self._name(kind), json.dumps(record), beside=self._folder.parent)
            except OSError as error:
                logging.warning("outbox: %s", error)
                self._kept = {k: v for k, v in self._kept.items() if k[0] not in ("sample", "work")}
                return
            del self._kept[kind, key]


class Agentd:
    def __init__(self, config, root="/", prefix="lhr", clock=time.time):
        root = pathlib.Path(root)
        self._config, self._clock = config, clock
        self._run, folder = root / "run/lhr", root / "var/lib/lhr"
        self._run.mkdir(parents=True, exist_ok=True)
        self._outbox = Outbox(folder / "outbox", clock)
        # People sit at a machine with `yields`. A program on its screens says when jobs may run (`host`),
        # and sends its load. Here is only an environment for jobs, so agentd writes only their records.
        self._only_jobs = config.get("yields", False)
        systemd = Systemd(self._run, prefix, together=self._only_jobs)
        if config.get("takes_jobs"):
            systemd.prepare(config.get("caps", {}))
        if self._only_jobs:
            login_of, unfiled = Logins(config).of_process, lambda: 0
        else:
            self._sampler = sample.Sampler(config, clock)
            login_of, unfiled = self._sampler.login_of, self._sampler.unfiled
            write(folder / "about.json", json.dumps(sample.about(config)))
        self._queue = Queue(root, config, systemd, login_of, unfiled, clock)
        self._selector = selectors.DefaultSelector()
        self._callers = set()
        self._stopping = False
        self._problems = {}  # what broke: the last text, so that one fault is one event
        interval = config.get("interval", 10)
        now = time.monotonic()
        # (seconds between two, when next, what)
        self._timers = [[1, now, self._tick]]
        if not self._only_jobs:
            self._timers += [[interval, now + interval, self._sample], [max(30, interval), now + interval + 0.5, self._work]]
        if config.get("stop_when_unit"):
            self._timers.append([5, now, self._stop_for_unit])

    # The loop

    def run(self):
        """Answer and measure until a signal says stop."""
        for name, ci in (("agentd.sock", False), ("ci.sock", True)):
            if not ci or self._config.get("ci_user"):
                self._listen(self._run / name, ci)
        for number in (signal.SIGTERM, signal.SIGINT):
            signal.signal(number, self._stop)
        while not self._stopping:
            pause = min(at for _, at, _ in self._timers) - time.monotonic()
            for key, _ in self._selector.select(max(0, pause)):
                key.data(key.fileobj)
            for timer in self._timers:
                every, at, do = timer
                if time.monotonic() >= at:
                    self._guard(do.__name__.strip("_"), do)
                    timer[1] = max(at + every, time.monotonic())
        for caller in [caller for caller in self._callers if caller.until]:
            self._answer_wait(caller, last=True)
        self._queue.close()

    def _stop(self, *_):
        self._stopping = True

    def _guard(self, name, do):
        """A fault in one part must not end the others: the queue goes on without a collector."""
        try:
            do()
            self._problems.pop(name, None)
        except Exception as error:
            logging.exception("%s failed", name)
            text = f"{name} failed: {error!r}"
            if self._problems.get(name) != text:
                self._problems[name] = text
                self._event(text)

    def _event(self, text):
        if self._only_jobs:
            return  # The journal has it.
        self._outbox.add("event", {"schema": contract.SCHEMA, "machine": self._config["name"], "at": self._clock(),
                                   "kind": "collector", "text": text})

    def _tick(self):
        self._queue.tick()
        self._send()
        self._outbox.write()

    def _send(self):
        """Put what changed into the outbox, and answer those who waited for it."""
        for kind, record in self._queue.changed():
            if kind == "job" or not self._only_jobs:
                self._outbox.add(kind, record)
        for text in self._queue.news():
            logging.warning(text)
            self._event(text)
        for caller in [caller for caller in self._callers if caller.until]:
            self._answer_wait(caller)

    def _sample(self):
        self._queue.sample = self._sampler.sample(self._queue.active())
        self._outbox.add("sample", self._queue.sample)
        for event in self._sampler.events():
            self._outbox.add("event", event)

    def _work(self):
        self._outbox.add("work", self._sampler.work(self._queue.active()))

    def _stop_for_unit(self):
        """On the Orin, the car needs the computer for itself."""
        events = pathlib.Path("/sys/fs/cgroup/system.slice", self._config["stop_when_unit"], "cgroup.events")
        if events.exists() and "populated 1" in events.read_text(encoding="ascii"):
            logging.warning("%s runs, so agentd stops", self._config["stop_when_unit"])
            self._stopping = True

    # The sockets

    def _listen(self, path, ci):
        path.unlink(missing_ok=True)
        listener = socket.socket(socket.AF_UNIX)
        listener.bind(str(path))
        path.chmod(0o666)  # `_do` looks at the user
        listener.listen(64)
        listener.setblocking(False)
        self._selector.register(listener, selectors.EVENT_READ, lambda one: self._accept(one, ci))

    def _accept(self, listener, ci):
        link, _ = listener.accept()
        link.setblocking(False)
        caller = Caller(link, ci)
        self._callers.add(caller)
        self._selector.register(link, selectors.EVENT_READ, lambda _: self._hear(caller))

    def _hear(self, caller):
        try:
            data = caller.link.recv(65536)
        except OSError:
            data = b""
        if not data:  # The caller is gone. That ends its wait, and nothing else.
            self._close(caller)
            return
        caller.heard += data
        if caller.request is not None:
            return
        line, end, _ = caller.heard.partition(b"\n")
        if end:
            self._do(caller, line)
        elif len(caller.heard) > LONGEST_REQUEST:
            self._answer(caller, {"ok": False, "error": "The request is too long.", "hint": None})

    def _do(self, caller, line):
        ci_user = self._config.get("ci_user")
        is_ci = bool(ci_user) and caller.peer.uid == pwd.getpwnam(ci_user).pw_uid
        try:
            caller.request = request = json.loads(line)
            op, args = request["op"], request.get("args") or {}
            if is_ci != caller.ci and caller.peer.uid != 0:
                answer = {"ok": False, "error": "This socket is not for your Linux user.", "hint": None}
            elif caller.ci:
                answer = self._ci(caller, op, args)
            elif op == "wait":
                answer = self._queue.handle({**request, "op": "get"}, caller.peer)
                if answer["ok"] and answer["result"]["state"] in contract.ACTIVE:
                    caller.until = time.monotonic() + min(args.get("timeout") or LONGEST_WAIT, LONGEST_WAIT)
                    answer = None
            else:
                answer = self._queue.handle(request, caller.peer)
        except Exception as error:  # A strange request, or a fault of ours. agentd must go on.
            logging.exception("a request failed")
            answer = {"ok": False, "error": f"agentd could not do this: {error!r}", "hint": "Its journal has more."}
        self._send()  # first, so that what we answer is on its way to the team
        if answer is not None:
            self._answer(caller, answer)

    def _ci(self, caller, op, args):
        if op == "ci_start":
            if self._queue.ci_start(args):
                return {"go": True}
            caller.until = time.monotonic() + CI_WAIT
            return None
        if op == "ci_end":
            self._queue.ci_end()
            return {"ok": True, "result": None}
        return {"ok": False, "error": "This socket takes only ci_start and ci_end.", "hint": None}

    def _answer_wait(self, caller, last=False):
        """Answer a caller that waits, if its job ended or its time is over. `last`: agentd stops.

        A job that did not end means "ask again", after a timeout and before a restart alike.
        """
        over = last or time.monotonic() >= caller.until
        if caller.ci:
            go = self._queue.ci_start(caller.request.get("args") or {})
            if go or over:
                self._answer(caller, {"go": go})
            return
        answer = self._queue.handle({**caller.request, "op": "get"}, caller.peer)
        if over or answer["result"]["state"] in contract.ENDED:
            self._answer(caller, answer)

    def _answer(self, caller, answer):
        caller.until = None
        caller.answer = json.dumps(answer).encode() + b"\n"
        self._write(caller)

    def _write(self, caller):
        """Send what the caller can take now. A slow caller must not hold the others."""
        try:
            while caller.answer:
                caller.answer = caller.answer[caller.link.send(caller.answer):]
        except BlockingIOError:
            events, call = selectors.EVENT_WRITE, lambda _: self._write(caller)
            if caller.link in self._selector.get_map():
                self._selector.modify(caller.link, events, call)
            else:
                self._selector.register(caller.link, events, call)
            return
        except OSError:
            pass  # The caller is gone.
        self._close(caller)

    def _close(self, caller):
        self._callers.discard(caller)
        if caller.link in self._selector.get_map():
            self._selector.unregister(caller.link)
        caller.link.close()


def main():
    words = argparse.ArgumentParser(description="Measure this machine and run its queue.")
    words.add_argument("--config", default="/etc/lhr/machine.toml")
    words.add_argument("--root", default="/", help="the folder above run/lhr and var/lib/lhr, for a test")
    words.add_argument("--prefix", default="lhr", help="the first letters of all units and slices, for a test")
    args = words.parse_args()
    config = tomllib.loads(pathlib.Path(args.config).read_text(encoding="utf-8"))
    os.umask(0o022)
    Agentd(config, args.root, args.prefix).run()


if __name__ == "__main__":
    main()
