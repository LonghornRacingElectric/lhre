"""The queue of one machine: who waits, what runs, and what ends. CONTRACT.md has the rules.

It can stop between any two lines. Each change is first a record and then an act, and each tick
compares the record with what systemd says. `calls.py` has the requests of people.
"""

import json
import logging
import os
import pathlib
import time

from lhr_machines import contract
from lhr_machines.contract import (ACTIVE, ENDED, FAILED, FINISHED, LOG_TAIL, LOST, PAUSED, QUEUED, RUNNING,
                                   STARTING, STOPPED, UNKNOWN_END)
from lhr_machines.jobs import estimate, filing, logs, marks, progress, untrusted
from lhr_machines.jobs.calls import Calls
from lhr_machines.jobs.host import Host
from lhr_machines.jobs.job import Job
from lhr_machines.jobs.store import Store, write
from lhr_machines.jobs.systemd import KILL_AFTER, SystemdError

MEASURE, SEND = 10, 30  # seconds between two looks at the counters, and two records without news
STALLED_AFTER, STALLED_THREADS = 900, 0.05
DISTURBED_THREADS = 2
GIVE_WAY = 300  # seconds between a claim of the machine and the stop
CI_LONGEST = 3600  # a CI job that did not say its end is over after this
DOCKER_LAG = 15
CREATE_TAKES = 10  # seconds that Docker can need to make a container on a full machine
CLOCKS_DIFFER = 60  # seconds between two machines
LATE_CONTAINERS = 120  # Docker can start a container a moment after its job ended
KEEP = 50  # ended jobs that stay in memory


