"""A small agentd for the tests of the `lhre` command. It keeps the socket calls of CONTRACT.md.

It runs the command of a job for real, as its own child, so that a test sees which words arrive.
Everything else is as simple as it can be: one machine, and one job at a time in the line.

To try the command by hand: python3 -m lhre_machines.cli.fake_agentd SOCKET FOLDER
"""

import json
import os
import pathlib
import shlex
import signal
import socket
import subprocess
import sys
import threading
import time

from lhre_machines import contract

EXAMPLES = pathlib.Path(__file__).parents[2] / "testdata"
THREADS = 48


class FakeAgentd:
    def __init__(self, path, folder, login="Ada Park"):
        self.path, self.folder, self.login = str(path), pathlib.Path(folder), login
        self.calls = []  # each request, as it came
        self.warning = None  # what an answer says beside its result
        self.at_start = None  # fields of the next jobs, which then do not run
        self.grows = 0  # so many looks at a log find one more line, as if the job prints all the time
        self.told = 0  # so many calls until the server has the last record
        self.jobs = {}
        self.status = json.loads((EXAMPLES / "now.json").read_text(encoding="utf-8"))
        self.status["jobs"] = []
        self._children = {}
        self._links = set()
        self._change = threading.Condition()
        self._socket = None

    def start(self):
        self._socket = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self._socket.bind(self.path)
        self._socket.listen()
        threading.Thread(target=self._accept, args=(self._socket,), daemon=True).start()
        return self

    def stop(self):
        """As `systemctl stop`: calls that wait end without an answer, and jobs go on."""
        self._socket.close()
        os.unlink(self.path)
        for link in list(self._links):
            link.shutdown(socket.SHUT_RDWR)

    def end(self):
        """After a test: leave no process behind."""
        self._socket.close()
        for child in self._children.values():
            if child.poll() is None:
                os.killpg(child.pid, signal.SIGKILL)

    def finish(self, job_id, **fields):
        """End a job without its command, for states that are hard to make."""
        with self._change:
            self.jobs[job_id].update({"state": "finished", "ended_at": int(time.time()), "exit_code": 0} | fields)
            self._change.notify_all()

    def _accept(self, listening):
        while True:
            try:
                link, _ = listening.accept()
            except OSError:
                return
            threading.Thread(target=self._serve, args=(link,), daemon=True).start()

    def _serve(self, link):
        self._links.add(link)
        with link, link.makefile("rb") as lines:
            line = lines.readline()
            if line:
                request = json.loads(line)
                self.calls.append(request)
                try:
                    answer = {"ok": True, "result": getattr(self, f"_{request['op']}")(request, **request["args"]),
                              "warning": self.warning}
                except contract.Invalid as error:
                    answer = {"ok": False, "error": str(error), "hint": "lhre jobs shows the jobs."}
                try:
                    link.sendall(json.dumps(answer).encode() + b"\n")
                except OSError:  # the caller left, or stop()
                    pass
            self._links.discard(link)

    def _job(self, job_id):
        if job_id not in self.jobs:
            raise contract.Invalid(f"There is no job {job_id}.")
        return self.jobs[job_id]

    def _new(self, request, call):
        if not (request["person"] or self.login):
            raise contract.Invalid("I do not know who you are. Add --for NAME.")
        number = 430 + len(self.jobs)
        needs = {**call["needs"], "threads": call["needs"]["threads"] or 12}
        out = self.folder / str(number)
        out.mkdir(parents=True)
        now = int(time.time())
        return contract.new_job(
            id=f"hil-{number}", machine="hil", title=call["title"], person=request["person"] or self.login,
            agent=call["agent"], tool=call["tool"], refs=call["refs"], personal=call["personal"], needs=needs,
            end=call["end"] or contract.UNKNOWN_END, filed_at=now, started_at=now, state="running", out=str(out))

    def _submit(self, request, **call):
        with self._change:
            job = self._new(request, call)
            job.update(command=contract.hide_secrets(call["command"]), folder=call["cwd"], after=call["after"])
            self.jobs[job["id"]] = job
            if self.at_start:
                job.update(self.at_start)
                return job
            busy = sum(other["needs"]["threads"] for other in self.jobs.values()
                       if other["state"] == "running" and other is not job)
            if not call["now"] and (call["after"] or (busy and busy + job["needs"]["threads"] > THREADS)):
                job.update(state="queued", started_at=None, reason=f"needs {job['needs']['threads']} threads, {THREADS - busy} are free")
                return job
            threading.Thread(target=self._execute, args=(job, call), daemon=True).start()
            return dict(job)

    def _execute(self, job, call):
        with open(pathlib.Path(job["out"]) / "log", "wb") as log:
            env = {**call["env"], "LHRE_JOB_ID": job["id"], "LHRE_OUT": job["out"]}
            try:
                child = subprocess.Popen(call["command"], cwd=call["cwd"], env=env, stdin=subprocess.DEVNULL,
                                         stdout=log, stderr=log, start_new_session=True)
                self._children[job["id"]] = child
                code = child.wait()
                time.sleep(0.5)
            except FileNotFoundError:
                code = 127
        with self._change:
            if job["ended_at"] is None:
                state = "stopped" if job["reason"] else "failed" if code else "finished"
                job.update(state=state, ended_at=int(time.time()), exit_code=None if job["reason"] else code)
                self._change.notify_all()

    def _wait(self, request, id, timeout):
        job = self._job(id)
        with self._change:
            self._change.wait_for(lambda: job["ended_at"] is not None, timeout)
        return job

    def _get(self, request, id):
        return {**self._job(id), "log_tail": self._text(id)[-64 * 1024:].decode(errors="replace")}

    def _text(self, job_id):
        log = pathlib.Path(self._job(job_id)["out"]) / "log"
        return log.read_bytes() if log.exists() else b""

    def _log(self, request, id, offset):
        """At most 256 kB, as agentd. A negative offset counts from the end."""
        if self.grows and offset != -1:  # -1 asks for the size
            self.grows -= 1
            with open(pathlib.Path(self._job(id)["out"]) / "log", "a", encoding="utf-8") as log:
                log.write("more\n")
        text = self._text(id)
        start = max(0, len(text) + offset) if offset < 0 else offset
        part = text[start:start + 2**18]
        return {"text": part.decode(errors="replace"), "next": start + len(part),
                "ended": self._job(id)["ended_at"] is not None}

    def _stop(self, request, id):
        """The answer comes before the job has ended, as in agentd, which gives it 30 s."""
        job = self._job(id)
        job["reason"] = f"stopped by {request['person'] or self.login}: {request['why']}"
        os.killpg(self._children[id].pid, signal.SIGTERM)
        return dict(job)

    def _pause(self, request, id):
        self._job(id)["state"] = "paused"
        return self._job(id)

    def _resume(self, request, id):
        self._job(id)["state"] = "running"
        return self._job(id)

    def _set_end(self, request, id, end, stop_at_end):
        job = self._job(id)
        if (request["person"] or self.login) != job["person"] and not request["why"]:
            raise contract.Invalid(f"{id} is the job of {job['person']}. Say why with --why TEXT.")
        job["end"] = end
        return job

    def _mark(self, request, machine, state, until_at, until_kind):
        mark = {"machine": machine, "state": state, "person": request["person"] or self.login, "reason": request["why"],
                "from_at": int(time.time()), "until_at": until_at, "until_kind": until_kind, "job": None, "leaves": False}
        next(m for m in self.status["machines"] if m["name"] == machine)["mark"] = mark
        return mark

    def _leave(self, request, now=None):
        """As for root, because the tests run without it."""
        mark = self.status["machines"][0]["mark"]
        if request["why"] and not mark.get("leaves"):
            mark = self._mark(request, "hil", "closed", None, "indefinite")
            mark["leaves"] = True
        runs = [job["id"] for job in self.jobs.values() if job["ended_at"] is None]
        if now:
            for job in runs:
                self._stop(request, job)
        self.told -= 1
        return {"mark": mark, "runs": runs, "left": not runs, "told": not runs and self.told < 0}

    def _adopt(self, request, pid, container, **call):
        with self._change:
            job = self._new(request, call)
            job.update(command=f"pid {pid}" if pid else container, folder="~", notes=["adopted"])
            self.jobs[job["id"]] = job
        return job

    def _shell(self, request, cwd, **call):
        job = self._adopt(request, None, "shell", **call)
        return {**job, "cgroup": "/", "bin": "/opt/lhre-bin", "env": {"LHRE_JOB_ID": job["id"], "LHRE_OUT": job["out"]}}

    def _status(self, request):
        return {**self.status, "machine": "hil", "jobs": list(self.jobs.values())}


if __name__ == "__main__":
    agentd = FakeAgentd(sys.argv[1], sys.argv[2]).start()
    print(f"export LHRE_SOCKET={shlex.quote(sys.argv[1])}", flush=True)
    while True:
        seen = len(agentd.calls)
        time.sleep(0.2)
        for call in agentd.calls[seen:]:
            call["args"].pop("env", None)
            print(json.dumps(call), flush=True)