class Queue(Calls, Host):
    def __init__(self, root, config, systemd, login_of, unfiled, clock=time.time):
        root = pathlib.Path(root)
        self._folder, self._run_folder = root / "var/lib/lhr", root / "run/lhr"
        self._config, self._systemd = config, systemd
        self._login_of, self._unfiled, self._clock = login_of, unfiled, clock
        self.name, self._caps = config["name"], config.get("caps", {})
        # A cap makes the machine smaller.
        self._threads = min(systemd.threads, self._caps.get("max_threads") or systemd.threads)
        self._memory = self._whole_memory = min(systemd.memory, self._caps.get("max_memory") or systemd.memory)
        self._yields = bool(config.get("yields"))  # people sit at this computer
        self._store = Store(self._folder / "jobs.sqlite", self._run_folder / "jobs", clock)
        self._status, self._status_is = {"machines": [], "jobs": []}, None
        self._faults = {}  # number: the last fault with this job
        self._marks_to_send, self._to_send = [], set()
        self._told_to_stop = set()  # since the start of agentd, so a stop is sent again after a crash
        self._late = {}  # number: (job, until when we look for late containers)
        self._ci = None
        self._measured_at = self._sent_at = clock()
        self.sample = None  # the last one, for `status`
        kept = self._folder / "mark.json"
        self._mark = json.loads(kept.read_text(encoding="utf-8")) if kept.exists() else marks.new(self.name)
        self._jobs = {number: Job(number, *kept) for number, kept in self._store.jobs().items()}
        self._host, self._host_cpu, self._limit = self._read_host(), None, None
        self._warnings = []
        self._go_on()
        self._last = self._store.last_number()

    def _go_on(self):
        """After a start of agentd: bring back what a crash can have left half done."""
        self._to_send = set(self._jobs)  # the last change is perhaps not in the outbox
        for job in self._jobs.values():
            if job["state"] in ACTIVE and job["boot_id"] != self._systemd.boot_id:
                if self._environment_was_off(job):
                    continue
                # What a job needs for its start, such as its variables, is only in memory.
                self._end(job, LOST, f"{self.name} restarted" + ("" if job.on else " before it started. File it again"))
            elif job.on and not job.ending:
                self._systemd.freeze(job.own["cgroup"], job["state"] == PAUSED)

    # For agentd

    def active(self):
        """The name of the control group of each job that runs -> its record."""
        return {job.own["unit"]: job.record for job in self._jobs.values() if job.on}

    def changed(self):
        """(kind, record) pairs to send since the last call."""
        found = [("job", self._jobs[number].record) for number in sorted(self._to_send)]
        found += [("mark", mark) for mark in self._marks_to_send]
        self._to_send, self._marks_to_send = set(), []
        ended = sorted(number for number, job in self._jobs.items() if job["state"] in ENDED)
        for number in ended[:-KEEP]:
            del self._jobs[number]
        return found

    def close(self):
        self._store.close()

    def news(self):
        """Texts about the queue itself since the last call, for example a broken database."""
        found, self._store.news = self._store.news, []
        return found

    def tick(self):
        """Compare each record with the machine. Call it each second."""
        now = self._clock()
        self._read_status()
        for job in [job for job in self._jobs.values() if job.on]:
            self._guard(job, self._watch)
        if marks.is_over(self._mark, now):
            self._set_mark(marks.new(self.name, from_at=now))
            self._marks_to_send.append(self._mark)
        self._obey_host()
        self._hold_jobs()
        self._schedule()
        if now - self._measured_at >= MEASURE:
            self._measure(now)
            self._store.flush()
        self._stop_late_containers(now)

    def _guard(self, job, do):
        """A fault with one job must not hold the others."""
        try:
            do(job)
            self._faults.pop(job.number, None)
        except Exception as error:
            if self._faults.get(job.number) != repr(error):
                self._faults[job.number] = repr(error)
                logging.exception("a fault with %s", job["id"])
                self._store.news.append(f"agentd has a fault with {job['id']}: {error!r}")

    # CI

    def ci_start(self, args):
        """True: go. False: an exclusive job has the machine or is the next one. Ask again."""
        next_ = any(job.exclusive and job["state"] == QUEUED and job.own["in_line"] for job in self._jobs.values())
        if next_ or self.mark()["state"] in ("exclusive", "closed"):
            return False
        self._ci = {**args, "at": self._clock()}
        return True

    def ci_end(self):
        self._ci = None
        self._schedule()

    def _ci_runs(self):
        return self._ci is not None and self._clock() - self._ci["at"] < CI_LONGEST

    # The line

    def mark(self):
        """What holds for this machine now: an exclusive job, or what a person declared."""
        alone = self._alone()
        return marks.of_job(alone.record) if alone and not self._claimed(alone) else self._mark

    def _alone(self):
        return next((job for job in self._jobs.values() if job.exclusive and job.on), None)

    def _claimed(self, job):
        """True if the machine belongs to somebody who wants it back from this job."""
        return (self._yields and self._mark["state"] == "reserved"
                and not marks.is_for(self._mark, job["person"]))

    def _schedule(self):
        """Start what may start, in order, and write down why the others wait."""
        waiting = sorted((job for job in self._jobs.values() if job["state"] == QUEUED),
                         key=lambda job: ("skipped_line" not in job["notes"], job.number))
        first = None  # the first job that waits for a place. Nobody passes it
        for job in waiting:
            reason, in_line = self._waits_for(job, first)
            if reason is None:
                self._start(job)
                continue
            if in_line and first is None:
                first = job
            end = self._expected_end(job)
            if (reason, in_line, end) != (job["reason"], job.own["in_line"], job["end"]):
                job.record.update(reason=reason, end=end)
                job.own["in_line"] = in_line
                self._save(job)

    def _waits_for(self, job, first):
        """(why the job cannot start now, or None; whether the jobs behind it wait for it)"""
        needs, now = job["needs"], "skipped_line" in job["notes"]
        before = [name for name in job["after"] if self.job(name)["state"] in ACTIVE]
        if before:
            return f"after {' and '.join(before)}", False
        if reason := marks.why_not(self.mark(), job["person"]) or self._why_not_now():
            return reason, False
        others = [other for other in self._jobs.values() if other.on and (job.spare or not other.spare)]
        if first and not job.spare and not now:
            return f"in line after {first['id']}", True
        if job.exclusive:
            names = [other["id"] for other in others if other["state"] != PAUSED]
            names += ["a CI job"] if self._ci_runs() else []
            return (f"needs {self.name} alone, after {' and '.join(names)}" if names else None), True
        if now or not others:
            return None, True
        # A frozen job uses no threads, and keeps its memory.
        threads = max(0, self._threads - sum(o["needs"]["threads"] for o in others if o["state"] != PAUSED))
        memory = max(0, self._memory - sum(o["needs"]["memory"] for o in others))
        beside = " and ".join(other["id"] for other in others)
        if needs["threads"] > threads:
            return f"needs {needs['threads']} threads, {threads} are free beside {beside}", not job.spare
        if needs["memory"] > memory:
            return f"needs {_gb(needs['memory'])} of memory, {_gb(memory)} are free beside {beside}", not job.spare
        return None, True

    def _start(self, job):
        now = self._clock()
        job.record.update(state=STARTING, reason=None, started_at=int(now))
        job.own.update(in_line=False, busy_at=now)
        if job["end"]["kind"] == "estimate":
            job.record["end"] = dict(UNKNOWN_END)
        self._save(job)
        self._launch(job)

    def _launch(self, job):
        own = job.own
        try:
            self._systemd.start(job.number, own["uid"], own["gid"], own["low"], f"{job['id']} {job['title']}")
        except SystemdError as error:
            if "already" not in str(error):
                self._end(job, FAILED, f"systemd did not start it: {error}")
            # Else a start from before a crash is on its way, and the next tick sees it.
            return
        job.record["state"] = RUNNING
        self._guess(job)
        self._save(job)
        self._has_machine(job)

    def _has_machine(self, job):
        """Say that an exclusive job has the machine, and freeze the spare jobs."""
        if job.exclusive:
            if (self._unfiled() or 0) > DISTURBED_THREADS:
                self._note(job, "disturbed", True)
            self._marks_to_send.append(marks.of_job(job.record))
            self._hold_jobs()

    # Jobs that give way

    def _must_hold(self, job):
        """Who freezes this job now: ("claim", "host" or "alone", person, reason), or None."""
        if self._claimed(job):
            return "claim", self._mark["person"], f"{self._mark['person']} has {self.name}"
        if reason := self._why_not_now():
            return "host", None, reason
        alone = self._alone()
        if alone and job.spare:
            return "alone", alone["person"], f"{alone['id']} has {self.name} alone"
        return None

    def _hold_jobs(self):
        """Freeze what must give way, and let it go on when the reason is over."""
        now = self._clock()
        for job in [job for job in self._jobs.values() if job["state"] in (RUNNING, PAUSED) and not job.ending]:
            kind, person, reason = self._must_hold(job) or (None, None, None)
            if kind != "claim":
                job.own["give_way_at"] = None
            elif job.own["give_way_at"] is None:
                job.own["give_way_at"] = now + GIVE_WAY
            if kind and job["state"] == RUNNING:
                if person:  # A hand on the mouse is often a mistake, and no news for the team.
                    self._act(job, "pause", person, reason)
                self._pause(job, kind, reason)
            elif kind == "claim" and now >= job.own["give_way_at"]:
                self._act(job, "stop", person, f"gave way to {person}")
                self._stop(job, f"gave way to {person}")
            elif not kind and job.own["held"] in ("claim", "alone", "host"):
                if job.own["held"] != "host":
                    self._act(job, "resume", job["person"], f"{self.name} is free again")
                self._resume(job)

    def _pause(self, job, held, reason):
        job.own["held"] = held
        if job["state"] != PAUSED:
            job.own["paused_at"] = self._clock()
        job.record.update(state=PAUSED, reason=reason)
        self._save(job)
        self._systemd.freeze(job.own["cgroup"], True)

    def _resume(self, job):
        now = self._clock()
        job.own["paused"] += now - job.own["paused_at"]
        job.own.update(held=None, paused_at=None, busy_at=now)
        job.record.update(state=RUNNING, reason=None)
        self._save(job)
        self._systemd.freeze(job.own["cgroup"], False)

    # From the start to the end

    def _watch(self, job):
        """Has it started, has it ended, is all of it gone?"""
        now, own = self._clock(), job.own
        alive = self._systemd.alive(own["cgroup"])
        if job["state"] == STARTING:
            if not alive and self._systemd.can_start(job.number):
                self._launch(job)
                return
            job.record["state"] = RUNNING
            self._save(job)
            self._has_machine(job)
        self._read_progress(job)
        if own["over"] is None:
            self._look_for_end(job, alive)
            if job["state"] in ENDED:
                return
        if (own["stop"] or own["over"]) and job.number not in self._told_to_stop:
            self._send_stop(job)
        if own["over"] and not alive:
            # Docker is done a few seconds later. Until then, the next job cannot use the same names.
            busy = self._systemd.docker_has(job["id"]) or (
                own["stop"] and now - self._systemd.docker_called_at(job.number) < CREATE_TAKES)
            if not busy or now - own["gone_at"] > KILL_AFTER + DOCKER_LAG:
                self._finish(job)
            return
        since = [at for at in (own["stop"] and own["stop"]["at"], own["gone_at"]) if at]
        if not since:
            self._check_end(job, now)
        elif now - min(since) > KILL_AFTER:
            self._systemd.kill(own["cgroup"])

    def _look_for_end(self, job, alive):
        """Write down how the main process ended. Then the rest of the job must end too."""
        own = job.own
        if own["process"]:  # It ran before we knew it, so systemd has no exit code.
            if self._systemd.alive(own["process"]):
                return
            container = self._systemd.container(own["container"]) if own["container"] else None
            own["over"] = {"at": self._clock(), "exit_code": container and container["exit_code"], "signal": None}
        elif alive and not self._systemd.main_is_gone(job.number, own["uid"]):
            return
        else:
            own["over"] = self._systemd.ended(job.number)
            if own["over"] is None and alive:
                return  # systemd sees it in a moment.
            if own["over"] is None and not own["stop"]:
                self._end(job, LOST, "it is gone, and left no exit code")
                return
            # After a stop, systemd forgets the job and its exit code at once.
            own["over"] = own["over"] or {"at": self._clock(), "exit_code": None, "signal": None}
        own["over"]["usage"] = self._systemd.usage(own["cgroup"])
        own["gone_at"] = self._clock()
        self._save(job)
        self._send_stop(job)

    def _stop(self, job, reason, again=False):
        """Write down that it stops, and send TERM. `_watch` does the rest, also after a crash.

        With `again`, the job goes back into the line afterwards.
        """
        if job.own["stop"] is None or (job.own["again"] and not again):
            job.own["stop"] = {"at": (job.own["stop"] or {"at": self._clock()})["at"], "reason": reason}
            job.own["again"] = again
            job.record["reason"] = reason
            # The counters of work that we did not start are gone when it ends.
            if usage := self._systemd.usage(job.own["cgroup"]):
                self._use(job, usage)
        self._save(job)
        self._send_stop(job)

    def _send_stop(self, job):
        self._told_to_stop.add(job.number)
        self._systemd.stop(job.own["unit"])
        # A frozen process gets the signal when it runs again.
        self._systemd.freeze(job.own["cgroup"], False)

    def _finish(self, job):
        """All of it is gone. Say how it ended."""
        own, over = job.own, job.own["over"]
        if own["again"]:
            self._read_progress(job)
            self._put_back(job)
            return
        if over["usage"]:
            self._use(job, over["usage"])
        self._read_progress(job)
        bad = next((step for step in job["steps"] if step["exit_code"]), None)
        job.record["exit_code"] = code = over["exit_code"]
        if own["stop"]:
            state, reason = STOPPED, own["stop"]["reason"]
        elif own["out_of_memory"]:
            state, reason = FAILED, f"memory ran out, and the system ended {own['out_of_memory']} of its processes"
        elif code:
            state, reason = FAILED, f"killed by {over['signal']}" if over["signal"] else f"exit {code}"
        elif bad:
            state, reason = FAILED, f"step {bad['name']} exited {bad['exit_code']}"
        else:
            state, reason = FINISHED, None
            if code is None and "adopted" in job["notes"]:
                reason = "lhr did not start it, so nobody knows its exit code"
        self._end(job, state, reason, over["at"])

    def _end(self, job, state, reason, at=None):
        was_on, now = job.on, self._clock()
        if was_on:
            self._read_progress(job)
        job.record.update(state=state, reason=reason, ended_at=int(at or now),
                          commit=job["commit"] or self._systemd.commit(job.number, job.own["uid"]))
        if job["end"]["kind"] == "estimate":
            job.record["end"] = dict(UNKNOWN_END)
        if was_on:
            progress.end(job.record, job["ended_at"])
            job.record["log_tail"] = self._tail(job)
            self._late[job.number] = (job, now + LATE_CONTAINERS)
        self._save(job)
        self._systemd.forget(job.number)
        self._again_file(job.number).unlink(missing_ok=True)
        if was_on and job.exclusive:
            # The newest mark wins everywhere, so what a person declared before must be newer now.
            self._set_mark({**self._mark, "from_at": now})
            self._marks_to_send.append(self._mark)

    def _stop_late_containers(self, now):
        for number, (job, until) in list(self._late.items()):
            if self._systemd.alive(job.own["cgroup"]):
                self._systemd.stop(job.own["unit"])
                self._systemd.kill(job.own["cgroup"])
            elif now > until:
                self._systemd.docker_has(job["id"])  # It removes a container that came late and never started.
                del self._late[number]

    def _check_end(self, job, now):
        """A job past its end goes on, and its person hears about it."""
        end = job["end"]
        if end["kind"] not in ("declared", "approximate", "indefinite") or now < end["high"]:
            return
        if end["kind"] == "indefinite":
            self._act(job, "ask", "lhr", f"it runs without an end. Is it still needed? Use lhr end {job['id']} or "
                                         f"lhr stop {job['id']}")
            job.record["end"] = {**end, "high": int(now) + filing.ASK_AGAIN}
            self._save(job)
        elif job.own["stop_at_end"]:
            self._act(job, "stop", job["person"], "its end, with --stop-at-end")
            self._stop(job, "stopped at its end, as its person asked")
            return
        self._note(job, "past_end", True)

    # Counters

    def _measure(self, now):
        seconds, self._measured_at = min(now - self._measured_at, 2 * MEASURE), now
        running = [job for job in self._jobs.values() if job.on]
        threads = {}
        for job in running:
            usage = self._systemd.usage(job.own["cgroup"])
            if usage is None:
                continue
            before, job.own["cpu"] = job.own["cpu"], [now, usage["cpu_seconds"]]
            if before and now > before[0]:
                threads[job.number] = (usage["cpu_seconds"] - before[1]) / (now - before[0])
            self._use(job, usage)
            job.record["commit"] = job["commit"] or self._systemd.commit(job.number, job.own["uid"])
            job.record["image"] = job["image"] or self._systemd.image(job.own["cgroup"])
        unfiled = self._unfiled() or 0
        for job in running:
            if job.exclusive and job["state"] == RUNNING and unfiled > DISTURBED_THREADS:
                self._note(job, "disturbed", True)
        send = now - self._sent_at >= SEND
        for job in running:
            if job.number in threads and job["state"] == RUNNING:
                self._beside(job, seconds, unfiled, threads, now)
            self._guess(job)
            if send:
                job.record["log_tail"] = self._tail(job)
                self._save(job)
        if send:
            self._sent_at = now

    def _use(self, job, usage):
        # Without memory.peak, the counters give the memory of now.
        peak = max(usage["memory_peak"], job["used"]["memory_peak"] or 0)
        job.record["used"] = {"cpu_seconds": usage["cpu_seconds"], "memory_peak": peak, "disk_written": usage["disk_written"]}
        job.own["out_of_memory"] = usage["out_of_memory"]

    def _beside(self, job, seconds, unfiled, threads, now):
        """The load of others while it runs, and whether it does anything itself."""
        others = {number: used for number, used in threads.items() if number != job.number}
        other = unfiled + sum(others.values())
        total, time_, most = job.own["other"]
        total, time_, most = job.own["other"] = [total + other * seconds, time_ + seconds, max(most, other)]
        names = [*(job["other_load"] or {"jobs": []})["jobs"],
                 *(self._jobs[number]["id"] for number, used in others.items() if used >= 0.1)]
        job.record["other_load"] = {"mean": round(total / time_, 1), "max": round(most, 1), "jobs": list(dict.fromkeys(names))}
        if threads[job.number] >= STALLED_THREADS:
            job.own["busy_at"] = now
        self._note(job, "stalled", now - job.own["busy_at"] >= STALLED_AFTER)

    def _note(self, job, name, on):
        if on == (name in job["notes"]):
            return
        job.record["notes"] = [*job["notes"], name] if on else [note for note in job["notes"] if note != name]
        self._save(job)

    # Ends that nobody declared

    def _guess(self, job):
        """A new estimate for a job that runs."""
        if job["end"]["kind"] not in ("estimate", "unknown"):
            return
        now = self._clock()
        start = job["started_at"] + job.own["paused"] + (now - job.own["paused_at"] if job.own["paused_at"] else 0)
        found = estimate.duration(job.own["history"], job["units"], now - start)
        if not found or start + found[1] <= now or "stalled" in job["notes"]:
            job.record["end"] = dict(UNKNOWN_END)
        else:
            job.record["end"] = {"kind": "estimate", "low": int(max(now, start + found[0])),
                                 "high": int(start + found[1]), "basis": found[2]}

    def _expected_end(self, job):
        """The estimate for a job that waits: when the jobs before it end, and then its own time."""
        if job["end"]["kind"] not in ("estimate", "unknown"):
            return job["end"]
        found = estimate.duration(job.own["history"], None, 0)
        if job["after"]:
            before = [self.job(name) for name in job["after"]]
        else:
            before = [other.record for other in self._jobs.values()
                      if other.on or (other["state"] == QUEUED and other.number < job.number)]
        ends = [record["end"] for record in before if record["state"] in ACTIVE]
        if not found or not ends or any(end["low"] is None for end in ends):
            return dict(UNKNOWN_END)
        return {"kind": "estimate", "low": int(max(end["low"] for end in ends) + found[0]),
                "high": int(max(end["high"] for end in ends) + found[1]), "basis": found[2]}

    # Records and files

    def _act(self, job, what, person, why):
        job["actions"].append({"at": int(self._clock()), "what": what, "person": person, "reason": why})

    def _save(self, job):
        job.record["rev"] += 1
        self._store.save(job.number, job.record, job.own)
        self._to_send.add(job.number)

    def _set_mark(self, mark):
        self._mark = mark
        try:
            write(self._folder / "mark.json", json.dumps(mark))
        except OSError as error:
            self._store.news.append(f"The mark of {self.name} is not on the disk, and a restart forgets it: {error}")

    def _read_status(self):
        """The last answer of the server. It can have a newer mark for this machine."""
        file = self._folder / "inbox/status.json"
        try:
            about = os.lstat(file)
        except FileNotFoundError:
            return
        if (about.st_ino, about.st_mtime_ns) == self._status_is:
            return
        self._status_is = about.st_ino, about.st_mtime_ns
        found = untrusted.status(file)
        if found is None:
            self._store.news.append("The last answer of the server is not valid, so the one before it counts")
            return
        self._status = found
        mark = next((m["mark"] for m in self._status["machines"] if m["name"] == self.name), None)
        # A mark with a job comes from here, so we know more about it than the server. And a mark from
        # the future would win against all others.
        if mark and not mark["job"] and marks.is_newer(mark, self._mark) and mark["from_at"] <= self._clock() + CLOCKS_DIFFER:
            self._set_mark(mark)

    def _log(self, job):
        """Where the log is. On a full disk it is in memory."""
        in_memory = self._systemd.log_in_memory(job.number)
        return in_memory if os.path.exists(in_memory) else job.own["log"]

    def _tail(self, job):
        return logs.tail(self._log(job), job.own["uid"], LOG_TAIL)

    def _read_progress(self, job):
        """Read the new lines of the log. Each line counts from now, and not from after the end."""
        own, changed = job.own, False
        now = own["over"]["at"] if own["over"] else self._clock()
        while True:
            lines, offset = logs.lines(self._log(job), own["uid"], own["offset"])
            if offset == own["offset"]:
                break
            own.update(offset=offset, busy_at=now)
            for line in lines:
                if line.startswith("=== "):
                    own["parallel"] = progress.read(job.record, line, int(now), own["parallel"])
                    changed = True
        if changed:
            self._guess(job)
            self._save(job)

    def job(self, name):
        """The record of a job, or Refused."""
        machine, _, number = str(name).rpartition("-")
        if machine != self.name or not number.isdecimal():
            raise filing.Refused(f"{name} is not a job of {self.name}.", "`lhr jobs --all` shows the jobs.")
        known = self._jobs.get(int(number))
        record = known.record if known else self._store.get(int(number))[0]
        if record is None:
            raise filing.Refused(f"There is no job {name}.", "`lhr jobs --all` shows the jobs.")
        return record

    def handle(self, request, peer):
        """One request from the socket. `peer` has pid, uid and gid of the caller."""
        self._warnings = []
        try:
            call = getattr(self, f"_do_{request.get('op')}", None)
            if call is None:
                raise filing.Refused(f"There is no call {request.get('op')!r}.")
            result = call(request.get("args") or {}, request.get("person"), request.get("why"), peer)
        except contract.Invalid as error:
            return {"ok": False, "error": str(error), "hint": getattr(error, "hint", None)}
        if self._store.problem:
            self._warnings.append(f"The disk of {self.name} has no record of this: {self._store.problem}")
        return {"ok": True, "result": result, **({"warning": " ".join(self._warnings)} if self._warnings else {})}


def _gb(size):
    return f"{size / 1e9:.{0 if size >= 1e10 else 1}f} GB"
